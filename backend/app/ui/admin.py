"""Admin tab (REQUIREMENTS.md R70-R72): users, system info, mail tools. Every handler is admin=True (R5).

Users, mail test and summary go through the API's admin router functions, so both UIs store and
audit alike. Passwords come from uikit secret inputs (data["secrets"]) and are never logged or put
in the state. An admin cannot take away their own admin right, deactivate or delete themselves:
the last admin would lock everybody out.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from app import ui as uimod
from app.api import health as health_api
from app.core.database import async_session_factory
from app.core.exceptions import ConflictError, NotFoundError
from app.models.user import User
from app.routers import admin as api
from app.routers import auth as auth_api
from app.schemas.admin import UserCreate, UserUpdate
from app.services.i18n import normalize_locale
from app.services.user_llm import get_llm_config_row
from app.ui.settings_tab import EMAIL, MAIL_TEST_TIMEOUT

log = logging.getLogger(__name__)

ADMIN_TAB = 4  # index of the admin tab in main_tabs
OLLAMA_VARIANT = {"ok": "success", "error": "danger", "off": "neutral"}

DEFAULTS = {
    "n_name": "", "n_display": "", "n_admin": False,
    "rows": [], "has_rows": False, "sel": "",
    "del_open": False, "del_id": 0, "del_name": "",
    "rp_open": False, "rp_id": 0, "rp_name": "",
    "status": "?", "version": "?", "uptime": "?", "ollama": "?", "ollama_var": "neutral",
    "to": "", "preview_open": False, "preview": "",
}


def _labels(user) -> dict:
    return uimod.ui.i18n.get(normalize_locale(user.locale), {})  # table cells are not translated by uikit


def _uptime(seconds: float) -> str:
    m = int(seconds) // 60
    d, h, m = m // 1440, m // 60 % 24, m % 60
    return f"{d} d {h} h" if d else f"{h} h {m} min" if h else f"{m} min"


async def _users(admin) -> list[dict]:
    labels = _labels(admin)
    async with async_session_factory() as db:
        users = await api.list_users(db=db, admin=admin)
    return [{"id": u.id, "username": u.username, "name": u.display_name or "",
             "role": labels.get("admin.role_admin" if u.is_admin else "admin.role_user", ""),
             "status": labels.get("admin.active" if u.is_active else "admin.inactive", "")} for u in users]


async def _create(admin, username: str, password: str, display: str, is_admin: bool) -> None:
    body = UserCreate(username=username, password=password, display_name=display or None, is_admin=is_admin)
    async with async_session_factory() as db:
        # the login matches names case-insensitively, the API's check does not
        if await uimod._find(db, username.lower()) is not None:
            raise ConflictError(f"user {username!r} exists")
        await api.create_user(body=body, db=db, admin=admin)


async def _get(admin, uid: int):
    async with async_session_factory() as db:
        return await api.get_user(user_id=uid, db=db, admin=admin)


async def _toggle(admin, uid: int, field: str) -> tuple[bool, str]:
    """Returns the new value and the login name."""
    async with async_session_factory() as db:
        target = await api.get_user(user_id=uid, db=db, admin=admin)
        name, value = target.username.lower(), not getattr(target, field)
        await api.update_user(user_id=uid, body=UserUpdate(**{field: value}), db=db, admin=admin)
        return value, name


async def _delete(admin, uid: int, hard: bool) -> str:
    async with async_session_factory() as db:
        name = (await api.get_user(user_id=uid, db=db, admin=admin)).username.lower()
        await api.delete_user(user_id=uid, hard=hard, db=db, admin=admin)
        return name


async def _reset(admin, uid: int, password: str) -> str:
    async with async_session_factory() as db:
        name = (await api.get_user(user_id=uid, db=db, admin=admin)).username.lower()
        await api.reset_password(user_id=uid, new_password=password, db=db, admin=admin)
        return name


async def _ollama(admin) -> str:
    """Reachability of the admin's own Ollama: the LLM is configured per user, health has no global one."""
    async with async_session_factory() as db:
        cfg = await get_llm_config_row(db, admin.id)
        if cfg is None:
            return "off"
        res = await auth_api.test_llm_config(body={"ollama_base_url": cfg.ollama_base_url}, current_user=admin, db=db)
    if not res["success"]:
        log.info("UI: Ollama check for %s failed: %s", admin.username, res.get("detail"))
    return "ok" if res["success"] else "error"


