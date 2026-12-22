"""uikit UI phase 7: admin tab (R70-R72). Same setup as test_ui_auth.py."""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from app import __version__
from app.core.database import async_session_factory
from app.core.security import verify_password
from app.models.config import AuditLog
from app.models.llm import UserLLMConfig
from app.models.user import User
from app.services import email as email_service
from app.services import scheduler, user_llm, user_mail
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import _deactivate, _user, connect, logged_out, open_window
from tests.test_ui_categories import patched
from tests.test_ui_tasks import change, notified

app_ui = test_ui_auth.app_ui  # reuse the fixture


def names(app, user="chef"):
    return [r["username"] for r in app.get("me.a.rows", user=user)]


def ended(c):
    """The background send is over."""
    c.until(lambda m: m["type"] == "patch" and {"path": "summary.running", "value": False} in m["ops"], limit=50)


async def _gone(username):
    async with async_session_factory() as db:
        return (await db.execute(select(User).where(User.username == username))).scalar_one_or_none() is None


async def _actions(username):
    user = await _user(username)
    async with async_session_factory() as db:
        return [a.action for a in (await db.execute(select(AuditLog).where(AuditLog.user_id == user.id))).scalars()]


async def test_create_toggle_reset_delete(app_ui):
    app, clients = app_ui
    await _create_user("chef", "chef-password-1", is_admin=True)
    await _create_user("anna", "anna-password-1", is_admin=False)

    def scenario():
        c = connect(app, clients, "chef", "chef-password-1")
        assert names(app) == ["anna", "chef"]
        assert app.get("me.a.version", user="chef") == __version__
        change(c, "me.a.n_name", "carl")
        c.event("admin.create", {"secrets": {"a_new_pw": "kurz"}})
        assert notified(c) == "@admin.bad_value"
        change(c, "me.a.n_name", "Anna")  # the login ignores case, so this would clash
        c.event("admin.create", {"secrets": {"a_new_pw": "carl-password-1"}})
        assert notified(c) == "@admin.exists"
        change(c, "me.a.n_name", " carl ")
        change(c, "me.a.n_display", "Carl C.")
        change(c, "me.a.n_admin", True)
        c.event("admin.create", {"secrets": {"a_new_pw": "carl-password-1"}})
        assert notified(c) == "@admin.created"
        patched(c, "me.a.rows")
        assert names(app) == ["anna", "carl", "chef"]
        assert app.get("me.a.n_name", user="chef") == ""
        rows = {r["username"]: r for r in app.get("me.a.rows", user="chef")}
        assert (rows["carl"]["role"], rows["carl"]["status"]) == ("Admin", "aktiv")
        assert "carl-password-1" not in str(app.get("me.a", user="chef"))
        return rows["carl"]["id"], rows["chef"]["id"]
    carl, chef = await asyncio.to_thread(scenario)
    u = await _user("carl")
    assert (u.display_name, u.is_admin, u.must_change_password) == ("Carl C.", True, True)
    assert verify_password("carl-password-1", u.password_hash)

    def toggles():
        c = clients[0]
        c.event("admin.toggle_admin", {"row_key": carl})
        patched(c, "me.a.rows")
        c.event("admin.toggle_active", {"row_key": carl})
        patched(c, "me.a.rows")
        for event in ("admin.toggle_admin", "admin.toggle_active", "admin.delete_ask"):
            c.event(event, {"row_key": chef})
            assert notified(c) == "@admin.self"
        c.event("admin.toggle_admin", {"row_key": 9999})
        assert notified(c) == "@admin.not_found"
    await asyncio.to_thread(toggles)
    u = await _user("carl")
    assert (u.is_admin, u.is_active) == (False, False)
    me = await _user("chef")
    assert (me.is_admin, me.is_active) == (True, True)

    def reset():
        c = clients[0]
        c.event("admin.reset_ask", {"row_key": carl})
        c.until(lambda m: m["type"] == "focus")
        assert app.get("me.a.rp_name", user="chef") == "carl"
        c.event("admin.reset", {"secrets": {"a_rp1": "neues-passwort-1", "a_rp2": "neues-passwort-2"}})
        assert notified(c) == "@settings.pw_mismatch"
        c.event("admin.reset", {"secrets": {"a_rp1": "kurz", "a_rp2": "kurz"}})
        assert notified(c) == "@settings.pw_too_short"
        c.event("admin.reset", {"secrets": {"a_rp1": "neues-passwort-1", "a_rp2": "neues-passwort-1"}})
        assert notified(c) == "@admin.reset_done"
        assert app.get("me.a.rp_open", user="chef") is False
    await asyncio.to_thread(reset)
    assert verify_password("neues-passwort-1", (await _user("carl")).password_hash)

    def delete():
        c = clients[0]
        c.event("admin.delete_ask", {"row_key": carl})
        patched(c, "me.a.del_open")
        assert app.get("me.a.del_name", user="chef") == "carl"
        c.event("admin.delete_hard")
        assert notified(c) == "@admin.deleted"
        patched(c, "me.a.rows")
    await asyncio.to_thread(delete)
    assert await _gone("carl")
    assert names(app) == ["anna", "chef"]
    assert {"admin.user.create", "admin.user.update", "admin.user.reset_password",
            "admin.user.delete"} <= set(await _actions("chef"))


