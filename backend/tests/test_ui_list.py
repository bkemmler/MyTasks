"""Task list of 1.1.0: checkbox, clickable cells, sorting, kept view, follow-up instances (R20-R24).

Same setup as test_ui_auth.py: the blocking WebSocket client runs in a thread.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime

from sqlalchemy import func, select

from app import ui
from app.core.database import async_session_factory
from app.models.task import Task
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import connect
from tests.test_ui_tasks import (
    _category,
    _get,
    _instances,
    _set,
    _task,
    change,
    notified,
    reloaded,
    rows,
)

app_ui = test_ui_auth.app_ui  # reuse the fixture
ALL = 6


def titles(c, key=None, direction="asc"):
    return [r["title"] for r in rows(c, key and {"key": key, "dir": direction})]


def check(c, uuid, value):
    c.event("task.check", {"row_key": uuid, "key": "done", "value": value})
    reloaded(c)


async def _open_followers(uuid):
    async with async_session_factory() as db:
        query = select(func.count()).select_from(Task).where(
            Task.parent_task_id == (await _get(uuid)).id, Task.deleted_at.is_(None))
        return (await db.execute(query)).scalar_one()


async def _recurring():
    return await _task("anna", title="Müll", due_at=datetime(2026, 12, 18, 7, 0),
                       recurrence_rule="FREQ=WEEKLY;BYDAY=FR")


async def test_checkbox_completes_and_reopens(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _recurring()
    other = await _task("anna", title="Andere")
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")

    def tick():
        change(a, "me.keep.view", ALL)
        change(a, "me.f.done", True)
        change(a, "me.sel", other)
        assert [r["done"] for r in rows(a)] == [False, False]
        check(a, uuid, True)
        check(a, uuid, True)  # double click: only one follow-up instance
        assert app.get("me.undo", user="anna") == uuid
        assert app.get("me.sel", user="anna") == other  # ticking another row keeps the selection
    await asyncio.to_thread(tick)
    assert (await _get(uuid)).status == "erledigt"
    assert await _open_followers(uuid) == 1

    await asyncio.to_thread(check, a, uuid, False)
    task = await _get(uuid)
    assert (task.status, task.completed_at) == ("offen", None)
    assert await _open_followers(uuid) == 0  # nobody touched it: gone with the completion

    def undo_without_target():
        a.until(lambda m: m["type"] == "patch" and {"path": "me.undo", "value": ""} in m["ops"])
        a.event("task.undo")  # must not fall back to the selected task
        a.event("task.reparse", {"row_key": "gibt-es-nicht"})  # sync point
        assert notified(a) == "@err.not_found"
    await asyncio.to_thread(undo_without_target)


async def test_reopen_keeps_an_edited_follow_up(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _recurring()
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await asyncio.to_thread(check, a, uuid, True)
    follower = next(t for t in await _instances("Müll") if t.uuid != uuid)
    await asyncio.sleep(1.1)  # an edit counts from one second after the creation
    await _set(follower.uuid, notes="Tonne ist kaputt")

    def undo():
        a.event("task.undo")
        reloaded(a)
    await asyncio.to_thread(undo)
    assert (await _get(uuid)).status == "offen"
    assert await _open_followers(uuid) == 1


async def test_click_on_priority_and_review(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Bericht", priority=3, needs_review=True)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.keep.view", ALL)
        seen = []
        for _ in range(4):
            a.event("task.next_prio", {"row_key": uuid, "key": "prio"})
            reloaded(a)
            seen.append(rows(a)[0]["prio"])
        assert seen == ["P4", "P1", "P2", "P3"]
        assert rows(a)[0]["review"] == "⚠"
        a.event("task.confirm_review", {"row_key": uuid, "key": "review"})
        reloaded(a)
        assert rows(a)[0]["review"] == ""
    await asyncio.to_thread(scenario)
    assert (await _get(uuid)).needs_review is False


async def test_sort_by_header_and_reset(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    work = await _category("anna", "Arbeit")
    home = await _category("anna", "Zuhause")
    await _task("anna", title="b", priority=1, due_at=datetime(2026, 12, 20), category_id=home)
    await _task("anna", title="A", priority=3, due_at=datetime(2026, 12, 19), category_id=work)
    await _task("anna", title="c", priority=2)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.keep.view", ALL)
        assert titles(a) == ["A", "b", "c"]  # default: due date, undated last
        assert titles(a, "title", "desc") == ["c", "b", "A"]
        assert titles(a, "prio") == ["b", "c", "A"]
        assert titles(a, "due", "desc") == ["b", "A", "c"]  # undated last here too
        assert titles(a, "category", "desc") == ["b", "A", "c"]
        assert titles(a, "uuid") == ["A", "b", "c"]  # not a sortable column: the default
        change(a, "me.keep.view", 4)  # inbox: newest first
        assert titles(a) == ["c"]
        change(a, "me.keep.table", {"widths": {"title": 300}, "sort": {"key": "title", "dir": "desc"}})
        a.event("tasks.sort_reset")
        reloaded(a)
        assert app.get("me.keep.table", user="anna") == {"widths": {"title": 300}}
    await asyncio.to_thread(scenario)


async def test_view_is_kept_per_user_over_a_restart(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)
    table = {"widths": {"title": 300}, "sort": {"key": "prio", "dir": "asc"}}

    def before():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.keep.view", ALL)
        change(a, "me.keep.table", table)
        change(a, "me.f.search", "geheim")
        a.event("tasks.filter")
        reloaded(a)
    await asyncio.to_thread(before)
    loop = asyncio.get_running_loop()
    await asyncio.to_thread(ui.stop)
    assert json.loads(ui.PREFS_FILE.read_text(encoding="utf-8")) == {"anna": {"view": ALL, "table": table}}

    again = ui.start(loop, host="127.0.0.1", port=0)  # the fixture stops it

    def after():
        connect(again, clients, "anna", "anna-password-1")
        connect(again, clients, "ben", "ben-password-1")
        assert again.get("me.keep", user="anna") == {"view": ALL, "table": table}
        assert again.get("me.f.search", user="anna") == ""  # filters are not kept
        assert again.get("me.keep", user="ben") == {"view": 0, "table": {}}
    await asyncio.to_thread(after)
