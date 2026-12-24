"""uikit UI phase 4: categories tab (R40). Same setup as test_ui_auth.py."""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.category import Category
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import _deactivate, _user, connect
from tests.test_ui_tasks import _category, _get, _task, change, notified, reloaded

app_ui = test_ui_auth.app_ui  # reuse the fixture


def patched(c, path):
    c.until(lambda m: m["type"] == "patch" and any(op["path"] == path for op in m["ops"]))


async def _cats(username):
    user = await _user(username)
    async with async_session_factory() as db:
        cats = (await db.execute(select(Category).where(Category.user_id == user.id))).scalars()
        return sorted((c.name, c.color) for c in cats)


async def test_create_sorted_duplicate_and_bad_colour(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.c.name", "   ")
        a.event("cat.create")  # blank: ignored
        change(a, "me.c.name", "Zeta")
        a.event("cat.create")
        reloaded(a)
        change(a, "me.c.name", " alpha ")
        change(a, "me.c.color", "#22c55e")
        a.event("cat.create")
        reloaded(a)
        change(a, "me.c.name", "Zeta")
        a.event("cat.create")
        assert notified(a) == "@categories.exists"
        change(a, "me.c.name", "Neu")
        for forged in ("red", "#12345", "#1234567", "#22c55e;x", 7):
            change(a, "me.c.color", forged)
            a.event("cat.create")
            assert notified(a) == "@categories.bad_value"
    await asyncio.to_thread(scenario)
    assert await _cats("anna") == [("Zeta", "#3b82f6"), ("alpha", "#22c55e")]
    assert app.get("me.c.colors", user="anna") == {"Zeta": "#3b82f6", "alpha": "#22c55e"}  # badge colours
    assert [r["name"] for r in app.get("me.c.rows", user="anna")] == ["alpha", "Zeta"]
    assert sorted(o["label"] for o in app.get("me.categories", user="anna")) == ["@filter.cat_all", "Zeta", "alpha"]
    assert app.get("me.c.has_rows", user="anna") is True


async def test_rename_recolour_and_delete_unlinks_tasks(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    cid = await _category("anna", "Arbeit")  # #888888
    await _category("anna", "Privat")
    uuid = await _task("anna", title="Bericht", category_id=cid)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        a.event("cat.edit", {"row_key": cid})
        patched(a, "me.c.e_open")
        assert app.get("me.c.e_color", user="anna") == "#888888"
        change(a, "me.c.e_name", "Job")
        change(a, "me.c.e_color", "#123456")
        a.event("cat.save")
        reloaded(a)
        assert app.get("me.c.colors", user="anna") == {"Job": "#123456", "Privat": "#888888"}
        a.event("cat.edit", {"row_key": cid})
        patched(a, "me.c.e_open")
        change(a, "me.c.e_name", "Privat")
        a.event("cat.save")
        assert notified(a) == "@categories.exists"
        a.event("cat.edit_cancel")
        change(a, "me.f.cat", cid)
        a.event("cat.delete_ask", {"row_key": cid})
        patched(a, "me.c.del_open")
        assert app.get("me.c.del_name", user="anna") == "Job"
        a.event("cat.delete")
        reloaded(a)
    await asyncio.to_thread(scenario)
    assert await _cats("anna") == [("Privat", "#888888")]
    assert (await _get(uuid)).category_id is None
    assert app.get("me.f.cat", user="anna") == ""
    assert app.get("me.c.del_open", user="anna") is False
    assert [r["name"] for r in app.get("me.c.rows", user="anna")] == ["Privat"]


async def test_other_users_category_is_not_found(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)
    cid = await _category("anna", "Geheim")

    def scenario():
        b = connect(app, clients, "ben", "ben-password-1")
        assert app.get("me.c.rows", user="ben") == []
        b.event("cat.edit", {"row_key": cid})
        assert notified(b) == "@categories.not_found"
        b.event("cat.delete_ask", {"row_key": cid})
        assert notified(b) == "@categories.not_found"
    await asyncio.to_thread(scenario)
    assert app.get("me.c.e_open", user="ben") is False
    assert app.get("me.c.del_open", user="ben") is False
    assert await _cats("anna") == [("Geheim", "#888888")]


async def test_deactivated_user_cannot_create(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    a = await asyncio.to_thread(connect, app, clients, "anna", "anna-password-1")
    await _deactivate("anna")

    def scenario():
        change(a, "me.c.name", "Neu")
        a.event("cat.create")
        assert notified(a) == "@err.inactive"
    await asyncio.to_thread(scenario)
    assert await _cats("anna") == []
