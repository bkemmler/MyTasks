"""Task list of the uikit UI: capture, views, filters, row provider, actions, details (R10-R31).

Filters, selection and the detail form live in me.* (per user, in memory); the view, the sort order
and the column widths live in me.keep, which uikit keeps in a file. All data access goes through
TaskRepository with the caller's id, so a user only ever sees their own tasks.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pydantic
from sqlalchemy import select

from app import ui as uimod
from app.core.database import async_session_factory
from app.core.exceptions import NotFoundError, ValidationError
from app.models.category import Category
from app.repositories.task_repo import TaskRepository
from app.routers.tasks import apply_update, capture, queue_reparse
from app.schemas.task import TaskUpdate
from app.services.sse import sse_manager

log = logging.getLogger(__name__)

VIEWS = ["today", "tomorrow", "week", "next_week", "inbox", "review", "all"]  # order of the view tabs
UNDO_SECONDS = 8
MAX_CAPTURE = 5000
DEFAULTS = {
    "capture": "", "capture_len": 0, "capture_err": "", "capture_open": False,
    "keep": {"view": 0, "table": {}},  # table: {"widths": {...}, "sort": {"key", "dir"}}, written by the renderer
    "sel": "", "undo": "", "del_open": False, "del_title": "", "del_uuid": "",
    "f": {"search": "", "status": "", "prio": "", "cat": "", "undated": False, "done": False},
    "categories": [{"value": "", "label": "@filter.cat_all"}],
    "d": {"open": False, "uuid": "", "title": "", "due": "", "orig_due": "", "rec": "none", "cat": "",
          "status": "offen", "prio": 3, "waiting": "", "desc": "", "notes": "", "cats": [],
          "subtasks": [], "has_sub": False, "source": "", "raw_open": False},  # detail form, filled by detail.open
    "d0": {},  # detail form as loaded; save writes only the fields that differ
}
FORM_FIELDS = ("title", "due", "rec", "cat", "status", "prio", "waiting", "desc", "notes")
WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


# ---- rows ---------------------------------------------------------------------------------

def _now(tz: str) -> datetime:
    """Now as naive local time of the user; due_at is stored as naive wall time like the React UI reads it."""
    try:
        return datetime.now(ZoneInfo(tz)).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _in_view(t, view: str, now: datetime, undated: bool) -> bool:
    """Same rules as the former React UI (frontend/src/pages/Tasks.tsx, removed in 1.0.0)."""
    due, start = t.due_at, t.start_at
    if undated and not due and not start:
        return True
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - timedelta(days=today.weekday())
    week_end = week + timedelta(days=7) - timedelta(microseconds=1)
    if view == "today":
        return bool((due and due < today + timedelta(days=1)) or (start and start <= now))
    if view == "tomorrow":
        return bool(due and today + timedelta(days=1) <= due <= today + timedelta(days=2))
    if view == "week":
        return bool(due and week <= due <= week_end)
    if view == "next_week":
        return bool(due and week + timedelta(days=7) <= due <= week_end + timedelta(days=7))
    if view == "inbox":
        return not due and t.status not in ("erledigt", "abgebrochen")
    return True


def _matches(t, q: str) -> bool:
    return any(q in (v or "").lower() for v in (t.title, t.description, t.source_text, t.waiting_for))


def _sorted(tasks: list, sort: dict | None, view: str, categories: dict[int, str]) -> list:
    """By the clicked column header, else by due date (inbox: newest first). Empty values come last either way."""
    values = {
        "title": lambda t: t.title.lower(),
        "prio": lambda t: t.priority,
        "due": lambda t: t.due_at,
        "category": lambda t: categories.get(t.category_id, "").lower(),
    }
    value, desc = values.get((sort or {}).get("key")), (sort or {}).get("dir") == "desc"
    if value is None:
        value, desc = (lambda t: t.created_at, True) if view == "inbox" else (values["due"], False)
    filled = [t for t in tasks if value(t) not in (None, "")]
    return sorted(filled, key=value, reverse=desc) + [t for t in tasks if value(t) in (None, "")]


def _row(t, categories: dict[int, str]) -> dict:
    due = ""
    if t.due_at:
        due = t.due_at.strftime("%d.%m.%Y" if t.due_is_all_day else "%d.%m.%Y %H:%M")
    return {"uuid": t.uuid, "done": t.status == "erledigt", "title": t.title, "prio": f"P{t.priority}",
            "review": "⚠" if t.needs_review else "",
            "hints": [h for h, on in (("✦", t.llm_state == "pending"), ("↻", t.recurrence_rule)) if on],
            "due": due, "category": categories.get(t.category_id, "")}


async def _rows(user_id: int, tz: str, me: dict, sort: dict | None) -> list[dict]:
    f, index = me["f"], me["keep"].get("view")
    view = VIEWS[index] if index in range(len(VIEWS)) else "today"
    async with async_session_factory() as db:
        # shortcut: loads all matching tasks of the user per page request; fine for personal
        # lists, move filtering into SQL if a user has many thousand open tasks
        tasks = await TaskRepository(db, user_id).get_all(
            status=f["status"] or None,
            priority=f["prio"] or None,
            category_id=f["cat"] or None,
            needs_review=True if view == "review" else None,
            include_completed=bool(f["done"]) or f["status"] == "erledigt",
            limit=100_000,
        )
        categories = dict(await _category_names(db, user_id))
    now, q = _now(tz), str(f["search"] or "").strip().lower()
    shown = [t for t in tasks if _in_view(t, view, now, f["undated"]) and (not q or _matches(t, q))]
    return [_row(t, categories) for t in _sorted(shown, sort, view, categories)]


def provide(offset: int, count: int, sort) -> tuple[int, list[dict]]:
    user = uimod.run(uimod._load(uimod.ui.user))
    if not uimod._usable(user):
        return 0, []
    rows = uimod.run(_rows(user.id, user.timezone, uimod.ui.get("me"), sort))
    return len(rows), rows[offset:offset + count]


# ---- actions ------------------------------------------------------------------------------

async def _category_names(db, user_id: int) -> list[tuple[int, str]]:
    result = await db.execute(select(Category.id, Category.name)
                              .where(Category.user_id == user_id).order_by(Category.name))
    return list(result.all())


async def _categories(user_id: int) -> list[dict]:
    async with async_session_factory() as db:
        return DEFAULTS["categories"] + [{"value": cid, "label": name} for cid, name in await _category_names(db, user_id)]


def on_connect(user) -> None:
    """Called from the uikit.connect handler: the category filter needs the user's categories."""
    uimod.ui.set("me.categories", uimod.run(_categories(user.id)))


