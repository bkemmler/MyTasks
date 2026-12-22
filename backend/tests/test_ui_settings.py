"""uikit UI phase 5: settings tab (R60-R63). Same setup as test_ui_auth.py."""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.database import async_session_factory
from app.core.security import verify_password
from app.models.config import AuditLog
from app.models.llm import UserLLMConfig
from app.models.mail import UserMailConfig
from app.services import email as email_service
from app.services import user_llm
from app.services.user_mail import decrypt_password
from tests import test_ui_auth
from tests.conftest import _create_user
from tests.test_ui_auth import _deactivate, _user, connect, logged_out, open_window
from tests.test_ui_tasks import change, notified

app_ui = test_ui_auth.app_ui  # reuse the fixture


async def _row(model, username):
    user = await _user(username)
    async with async_session_factory() as db:
        return (await db.execute(select(model).where(model.user_id == user.id))).scalar_one_or_none()


async def _actions(username):
    user = await _user(username)
    async with async_session_factory() as db:
        return [a.action for a in (await db.execute(select(AuditLog).where(AuditLog.user_id == user.id))).scalars()]


async def test_profile_save_clear_and_refuse(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.s.p.name", " Anna A. ")
        change(a, "me.s.p.email", "anna@example.org")
        change(a, "me.s.p.tz", "Europe/Vienna")
        change(a, "me.s.p.summary", True)
        change(a, "me.s.p.time", "06:30")
        a.event("settings.profile_save")
        assert notified(a) == "@settings.profile_saved"
        assert app.get("me.s.p.username", user="anna") == "anna"
        change(a, "me.s.p.email", "")  # clearing is allowed here, unlike PATCH /me
        a.event("settings.profile_save")
        assert notified(a) == "@settings.profile_saved"
        change(a, "me.s.p.email", "kein-at")
        a.event("settings.profile_save")
        assert notified(a) == "@settings.bad_value"
        change(a, "me.s.p.email", "")
        change(a, "me.s.p.tz", "Mars/Olympus")  # forged option
        a.event("settings.profile_save")
        assert notified(a) == "@settings.bad_value"
        change(a, "me.s.p.tz", "UTC")
        change(a, "me.s.p.time", "25:00")
        a.event("settings.profile_save")
        assert notified(a) == "@settings.bad_value"
    await asyncio.to_thread(scenario)
    u = await _user("anna")
    assert (u.display_name, u.email, u.timezone, u.daily_summary_enabled, u.daily_summary_time) == \
        ("Anna A.", None, "Europe/Vienna", True, "06:30")


async def test_password_change(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        a.event("settings.pw_open")
        a.until(lambda m: m["type"] == "focus")
        assert app.get("me.s.pw_open", user="anna") is True
        a.event("settings.pw_save", {"secrets": {"pw_old": "anna-password-1", "pw_new": "neues-passwort-1",
                                                 "pw_new2": "neues-passwort-2"}})
        assert notified(a) == "@settings.pw_mismatch"
        a.event("settings.pw_save", {"secrets": {"pw_old": "anna-password-1", "pw_new": "kurz", "pw_new2": "kurz"}})
        assert notified(a) == "@settings.pw_too_short"
        a.event("settings.pw_save", {"secrets": {"pw_old": "falsch-falsch", "pw_new": "neues-passwort-1",
                                                 "pw_new2": "neues-passwort-1"}})
        assert notified(a) == "@settings.pw_wrong"
    await asyncio.to_thread(scenario)
    u = await _user("anna")
    assert u.failed_login_count == 1  # the wrong old password counts towards lockout
    assert verify_password("anna-password-1", u.password_hash)

    def success():
        a = clients[0]
        a.event("settings.pw_save", {"secrets": {"pw_old": "anna-password-1", "pw_new": "neues-passwort-1",
                                                 "pw_new2": "neues-passwort-1"}})
        assert notified(a) == "@settings.pw_changed"
        logged_out(a)
        logged_out(other)  # a second login of the same user
        open_window(app, clients, "anna", "neues-passwort-1")
    other = await asyncio.to_thread(open_window, app, clients, "anna", "anna-password-1")
    await asyncio.to_thread(success)
    u = await _user("anna")
    assert verify_password("neues-passwort-1", u.password_hash)
    assert u.failed_login_count == 0
    assert app.get("me.s.pw_open", user="anna") is False
    assert "password.change" in await _actions("anna")


async def test_llm_test_save_delete(app_ui, monkeypatch):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    calls = []

    async def fake_models(base_url, timeout=5.0):
        calls.append(base_url)
        if "down" in base_url:
            raise ConnectionError("refused")
        return ["gemma4:e2b", "llama3"]
    monkeypatch.setattr(user_llm, "list_ollama_models", fake_models)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        a.event("settings.llm_test")  # default "http://" is no URL yet
        assert notified(a) == "@settings.url_invalid"
        change(a, "me.s.l.url", "http://down:11434")
        a.event("settings.llm_test")
        assert notified(a) == "@settings.conn_failed"
        assert app.get("me.s.l.detail", user="anna") == "refused"
        change(a, "me.s.l.url", "http://ollama:11434/")
        a.event("settings.llm_test")
        assert notified(a) == "@settings.conn_ok"
        assert [o["value"] for o in app.get("me.s.l.models", user="anna")] == ["", "gemma4:e2b", "llama3"]
        assert app.get("me.s.l.count", user="anna") == 2
        change(a, "me.s.l.model", "llama3")
        a.event("settings.llm_save")
        assert notified(a) == "@settings.llm_saved_active"
        assert app.get("me.s.l.url", user="anna") == "http://ollama:11434"
        assert app.get("me.s.l.active", user="anna") == "llama3"
    await asyncio.to_thread(scenario)
    assert calls == ["http://down:11434", "http://ollama:11434/"]
    cfg = await _row(UserLLMConfig, "anna")
    assert (cfg.ollama_base_url, cfg.ollama_model) == ("http://ollama:11434", "llama3")

    def off_and_delete():
        a = clients[0]
        change(a, "me.s.l.model", "")
        a.event("settings.llm_save")
        assert notified(a) == "@settings.llm_saved_inactive"
        a.event("settings.llm_delete_ask")
        a.event("settings.llm_delete")
        assert notified(a) == "@settings.llm_deleted"
    await asyncio.to_thread(off_and_delete)
    assert await _row(UserLLMConfig, "anna") is None
    assert app.get("me.s.l.has_cfg", user="anna") is False
    assert app.get("me.s.l.url", user="anna") == "http://"
    assert {"llm.config.update", "llm.config.delete"} <= set(await _actions("anna"))


async def test_mail_save_keeps_password_test_delete(app_ui, monkeypatch):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    sent = []

    async def fake_send(**kw):
        sent.append((kw["to"], kw["smtp"].password))
        return True
    monkeypatch.setattr(email_service, "send_email", fake_send)

    def scenario():
        a = connect(app, clients, "anna", "anna-password-1")
        change(a, "me.s.m.host", "smtp.example.org")
        change(a, "me.s.m.from_addr", "kein-at")
        a.event("settings.mail_save", {"secrets": {"m_pw": "smtp-geheim"}})
        assert notified(a) == "@settings.bad_value"
        change(a, "me.s.m.from_addr", "tasks@example.org")
        change(a, "me.s.m.port", "abc")
        a.event("settings.mail_save", {"secrets": {"m_pw": "smtp-geheim"}})
        assert notified(a) == "@settings.bad_value"
        change(a, "me.s.m.port", 465)
        change(a, "me.s.m.sec", "ssl")
        a.event("settings.mail_save", {"secrets": {"m_pw": "smtp-geheim"}})
        assert notified(a) == "@settings.mail_saved"
        change(a, "me.s.m.user", "anna")
        a.event("settings.mail_save", {"secrets": {"m_pw": ""}})  # empty keeps the stored password
        assert notified(a) == "@settings.mail_saved"
        assert app.get("me.s.m.has_pw", user="anna") is True
        a.event("settings.mail_test")
        assert notified(a) == "@settings.sending"
        assert notified(a) == "@settings.mail_test_sent"
        assert app.get("me.s.m.to", user="anna") == "tasks@example.org"  # no profile e-mail: the sender
    await asyncio.to_thread(scenario)
    assert sent == [("tasks@example.org", "smtp-geheim")]
    cfg = await _row(UserMailConfig, "anna")
    assert (cfg.smtp_host, cfg.smtp_port, cfg.smtp_security, cfg.smtp_username) == ("smtp.example.org", 465, "ssl", "anna")
    assert decrypt_password(cfg.smtp_password_encrypted) == "smtp-geheim"
    assert "smtp-geheim" not in str(app.get("me.s.m", user="anna"))

    def delete():
        a = clients[0]
        a.event("settings.mail_delete_ask")
        a.event("settings.mail_delete")
        assert notified(a) == "@settings.mail_deleted"
    await asyncio.to_thread(delete)
    assert await _row(UserMailConfig, "anna") is None
    assert app.get("me.s.m.has_cfg", user="anna") is False


async def test_state_is_per_user_and_deactivated_user_is_refused(app_ui):
    app, clients = app_ui
    await _create_user("anna", "anna-password-1", is_admin=False)
    await _create_user("ben", "ben-password-1", is_admin=False)
    async with async_session_factory() as db:
        db.add(UserLLMConfig(user_id=(await _user("anna")).id, ollama_base_url="http://anna:11434", ollama_model="x"))
        await db.commit()
    b = await asyncio.to_thread(connect, app, clients, "ben", "ben-password-1")
    await _deactivate("ben")

    def scenario():
        change(b, "me.s.p.name", "Ben")
        b.event("settings.profile_save")
        assert notified(b) == "@err.inactive"
        b.event("settings.llm_delete")
        assert notified(b) == "@err.inactive"
    await asyncio.to_thread(scenario)
    assert app.get("me.s.l.has_cfg", user="ben") is False
    assert (await _user("ben")).display_name is None
    assert await _row(UserLLMConfig, "anna") is not None
