"""FastAPI 应用入口。

在仓库根目录运行：
    uvicorn clb.main:app --host 127.0.0.1 --port 8000 --workers 1
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from clb.adapters.embeddings import Embedder, create_embedder
from clb.adapters.extractors.base import Extractor
from clb.adapters.extractors.mineru import MineruExtractor
from clb.adapters.llm import LLMClient, create_llm_client
from clb.adapters.metadata.pdf import PdfEvidenceReader, PypdfEvidenceReader
from clb.api.routers.cards import router as cards_router
from clb.api.routers.checks import router as checks_router
from clb.api.routers.health import router as health_router
from clb.api.routers.index_builds import router as index_builds_router
from clb.api.routers.intake import router as intake_router
from clb.api.routers.ops import router as ops_router
from clb.api.routers.search import router as search_router
from clb.config import Settings, ensure_storage_dirs, load_env_file, load_settings
from clb.core.errors import AppError
from clb.db.engine import create_db_engine
from clb.db.revision import ensure_db_at_head
from clb.db.sessions import make_session_factory
from clb.db.vector import verify_vector_store
from clb.domain.indexing import recover_interrupted_builds
from clb.domain.metadata import ExternalMetadataResolver


def _error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    details: object = None,
    retryable: bool = False,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details,
                "retryable": retryable,
            }
        },
    )


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return _error_response(
            exc.status_code,
            exc.code,
            exc.message,
            details=exc.details,
            retryable=exc.retryable,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "loc": list(item.get("loc", [])),
                "msg": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
            for item in exc.errors()
        ]
        return _error_response(
            400,
            "INVALID_ARGUMENT",
            "request validation failed",
            details={"errors": errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            code = "NOT_FOUND"
        elif exc.status_code >= 500:
            code = "INTERNAL_ERROR"
        else:
            code = "INVALID_ARGUMENT"
        message = exc.detail if isinstance(exc.detail, str) else "request failed"
        return _error_response(exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        return _error_response(500, "INTERNAL_ERROR", "internal server error")


def create_app(
    settings: Settings | None = None,
    extractor: Extractor | None = None,
    llm: LLMClient | None = None,
    embedder: Embedder | None = None,
    metadata_reader: PdfEvidenceReader | None = None,
    external_metadata_resolver: ExternalMetadataResolver | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        load_env_file()
        effective = settings or load_settings()
        ensure_storage_dirs(effective)
        engine = create_db_engine(effective)
        ensure_db_at_head(engine)
        session_factory = make_session_factory(engine)
        verify_vector_store(effective)
        recover_interrupted_builds(session_factory, effective)
        app.state.settings = effective
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.extractor = extractor or MineruExtractor(effective)
        app.state.metadata_reader = metadata_reader or PypdfEvidenceReader()
        app.state.external_metadata_resolver = external_metadata_resolver
        app.state.llm = llm or create_llm_client(effective.models.card)
        app.state.embedder = embedder or create_embedder(effective.models.embed)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="CLB", version="0.1.0", lifespan=lifespan)
    _register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(intake_router)
    app.include_router(cards_router)
    app.include_router(checks_router)
    app.include_router(ops_router)
    app.include_router(index_builds_router)
    app.include_router(search_router)
    return app


app = create_app()
