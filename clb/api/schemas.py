"""HTTP 请求/响应 DTO；不直接泄露 ORM 对象。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class IntakeFileResponse(BaseModel):
    intake_id: str
    file_sha256: str


class IntakeResponse(BaseModel):
    """API-104 返回的 Intake 对象（不返回 raw_metadata_* 原始响应）。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    channel: str
    actor: str
    input_value: str
    at: str
    file_sha256: str | None
    doi: str | None
    doi_status: str
    doi_source: str | None
    metadata_json: dict[str, Any] | None
    metadata_status: str | None
    metadata_conflict: dict[str, Any] | None
    decision: str | None
    dedup_by: str | None
    paper_id: str | None