async def test_deactivate_and_tab_reload(app_ui):
    app, clients = app_ui
    await _create_user("chef", "chef-password-1", is_admin=True)
    await _create_user("anna", "anna-password-1", is_admin=False)
    c = await asyncio.to_thread(connect, app, clients, "chef", "chef-password-1")
    await _create_user("ben", "ben-password-1", is_admin=False)  # after connect: only a reload shows him

    def scenario():
        change(c, "me.tab", 4)
        c.event("main.tab")
        patched(c, "me.a.rows")
        assert names(app) == ["anna", "ben", "chef"]
        anna = next(r["id"] for r in app.get("me.a.rows", user="chef") if r["username"] == "anna")
        c.event("admin.delete_ask", {"row_key": anna})
        patched(c, "me.a.del_open")
        c.event("admin.deactivate")
        assert notified(c) == "@admin.deactivated"
    await asyncio.to_thread(scenario)
    anna = await _user("anna")
    assert anna is not None and anna.is_active is False


async def test_non_admin_and_deactivated_admin_are_refused(app_ui):
    app, clients = app_ui
    await _create_user("chef", "chef-password-1", is_admin=True)
    await _create_user("anna", "anna-password-1", is_admin=False)
    c = await asyncio.to_thread(connect, app, clients, "chef", "chef-password-1")

    def as_anna():
        a = connect(app, clients, "anna", "anna-password-1")
        assert app.get("me.a.rows", user="anna") == []  # no user list for non-admins
        change(a, "me.a.n_name", "eve")
        a.event("admin.create", {"secrets": {"a_new_pw": "eve-password-12"}})
        assert notified(a) == "@err.forbidden"
        for event in ("admin.toggle_admin", "admin.delete_hard", "admin.summary_send", "admin.summary_cancel", "admin.preview"):
            a.event(event, {"row_key": 1})
            assert notified(a) == "@err.forbidden"
        change(a, "me.tab", 4)
        a.event("main.tab")
        a.event("admin.preview")  # sync point after the tab event
        assert notified(a) == "@err.forbidden"
        assert app.get("me.a.rows", user="anna") == []
    await asyncio.to_thread(as_anna)
    assert await _gone("eve")
    await _deactivate("chef")

    def as_chef():
        c.event("admin.toggle_admin", {"row_key": 1})
        assert notified(c) == "@err.inactive"
    await asyncio.to_thread(as_chef)
    assert (await _user("anna")).is_admin is False


async def test_ollama_mail_test_summary_and_preview(app_ui, monkeypatch):
    app, clients = app_ui
    await _create_user("chef", "chef-password-1", is_admin=True)
    await _create_user("anna", "anna-password-1", is_admin=False)
    sent, summaries = [], []

    async def fake_models(base_url, timeout=5.0):
        if "down" in base_url:
            raise ConnectionError("refused")
        return ["llama3"]

    async def fake_smtp(db, user):
        return object()

    async def fake_send(**kw):
        sent.append(kw["to"])
        return True

    async def fake_summary(db, user):
        summaries.append(user.username)
        return True
    monkeypatch.setattr(user_llm, "list_ollama_models", fake_models)
    monkeypatch.setattr(user_mail, "get_smtp_config", fake_smtp)
    monkeypatch.setattr(email_service, "send_email", fake_send)
    monkeypatch.setattr(scheduler, "send_daily_summary_to_user", fake_summary)

    def ollama(c):
        c.event("admin.ollama")
        patched(c, "me.a.ollama")  # its text changes on every call below
        return app.get("me.a.ollama", user="chef"), app.get("me.a.ollama_var", user="chef")

    def scenario():
        c = connect(app, clients, "chef", "chef-password-1")
        assert ollama(c) == ("nicht konfiguriert", "neutral")
        return c
    c = await asyncio.to_thread(scenario)
    chef = await _user("chef")
    async with async_session_factory() as db:
        db.add(UserLLMConfig(user_id=chef.id, ollama_base_url="http://down:11434", ollama_model="x"))
        await db.commit()
    assert await asyncio.to_thread(ollama, c) == ("nicht erreichbar", "danger")
    async with async_session_factory() as db:
        (await db.get(UserLLMConfig, chef.id)).ollama_base_url = "http://ollama:11434"
        await db.commit()
    assert await asyncio.to_thread(ollama, c) == ("erreichbar", "success")

    def mail():
        change(c, "me.a.to", "kein-at")
        c.event("admin.mail_test")
        assert notified(c) == "@settings.email_invalid"
        change(c, "me.a.to", "test@example.org")
        c.event("admin.mail_test")
        assert notified(c) == "@settings.sending"
        assert notified(c) == "@admin.test_ok"
        c.event("admin.summary_send")
        ended(c)
        assert app.get("summary.phase") == "done"
        assert app.get("summary.result") == "1/1"  # the sending admin is left out, as in the API
        c.event("admin.preview")
        patched(c, "me.a.preview_open")
        assert app.get("me.a.preview_open", user="chef") is True
        c.event("admin.preview_close")
        patched(c, "me.a.preview_open")
    await asyncio.to_thread(mail)
    assert sent == ["test@example.org"]
    assert summaries == ["anna"]
    assert app.get("me.a.preview", user="chef").startswith("Hallo chef,")  # the admin's own summary
    assert app.get("me.a.preview_open", user="chef") is False


