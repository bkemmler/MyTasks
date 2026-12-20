"""Task list of the uikit UI: capture, views, filters, row provider, actions (R10-R25).

Filters, view and selection live in me.* (per user, in memory). The row provider loads the
caller's tasks through TaskRepository, so a user only ever sees their own rows.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import ui as uimod
from app.core.database import async_session_factory
from app.core.exceptions import NotFoundError, ValidationError
from app.models.category import Category
from app.repositories.task_repo import TaskRepository
from app.routers.tasks import capture, queue_reparse
from app.services.sse import sse_manager

log = logging.getLogger(__name__)

VIEWS = ["today", "tomorrow", "week", "next_week", "inbox", "review", "all"]  # order of the view tabs
UNDO_SECONDS = 4
MAX_CAPTURE = 5000
DEFAULTS = {
    "capture": "", "capture_len": 0, "capture_err": "", "capture_open": False,
    "view": 0, "sel": "", "undo": "", "del_open": False, "del_title": "", "del_uuid": "",
    "f": {"search": "", "status": "", "prio": "", "cat": "", "sort": "due", "undated": False, "done": False},
    "categories": [{"value": "", "label": "@filter.cat_all"}],
}


# ---- rows ---------------------------------------------------------------------------------

def _now(tz: str) -> datetime:
    """Now as naive local time of the user; due_at is stored as naive wall time like the React UI reads it."""
    try:
        return datetime.now(ZoneInfo(tz)).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _in_view(t, view: str, now: datetime, undated: bool) -> bool:
    """Same rules as frontend/src/pages/Tasks.tsx."""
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


def _sort_key(sort: str, view: str):
    if view == "inbox" or sort == "created":
        return lambda t: -t.created_at.timestamp()
    if sort == "priority":
        return lambda t: t.priority
    if sort == "title":
        return lambda t: t.title.lower()
    return lambda t: (t.due_at is None, t.due_at or datetime.min)


def _row(t, categories: dict[int, str]) -> dict:
    hints = [h for h, on in (("⚠", t.needs_review), ("✦", t.llm_state == "pending"), ("↻", t.recurrence_rule)) if on]
    due = ""
    if t.due_at:
        due = t.due_at.strftime("%d.%m.%Y" if t.due_is_all_day else "%d.%m.%Y %H:%M")
    return {"uuid": t.uuid, "title": t.title, "prio": f"P{t.priority}", "hints": hints,
            "due": due, "category": categories.get(t.category_id, "")}


async def _rows(user_id: int, tz: str, me: dict) -> list[dict]:
    f, view = me["f"], VIEWS[me["view"]] if me["view"] in range(len(VIEWS)) else "today"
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
    shown.sort(key=_sort_key(f["sort"], view))
    return [_row(t, categories) for t in shown]


def provide(offset: int, count: int, sort) -> tuple[int, list[dict]]:
    user = uimod.run(uimod._load(uimod.ui.user))
    if not uimod._usable(user):
        return 0, []
    rows = uimod.run(_rows(user.id, user.timezone, uimod.ui.get("me")))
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
            await repo.complete(task)
        elif action == "undo":  # as the React UI: reopen, the next recurrence instance stays
            task.status, task.completed_at = "offen", None
        elif action == "priority":
            task.priority = value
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

    @handler("tasks.filter")
    def filtered(user, data):
        ui.refresh_rows("tasks")

    @handler("task.complete")
    def complete(user, data):
        uuid = _target(data)
        if _do(user, data, "complete"):
            ui.update({"me.undo": uuid, "me.sel": ""})
            timer = threading.Timer(UNDO_SECONDS, _clear_undo, (ui.user, uuid))
            timer.daemon = True
            timer.start()

    @handler("task.undo")
    def undo(user, data):
        uuid = ui.get("me.undo")
        ui.set("me.undo", "")
        _do(user, {"row_key": uuid}, "undo")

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
