"""Categories tab (REQUIREMENTS.md R40): create, rename, recolour, delete with confirmation.

The colour is any #rrggbb value; the badges of the task list and of this tab show it (me.c.colors).
"""
from __future__ import annotations

import json
import logging
import re

from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError

from app import ui as uimod
from app.core.database import async_session_factory
from app.core.exceptions import ConflictError, NotFoundError
from app.models.category import Category
from app.models.task import Task
from app.repositories.category_repo import CategoryRepository
from app.schemas.category import CategoryCreate, CategoryUpdate
from app.ui import tasks

log = logging.getLogger(__name__)

COLOR = re.compile(r"#[0-9a-fA-F]{6}")
DEFAULT_COLOR = "#3b82f6"
DEFAULTS = {
    "name": "", "color": DEFAULT_COLOR,
    "rows": [], "has_rows": False, "sel": "", "colors": {},  # colors: category name -> #rrggbb
    "e_open": False, "e_id": 0, "e_name": "", "e_color": DEFAULT_COLOR,
    "del_open": False, "del_id": 0, "del_name": "",
}


async def _rows(user_id: int) -> list[dict]:
    async with async_session_factory() as db:
        cats = sorted(await CategoryRepository(db, user_id).get_all(), key=lambda c: c.name.lower())
        return [{"id": c.id, "name": c.name, "color": c.color or ""} for c in cats]


async def _get(user_id: int, cid: int) -> Category:
    async with async_session_factory() as db:
        return await CategoryRepository(db, user_id).get_by_id(cid)


def _valid_color(color) -> bool:
    return isinstance(color, str) and COLOR.fullmatch(color) is not None


def _check_color(color) -> None:
    if not _valid_color(color):  # the renderer is not trusted
        raise ValueError("colour is not #rrggbb")


async def _create(user_id: int, name: str, color: str) -> None:
    _check_color(color)
    kwargs = CategoryCreate(name=name, color=color).model_dump()
    kwargs["aliases"] = json.dumps(kwargs["aliases"])  # stored as JSON text, as routers/categories.py does
    async with async_session_factory() as db:
        await CategoryRepository(db, user_id).create(**kwargs)


async def _update(user_id: int, cid: int, name: str, color: str) -> None:
    _check_color(color)
    async with async_session_factory() as db:
        repo = CategoryRepository(db, user_id)
        cat = await repo.get_by_id(cid)
        await repo.update(cat, **CategoryUpdate(name=name, color=color).model_dump(exclude_none=True))


async def _delete(user_id: int, cid: int) -> None:
    async with async_session_factory() as db:
        await CategoryRepository(db, user_id).get_by_id(cid)  # NotFoundError for a foreign id
        # foreign_keys=ON is not set on every connection, so ON DELETE SET NULL cannot be relied on
        await db.execute(update(Task).where(Task.user_id == user_id, Task.category_id == cid).values(category_id=None))
        await db.execute(delete(Category).where(Category.user_id == user_id, Category.id == cid))
        await db.commit()


def _tab_state(user) -> dict:
    rows = uimod.run(_rows(user.id))
    return {"me.c.rows": rows, "me.c.has_rows": bool(rows), "me.c.colors": {r["name"]: r["color"] for r in rows}}


def _reload(user) -> None:
    """After a change: the tab, the category filter and the task table (it shows category names)."""
    options = uimod.run(tasks._categories(user.id))
    values = {**_tab_state(user), "me.categories": options}
    if uimod.ui.get("me.f.cat") not in [o["value"] for o in options]:
        values["me.f.cat"] = ""  # the filtered category is gone
    uimod.ui.update(values)
    uimod.ui.refresh_rows("tasks")


def _target(data) -> int | None:
    key = (data or {}).get("row_key") or uimod.ui.get("me.c.sel")
    try:
        return int(key)
    except (TypeError, ValueError):
        return None


def on_connect(user) -> None:
    uimod.ui.update(_tab_state(user))


def register() -> None:
    ui, handler = uimod.ui, uimod.handler

    def refused(user, action, e) -> None:
        log.info("UI: %s category %s refused: %s", user.username, action, e)
        ui.notify("@categories.exists" if isinstance(e, ConflictError | IntegrityError) else "@categories.bad_value",
                  level="warning")

    @handler("cat.create")
    def create(user, data):
        name = str(ui.get("me.c.name") or "").strip()
        if not name:
            return
        try:
            uimod.run(_create(user.id, name, ui.get("me.c.color") or DEFAULT_COLOR))
        except (ConflictError, IntegrityError, ValueError) as e:  # ValueError covers pydantic's errors
            return refused(user, "create", e)
        log.info("UI: %s created category %r", user.username, name)
        ui.set("me.c.name", "")
        _reload(user)
        ui.focus("cat_name")

    @handler("cat.edit")
    def edit(user, data):
        cid = _target(data)
        if cid is None:
            return
        try:
            cat = uimod.run(_get(user.id, cid))
        except NotFoundError:
            ui.notify("@categories.not_found", level="warning")
            return _reload(user)
        ui.update({"me.c.sel": cid, "me.c.e_open": True, "me.c.e_id": cid, "me.c.e_name": cat.name,
                   "me.c.e_color": cat.color if _valid_color(cat.color) else DEFAULT_COLOR})
        ui.focus("cat_e_name")

    @handler("cat.save")
    def save(user, data):
        cid = ui.get("me.c.e_id")
        name = str(ui.get("me.c.e_name") or "").strip()
        try:
            uimod.run(_update(user.id, cid, name, ui.get("me.c.e_color") or DEFAULT_COLOR))
        except NotFoundError:
            ui.set("me.c.e_open", False)
            ui.notify("@categories.not_found", level="warning")
            return _reload(user)
        except (IntegrityError, ValueError) as e:  # duplicate name, empty name, bad colour
            return refused(user, "update", e)
        log.info("UI: %s updated category %s", user.username, cid)
        ui.set("me.c.e_open", False)
        _reload(user)

    @handler("cat.edit_cancel")
    def edit_cancel(user, data):
        ui.set("me.c.e_open", False)

    @handler("cat.delete_ask")
    def delete_ask(user, data):
        cid = _target(data)
        if cid is None:
            return
        try:
            cat = uimod.run(_get(user.id, cid))
        except NotFoundError:
            ui.notify("@categories.not_found", level="warning")
            return _reload(user)
        ui.update({"me.c.sel": cid, "me.c.del_open": True, "me.c.del_id": cid, "me.c.del_name": cat.name})

    @handler("cat.delete")
    def delete_(user, data):
        cid = ui.get("me.c.del_id")
        ui.set("me.c.del_open", False)
        try:
            uimod.run(_delete(user.id, cid))
        except NotFoundError:
            ui.notify("@categories.not_found", level="warning")
        else:
            log.info("UI: %s deleted category %s", user.username, cid)
            ui.set("me.c.sel", "")
        _reload(user)

    @handler("cat.delete_cancel")
    def delete_cancel(user, data):
        ui.set("me.c.del_open", False)