async def _capture(user_id: int, text: str) -> int:
    async with async_session_factory() as db:
        return len(await capture(db, user_id, text))


async def _act(user_id: int, uuid: str, action: str, value=None) -> str:
    """Change one task of this user; returns its title. NotFoundError for foreign or unknown uuids."""
    async with async_session_factory() as db:
        repo = TaskRepository(db, user_id)
        task = await repo.get_by_uuid(uuid)
        if action == "complete":
            if task.status != "erledigt":  # a double click must not create two follow-up instances
                await repo.complete(task)
        elif action == "reopen":
            if task.status == "erledigt":
                await repo.reopen(task)
        elif action == "priority":
            task.priority = value
        elif action == "next_priority":
            task.priority = task.priority % 4 + 1
        elif action == "confirm_review":
            task.needs_review = False
        elif action == "reparse":
            await queue_reparse(db, user_id, task)
        elif action == "delete":
            await repo.soft_delete(task)
        await db.commit()
        return task.title


def _target(data: dict) -> str:
    """Row of the context menu, else the selected row."""
    return data.get("row_key") or uimod.ui.get("me.sel") or ""


def _do(user, data: dict, action: str, value=None) -> str | None:
    uuid = _target(data)
    if not uuid:
        return None
    try:
        title = uimod.run(_act(user.id, uuid, action, value))
    except NotFoundError:
        uimod.ui.notify("@err.not_found", level="warning")
        uimod.ui.refresh_rows("tasks")
        return None
    except ValidationError:
        uimod.ui.notify("@err.no_source", level="warning")
        return None
    log.info("UI: %s %s task %s", user.username, action, uuid)
    uimod.ui.refresh_rows("tasks")
    return title


