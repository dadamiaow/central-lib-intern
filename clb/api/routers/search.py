"""检索与带引用问答接口：API-703 检索、API-704 问答、API-705 问答记录。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from clb.api.schemas import (
    AnchorResponse,
    ChatLogListResponse,
    ChatLogResponse,
    QaCitationResponse,
    QaRequest,
    QaResponse,
    RetrievalSnapshot,
    SearchFiltersRequest,
    SearchHitResponse,
    SearchRequest,
    SearchResponse,
)
from clb.config import Settings
from clb.core.errors import AppError, invalid_argument
from clb.core.pagination import decode_cursor, encode_cursor
from clb.db.models import ChatLog
from clb.db.vector import IndexNotAvailableError
from clb.domain import qa as qa_domain
from clb.domain import retrieval

router = APIRouter(prefix="/api/v1")


def _filters(value: SearchFiltersRequest) -> retrieval.RetrievalFilters:
    return retrieval.RetrievalFilters(
        project_id=value.project_id,
        tags=tuple(value.tags),
        stage=value.stage,
    )


def _top_k(settings: Settings, value: int | None) -> int:
    resolved = settings.search.top_k_default if value is None else value
    if resolved < 1 or resolved > settings.search.top_k_max:
        raise invalid_argument(f"top_k must be between 1 and {settings.search.top_k_max}")
    return resolved


def _hit_response(hit: retrieval.SearchHit) -> SearchHitResponse:
    return SearchHitResponse(
        chunk_id=hit.chunk_id,
        card_id=hit.card_id,
        paper_id=hit.paper_id,
        lang=hit.lang,
        block_id=hit.block_id,
        score=hit.score,
        text=hit.text,
        review_status=hit.review_status,
        anchors=[
            AnchorResponse(
                anchor_id=anchor.anchor_id,
                card_id=hit.card_id,
                block_id=hit.block_id,
                kind=anchor.kind,
                value=anchor.value,
                unit=anchor.unit,
                source_file_id=anchor.source_file_id,
                source_page=anchor.source_page,
                source_rect=anchor.source_rect,
                quote=anchor.quote,
                state=anchor.state,
            )
            for anchor in hit.anchors
        ],
    )


@router.post(
    "/search",
    response_model=SearchResponse,
    operation_id="API-703_search",
)
def search(body: SearchRequest, request: Request) -> SearchResponse:
    query = body.query.strip()
    if not query:
        raise invalid_argument("query must not be empty")
    settings = request.app.state.settings
    top_k = _top_k(settings, body.top_k)
    filters = _filters(body.filters)
    session_factory = request.app.state.session_factory
    embedder = request.app.state.embedder
    try:
        build = retrieval.require_current_build(session_factory, settings)
        result = retrieval.search_index(
            session_factory,
            settings,
            embedder,
            build=build,
            query=query,
            filters=filters,
            top_k=top_k,
        )
    except IndexNotAvailableError as exc:
        raise AppError(409, "INDEX_NOT_AVAILABLE", str(exc)) from exc
    except retrieval.QueryEmbeddingError as exc:
        raise AppError(502, "UPSTREAM_FAILED", str(exc), retryable=True) from exc
    return SearchResponse(
        index_build_id=result.index_build_id,
        hits=[_hit_response(hit) for hit in result.hits],
    )


@router.post(
    "/qa",
    response_model=QaResponse,
    operation_id="API-704_qa",
)
def qa(body: QaRequest, request: Request) -> QaResponse:
    question = body.question.strip()
    if not question:
        raise invalid_argument("question must not be empty")
    settings = request.app.state.settings
    top_k = _top_k(settings, body.top_k)
    filters = _filters(body.filters)
    try:
        result = qa_domain.answer_question(
            request.app.state.session_factory,
            settings,
            request.app.state.embedder,
            request.app.state.llm,
            question=question,
            session_id=body.session_id,
            filters=filters,
            top_k=top_k,
        )
    except IndexNotAvailableError as exc:
        raise AppError(409, "INDEX_NOT_AVAILABLE", str(exc)) from exc
    return QaResponse(
        chat_log_id=result.chat_log_id,
        session_id=result.session_id,
        answer=result.answer,
        citations=[
            QaCitationResponse(
                chunk_id=citation.chunk_id,
                card_id=citation.card_id,
                paper_id=citation.paper_id,
                block_id=citation.block_id,
                anchor_ids=list(citation.anchor_ids),
            )
            for citation in result.citations
        ],
        index_build_id=result.index_build_id,
        model=result.model,
        retrieval=RetrievalSnapshot.model_validate(result.retrieval),
    )


@router.get(
    "/chat-logs",
    response_model=ChatLogListResponse,
    operation_id="API-705_list_chat_logs",
)
def list_chat_logs(
    request: Request,
    session_id: Annotated[list[str] | None, Query()] = None,
    index_build_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> ChatLogListResponse:
    offset = decode_cursor(cursor)
    with request.app.state.session_factory() as session:
        stmt = select(ChatLog)
        if session_id is not None:
            stmt = stmt.where(ChatLog.session_id.in_(session_id))
        if index_build_id is not None:
            stmt = stmt.where(ChatLog.index_build_id == index_build_id)
        stmt = stmt.order_by(ChatLog.at.desc(), ChatLog.id.desc())
        rows = session.scalars(stmt.offset(offset).limit(limit + 1)).all()
        items = [ChatLogResponse.model_validate(row) for row in rows[:limit]]
        next_cursor = encode_cursor(offset + limit) if len(rows) > limit else None
        return ChatLogListResponse(items=items, next_cursor=next_cursor)
