"""FastAPI 应用入口。

在仓库根目录运行：
    uvicorn clb.main:app --host 127.0.0.1 --port 8000 --workers 1
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from clb.api.routers.health import router as health_router
from clb.config import Settings, ensure_storage_dirs, load_settings
from clb.db.engine import create_db_engine
from clb.db.revision import ensure_db_at_head


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        effective = settings or load_settings()
        ensure_storage_dirs(effective)
        engine = create_db_engine(effective)
        ensure_db_at_head(engine)
        app.state.settings = effective
        app.state.engine = engine
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="CLB", version="0.1.0", lifespan=lifespan)
    app.include_router(health_router)
    return app


app = create_app()
