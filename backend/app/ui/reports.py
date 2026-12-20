"""Reports tab (REQUIREMENTS.md R50-R52): stat tiles, open/done task list, CSV/JSON export.

Tiles and export call the API's functions, so both UIs count and export alike. The list loads
on connect, when the tab is opened and on every filter change.
"""
from __future__ import annotations

import copy
import logging
from datetime import date

from app import ui as uimod
from app.core.database import async_session_factory
from app.repositories.task_repo import TaskRepository
from app.routers import reports as api
from app.services.i18n import normalize_locale
from app.ui.tasks import _matches

log = logging.getLogger(__name__)

REPORTS_TAB = 2  # index of the reports tab in main_tabs
DAYS = (7, 30, 90, 365)
STATUSES = ("offen", "in_bearbeitung", "wartend", "erledigt", "abgebrochen")
LIMIT = 500  # as Reports.tsx
DASH = "\u2013"  # shown for empty dates/averages

DEFAULTS = {
    "view": 0, "search": "", "status": "", "days": 30,
    "created": "0", "completed": "0", "rate": "0%", "overdue": "0", "overdue_var": "neutral", "avg": DASH,
    "rows": [], "has_rows": False, "count": 0,
}


def _fmt(dt, pattern: str) -> str:
    return dt.strftime(pattern) if dt else DASH


async def _load(user, r: dict) -> dict:
    days = r["days"] if r["days"] in DAYS else 30
    status = r["status"] if r["status"] in STATUSES else None
    done = r["view"] == 1
    labels = uimod.ui.i18n.get(normalize_locale(user.locale), {})  # table cells are not translated by uikit
    async with async_session_factory() as db:
        s = await api.stats(days=days, current_user=user, db=db)
        # open: not done/cancelled unless a status is chosen; done: only done (React showed all in "open")
        tasks = await TaskRepository(db, user.id).get_all(
            status=status or ("erledigt" if done else None), include_completed=done or bool(status), limit=LIMIT)
    q = str(r["search"] or "").strip().lower()
    rows = [{"uuid": t.uuid, "title": t.title, "status": labels.get(f"status.{t.status}", t.status),
             "prio": f"P{t.priority}", "due": _fmt(t.due_at, "%d.%m.%Y %H:%M"),
             "completed": _fmt(t.completed_at, "%d.%m.%Y %H:%M"), "created": _fmt(t.created_at, "%d.%m.%Y")}
            for t in tasks if not q or _matches(t, q)]
    return {
        "me.r.created": str(s["created"]), "me.r.completed": str(s["completed"]),
        "me.r.rate": f"{round(s['completion_rate'] * 100)}%", "me.r.overdue": str(s["overdue"]),
        "me.r.overdue_var": "danger" if s["overdue"] else "neutral",
        "me.r.avg": DASH if s["avg_completion_hours"] is None else str(s["avg_completion_hours"]),
        "me.r.rows": rows, "me.r.has_rows": bool(rows), "me.r.count": len(rows),
    }


async def _export(user_id: int, fmt: str) -> str:
    async with async_session_factory() as db:
        return await api.export_content(db, user_id, fmt)


def _reload(user) -> None:
    uimod.ui.update(uimod.run(_load(user, copy.deepcopy(uimod.ui.get("me.r")))))


def on_connect(user) -> None:
    _reload(user)


def register() -> None:
    ui, handler = uimod.ui, uimod.handler

    @handler("reports.filter")
    def filter_(user, data):
        _reload(user)

    @handler("main.tab")
    def tab(user, data):
        if ui.get("me.tab") == REPORTS_TAB:
            _reload(user)

    for fmt in ("csv", "json"):
        @handler(f"reports.export_{fmt}")
        def export(user, data, fmt=fmt):
            content = uimod.run(_export(user.id, fmt))
            log.info("UI: %s exported tasks as %s (%d bytes)", user.username, fmt, len(content))
            ui.download(content, f"MyTasks-export-{date.today():%Y%m%d}.{fmt}")