async def _call(func, admin, **kw):
    async with async_session_factory() as db:
        return await func(admin=admin, db=db, **kw)


async def _recipients(admin) -> list[int]:
    """Same users as POST /admin/summary/send without user_id."""
    async with async_session_factory() as db:
        result = await db.execute(select(User.id).where(User.id != admin.id, User.is_active).order_by(User.id))
        return list(result.scalars())


def _send_all(run, admin) -> str:
    """Background run: one mail per user; a cancel takes effect after the current one. Returns "sent/total"."""
    ids, sent = uimod.run(_recipients(admin)), 0
    log.info("UI: %s started the summary send to %s user(s)", admin.username, len(ids))
    for i, uid in enumerate(ids):
        if run.cancelled:
            break
        run.progress(100 * i / len(ids), f"{i}/{len(ids)}")
        try:
            sent += uimod.run(_call(api.send_summary_now, admin, user_id=uid), timeout=MAIL_TEST_TIMEOUT)["sent"]
        except Exception:  # one broken mail configuration must not keep the others from their mail
            log.exception("UI: summary for user %s failed", uid)
    log.info("UI: summary send by %s ended: %s/%s%s", admin.username, sent, len(ids),
             " (cancelled)" if run.cancelled else "")
    return f"{sent}/{len(ids)}"


def reload(user) -> None:
    """Users and system info; on connect and when the tab is opened. Nothing for non-admins."""
    if not user.is_admin:
        return
    rows = uimod.run(_users(user))
    health = uimod.run(health_api.health())
    uimod.ui.update({"me.a.rows": rows, "me.a.has_rows": bool(rows), "me.a.status": health.status,
                     "me.a.version": health.version, "me.a.uptime": _uptime(health.uptime_seconds)})


def on_connect(user) -> None:
    reload(user)


