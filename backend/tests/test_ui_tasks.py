"""uikit UI phase 2: capture, views, filters, row provider, actions, live update (R10-R25).

Same setup as test_ui_auth.py: the blocking WebSocket client runs in a thread.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.llm import LLMJob
from app.models.task import Task
from app.repositories.task_repo import TaskRepository
from app.services.sse import sse_manager
from app.ui import tasks as ui_tasks
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import _deactivate, _user, connect

app_ui = test_ui_auth.app_ui  # reuse the fixture
INBOX = 4


def rows(c):
    c.send({"type": "rows_request", "id": "tasks", "offset": 0, "count": 100})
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
        change(a, "me.view", INBOX)
        change(b, "me.view", INBOX)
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
        change(a, "me.view", INBOX)
        assert rows(a)[0]["hints"] == ["⚠"]
        change(a, "me.sel", uuid)
        a.event("task.prio1")
        reloaded(a)
        a.event("task.confirm_review", {"row_key": uuid})
        reloaded(a)
        assert [(r["prio"], r["hints"]) for r in rows(a)] == [("P1", [])]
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
        change(a, "me.view", 6)  # all
        change(a, "me.f.sort", "title")
        assert [r["title"] for r in rows(a)] == ["Auto waschen", "Zahnarzt anrufen"]
        change(a, "me.f.sort", "priority")
        change(a, "me.f.done", True)
        assert [r["title"] for r in rows(a)] == ["Auto waschen", "Zahnarzt anrufen", "Alt"]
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
        change(a, "me.view", INBOX)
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
