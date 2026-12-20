"""uikit UI phase 6: reports tab (R50-R52). Same setup as test_ui_auth.py."""
from __future__ import annotations

import asyncio
import csv
import http.client
import io
import json
from datetime import timedelta

from app.core.security import naive_utc_now
from app.ui import reports
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import _deactivate, connect
from tests.test_ui_categories import patched
from tests.test_ui_tasks import _task, change, notified

app_ui = test_ui_auth.app_ui  # reuse the fixture


async def _data():
    """anna: one overdue, one waiting, one done task; ben: one task."""
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)
    now = naive_utc_now()
    await _task("anna", title="Bericht", priority=1, due_at=now - timedelta(days=1))
    await _task("anna", title="Einkauf", waiting_for="Bob")
    await _task("anna", title="Steuer", status="erledigt", completed_at=now)
    await _task("ben", title="Geheim")


def titles(app, user):
    return sorted(r["title"] for r in app.get("me.r.rows", user=user))


def filtered(c, path, value):
    change(c, path, value)
    c.event("reports.filter")
    patched(c, "me.r.rows")


def fetch(app, c, url):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    conn.request("GET", url, headers={"Cookie": c.cookie})
    resp = conn.getresponse()
    body = resp.read().decode("utf-8")
    conn.close()
    return resp.status, body


async def test_tiles_views_and_filters(app_ui):
    app, clients = app_ui
    await _data()

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        r = app.get("me.r", user="anna")
        assert (r["created"], r["completed"], r["rate"], r["overdue"], r["overdue_var"]) == ("3", "1", "33%", "1", "danger")
        assert titles(app, "anna") == ["Bericht", "Einkauf"]  # open view: nothing done
        assert {row["status"] for row in r["rows"]} == {"Offen"}  # translated: cells are plain text
        filtered(a, "me.r.view", 1)
        rows = app.get("me.r.rows", user="anna")
        assert [row["title"] for row in rows] == ["Steuer"] and rows[0]["completed"] != reports.DASH
        filtered(a, "me.r.view", 0)
        filtered(a, "me.r.search", "BOB")  # waiting_for counts, case-insensitive
        assert titles(app, "anna") == ["Einkauf"]
        filtered(a, "me.r.search", "")
        filtered(a, "me.r.status", "erledigt")  # a status filter in the open view shows that status
        assert titles(app, "anna") == ["Steuer"]
        filtered(a, "me.r.status", "abgebrochen")
        assert app.get("me.r.has_rows", user="anna") is False
        filtered(a, "me.r.status", "kaputt")  # forged value: ignored
        assert titles(app, "anna") == ["Bericht", "Einkauf"]
        connect(app, clients, "ben", "ben-password-1")
        assert titles(app, "ben") == ["Geheim"]
        assert app.get("me.r.overdue_var", user="ben") == "neutral"
    await asyncio.to_thread(scenario)


async def test_opening_the_tab_reloads(app_ui):
    app, clients = app_ui
    await _data()
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await _task("anna", title="Neu")

    def scenario():
        change(a, "me.tab", 1)
        a.event("main.tab")  # another tab: no reload
        change(a, "me.tab", 2)
        a.event("main.tab")
        patched(a, "me.r.rows")
    await asyncio.to_thread(scenario)
    assert titles(app, "anna") == ["Bericht", "Einkauf", "Neu"]


async def test_export_csv_and_json_only_own_tasks(app_ui):
    app, clients = app_ui
    await _data()

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        a.event("reports.export_csv")
        msg = a.until(lambda m: m["type"] == "download")
        assert msg["name"].startswith("MyTasks-export-") and msg["name"].endswith(".csv")
        status, body = fetch(app, a, msg["url"])
        assert status == 200
        assert sorted(row["title"] for row in csv.DictReader(io.StringIO(body))) == ["Bericht", "Einkauf", "Steuer"]
        a.event("reports.export_json")
        msg = a.until(lambda m: m["type"] == "download")
        status, body = fetch(app, a, msg["url"])
        assert status == 200
        assert sorted(t["title"] for t in json.loads(body)["tasks"]) == ["Bericht", "Einkauf", "Steuer"]
        b = connect(app, clients, "ben", "ben-password-1")
        assert fetch(app, b, msg["url"])[0] != 200  # a download link is not for another login (and works once)
    await asyncio.to_thread(scenario)


async def test_deactivated_user_cannot_export(app_ui):
    app, clients = app_ui
    await _data()
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await _deactivate("anna")

    def scenario():
        a.event("reports.export_csv")
        assert notified(a) == "@err.inactive"
        a.event("reports.filter")
        assert notified(a) == "@err.inactive"
    await asyncio.to_thread(scenario)
