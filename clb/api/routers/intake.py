"""入库接口：API-103 上传文件、API-104 查询投递。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, File, Form, Request, UploadFile

from clb.api.schemas import IntakeFileResponse, IntakeResponse
from clb.config import Settings
from clb.domain.intake import create_file_intake, get_intake, run_intake_processing

router = APIRouter(prefix="/api/v1")


@router.post(
    "/intake/file",
    status_code=202,
    response_model=IntakeFileResponse,
    operation_id="API-103_intake_file",
)
def intake_file(
    request: Request,
    background_tasks: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    actor: Annotated[str, Form()],
    role: Annotated[str | None, Form()] = None,
) -> IntakeFileResponse:
    settings: Settings = request.app.state.settings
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

    background_tasks.add_task(
        run_intake_processing,
        request.app.state.session_factory,
        settings,
        intake_id,
        request.app.state.extractor,
        request.app.state.llm,
    )
    return IntakeFileResponse(intake_id=intake_id, file_sha256=file_sha256)


@router.get(
    "/intakes/{intake_id}",
    response_model=IntakeResponse,
    operation_id="API-104_get_intake",
)
def read_intake(intake_id: str, request: Request) -> IntakeResponse:
    with request.app.state.session_factory() as session:
        row = get_intake(session, intake_id)
        return IntakeResponse.model_validate(row)