async def test_summary_run_survives_errors_and_can_be_cancelled(app_ui, monkeypatch):
    app, clients = app_ui
    await _create_user("chef", "chef-password-1", is_admin=True)
    await _create_user("vize", "vize-password-1", is_admin=True)
    for name in ("anna", "ben", "carl"):
        await _create_user(name, f"{name}-password-1", is_admin=False)
    await _deactivate("carl")
    tried, gate = [], asyncio.Event()

    async def fake_summary(db, user):
        tried.append(user.username)
        if user.username == "anna":
            raise RuntimeError("broken mail configuration")
        if user.username == "vize":
            await gate.wait()
        return True
    monkeypatch.setattr(scheduler, "send_daily_summary_to_user", fake_summary)
    loop = asyncio.get_running_loop()
    c = await asyncio.to_thread(connect, app, clients, "chef", "chef-password-1")
    v = await asyncio.to_thread(connect, app, clients, "vize", "vize-password-1")

    def cancelled():
        c.event("admin.summary_send")
        c.until(lambda m: m["type"] == "patch" and {"path": "summary.status", "value": "0/3"} in m["ops"])
        v.event("admin.summary_send")
        assert notified(v) == "@admin.summary_running"
        v.event("admin.summary_cancel")  # any admin may cancel
        v.until(lambda m: m["type"] == "patch" and {"path": "summary.phase", "value": "cancelling"} in m["ops"])
        loop.call_soon_threadsafe(gate.set)  # the current mail still goes out
        ended(c)
        assert (app.get("summary.phase"), app.get("summary.result")) == ("cancelled", "1/3")
    await asyncio.to_thread(cancelled)
    assert tried == ["vize"]

    def complete():
        c.event("admin.summary_send")
        ended(c)
        assert (app.get("summary.phase"), app.get("summary.result")) == ("done", "2/3")
    await asyncio.to_thread(complete)
    assert tried == ["vize", "vize", "anna", "ben"]  # anna's error stopped nobody; carl is inactive
    assert "anna" not in str(app.get("summary"))  # every user receives this state


async def test_sessions_end_at_once(app_ui):
    app, clients = app_ui
    await _create_user("chef", "chef-password-1", is_admin=True)
    ids = {}
    for name in ("Anna", "ben", "carl", "dora"):  # login names are lower case in uikit
        await _create_user(name, f"{name}-password-1", is_admin=False)
        ids[name] = (await _user(name)).id
    chef = (await _user("chef")).id

    def scenario():
        c = connect(app, clients, "chef", "chef-password-1")
        windows = {name: connect(app, clients, name, f"{name}-password-1") for name in ids}
        c.event("admin.toggle_admin", {"row_key": ids["Anna"]})  # no reason to end a session
        patched(c, "me.a.rows")
        windows["Anna"].event("detail.open", {"row_key": "gibt-es-nicht"})
        assert notified(windows["Anna"]) == "@err.not_found"
        c.event("admin.toggle_active", {"row_key": ids["Anna"]})
        logged_out(windows["Anna"])
        for name, event in (("ben", "admin.deactivate"), ("carl", "admin.delete_hard")):
            c.event("admin.delete_ask", {"row_key": ids[name]})
            c.event(event)
            logged_out(windows[name])
        for uid, window in ((ids["dora"], windows["dora"]), (chef, c)):  # the own account last
            c.event("admin.reset_ask", {"row_key": uid})
            c.event("admin.reset", {"secrets": {"a_rp1": "neues-passwort-1", "a_rp2": "neues-passwort-1"}})
            logged_out(window)
        open_window(app, clients, "chef", "neues-passwort-1")
    await asyncio.to_thread(scenario)
