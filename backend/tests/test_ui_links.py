"""Direct links (R32): the address follows view, tab and open task; opened addresses are checked."""
from __future__ import annotations

import asyncio

from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import Client, _user, connect, log_in
from tests.test_ui_tasks import _task, change, notified

app_ui = test_ui_auth.app_ui  # reuse the fixture


def address(c):
    msg = c.until(lambda m: m["type"] == "link", limit=30)
    return msg["params"], msg["push"]


def go(c, **params):
    """Back or Forward in the browser."""
    c.send({"type": "link", "params": params})


async def test_address_follows_the_state(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Steuer")

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.keep.view", 2)
        a.event("tasks.filter")
        assert address(a) == ({"view": "week"}, True)
        a.event("detail.open", {"row_key": uuid})
        assert address(a) == ({"view": "week", "task": uuid}, True)
        a.event("detail.cancel")
        assert address(a) == ({"view": "week"}, True)
        change(a, "me.tab", 2)
        a.event("main.tab")
        assert address(a) == ({"view": "reports"}, True)
        change(a, "me.tab", 99)  # forged
        a.event("main.tab")
        assert address(a) == ({"view": "week"}, True)
    await asyncio.to_thread(scenario)


async def test_back_and_forward(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Steuer")

    def opened(a, value):
        a.until(lambda m: m["type"] == "patch" and any(
            (op["path"] == "me.d.open" and op["value"] is value)
            or (op["path"] == "me.d" and op["value"].get("open") is value) for op in m["ops"]), limit=30)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        go(a, view="inbox", task=uuid)
        opened(a, True)
        assert (app.get("me.tab", user="anna"), app.get("me.keep.view", user="anna")) == (0, 4)
        assert app.get("me.d.title", user="anna") == "Steuer"
        change(a, "me.d.title", "Steuer 2026")
        go(a, view="today", task=uuid)  # the same task: what was typed stays
        go(a, view="inbox")
        opened(a, False)
        assert app.get("me.d.title", user="anna") == "Steuer 2026"
        go(a, view="settings")
        a.until(lambda m: m["type"] == "patch" and {"path": "me.tab", "value": 3} in m["ops"], limit=30)
    await asyncio.to_thread(scenario)


async def test_link_opened_through_the_login(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    uuid = await _task("anna", title="Steuer")

    def scenario():
        cookie = log_in(app, "anna", "anna-password-1").getheader("Set-Cookie").split(";")[0]
        a = Client(app.port, cookie=cookie)
        clients.append(a)
        a.send({"type": "hello", "protocol": 1, "renderer": "web", "opened": True,
                "link": {"view": "review", "task": uuid}})
        a.until(lambda m: m["type"] == "patch" and any(op["path"] == "me.d" for op in m["ops"]), limit=30)
    await asyncio.to_thread(scenario)
    assert app.get("me.keep.view", user="anna") == 5
    assert app.get("me.d.uuid", user="anna") == uuid


async def test_foreign_task_and_admin_tab_are_refused(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)
    uuid = await _task("anna", title="Geheim")

    def scenario():
        b = connect(app, clients, "ben", "ben-password-1")
        go(b, view="inbox", task=uuid)
        assert notified(b) == "@err.not_found"
        assert address(b) == ({"view": "inbox"}, False)  # corrected without a history step
        go(b, view="admin")
        assert address(b) == ({"view": "inbox"}, False)
        go(b, view="../x", other="1")
        assert address(b) == ({"view": "inbox"}, False)
    await asyncio.to_thread(scenario)
    assert app.get("me.d.open", user="ben") is False
    assert "Geheim" not in str(app.get("me", user="ben"))
    assert app.get("me.tab", user="ben") == 0
    assert (await _user("ben")).is_admin is False
