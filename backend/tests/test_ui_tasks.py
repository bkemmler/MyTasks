"""uikit UI phases 2 and 3: capture, views, filters, row provider, actions, live update, details (R10-R31).

Same setup as test_ui_auth.py: the blocking WebSocket client runs in a thread.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.category import Category
from app.models.llm import LLMJob
from app.models.task import Subtask, Task
from app.repositories.task_repo import TaskRepository
from app.services.sse import sse_manager
from app.ui import tasks as ui_tasks
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import _deactivate, _user, connect

app_ui = test_ui_auth.app_ui  # reuse the fixture
INBOX = 4


def rows(c, sort=None):
    c.send({"type": "rows_request", "id": "tasks", "offset": 0, "count": 100} | ({"sort": sort} if sort else {}))
    return c.until(lambda m: m["type"] == "rows" and not m.get("reset"))["rows"]


def change(c, path, value):
    c.send({"type": "change", "path": path, "value": value})


def reloaded(c):
    """The handler told this window to reload the table."""
    c.until(lambda m: m["type"] == "rows" and m.get("reset"))


async def _task(username, **kw):
    user = await _user(username)
    async with async_session_factory() as db:
        return (await TaskRepository(db, user.id).create(**kw)).uuid


async def _get(uuid):
    async with async_session_factory() as db:
        return (await db.execute(select(Task).where(Task.uuid == uuid))).scalar_one()


async def _jobs(job_type):
    async with async_session_factory() as db:
        return list((await db.execute(select(LLMJob).where(LLMJob.job_type == job_type))).scalars())


async def test_capture_creates_tasks_only_for_the_caller(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        b = connect(app, clients, "ben", "ben-password-1")
        change(a, "me.capture", "x" * 5001)
        a.event("capture.send")
        assert a.until(lambda m: m["type"] == "patch")["ops"][0] == {"path": "me.capture_err", "value": "@capture.too_long"}
        change(a, "me.capture", "Milch kaufen")
        a.event("capture.changed")
        a.until(lambda m: m["type"] == "patch" and m["ops"][0] == {"path": "me.capture_len", "value": 12})
        a.event("capture.send")
        assert a.until(lambda m: m["type"] == "notify")["text"] == "@capture.done"
        change(a, "me.keep.view", INBOX)
        change(b, "me.keep.view", INBOX)
        anna_rows = rows(a)
        assert [(r["title"], r["hints"]) for r in anna_rows] == [("Milch kaufen", ["✦"])]
        assert rows(b) == []  # tenant isolation of the row provider
        b.event("task.complete", {"row_key": anna_rows[0]["uuid"]})
        assert b.until(lambda m: m["type"] == "notify")["text"] == "@err.not_found"
        return anna_rows[0]["uuid"]
    uuid = await asyncio.to_thread(scenario)
    assert (await _get(uuid)).status == "offen"
    assert len(await _jobs("capture")) == 1
    assert app.get("me.capture", user="ben") == ""


async def test_complete_and_undo(app_ui, monkeypatch):
    app, clients = app_ui
    monkeypatch.setattr(ui_tasks, "UNDO_SECONDS", 0.3)
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Steuer", due_at=ui_tasks._now("Europe/Berlin"))
    other = await _task("anna", title="Zweite", due_at=ui_tasks._now("Europe/Berlin"))

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        assert sorted(r["title"] for r in rows(a)) == ["Steuer", "Zweite"]
        a.event("task.complete", {"row_key": uuid})
        reloaded(a)
        a.until(lambda m: m["type"] == "patch" and {"path": "me.undo", "value": uuid} in m["ops"])
        assert [r["title"] for r in rows(a)] == ["Zweite"]
        a.event("task.undo")
        reloaded(a)
        assert sorted(r["title"] for r in rows(a)) == ["Steuer", "Zweite"]
        # the undo button disappears by itself after UNDO_SECONDS
        change(a, "me.sel", other)
        a.event("task.complete")  # toolbar / Alt+X: the selected row
        a.until(lambda m: m["type"] == "patch" and {"path": "me.undo", "value": other} in m["ops"])
        a.until(lambda m: m["type"] == "patch" and m["ops"] == [{"path": "me.undo", "value": ""}])
    await asyncio.to_thread(scenario)
    assert (await _get(uuid)).status == "offen"
    assert (await _get(other)).status == "erledigt"


async def test_priority_review_reparse_delete(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Bericht", source_text="Bericht schreiben", needs_review=True)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.keep.view", INBOX)
        assert rows(a)[0]["review"] == "⚠"
        change(a, "me.sel", uuid)
        a.event("task.prio1")
        reloaded(a)
        a.event("task.confirm_review", {"row_key": uuid})
        reloaded(a)
        assert [(r["prio"], r["review"]) for r in rows(a)] == [("P1", "")]
        a.event("task.reparse")
        assert a.until(lambda m: m["type"] == "notify")["text"] == "@task.reparse_started"
        a.event("task.delete_ask")
        a.until(lambda m: m["type"] == "patch" and {"path": "me.del_open", "value": True} in m["ops"])
        assert app.get("me.del_title", user="anna") == "Bericht"
        a.event("task.delete")
        assert a.until(lambda m: m["type"] == "notify")["text"] == "@task.deleted"
        assert rows(a) == []
    await asyncio.to_thread(scenario)
    task = await _get(uuid)
    assert (task.priority, task.needs_review, task.deleted_at is not None) == (1, False, True)
    assert len(await _jobs("reparse")) == 1


async def test_filters_and_sort(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _task("anna", title="Zahnarzt anrufen", priority=2)
    await _task("anna", title="Auto waschen", priority=1, description="mit Wachs")
    await _task("anna", title="Alt", status="erledigt")

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.keep.view", 6)  # all
        by_prio = {"key": "prio", "dir": "asc"}
        assert [r["title"] for r in rows(a, by_prio)] == ["Auto waschen", "Zahnarzt anrufen"]
        change(a, "me.f.done", True)
        assert [r["title"] for r in rows(a, by_prio)] ==["Auto waschen", "Zahnarzt anrufen", "Alt"]
        change(a, "me.f.search", "WACHS")  # description counts, case-insensitive
        assert [r["title"] for r in rows(a)] == ["Auto waschen"]
        change(a, "me.f.search", "")
        change(a, "me.f.prio", 2)
        assert [r["title"] for r in rows(a)] == ["Zahnarzt anrufen"]
        change(a, "me.f.prio", "")
        change(a, "me.f.status", "erledigt")
        assert [r["title"] for r in rows(a)] == ["Alt"]
    await asyncio.to_thread(scenario)


def test_view_rules():
    now = datetime(2026, 12, 16, 10, 0)  # a Wednesday

    def task(due=None, start=None, status="offen"):
        return SimpleNamespace(due_at=due, start_at=start, status=status)

    def views(t, undated=False):
        return [v for v in ui_tasks.VIEWS if ui_tasks._in_view(t, v, now, undated)]

    # overdue counts as today; "review" filters needs_review in the query, not here
    assert views(task(now - timedelta(days=3))) == ["today", "review", "all"]
    assert views(task(datetime(2026, 12, 17, 9))) == ["tomorrow", "week", "review", "all"]
    assert views(task(datetime(2026, 12, 20, 23))) == ["week", "review", "all"]  # Sunday
    assert views(task(datetime(2026, 12, 21, 8))) == ["next_week", "review", "all"]
    assert views(task(start=now - timedelta(hours=1))) == ["today", "inbox", "review", "all"]  # inbox = no due
    assert views(task()) == ["inbox", "review", "all"]
    assert views(task(), undated=True) == ui_tasks.VIEWS


async def test_deactivated_user_gets_no_rows_and_cannot_capture(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _task("anna", title="Geheim")
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await _deactivate("anna")

    def scenario():
        change(a, "me.keep.view", INBOX)
        assert rows(a) == []
        change(a, "me.capture", "Neu")
        a.event("capture.send")
        assert a.until(lambda m: m["type"] == "notify")["text"] == "@err.inactive"
    await asyncio.to_thread(scenario)
    assert len(await _jobs("capture")) == 0


async def test_worker_update_reloads_the_table(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    sse_manager.broadcast("task.updated", {"task_id": 1, "user_id": 1})
    await asyncio.to_thread(reloaded, a)


# ---- details (phase 3) ---------------------------------------------------------------------

async def _category(username, name):
    user = await _user(username)
    async with async_session_factory() as db:
        cat = Category(user_id=user.id, name=name, color="#888888")
        db.add(cat)
        await db.commit()
        return cat.id


async def _set(uuid, **values):
    """Change a task behind the UI's back, like the worker does."""
    async with async_session_factory() as db:
        task = (await db.execute(select(Task).where(Task.uuid == uuid))).scalar_one()
        for key, value in values.items():
            setattr(task, key, value)
        await db.commit()


