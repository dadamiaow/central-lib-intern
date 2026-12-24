"""运维接口：API-901/902 失败查询、API-903 人工重试。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request
from sqlalchemy import and_, not_, select

from clb.api.schemas import FailureListResponse, FailureResponse
from clb.core.errors import AppError, not_found
from clb.core.pagination import decode_cursor, encode_cursor
from clb.db.models import Failure
from clb.domain.retries import (
    execute_retry,
    mark_manual_retry,
    release_retry,
    try_claim_retry,
)

router = APIRouter(prefix="/api/v1")


@router.get(
    "/failures",
    response_model=FailureListResponse,
    operation_id="API-901_list_failures",
)
def list_failures(
    request: Request,
    module: str | None = None,
    resolved: bool | None = None,
    pending_manual: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> FailureListResponse:
    settings = request.app.state.settings
    offset = decode_cursor(cursor)
    with request.app.state.session_factory() as session:
        stmt = select(Failure)
        if module is not None:
            stmt = stmt.where(Failure.module == module)
        if resolved is not None:
            stmt = stmt.where(
                Failure.resolved_at.is_not(None) if resolved else Failure.resolved_at.is_(None)
            )
        if pending_manual is not None:
            pending = and_(
                Failure.attempts >= settings.failure.max_auto_attempts,
                Failure.resolved_at.is_(None),
            )
            stmt = stmt.where(pending if pending_manual else not_(pending))
        stmt = stmt.order_by(Failure.first_seen_at.desc(), Failure.id.desc())
        rows = session.scalars(stmt.offset(offset).limit(limit + 1)).all()
        items = [FailureResponse.model_validate(row) for row in rows[:limit]]
        next_cursor = encode_cursor(offset + limit) if len(rows) > limit else None
        return FailureListResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/failures/{failure_id}",
    response_model=FailureResponse,
    operation_id="API-902_get_failure",
)
def get_failure(failure_id: str, request: Request) -> FailureResponse:
    with request.app.state.session_factory() as session:
        row = session.get(Failure, failure_id)
        if row is None:
            raise not_found("failure not found", details={"failure_id": failure_id})
        return FailureResponse.model_validate(row)


@router.post(
    "/failures/{failure_id}/retry",
    status_code=202,
    response_model=FailureResponse,
    operation_id="API-903_retry_failure",
)
def retry_failure(
    failure_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
) -> FailureResponse:
    settings = request.app.state.settings
    session_factory = request.app.state.session_factory
    with session_factory() as session:
        failure = session.get(Failure, failure_id)
        if failure is None:
            raise not_found("failure not found", details={"failure_id": failure_id})
        if failure.resolved_at is not None:
            raise AppError(409, "INVALID_STATE", "failure is already resolved")
    if not try_claim_retry(failure_id):
        raise AppError(409, "CONFLICT", "failure retry is already running")
    try:
        with session_factory() as session:
            failure = session.get(Failure, failure_id)
            if failure is None:
                raise not_found("failure not found", details={"failure_id": failure_id})
            mark_manual_retry(session, failure)
            session.commit()
            response = FailureResponse.model_validate(failure)
    except BaseException:
        release_retry(failure_id)
        raise
    background_tasks.add_task(
        execute_retry,
        session_factory,
        settings,
        failure_id,
        request.app.state.extractor,
        request.app.state.llm,
        request.app.state.embedder,
        request.app.state.metadata_reader,
        request.app.state.external_metadata_resolver,
    )
    return response
