"""Settings tab (REQUIREMENTS.md R60-R63): profile, own password, LLM and mail configuration.

LLM and mail go through the API's router functions, so both UIs store, test and audit alike.
Passwords come from uikit secret inputs (data["secrets"]) and are never logged or put in the state.
"""
from __future__ import annotations

import copy
import logging
import re

from app import ui as uimod
from app.core.database import async_session_factory
from app.core.deps import authenticate_user
from app.core.exceptions import UnauthorizedError
from app.core.security import hash_password, naive_utc_now
from app.models.user import User
from app.routers import auth as api
from app.schemas.auth import ChangePasswordRequest, LLMConfigIn, MailConfigIn
from app.services.audit import audit
from app.services.user_llm import get_llm_config_row
from app.services.user_mail import get_mail_config

log = logging.getLogger(__name__)

TIMEZONES = ["Europe/Berlin", "Europe/Vienna", "Europe/Zurich", "Europe/London", "UTC"]  # as Settings.tsx
TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MODEL_OFF = {"value": "", "label": "@settings.model_off"}
MAIL_TEST_TIMEOUT = 90  # send_email: two tries with a 30 s socket timeout and a 5 s pause

DEFAULTS = {
    "p": {"username": "", "name": "", "email": "", "tz": TIMEZONES[0],
          "tzs": [{"value": z, "label": z} for z in TIMEZONES], "summary": False, "time": "07:00"},
    "pw_open": False,
    "l": {"url": "http://", "model": "", "models": [MODEL_OFF], "has_models": False, "has_cfg": False,
          "enabled": False, "active": "", "count": 0, "detail": "", "del_open": False},
    "m": {"host": "", "port": 587, "sec": "starttls", "user": "", "from_addr": "", "from_name": "",
          "has_pw": False, "has_cfg": False, "to": "", "del_open": False},
}


def _profile(u: User) -> dict:
    zones = TIMEZONES if u.timezone in TIMEZONES else [*TIMEZONES, u.timezone]
    return {"username": u.username, "name": u.display_name or "", "email": u.email or "", "tz": u.timezone,
            "tzs": [{"value": z, "label": z} for z in zones], "summary": u.daily_summary_enabled,
            "time": u.daily_summary_time or "07:00"}


def _llm(cfg) -> dict:
    if cfg is None:
        return copy.deepcopy(DEFAULTS["l"])
    return {**copy.deepcopy(DEFAULTS["l"]), "url": cfg.ollama_base_url, "model": cfg.ollama_model,
            "has_cfg": True, "enabled": bool(cfg.ollama_model), "active": cfg.ollama_model}


def _mail(cfg) -> dict:
    if cfg is None:
        return copy.deepcopy(DEFAULTS["m"])
    return {**copy.deepcopy(DEFAULTS["m"]), "host": cfg.smtp_host, "port": cfg.smtp_port, "sec": cfg.smtp_security,
            "user": cfg.smtp_username or "", "from_addr": cfg.from_address, "from_name": cfg.from_name or "",
            "has_pw": bool(cfg.smtp_password_encrypted), "has_cfg": True}


async def _load(user_id: int) -> dict:
    async with async_session_factory() as db:
        user = await db.get(User, user_id)
        return {"me.s.p": _profile(user), "me.s.l": _llm(await get_llm_config_row(db, user_id)),
                "me.s.m": _mail(await get_mail_config(db, user_id))}


async def _api(func, user: User, **kw):
    """Call an API router function with its own session, as FastAPI's Depends would."""
    async with async_session_factory() as db:
        return await func(current_user=user, db=db, **kw)


async def _save_profile(user_id: int, name: str, email: str, tz: str, summary: bool, time: str) -> None:
    async with async_session_factory() as db:
        user = await db.get(User, user_id)
        if (len(name) > 255 or (email and (len(email) > 255 or not EMAIL.fullmatch(email)))
                or not TIME.fullmatch(time) or (tz not in TIMEZONES and tz != user.timezone)):
            raise ValueError("invalid profile value")
        user.display_name, user.email = name or None, email or None  # empty clears, unlike PATCH /me
        user.timezone, user.daily_summary_enabled, user.daily_summary_time = tz, summary, time[:5]
        user.updated_at = naive_utc_now()
        await db.commit()


async def _change_password(username: str, old: str, new: str) -> None:
    async with async_session_factory() as db:
        user = await authenticate_user(db, username, old)  # a wrong old password counts towards lockout
        user.password_hash = hash_password(new)
        user.must_change_password = False
        user.updated_at = naive_utc_now()
        await db.commit()
        await audit(db, "password.change", user_id=user.id)


def on_connect(user) -> None:
    uimod.ui.update(uimod.run(_load(user.id)))