def register() -> None:
    ui = uimod.ui

    def handler(name):
        return uimod.handler(name, admin=True)

    def target(data) -> int | None:
        key = (data or {}).get("row_key") or ui.get("me.a.sel")
        try:
            return int(key)
        except (TypeError, ValueError):
            return None

    def not_found(user, uid) -> None:
        log.info("UI: %s admin action on unknown user %s", user.username, uid)
        ui.notify("@admin.not_found", level="warning")
        reload(user)

    def other(user, data) -> int | None:
        """Selected user id, unless it is the acting admin."""
        uid = target(data)
        if uid == user.id:
            log.info("UI: %s refused an admin action on the own account", user.username)
            ui.notify("@admin.self", level="warning")
            return None
        return uid

    # ---- users (R70) ----

    @handler("admin.create")
    def create(user, data):
        name = str(ui.get("me.a.n_name") or "").strip()
        password = ((data or {}).get("secrets") or {}).get("a_new_pw") or ""
        try:
            uimod.run(_create(user, name, password, str(ui.get("me.a.n_display") or "").strip(),
                              bool(ui.get("me.a.n_admin"))))
        except ConflictError as e:
            log.info("UI: %s user create refused: %s", user.username, e)
            return ui.notify("@admin.exists", level="warning")
        except ValueError as e:  # pydantic: empty name, password under 12 characters
            log.info("UI: %s user create refused: %s", user.username, e)
            return ui.notify("@admin.bad_value", level="warning")
        log.info("UI: %s created user %r", user.username, name)
        ui.update({"me.a.n_name": "", "me.a.n_display": "", "me.a.n_admin": False})
        ui.notify("@admin.created", level="success")
        reload(user)

    for field in ("is_admin", "is_active"):
        @handler(f"admin.toggle_{field.removeprefix('is_')}")
        def toggle(user, data, field=field):
            uid = other(user, data)
            if uid is None:
                return
            try:
                value, name = uimod.run(_toggle(user, uid, field))
            except NotFoundError:
                return not_found(user, uid)
            log.info("UI: %s set %s=%s for user %s", user.username, field, value, uid)
            if field == "is_active" and not value:
                ui.logout(name)
            ui.set("me.a.sel", uid)
            reload(user)

    @handler("admin.delete_ask")
    def delete_ask(user, data):
        uid = other(user, data)
        if uid is None:
            return
        try:
            target_user = uimod.run(_get(user, uid))
        except NotFoundError:
            return not_found(user, uid)
        ui.update({"me.a.sel": uid, "me.a.del_open": True, "me.a.del_id": uid, "me.a.del_name": target_user.username})

    for hard in (False, True):
        @handler("admin.delete_hard" if hard else "admin.deactivate")
        def delete_(user, data, hard=hard):
            uid = ui.get("me.a.del_id")
            ui.set("me.a.del_open", False)
            if uid == user.id:  # del_id comes from the state, set only by delete_ask; checked again anyway
                return ui.notify("@admin.self", level="warning")
            try:
                name = uimod.run(_delete(user, uid, hard))
            except NotFoundError:
                return not_found(user, uid)
            ui.logout(name)
            log.info("UI: %s %s user %s", user.username, "deleted" if hard else "deactivated", uid)
            if hard:
                ui.set("me.a.sel", "")
            ui.notify("@admin.deleted" if hard else "@admin.deactivated", level="success")
            reload(user)

    @handler("admin.delete_cancel")
    def delete_cancel(user, data):
        ui.set("me.a.del_open", False)

    @handler("admin.reset_ask")
    def reset_ask(user, data):
        uid = target(data)
        if uid is None:
            return
        try:
            target_user = uimod.run(_get(user, uid))
        except NotFoundError:
            return not_found(user, uid)
        ui.update({"me.a.sel": uid, "me.a.rp_open": True, "me.a.rp_id": uid, "me.a.rp_name": target_user.username})
        ui.focus("a_rp1")

    @handler("admin.reset")
    def reset(user, data):
        secrets = (data or {}).get("secrets") or {}
        password = secrets.get("a_rp1") or ""
        if password != (secrets.get("a_rp2") or ""):
            return ui.notify("@settings.pw_mismatch", level="warning")
        if len(password) < 12:  # the API checks this in its Body(), which a direct call skips
            return ui.notify("@settings.pw_too_short", level="warning")
        uid = ui.get("me.a.rp_id")
        try:
            name = uimod.run(_reset(user, uid, password))
        except NotFoundError:
            ui.set("me.a.rp_open", False)
            return not_found(user, uid)
        log.info("UI: %s reset the password of user %s", user.username, uid)
        ui.set("me.a.rp_open", False)
        ui.notify("@admin.reset_done", level="success")
        ui.logout(name)  # last: it may be the own account

    @handler("admin.reset_cancel")
    def reset_cancel(user, data):
        ui.set("me.a.rp_open", False)

    # ---- system (R71) ----

    @handler("admin.ollama")
    def ollama(user, data):
        state = uimod.run(_ollama(user))
        ui.update({"me.a.ollama": _labels(user).get(f"admin.ollama_{state}", state),
                   "me.a.ollama_var": OLLAMA_VARIANT[state]})

    # ---- mail (R72) ----

    @handler("admin.mail_test")
    def mail_test(user, data):
        to = str(ui.get("me.a.to") or "").strip()
        if not EMAIL.fullmatch(to):
            return ui.notify("@settings.email_invalid", level="warning")
        ui.notify("@settings.sending")
        try:
            res = uimod.run(_call(api.test_smtp, user, to_address=to), timeout=MAIL_TEST_TIMEOUT)
        except TimeoutError:
            res = {"success": False}
        log.info("UI: %s admin mail test to %s: %s", user.username, to, res.get("success"))
        ui.notify("@admin.test_ok" if res["success"] else "@admin.test_fail",
                  level="success" if res["success"] else "error")

    @handler("admin.summary_send")
    def summary_send(user, data):
        if not ui.start_run("summary", lambda run: _send_all(run, user)):
            ui.notify("@admin.summary_running", level="warning")

    @handler("admin.summary_cancel")
    def summary_cancel(user, data):
        if ui.cancel_run("summary"):
            log.info("UI: %s cancelled the summary send", user.username)

    @handler("admin.preview")
    def preview(user, data):
        res = uimod.run(_call(api.preview_summary, user, user_id=None))
        ui.update({"me.a.preview": res["text"], "me.a.preview_open": True})

    @handler("admin.preview_close")
    def preview_close(user, data):
        ui.set("me.a.preview_open", False)
