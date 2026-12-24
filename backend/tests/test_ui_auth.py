"""uikit UI phase 1: login against the user table, role, language, tenant isolation, active check.

The WebSocket client blocks, and the UI's login check needs the test's event loop for the
database, so every scenario runs in a thread (asyncio.to_thread).
"""
from __future__ import annotations

import asyncio
import base64
import http.client
import json
import os
import socket
import struct
from urllib.parse import urlencode

import pytest
from sqlalchemy import select, update

from app import ui
from app.core.database import async_session_factory
from app.models.user import User
from tests.conftest import _create_user


class Client:
    """Just enough of RFC 6455 (copied from uikit tests/test_app.py)."""

    def __init__(self, port, cookie=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = ["GET /ws HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        if cookie:
            lines.append(f"Cookie: {cookie}")
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.file = self.sock.makefile("rb")
        self.status = int(self.file.readline().split()[1])
        while self.file.readline() not in (b"\r\n", b""):
            pass

    def send(self, msg):
        data = json.dumps(msg).encode()
        mask = os.urandom(4)
        head = bytes([0x81]) + (bytes([0x80 | len(data)]) if len(data) < 126
                                else bytes([0x80 | 126]) + struct.pack(">H", len(data)))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        first, second = self.file.read(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", self.file.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self.file.read(8))[0]
        data = self.file.read(length)
        return json.loads(data) if first & 0x0F == 1 else {"type": "_closed"}

    def until(self, pred, limit=10):
        """Read messages until one matches; returns it."""
        for _ in range(limit):
            msg = self.recv()
            if pred(msg):
                return msg
        raise AssertionError("expected message did not arrive")

    def event(self, name, data=None):
        self.send({"type": "event", "name": name, "data": data or {}})

    def close(self):
        self.file.close()
        self.sock.close()


@pytest.fixture
async def app_ui(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "PREFS_FILE", tmp_path / "ui-prefs.json")
    app = ui.start(asyncio.get_running_loop(), host="127.0.0.1", port=0)
    clients = []
    yield app, clients
    for c in clients:
        c.close()
    ui.stop()


def log_in(app, name, password):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    conn.request("POST", "/login", urlencode({"name": name, "password": password}),
                 {"Content-Type": "application/x-www-form-urlencoded"})
    resp = conn.getresponse()
    resp.read()
    conn.close()
    return resp


def open_window(app, clients, name, password):
    """Log in and open the WebSocket; returns after the first init, before the connect handler ran."""
    resp = log_in(app, name, password)
    assert resp.status == 303, resp.status
    c = Client(app.port, cookie=resp.getheader("Set-Cookie").split(";")[0])
    c.cookie = resp.getheader("Set-Cookie").split(";")[0]  # for downloads
    clients.append(c)
    c.send({"type": "hello", "protocol": 1, "renderer": "web"})
    assert c.recv()["type"] == "init"
    return c


def connect(app, clients, name, password):
    """open_window, then wait for the connect handler: me.role, then the init in the user's
    language (first connect of a name only); c.lang is that language."""
    c = open_window(app, clients, name, password)
    c.until(lambda m: m["type"] == "patch" and m["ops"][0]["path"] == "me.role")
    c.lang = c.until(lambda m: m["type"] == "init")["lang"]
    c.until(lambda m: m["type"] == "link")  # uikit's last message of a connect: the address
    return c


def logged_out(c):
    """uikit ended this window's session."""
    c.until(lambda m: m["type"] == "error" and m["code"] == "logged_out", limit=50)


async def _user(username):
    async with async_session_factory() as db:
        return (await db.execute(select(User).where(User.username == username))).scalar_one()


async def _deactivate(username):
    async with async_session_factory() as db:
        await db.execute(update(User).where(User.username == username).values(is_active=False))
        await db.commit()


async def test_login_checks_user_table(app_ui):
    app, _ = app_ui
    await _create_user("Anna", "anna-password-1", is_admin=False)
    await _create_user("gone", "gone-password-1", is_admin=False)
    await _deactivate("gone")

    def scenario():
        assert log_in(app, "anna", "anna-password-1").status == 303
        assert log_in(app, "ANNA", "anna-password-1").status == 303  # tasky stores "Anna"
        assert log_in(app, "anna", "wrong").status == 401
        assert log_in(app, "nobody", "anna-password-1").status == 401
        assert log_in(app, "gone", "gone-password-1").status == 401
    await asyncio.to_thread(scenario)
    assert (await _user("Anna")).failed_login_count == 1  # lockout counter of the API applies


async def test_role_and_language_come_from_the_user(app_ui):
    app, clients = app_ui
    await _create_user("boss", "boss-password-1", is_admin=True)
    await _create_user("ben", "ben-password-1", is_admin=False)
    async with async_session_factory() as db:
        await db.execute(update(User).where(User.username == "ben").values(locale="en-US"))
        await db.commit()

    def scenario():
        assert connect(app, clients, "boss", "boss-password-1").lang == "de"
        assert connect(app, clients, "ben", "ben-password-1").lang == "en"
        assert app.get("me.role", user="boss") == "admin"
        assert app.get("me.role", user="ben") == "user"
    await asyncio.to_thread(scenario)


async def test_users_do_not_see_each_others_state(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        b = connect(app, clients, "ben", "ben-password-1")
        a.event("lang.en")
        assert a.until(lambda m: m["type"] == "init")["lang"] == "en"
        app.set("me.filter", "mine", user="anna")
        app.set("ping", 1)  # ben's next message is this: anna's language and me.* did not reach him
        assert b.recv() == {"type": "patch", "ops": [{"path": "ping", "value": 1}]}
        assert app.get("me.filter", user="ben") is None
    await asyncio.to_thread(scenario)
    assert (await _user("anna")).locale == "en-US"
    assert (await _user("ben")).locale == "de-DE"


async def test_admin_handler_refused_for_non_admin(app_ui):
    app, clients = app_ui
    await _create_user("boss", "boss-password-1", is_admin=True)
    await _create_user("ben", "ben-password-1", is_admin=False)
    calls = []
    ui.handler("test.admin", admin=True)(lambda user, data: (calls.append(user.username), ui.ui.notify("ok")))

    def scenario():
        b = connect(app, clients, "ben", "ben-password-1")
        b.event("test.admin")
        assert b.until(lambda m: m["type"] == "notify")["text"] == "@err.forbidden"
        boss = connect(app, clients, "boss", "boss-password-1")
        boss.event("test.admin")
        assert boss.until(lambda m: m["type"] == "notify")["text"] == "ok"
    await asyncio.to_thread(scenario)
    assert calls == ["boss"]


async def test_deactivated_user_is_refused_in_handlers(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await _deactivate("anna")

    def scenario():
        a.event("lang.en")
        assert a.until(lambda m: m["type"] == "notify")["text"] == "@err.inactive"
    await asyncio.to_thread(scenario)
    assert (await _user("anna")).locale == "de-DE"
