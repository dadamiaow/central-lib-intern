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


class AnchorResponse(BaseModel):
    """Anchor 对象：字段与 anchors 表一致。"""

    model_config = ConfigDict(from_attributes=True)

    anchor_id: str
    card_id: str
    block_id: str
    kind: str
    value: float | None
    unit: str | None
    source_file_id: str
    source_page: int
    source_rect: list[float] | None
    quote: str
    state: str


class CardSummary(BaseModel):
    card_id: str
    paper_id: str
    lang: str
    version: int
    status: str
    title: str | None
    tldr: str | None
    source_extraction_id: str
    created_at: str
    review_status: str
    indexable: bool


class CardDetail(CardSummary):
    body_json: dict[str, Any] | None
    anchors: list[AnchorResponse]


class CardListResponse(BaseModel):
    items: list[CardSummary]
    next_cursor: str | None = None


class CheckResponse(BaseModel):
    """Check 对象：字段与 checks 表一致。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    anchor_id: str
    card_text: str
    source_text: str
    model: str | None
    verdict: str
    source: str
    reason: str | None
    at: str


class CheckListResponse(BaseModel):
    items: list[CheckResponse]
    next_cursor: str | None = None


class FailureResponse(BaseModel):
    """Failure 对象：字段与 failures 表一致。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    module: str
    ref_id: str
    error: str
    first_seen_at: str
    attempts: int
    next_retry_at: str | None
    resolved_at: str | None


class FailureListResponse(BaseModel):
    items: list[FailureResponse]
    next_cursor: str | None = None