# ---- details (R30, R31) -------------------------------------------------------------------

def _rec_option(rule: str | None) -> str:
    """Recurrence rule -> select option, as ruleToOption in TaskRow.tsx."""
    for option in ("daily", "weekly", "monthly", "yearly"):
        if rule and rule.startswith(f"FREQ={option.upper()}"):
            return option
    return "none"


def _rec_rule(option: str, due: datetime | None) -> str | None:
    """Select option -> recurrence rule anchored on the due date, as optionToRule in TaskRow.tsx."""
    base = due or datetime.now()
    return {
        "daily": "FREQ=DAILY",
        "weekly": f"FREQ=WEEKLY;BYDAY={WEEKDAYS[base.weekday()]}",
        "monthly": f"FREQ=MONTHLY;BYMONTHDAY={base.day}",
        "yearly": f"FREQ=YEARLY;BYMONTH={base.month};BYMONTHDAY={base.day}",
    }.get(option)


def _form(t, cats: list[tuple[int, str]]) -> dict:
    moved = t.original_due_at and t.original_due_at != t.due_at
    return {
        "open": True, "uuid": t.uuid, "title": t.title,
        "due": t.due_at.strftime("%Y-%m-%dT%H:%M") if t.due_at else "",
        "orig_due": t.original_due_at.strftime("%d.%m.%Y %H:%M") if moved else "",
        "rec": _rec_option(t.recurrence_rule), "cat": t.category_id or "", "status": t.status,
        "prio": t.priority, "waiting": t.waiting_for or "", "desc": t.description or "", "notes": t.notes or "",
        "cats": [{"value": "", "label": "@detail.no_category"}] + [{"value": i, "label": n} for i, n in cats],
        "subtasks": [{"id": s.id, "done": "✓" if s.is_done else "", "title": s.title} for s in t.subtasks],
        "has_sub": bool(t.subtasks), "source": t.source_text or "", "raw_open": False,
    }


async def _load_form(user_id: int, uuid: str) -> dict:
    async with async_session_factory() as db:
        task = await TaskRepository(db, user_id).get_by_uuid(uuid)
        return _form(task, await _category_names(db, user_id))


def _changes(form: dict, before: dict) -> dict:
    """Changed form fields as validated TaskUpdate fields; ValueError on bad input."""
    changed = {k for k in FORM_FIELDS if form.get(k) != before.get(k)}
    due = datetime.fromisoformat(form["due"]) if form.get("due") else None
    updates: dict = {}
    if "title" in changed:
        # the title field is multiline only for reading; a title stays one line
        updates["title"] = " ".join(str(form["title"]).split())
    if "due" in changed:
        updates["due_at"] = due
        if due:  # midnight means "the whole day", as the capture pipeline stores it
            updates["due_is_all_day"] = due.time() == time(0)
    if "rec" in changed:
        updates["recurrence_rule"] = _rec_rule(form["rec"], due)
    if "cat" in changed:
        updates["category_id"] = form["cat"] or None
    for field, column in (("status", "status"), ("prio", "priority")):
        if field in changed:
            updates[column] = form[field]
    for field, column in (("waiting", "waiting_for"), ("desc", "description"), ("notes", "notes")):
        if field in changed:
            updates[column] = str(form[field] or "").strip() or None
    try:  # the renderer is not trusted: same checks as PATCH /tasks/{uuid}
        return TaskUpdate.model_validate(updates).model_dump(exclude_unset=True)
    except pydantic.ValidationError as e:
        raise ValueError(str(e)) from e


