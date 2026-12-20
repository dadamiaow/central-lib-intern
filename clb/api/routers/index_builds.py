"""索引构建接口：API-601 列表、API-602 当前构建、API-603 发起、API-604 详情。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Request
from sqlalchemy import select

from clb.api.schemas import (
    IndexBuildCreateRequest,
    IndexBuildCreateResponse,
    IndexBuildListResponse,
    IndexBuildResponse,
)
from clb.core.errors import not_found
from clb.core.pagination import decode_cursor, encode_cursor
from clb.db.models import IndexBuild
from clb.domain import indexing as indexing_domain

router = APIRouter(prefix="/api/v1")


def _build_state(row: IndexBuild) -> str:
    if row.ok is None:
        return "running"
    return "succeeded" if row.ok else "failed"


def _build_response(row: IndexBuild) -> IndexBuildResponse:
    return IndexBuildResponse(
        id=row.id,
        target=row.target,
        is_current=row.is_current,
        scope=row.scope,
        collection=row.collection,
        embed_model=row.embed_model,
        embed_version=row.embed_version,
        embedding_dim=row.embedding_dim,
        config_hash=row.config_hash,
        started_at=row.started_at,
        finished_at=row.finished_at,
        docs=row.docs,
        ok=row.ok,
        note=row.note,
        state=_build_state(row),
    )


@router.get(
    "/index-builds",
    response_model=IndexBuildListResponse,
    operation_id="API-601_list_index_builds",
)
def list_index_builds(
    request: Request,
    scope: Literal["full", "incremental", "paper"] | None = None,
    ok: bool | None = None,
    is_current: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> IndexBuildListResponse:
    offset = decode_cursor(cursor)
    with request.app.state.session_factory() as session:
        stmt = select(IndexBuild)
        if scope is not None:
            stmt = stmt.where(IndexBuild.scope == scope)
        if ok is not None:
            stmt = stmt.where(IndexBuild.ok == ok)
        if is_current is not None:
            stmt = stmt.where(IndexBuild.is_current == is_current)
        stmt = stmt.order_by(IndexBuild.started_at.desc(), IndexBuild.id.desc())
        rows = session.scalars(stmt.offset(offset).limit(limit + 1)).all()
        items = [_build_response(row) for row in rows[:limit]]
        next_cursor = encode_cursor(offset + limit) if len(rows) > limit else None
        return IndexBuildListResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/index-builds/current",
    response_model=IndexBuildResponse,
    operation_id="API-602_get_current_index_build",
)
def get_current_index_build(request: Request) -> IndexBuildResponse:
    with request.app.state.session_factory() as session:
        row = session.scalars(
            select(IndexBuild)
            .where(
                IndexBuild.target == indexing_domain.INDEX_TARGET, IndexBuild.is_current.is_(True)
            )
            .limit(1)
        ).first()
        if row is None:
            raise not_found("no current index build")
        return _build_response(row)


@router.post(
    "/index-builds",
    status_code=202,
    response_model=IndexBuildCreateResponse,
    operation_id="API-603_create_index_build",
)
def create_index_build(
    body: IndexBuildCreateRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> IndexBuildCreateResponse:
    settings = request.app.state.settings
    session_factory = request.app.state.session_factory
    build_id = indexing_domain.create_index_build(
        session_factory,
        settings,
        scope=body.scope,
        paper_id=body.paper_id,
    )
    background_tasks.add_task(
        indexing_domain.run_index_build,
        session_factory,
        settings,
        build_id,
        request.app.state.embedder,
    )
    return IndexBuildCreateResponse(index_build_id=build_id)


@router.get(
    "/index-builds/{build_id}",
    response_model=IndexBuildResponse,
    operation_id="API-604_get_index_build",
)
def get_index_build(build_id: str, request: Request) -> IndexBuildResponse:
    with request.app.state.session_factory() as session:
        row = session.get(IndexBuild, build_id)
        if row is None:
            raise not_found("index build not found", details={"build_id": build_id})
        return _build_response(row)
