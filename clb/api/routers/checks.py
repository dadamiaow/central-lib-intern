"""校验读取接口：API-401 校验历史列表、API-402 单条校验。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from clb.api.schemas import CheckListResponse, CheckResponse
from clb.core.errors import not_found
from clb.core.pagination import decode_cursor, encode_cursor
from clb.db.models import Anchor, Card, Check

router = APIRouter(prefix="/api/v1")


@router.get(
    "/checks",
    response_model=CheckListResponse,
    operation_id="API-401_list_checks",
)
def list_checks(
    request: Request,
    paper_id: str | None = None,
    card_id: str | None = None,
    anchor_id: str | None = None,
    verdict: Literal["pass", "fail", "uncertain"] | None = None,
    source: Literal["llm", "human"] | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> CheckListResponse:
    offset = decode_cursor(cursor)
    with request.app.state.session_factory() as session:
        stmt = (
            select(Check)
            .join(Anchor, Check.anchor_id == Anchor.anchor_id)
            .join(Card, Anchor.card_id == Card.card_id)
        )
        if paper_id is not None:
            stmt = stmt.where(Card.paper_id == paper_id)
        if card_id is not None:
            stmt = stmt.where(Anchor.card_id == card_id)
        if anchor_id is not None:
            stmt = stmt.where(Check.anchor_id == anchor_id)
        if verdict is not None:
            stmt = stmt.where(Check.verdict == verdict)
        if source is not None:
            stmt = stmt.where(Check.source == source)
        stmt = stmt.order_by(Check.at.desc(), Check.id.desc())
        rows = session.scalars(stmt.offset(offset).limit(limit + 1)).all()
        items = [CheckResponse.model_validate(row) for row in rows[:limit]]
        next_cursor = encode_cursor(offset + limit) if len(rows) > limit else None
        return CheckListResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/checks/{check_id}",
    response_model=CheckResponse,
    operation_id="API-402_get_check",
)
def get_check(check_id: str, request: Request) -> CheckResponse:
    with request.app.state.session_factory() as session:
        row = session.get(Check, check_id)
        if row is None:
            raise not_found("check not found", details={"check_id": check_id})
        return CheckResponse.model_validate(row)
