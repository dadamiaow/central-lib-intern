"""卡片读取接口：API-303 某篇卡片列表、API-304 卡片详情与锚点。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from clb.api.schemas import AnchorResponse, CardDetail, CardListResponse, CardSummary
from clb.core.errors import not_found
from clb.db.models import Anchor, Card, Paper
from clb.domain.cards import compute_indexable, compute_review_status

router = APIRouter(prefix="/api/v1")


def _ordered_anchors(card: Card, anchors: list[Anchor]) -> list[Anchor]:
    """按 body_json 中 refs 的出现顺序排列锚点，未引用的按 anchor_id 排在后面。"""
    order: dict[str, int] = {}
    body_json = card.body_json
    if isinstance(body_json, dict):
        sections = body_json.get("sections")
        if isinstance(sections, list):
            position = 0
            for section in sections:
                if not isinstance(section, dict):
                    continue
                blocks = section.get("blocks")
                if not isinstance(blocks, list):
                    continue
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    refs = block.get("refs")
                    if not isinstance(refs, list):
                        continue
                    for ref in refs:
                        if isinstance(ref, str) and ref not in order:
                            order[ref] = position
                            position += 1
    return sorted(anchors, key=lambda item: (order.get(item.anchor_id, len(order)), item.anchor_id))


def _card_summary(session: Session, card: Card) -> CardSummary:
    return CardSummary(
        card_id=card.card_id,
        paper_id=card.paper_id,
        lang=card.lang,
        version=card.version,
        status=card.status,
        title=card.title,
        tldr=card.tldr,
        source_extraction_id=card.source_extraction_id,
        created_at=card.created_at,
        review_status=compute_review_status(session, card.card_id),
        indexable=compute_indexable(session, card),
    )


@router.get(
    "/papers/{paper_id}/cards",
    response_model=CardListResponse,
    operation_id="API-303_list_paper_cards",
)
def list_paper_cards(paper_id: str, request: Request) -> CardListResponse:
    with request.app.state.session_factory() as session:
        paper = session.get(Paper, paper_id)
        if paper is None:
            raise not_found("paper not found", details={"paper_id": paper_id})
        cards = session.scalars(
            select(Card)
            .where(Card.paper_id == paper_id)
            .order_by(Card.lang.desc(), Card.version.desc())
        ).all()
        items = [_card_summary(session, card) for card in cards]
        return CardListResponse(items=items, next_cursor=None)


@router.get(
    "/cards/{card_id}",
    response_model=CardDetail,
    operation_id="API-304_get_card",
)
def get_card(card_id: str, request: Request) -> CardDetail:
    with request.app.state.session_factory() as session:
        card = session.get(Card, card_id)
        if card is None:
            raise not_found("card not found", details={"card_id": card_id})
        anchors = session.scalars(select(Anchor).where(Anchor.card_id == card_id)).all()
        ordered = _ordered_anchors(card, list(anchors))
        summary = _card_summary(session, card)
        return CardDetail(
            **summary.model_dump(),
            body_json=card.body_json,
            anchors=[AnchorResponse.model_validate(anchor) for anchor in ordered],
        )