def register() -> None:
    ui, handler = uimod.ui, uimod.handler

    def bad(user, what, e) -> None:
        log.info("UI: %s settings %s refused: %s", user.username, what, e)
        ui.notify("@settings.bad_value", level="warning")

    # ---- profile (R60) ----

    @handler("settings.profile_save")
    def profile_save(user, data):
        p = ui.get("me.s.p")
        try:
            uimod.run(_save_profile(user.id, str(p["name"] or "").strip(), str(p["email"] or "").strip(),
                                    str(p["tz"]), bool(p["summary"]), str(p["time"] or "")))
        except ValueError as e:
            return bad(user, "profile", e)
        log.info("UI: %s saved the profile", user.username)
        ui.notify("@settings.profile_saved", level="success")

    # ---- own password (R61) ----

    @handler("settings.pw_open")
    def pw_open(user, data):
        ui.set("me.s.pw_open", True)
        ui.focus("pw_old")

    @handler("settings.pw_cancel")
    def pw_cancel(user, data):
        ui.set("me.s.pw_open", False)

    @handler("settings.pw_save")
    def pw_save(user, data):
        secrets = (data or {}).get("secrets") or {}
        old, new = secrets.get("pw_old") or "", secrets.get("pw_new") or ""
        if new != (secrets.get("pw_new2") or ""):
            return ui.notify("@settings.pw_mismatch", level="warning")
        try:
            ChangePasswordRequest(old_password=old, new_password=new)
        except ValueError:
            return ui.notify("@settings.pw_too_short", level="warning")
        try:
            uimod.run(_change_password(user.username, old, new))
        except UnauthorizedError:
            log.warning("UI: %s gave a wrong old password", user.username)
            return ui.notify("@settings.pw_wrong", level="error")
        log.info("UI: %s changed the password", user.username)
        ui.set("me.s.pw_open", False)
        ui.notify("@settings.pw_changed", level="success")
        ui.logout(ui.user)  # everywhere, this window too: somebody else may know the old password

    # ---- LLM (R62) ----

    def llm_url() -> str | None:
        url = str(ui.get("me.s.l.url") or "").strip()
        if url.startswith(("http://", "https://")) and len(url) > len("https://"):
            return url
        ui.notify("@settings.url_invalid", level="warning")
        return None

    @handler("settings.llm_test")
    def llm_test(user, data):
        url = llm_url()
        if url is None:
            return
        res = uimod.run(_api(api.test_llm_config, user, body={"ollama_base_url": url}))
        if not res["success"]:
            log.info("UI: %s LLM test against %s failed: %s", user.username, url, res.get("detail"))
            ui.update({"me.s.l.has_models": False, "me.s.l.detail": res.get("detail") or ""})
            return ui.notify("@settings.conn_failed", level="error")
        current = ui.get("me.s.l.model")
        names = res["models"] if not current or current in res["models"] else [current, *res["models"]]
        ui.update({"me.s.l.models": [MODEL_OFF, *({"value": n, "label": n} for n in names)],
                   "me.s.l.has_models": True, "me.s.l.count": len(res["models"])})
        ui.notify("@settings.conn_ok", level="success")

    @handler("settings.llm_save")
    def llm_save(user, data):
        url = llm_url()
        if url is None:
            return
        try:
            body = LLMConfigIn(ollama_base_url=url, ollama_model=str(ui.get("me.s.l.model") or ""))
        except ValueError as e:
            return bad(user, "llm", e)
        out = uimod.run(_api(api.put_llm_config, user, body=body))
        log.info("UI: %s saved the LLM config (model %r)", user.username, out.ollama_model)
        ui.update({"me.s.l.url": out.ollama_base_url, "me.s.l.has_cfg": True, "me.s.l.enabled": out.enabled,
                   "me.s.l.active": out.ollama_model})
        ui.notify("@settings.llm_saved_active" if out.enabled else "@settings.llm_saved_inactive", level="success")

    @handler("settings.llm_delete_ask")
    def llm_delete_ask(user, data):
        ui.set("me.s.l.del_open", True)

    @handler("settings.llm_delete_cancel")
    def llm_delete_cancel(user, data):
        ui.set("me.s.l.del_open", False)

    @handler("settings.llm_delete")
    def llm_delete(user, data):
        uimod.run(_api(api.delete_llm_config, user))
        log.info("UI: %s deleted the LLM config", user.username)
        ui.set("me.s.l", _llm(None))
        ui.notify("@settings.llm_deleted", level="success")

    # ---- mail (R63) ----

    @handler("settings.mail_save")
    def mail_save(user, data):
        m = ui.get("me.s.m")
        password = ((data or {}).get("secrets") or {}).get("m_pw") or None  # empty keeps the stored one
        try:
            sender = str(m["from_addr"] or "").strip()
            if not EMAIL.fullmatch(sender):
                raise ValueError("sender is not an e-mail address")
            body = MailConfigIn(smtp_host=str(m["host"] or "").strip(), smtp_port=int(m["port"]),
                                smtp_security=str(m["sec"]), smtp_username=str(m["user"] or "").strip() or None,
                                smtp_password=password, from_address=sender,
                                from_name=str(m["from_name"] or "").strip() or None)
        except (TypeError, ValueError) as e:  # pydantic's ValidationError is a ValueError
            return bad(user, "mail", e)
        out = uimod.run(_api(api.put_mail_config, user, body=body))
        log.info("UI: %s saved the mail config (host %s)", user.username, out.smtp_host)
        ui.update({"me.s.m.has_cfg": True, "me.s.m.has_pw": out.has_password})
        ui.notify("@settings.mail_saved", level="success")

    @handler("settings.mail_test")
    def mail_test(user, data):
        ui.notify("@settings.sending")
        try:
            res = uimod.run(_api(api.test_mail_config, user, to_address=None), timeout=MAIL_TEST_TIMEOUT)
        except TimeoutError:
            res = {"success": False}
        log.info("UI: %s mail test: %s", user.username, res)
        if not res["success"]:
            return ui.notify("@settings.mail_test_failed", level="error")
        ui.set("me.s.m.to", res["to"])
        ui.notify("@settings.mail_test_sent", level="success")

    @handler("settings.mail_delete_ask")
    def mail_delete_ask(user, data):
        ui.set("me.s.m.del_open", True)

    @handler("settings.mail_delete_cancel")
    def mail_delete_cancel(user, data):
        ui.set("me.s.m.del_open", False)

    @handler("settings.mail_delete")
    def mail_delete(user, data):
        uimod.run(_api(api.delete_mail_config, user))
        log.info("UI: %s deleted the mail config", user.username)
        ui.set("me.s.m", _mail(None))
        ui.notify("@settings.mail_deleted", level="success")
