"""入库接口：文件优先上传、投递查询与列表。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, File, Form, Query, Request, Response, UploadFile
from sqlalchemy import and_, or_, select

from clb.api.schemas import IntakeFileResponse, IntakeListResponse, IntakeResponse
from clb.core.pagination import decode_cursor, encode_cursor
from clb.db.models import Intake
from clb.domain.intake import (
    COMPLETED_INTAKE_DECISIONS,
    FAILED_INTAKE_DECISIONS,
    create_file_intake,
    derive_intake_state,
    get_intake,
    run_intake_processing,
)

router = APIRouter(prefix="/api/v1")

IntakeChannel = Literal["by_doi", "by_link", "by_file", "by_subscription"]
IntakeState = Literal["processing", "completed", "needs_review", "failed"]
IntakeDecision = Literal[
    "create_paper",
    "create_version",
    "attach_file",
    "duplicate",
    "needs_review",
    "incomplete_metadata",
    "failed",
]
IntakeDoiStatus = Literal["pending", "found", "not_found", "failed"]


def _intake_response(row: Intake) -> IntakeResponse:
    """构造带派生 state 的接口对象。"""
    return IntakeResponse.model_validate(row).model_copy(update={"state": derive_intake_state(row)})


def _stage_file_intake(
    request: Request,
    background_tasks: BackgroundTasks,
    *,
    file: UploadFile,
    actor: str,
    role: str | None,
) -> tuple[str, str, IntakeResponse]:
    """接收文件投递、写好响应快照并排入后台处理。"""
    settings = request.app.state.settings
    try:
        intake_id, file_sha256 = create_file_intake(
            request.app.state.session_factory,
            settings,
            stream=file.file,
            filename=file.filename,
            actor=actor,
            role=role,
        )
    finally:
        file.file.close()

    # 响应在后台任务运行前构造，客户端先拿到 state=processing 的收件快照。
    with request.app.state.session_factory() as session:
        payload = _intake_response(get_intake(session, intake_id))

    background_tasks.add_task(
        run_intake_processing,
        request.app.state.session_factory,
        settings,
        intake_id,
        request.app.state.extractor,
        request.app.state.llm,
        request.app.state.metadata_reader,
        request.app.state.external_metadata_resolver,
    )
    return intake_id, file_sha256, payload


@router.post(
    "/intake/file",
    status_code=202,
    response_model=IntakeFileResponse,
    operation_id="API-103_intake_file",
    deprecated=True,
)
def intake_file(
    request: Request,
    background_tasks: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    actor: Annotated[str, Form()],
    role: Annotated[str | None, Form()] = None,
) -> IntakeFileResponse:
    """兼容旧客户端：MVP 原上传入口，返回旧的 intake_id + file_sha256。"""
    intake_id, file_sha256, _ = _stage_file_intake(
        request,
        background_tasks,
        file=file,
        actor=actor,
        role=role,
    )
    return IntakeFileResponse(intake_id=intake_id, file_sha256=file_sha256)


@router.post(
    "/intakes/file",
    status_code=202,
    response_model=IntakeResponse,
    operation_id="API-108_intake_file",
)
def intake_file_v2(
    request: Request,
    background_tasks: BackgroundTasks,
    response: Response,
    file: Annotated[UploadFile, File()],
    actor: Annotated[str, Form()],
    role: Annotated[str | None, Form()] = None,
) -> IntakeResponse:
    """统一文件上传入口：校验并暂存原件后才写 intake，再返回轮询地址。"""
    intake_id, _, payload = _stage_file_intake(
        request,
        background_tasks,
        file=file,
        actor=actor,
        role=role,
    )
    response.headers["Location"] = f"/api/v1/intakes/{intake_id}"
    return payload


@router.get(
    "/intakes",
    response_model=IntakeListResponse,
    operation_id="API-105_list_intakes",
)
def list_intakes(
    request: Request,
    channel: IntakeChannel | None = None,
    state: IntakeState | None = None,
    decision: IntakeDecision | None = None,
    doi_status: IntakeDoiStatus | None = None,
    paper_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> IntakeListResponse:
    """按渠道、派生状态、结论等过滤投递记录，按最新在前分页。"""
    offset = decode_cursor(cursor)
    with request.app.state.session_factory() as session:
        stmt = select(Intake)
        if channel is not None:
            stmt = stmt.where(Intake.channel == channel)
        if state == "completed":
            stmt = stmt.where(Intake.decision.in_(COMPLETED_INTAKE_DECISIONS))
        elif state == "needs_review":
            stmt = stmt.where(Intake.decision == "needs_review")
        elif state == "failed":
            stmt = stmt.where(
                or_(
                    Intake.decision.in_(FAILED_INTAKE_DECISIONS),
                    Intake.doi_status == "failed",
                )
            )
        elif state == "processing":
            stmt = stmt.where(and_(Intake.decision.is_(None), Intake.doi_status != "failed"))
        if decision is not None:
            stmt = stmt.where(Intake.decision == decision)
        if doi_status is not None:
            stmt = stmt.where(Intake.doi_status == doi_status)
        if paper_id is not None:
            stmt = stmt.where(Intake.paper_id == paper_id)
        stmt = stmt.order_by(Intake.at.desc(), Intake.id.desc())
        rows = session.scalars(stmt.offset(offset).limit(limit + 1)).all()
        items = [_intake_response(row) for row in rows[:limit]]
        next_cursor = encode_cursor(offset + limit) if len(rows) > limit else None
        return IntakeListResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/intakes/{intake_id}",
    response_model=IntakeResponse,
    operation_id="API-104_get_intake",
)
def read_intake(intake_id: str, request: Request) -> IntakeResponse:
    """查询一次投递，返回底层原始状态字段和派生 state。"""
    with request.app.state.session_factory() as session:
        return _intake_response(get_intake(session, intake_id))
