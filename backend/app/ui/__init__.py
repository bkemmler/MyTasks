"""Web UI on uikit; the only web UI since 1.0.0 (REQUIREMENTS.md R1-R9e).

Runs in the FastAPI process on settings.ui_host:ui_port. uikit calls handlers in threads, the database
is async: run() hands a coroutine to the FastAPI event loop and waits for its result.
Every handler goes through handler(), which refuses inactive users and non-admins (R5, R6):
uikit keeps a login alive after its user was deactivated.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import sys
from pathlib import Path

from sqlalchemy import func, make_url, select

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.deps import _naive_utc, authenticate_user
from app.core.exceptions import UnauthorizedError
from app.models.user import User
from app.services.i18n import normalize_locale

# shortcut: vendored copy instead of a package; update by copying uikit again (see UIKIT_VERSION)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vendor" / "uikit" / "python"))
from uikit import App

log = logging.getLogger(__name__)

TEMPLATE = Path(__file__).with_name("tasky.ui.json")
STATE = {
    "me": {"role": "user"},
    # shared: every user receives the background send of admin.py, so only counts, never names or addresses
    "summary": {"running": False, "phase": "", "percent": 0, "status": "", "result": ""},
}
# next to the database, the one place the service may write; per user, no secrets in it
PREFS_FILE = Path(make_url(settings.database_url).database).with_name("ui-prefs.json")
LOCALES = {"de": "de-DE", "en": "en-US"}  # same values the React UI stores

TABS = ["tasks", "categories", "reports", "settings", "admin"]  # order of main_tabs; names used in addresses

ui: App | None = None
_loop: asyncio.AbstractEventLoop | None = None
_follow = None  # concurrent Future of tasks.follow_worker()
_lang_applied: set[str] = set()


def run(coro, timeout: float = 30):
    """Run a database coroutine on the FastAPI loop from a uikit thread and return its result."""
    return asyncio.run_coroutine_threadsafe(coro, _loop).result(timeout=timeout)


async def _find(db, name: str) -> User | None:
    # uikit hands in the name lower-cased, tasky stores it as typed. Two users differing only in
    # case make this raise, which uikit counts as a failed login.
    result = await db.execute(select(User).where(func.lower(User.username) == name))
    return result.scalar_one_or_none()


async def _check(name: str, password: str) -> bool:
    async with async_session_factory() as db:
        user = await _find(db, name)
        if user is None:
            return False
        try:
            await authenticate_user(db, user.username, password)  # lockout and counters as in the API
        except UnauthorizedError as e:
            log.info("UI login refused for %s: %s", name, e.detail)
            return False
        await db.commit()  # keeps the reset failure counter
        return True


async def _load(name: str | None) -> User | None:
    if not name:
        return None
    async with async_session_factory() as db:
        return await _find(db, name)


def _usable(user: User | None) -> bool:
    return bool(user and user.is_active and not (user.locked_until and user.locked_until > _naive_utc()))


def current_user(admin: bool = False) -> User | None:
    """User behind the running handler; None (and a message to the caller) if they may not act."""
    user = run(_load(ui.user))
    if not _usable(user):
        log.warning("UI: refused event for inactive or unknown user %s", ui.user)
        ui.notify("@err.inactive", level="error")
        return None
    if admin and not user.is_admin:
        log.warning("UI: refused admin event for %s", ui.user)
        ui.notify("@err.forbidden", level="error")
        return None
    return user


def handler(name: str, admin: bool = False):
    """Register func(user, data) for an event; it runs only for an active user (and admin)."""
    def register(func):
        def guarded(data):
            user = current_user(admin)
            if user is not None:
                func(user, data)
        ui.on(name)(guarded)
        return func
    return register


async def _save_locale(user_id: int, locale: str) -> None:
    async with async_session_factory() as db:
        user = await db.get(User, user_id)
        user.locale = locale
        await db.commit()


def _name(names: list[str], index) -> str:
    return names[index] if index in range(len(names)) else names[0]  # the renderer is not trusted


def show_address() -> None:
    """Direct links (R32): /?view=week&task=<uuid> or /?view=reports, taken from the state."""
    view = _name(TABS, ui.get("me.tab"))
    if view == "tasks":
        view = _name(tasks.VIEWS, ui.get("me.keep.view"))
    task = ui.get("me.d.uuid") if ui.get("me.d.open") else ""
    ui.link(view=view, **({"task": task} if task else {}))


def _load_tab(user: User) -> None:
    index = ui.get("me.tab")
    if index == reports.REPORTS_TAB:
        reports.on_connect(user)
    elif index == admin.ADMIN_TAB:
        admin.reload(user)  # does nothing for non-admins


def _register() -> None:
    @ui.on("uikit.connect")
    def connected(data):
        user = run(_load(data["user"]))
        if not _usable(user):
            return
        ui.set("me.role", "admin" if user.is_admin else "user")
        tasks.on_connect(user)
        categories.on_connect(user)
        settings_tab.on_connect(user)
        reports.on_connect(user)
        admin.on_connect(user)
        show_address()  # so that Back always leads to a named view, never to a bare /
        if user.username.lower() not in _lang_applied:  # once per login name, set_lang resends the init
            _lang_applied.add(user.username.lower())
            ui.set_lang(normalize_locale(user.locale))

    @handler("uikit.link")  # address opened, Back or Forward; the values come from outside
    def open_address(user, data):
        view, uuid = data.get("view"), data.get("task")
        if view in tasks.VIEWS:
            ui.update({"me.tab": 0, "me.keep.view": tasks.VIEWS.index(view)})
            ui.refresh_rows("tasks")
        elif view in TABS and (view != "admin" or user.is_admin):
            ui.set("me.tab", TABS.index(view))
            _load_tab(user)
        if not uuid:
            ui.set("me.d.open", False)
        elif not (ui.get("me.d.open") and ui.get("me.d.uuid") == uuid):  # already open: keep what was typed
            tasks.open_detail(user, uuid)
        show_address()  # corrects unknown values

    for lang in LOCALES:
        @handler(f"lang.{lang}")
        def switch(user, data, lang=lang):
            run(_save_locale(user.id, LOCALES[lang]))  # mails from the worker use it too
            ui.set_lang(lang)

    @handler("main.tab")  # uikit keeps one handler per event, so the tabs share this one
    def tab(user, data):
        _load_tab(user)
        show_address()

    tasks.register()
    categories.register()
    settings_tab.register()
    reports.register()
    admin.register()


def start(loop: asyncio.AbstractEventLoop, host: str = settings.ui_host,
          port: int = settings.ui_port) -> App:
    """Build the UI and start listening; loop is the running FastAPI event loop."""
    global ui, _loop, _follow
    _loop = loop
    _lang_applied.clear()
    state = copy.deepcopy(STATE)
    state["me"].update(copy.deepcopy(tasks.DEFAULTS))
    state["me"]["c"] = copy.deepcopy(categories.DEFAULTS)
    state["me"]["s"] = copy.deepcopy(settings_tab.DEFAULTS)
    state["me"]["r"] = copy.deepcopy(reports.DEFAULTS)
    state["me"]["a"] = copy.deepcopy(admin.DEFAULTS)
    state["me"]["tab"] = 0  # main tab index; opening the reports or admin tab reloads it
    ui = App(TEMPLATE, state=state, host=host, port=port, users=lambda n, p: run(_check(n, p)))
    _register()
    ui.keep("me.keep", PREFS_FILE)
    ui.start()
    _follow = asyncio.run_coroutine_threadsafe(tasks.follow_worker(), loop)
    return ui


def stop() -> None:
    global ui
    if _follow is not None:
        _follow.cancel()
    if ui is not None:
        ui.close()
        ui = None


from app.ui import admin, categories, reports, settings_tab, tasks  # noqa: E402  (import last)