async def _save(user_id: int, uuid: str, updates: dict) -> None:
    updates = dict(updates)  # the caller logs the original
    async with async_session_factory() as db:
        repo = TaskRepository(db, user_id)
        task = await repo.get_by_uuid(uuid)
        category = updates.get("category_id")
        if category is not None and category not in dict(await _category_names(db, user_id)):
            raise ValueError(f"category {category} is not the user's")
        done = updates.get("status") == "erledigt" and task.status != "erledigt"
        if done:  # complete() sets completed_at and creates the next recurrence instance
            del updates["status"]
        elif "status" in updates:
            updates["completed_at"] = None
        await apply_update(db, task, updates)
        if done:
            await db.refresh(task)  # the commit expired it; lazy loads fail under asyncio
            await repo.complete(task)


def _shift(form_due: str, days: int, tz: str) -> str:
    """+N days keeps the time; without a date it starts from today 00:00 (as TaskRow.tsx)."""
    base = datetime.fromisoformat(form_due) if form_due else datetime.combine(_now(tz).date(), time(0))
    return (base + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")


def open_detail(user, uuid: str) -> None:
    """Open the detail dialog; a message instead if the task is unknown or belongs to someone else."""
    ui = uimod.ui
    try:
        form = uimod.run(_load_form(user.id, uuid))
    except NotFoundError:
        ui.notify("@err.not_found", level="warning")
        ui.refresh_rows("tasks")
        return
    ui.update({"me.d": form, "me.d0": {k: form[k] for k in FORM_FIELDS}, "me.sel": uuid})
    ui.focus("d_title")


def _close_detail() -> None:
    uimod.ui.set("me.d.open", False)
    uimod.show_address()


def _clear_undo(name: str, uuid: str) -> None:
    if uimod.ui is not None and uimod.ui.get("me.undo", user=name) == uuid:
        uimod.ui.set("me.undo", "", user=name)


def register() -> None:
    ui, handler = uimod.ui, uimod.handler
    ui.rows("tasks")(provide)

    @handler("capture.changed")
    def changed(user, data):
        text = ui.get("me.capture") or ""
        ui.update({"me.capture_len": len(text), "me.capture_err": ""})

    @handler("capture.open")
    def open_capture(user, data):
        ui.set("me.capture_open", True)
        ui.focus("capture_dlg_text")

    @handler("capture.send")
    def send(user, data):
        text = (ui.get("me.capture") or "").strip()
        if not text:
            ui.set("me.capture_err", "@capture.empty")
            return
        if len(text) > MAX_CAPTURE:  # the renderer checks too, but values from it are not trusted
            ui.set("me.capture_err", "@capture.too_long")
            return
        count = uimod.run(_capture(user.id, text))
        log.info("UI: %s captured %d task(s)", user.username, count)
        ui.update({"me.capture": "", "me.capture_len": 0, "me.capture_err": "", "me.capture_open": False})
        ui.notify("@capture.done", level="success")
        ui.refresh_rows("tasks")

    @handler("tasks.filter")  # view tabs and filters
    def filtered(user, data):
        ui.refresh_rows("tasks")
        uimod.show_address()

    @handler("task.complete")
    def complete(user, data):
        uuid = _target(data)
        if _do(user, data, "complete"):
            ui.set("me.undo", uuid)
            if ui.get("me.sel") == uuid:
                ui.set("me.sel", "")
            timer = threading.Timer(UNDO_SECONDS, _clear_undo, (ui.user, uuid))
            timer.daemon = True
            timer.start()

    @handler("task.check")  # the checkbox in the list
    def check(user, data):
        if data.get("value") is True:
            complete(user, data)
        elif _do(user, data, "reopen"):
            _clear_undo(ui.user, _target(data))

    @handler("task.undo")
    def undo(user, data):
        uuid = ui.get("me.undo")
        if uuid:  # without it _do would take the selected task
            ui.set("me.undo", "")
            _do(user, {"row_key": uuid}, "reopen")

    @handler("task.next_prio")
    def next_priority(user, data):
        _do(user, data, "next_priority")

    @handler("tasks.sort_reset")
    def sort_reset(user, data):
        ui.remove("me.keep.table.sort")
        ui.refresh_rows("tasks")

    for prio in range(1, 5):
        @handler(f"task.prio{prio}")
        def set_priority(user, data, prio=prio):
            _do(user, data, "priority", prio)

    @handler("task.confirm_review")
    def confirm_review(user, data):
        _do(user, data, "confirm_review")

    @handler("task.reparse")
    def reparse(user, data):
        if _do(user, data, "reparse"):
            ui.notify("@task.reparse_started")

    @handler("task.delete_ask")
    def delete_ask(user, data):
        uuid = _target(data)
        if not uuid:
            return
        try:
            title = uimod.run(_title(user.id, uuid))
        except NotFoundError:
            ui.notify("@err.not_found", level="warning")
            return
        ui.update({"me.del_uuid": uuid, "me.del_title": title, "me.del_open": True})

    @handler("task.delete")
    def delete(user, data):
        uuid = ui.get("me.del_uuid")
        ui.update({"me.del_open": False, "me.del_uuid": "", "me.sel": ""})
        if _do(user, {"row_key": uuid}, "delete"):
            ui.notify("@task.deleted", level="success")

    @handler("task.delete_cancel")
    def delete_cancel(user, data):
        ui.update({"me.del_open": False, "me.del_uuid": ""})

    @handler("detail.open")
    def detail_open(user, data):
        uuid = _target(data)
        if uuid:
            open_detail(user, uuid)
            uimod.show_address()

    for days in (1, 2, 3):
        @handler(f"detail.shift{days}")
        def shift(user, data, days=days):
            try:
                ui.set("me.d.due", _shift(ui.get("me.d.due") or "", days, user.timezone))
            except ValueError:
                ui.notify("@detail.bad_value", level="warning")

    @handler("detail.clear_due")
    def clear_due(user, data):
        ui.set("me.d.due", "")

    @handler("detail.save")
    def detail_save(user, data):
        form = ui.get("me.d") or {}
        if not form.get("uuid"):
            return
        try:
            updates = _changes(form, ui.get("me.d0") or {})
            if updates:
                uimod.run(_save(user.id, form["uuid"], updates))
        except NotFoundError:
            _close_detail()
            ui.notify("@err.not_found", level="warning")
            ui.refresh_rows("tasks")
            return
        except ValueError as e:
            log.info("UI: %s detail save refused: %s", user.username, e)
            ui.notify("@detail.bad_value", level="warning")
            return
        _close_detail()
        if updates:
            log.info("UI: %s updated task %s (%s)", user.username, form["uuid"], ", ".join(sorted(updates)))
            ui.notify("@detail.saved", level="success")
            ui.refresh_rows("tasks")

    @handler("detail.cancel")  # also Escape and X
    def detail_cancel(user, data):
        _close_detail()


async def _title(user_id: int, uuid: str) -> str:
    async with async_session_factory() as db:
        return (await TaskRepository(db, user_id).get_by_uuid(uuid)).title


# ---- live update (R25) --------------------------------------------------------------------

async def follow_worker() -> None:
    """Reload task tables when the worker changed a task (the events the React UI got by SSE)."""
    queue = sse_manager.add_queue()
    try:
        while True:
            message = await queue.get()
            if message.startswith("event: task.updated") and uimod.ui is not None:
                # shortcut: tells every window to reload; each reloads only its own user's rows.
                # Target the user once uikit offers refresh_rows(user=).
                uimod.ui.refresh_rows("tasks")
    except asyncio.CancelledError:
        pass
    finally:
        sse_manager.remove_queue(queue)