async def _instances(title):
    async with async_session_factory() as db:
        return list((await db.execute(select(Task).where(Task.title == title))).scalars())


def opened(c, uuid):
    c.event("detail.open", {"row_key": uuid})
    c.until(lambda m: m["type"] == "patch" and any(op["path"] == "me.d" for op in m["ops"]))


def notified(c):
    return c.until(lambda m: m["type"] == "notify")["text"]


async def test_detail_shows_all_fields(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    work = await _category("anna", "Arbeit")
    uuid = await _task("anna", title="Bericht", source_text="Bericht bis Freitag", category_id=work,
                       due_at=datetime(2026, 12, 18, 14, 30), original_due_at=datetime(2026, 12, 16, 9, 0),
                       recurrence_rule="FREQ=WEEKLY;BYDAY=FR", waiting_for="Chef", notes="Entwurf da")
    async with async_session_factory() as db:
        db.add(Subtask(task_id=(await _get(uuid)).id, title="Zahlen holen", is_done=True))
        await db.commit()

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        opened(a, uuid)
        d = app.get("me.d", user="anna")
        assert (d["open"], d["title"], d["due"], d["orig_due"]) == (True, "Bericht", "2026-12-18T14:30", "16.12.2026 09:00")
        assert (d["rec"], d["cat"], d["status"], d["prio"], d["waiting"], d["notes"]) == ("weekly", work, "offen", 3, "Chef", "Entwurf da")
        assert d["cats"] == [{"value": "", "label": "@detail.no_category"}, {"value": work, "label": "Arbeit"}]
        assert (d["subtasks"], d["has_sub"], d["source"]) == ([{"id": d["subtasks"][0]["id"], "done": "✓", "title": "Zahlen holen"}], True, "Bericht bis Freitag")
        a.event("detail.shift2")
        a.until(lambda m: m["type"] == "patch" and m["ops"] == [{"path": "me.d.due", "value": "2026-12-20T14:30"}])
        a.event("detail.clear_due")
        a.until(lambda m: m["type"] == "patch" and m["ops"] == [{"path": "me.d.due", "value": ""}])
        a.event("detail.shift1")  # no date: tomorrow 00:00
        due = a.until(lambda m: m["type"] == "patch" and m["ops"][0]["path"] == "me.d.due")["ops"][0]["value"]
        assert due.endswith("T00:00") and due > datetime.now().strftime("%Y-%m-%d")
        a.event("detail.cancel")
        a.until(lambda m: m["type"] == "patch" and m["ops"] == [{"path": "me.d.open", "value": False}])
    await asyncio.to_thread(scenario)
    assert (await _get(uuid)).due_at == datetime(2026, 12, 18, 14, 30)  # cancel saved nothing


async def test_detail_save_writes_only_changed_fields(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    work = await _category("anna", "Arbeit")
    uuid = await _task("anna", title="Bericht", description="alt", due_at=datetime(2026, 12, 18, 14, 30))

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        opened(a, uuid)
        for path, value in (("title", " Bericht\n v2 "),("due", "2026-12-22T00:00"), ("rec", "weekly"),
                            ("cat", work), ("prio", 1), ("notes", "neu"), ("waiting", "  ")):
            change(a, f"me.d.{path}", value)
        a.send({"type": "ping"})  # keep the order: changes are applied before the event
        return a
    a = await asyncio.to_thread(scenario)
    await _set(uuid, description="vom Worker")  # changed while the dialog is open
    await asyncio.to_thread(a.event, "detail.save")
    assert await asyncio.to_thread(notified, a) == "@detail.saved"
    t = await _get(uuid)
    assert (t.title, t.source_text, t.description, t.notes, t.priority, t.category_id) == (
        "Bericht v2", "Bericht v2", "vom Worker", "neu", 1, work)
    assert (t.due_at, t.due_is_all_day, t.original_due_at) == (datetime(2026, 12, 22), True, datetime(2026, 12, 18, 14, 30))
    assert t.recurrence_rule == "FREQ=WEEKLY;BYDAY=TU"  # anchored on the new due date
    assert t.waiting_for is None
    assert app.get("me.d.open", user="anna") is False


async def test_detail_status_done_completes_recurring_task(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Müll", due_at=datetime(2026, 12, 18, 7, 0), recurrence_rule="FREQ=WEEKLY;BYDAY=FR")

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        opened(a, uuid)
        change(a, "me.d.status", "erledigt")
        a.event("detail.save")
        assert notified(a) == "@detail.saved"
    await asyncio.to_thread(scenario)
    done = await _get(uuid)
    assert (done.status, done.completed_at is not None) == ("erledigt", True)
    assert sorted(t.status for t in await _instances("Müll")) == ["erledigt", "offen"]  # next instance


async def test_detail_refuses_foreign_and_invalid_data(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)
    annas = await _task("anna", title="Geheim")
    annas_cat = await _category("anna", "Privat")
    bens = await _task("ben", title="Bens")

    def scenario():
        b = connect(app, clients, "ben", "ben-password-1")
        b.event("detail.open", {"row_key": annas})
        assert notified(b) == "@err.not_found"
        assert app.get("me.d.open", user="ben") is False
        opened(b, bens)
        for path, value in (("cat", annas_cat), ("title", ""), ("prio", 9), ("status", "weg"), ("due", "morgen")):
            change(b, f"me.d.{path}", value)
            b.event("detail.save")
            assert notified(b) == "@detail.bad_value", path
            change(b, f"me.d.{path}", app.get(f"me.d0.{path}", user="ben"))
        b.event("detail.cancel")
    await asyncio.to_thread(scenario)
    # me.d.uuid is not an input: uikit refuses a forged change to it before any handler runs
    assert (await _get(annas)).title == "Geheim"
    bens_task = await _get(bens)
    assert (bens_task.title, bens_task.category_id, bens_task.priority) == ("Bens", None, 3)


async def test_detail_refused_for_deactivated_user(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Bericht")
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await _deactivate("anna")
    await asyncio.to_thread(a.event, "detail.open", {"row_key": uuid})
    assert await asyncio.to_thread(notified, a) == "@err.inactive"
    assert app.get("me.d.open", user="anna") is False
