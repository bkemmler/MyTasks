from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__ as _APP_VERSION  # noqa: N812
from app import ui
from app.api.health import router as health_router
from app.api.version import router as version_router
from app.core.config import settings
from app.core.database import engine, init_db
from app.middleware.error_handler import ExceptionMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.categories import router as categories_router
from app.routers.reports import router as reports_router
from app.routers.sse import router as sse_router
from app.routers.tags import router as tags_router
from app.routers.tasks import router as tasks_router
from app.worker import start_worker, stop_worker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    worker_enabled = os.environ.get("TASKS_WORKER_ENABLED", "true").lower() == "true"
    if worker_enabled:
        await start_worker()
    if settings.ui_enabled:
        ui.start(asyncio.get_running_loop())
    try:
        yield
    finally:
        if settings.ui_enabled:
            await asyncio.to_thread(ui.stop)  # it waits for a running mail send, which needs this loop
        if worker_enabled:
            await stop_worker()
        await engine.dispose()


# Since 1.0.0 this app only serves /api/v1 (on bind_host, 127.0.0.1 by default);
# the web UI is uikit on ui_port (app/ui), started in lifespan.
app = FastAPI(
    title="MyTasks",
    description="LLM-gestützte Task-Anwendung",
    version=_APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(ExceptionMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
if settings.rate_limit_enabled:
    app.add_middleware(RateLimitMiddleware)

app.include_router(health_router, prefix="/api/v1")
app.include_router(version_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(tasks_router, prefix="/api/v1")
app.include_router(categories_router, prefix="/api/v1")
app.include_router(tags_router, prefix="/api/v1")
app.include_router(reports_router, prefix="/api/v1")
app.include_router(sse_router, prefix="/api/v1")
app.include_router(admin_router, prefix="/api/v1")
