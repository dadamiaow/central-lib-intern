"""带引用问答领域服务（表 chat_log）。

流程：读取当前索引构建 → 检索命中 → 调 LLM 生成严格 JSON 答案与 chunk_id 引用
→ 服务端校验引用只落在本次命中集合内 → 写 chat_log。同步失败按约定写
chat_log（answer=NULL），不进入 failures 自动重试队列。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from ulid import ULID

from clb.adapters.embeddings import Embedder
from clb.adapters.llm import LLMClient, LLMError, LLMResponseFormatError
from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.errors import AppError, invalid_argument
from clb.core.ids import new_id
from clb.db.models import ChatLog
from clb.db.vector import IndexNotAvailableError
from clb.domain import retrieval
from clb.domain.qa_schema import QaOutput
from clb.prompts.qa_v1 import build_qa_prompt

SessionFactory = sessionmaker[Session]

NO_HIT_ANSWER = "未检索到可用卡片内容"


@dataclass(frozen=True)
class QaCitation:
    chunk_id: str
    card_id: str
    paper_id: str
    block_id: str
    anchor_ids: tuple[str, ...]


@dataclass(frozen=True)
class QaResult:
    chat_log_id: str
    session_id: str
    answer: str
    citations: list[QaCitation]
    index_build_id: str
    model: str | None
    retrieval: dict[str, Any]


def _retrieval_snapshot(
    filters: retrieval.RetrievalFilters,
    hits: list[retrieval.SearchHit],
) -> dict[str, Any]:
    return {
        "filters": filters.snapshot(),
        "hits": [
            {"chunk_id": hit.chunk_id, "card_id": hit.card_id, "score": hit.score} for hit in hits
        ],
    }


def _write_chat_log(
    session_factory: SessionFactory,
    *,
    session_id: str,
    question: str,
    answer: str | None,
    retrieval_snapshot: dict[str, Any],
    index_build_id: str,
    model: str | None,
) -> str:
    chat_log_id = new_id()
    with session_factory() as session:
        session.add(
            ChatLog(
                id=chat_log_id,
                session_id=session_id,
                question=question,
                answer=answer,
                retrieval=retrieval_snapshot,
                index_build_id=index_build_id,
                model=model,
                at=now_utc(),
            )
        )
        session.commit()
    return chat_log_id


def _upstream_error(message: str, *, retryable: bool, details: Any = None) -> AppError:
    return AppError(502, "UPSTREAM_FAILED", message, details=details, retryable=retryable)


def _resolve_session_id(session_id: str | None) -> str:
    """校验并规范化会话 ID：不传时生成新 ULID，传入时必须是合法 ULID。"""
    if session_id is None:
        return new_id()
    text = session_id.strip()
    if not text:
        raise invalid_argument("session_id must not be empty")
    try:
        return str(ULID.from_str(text))
    except (TypeError, ValueError) as exc:
        raise invalid_argument("session_id must be a valid 26-character ULID") from exc


def _log_failed_answer(
    session_factory: SessionFactory,
    *,
    session_id: str,
    question: str,
    snapshot: dict[str, Any],
    index_build_id: str,
    model: str | None,
) -> None:
    _write_chat_log(
        session_factory,
        session_id=session_id,
        question=question,
        answer=None,
        retrieval_snapshot=snapshot,
        index_build_id=index_build_id,
        model=model,
    )


def answer_question(
    session_factory: SessionFactory,
    settings: Settings,
    embedder: Embedder,
    llm: LLMClient,
    *,
    question: str,
    session_id: str | None,
    filters: retrieval.RetrievalFilters,
    top_k: int,
) -> QaResult:
    """回答一个问题并写 chat_log；没有当前索引时抛 IndexNotAvailableError。"""
    question_text = question.strip()
    if not question_text:
        raise invalid_argument("question must not be empty")
    session_text = _resolve_session_id(session_id)

    build = retrieval.require_current_build(session_factory, settings)
    model_name = settings.models.card.name

    try:
        search_result = retrieval.search_index(
            session_factory,
            settings,
            embedder,
            build=build,
            query=question_text,
            filters=filters,
            top_k=top_k,
        )
    except IndexNotAvailableError:
        raise
    except retrieval.QueryEmbeddingError as exc:
        _log_failed_answer(
            session_factory,
            session_id=session_text,
            question=question_text,
            snapshot=_retrieval_snapshot(filters, []),
            index_build_id=build.id,
            model=None,
        )
        raise _upstream_error(
            f"query embedding failed: {exc}",
            retryable=True,
        ) from exc

    snapshot = _retrieval_snapshot(filters, search_result.hits)
    if not search_result.hits:
        chat_log_id = _write_chat_log(
            session_factory,
            session_id=session_text,
            question=question_text,
            answer=NO_HIT_ANSWER,
            retrieval_snapshot=snapshot,
            index_build_id=build.id,
            model=None,
        )
        return QaResult(
            chat_log_id=chat_log_id,
            session_id=session_text,
            answer=NO_HIT_ANSWER,
            citations=[],
            index_build_id=build.id,
            model=None,
            retrieval=snapshot,
        )

    prompt = build_qa_prompt(question_text, search_result.hits)
    try:
        raw = llm.answer_question(system=prompt.system, user=prompt.user)
        output = QaOutput.model_validate(raw)
    except LLMResponseFormatError as exc:
        _log_failed_answer(
            session_factory,
            session_id=session_text,
            question=question_text,
            snapshot=snapshot,
            index_build_id=build.id,
            model=model_name,
        )
        raise _upstream_error(
            "LLM answer output is not valid JSON",
            retryable=False,
            details={"error_type": type(exc).__name__},
        ) from exc
    except LLMError as exc:
        _log_failed_answer(
            session_factory,
            session_id=session_text,
            question=question_text,
            snapshot=snapshot,
            index_build_id=build.id,
            model=model_name,
        )
        raise _upstream_error(
            f"LLM answer failed: {type(exc).__name__}",
            retryable=True,
        ) from exc
    except ValidationError as exc:
        _log_failed_answer(
            session_factory,
            session_id=session_text,
            question=question_text,
            snapshot=snapshot,
            index_build_id=build.id,
            model=model_name,
        )
        raise _upstream_error(
            "LLM answer output does not match the required JSON contract",
            retryable=False,
            details={"error_type": type(exc).__name__},
        ) from exc
    except Exception as exc:
        _log_failed_answer(
            session_factory,
            session_id=session_text,
            question=question_text,
            snapshot=snapshot,
            index_build_id=build.id,
            model=model_name,
        )
        raise _upstream_error(
            f"LLM answer failed: {type(exc).__name__}",
            retryable=True,
        ) from exc

    hit_by_chunk = {hit.chunk_id: hit for hit in search_result.hits}
    unknown_chunk_ids = [chunk_id for chunk_id in output.citations if chunk_id not in hit_by_chunk]
    if unknown_chunk_ids:
        _log_failed_answer(
            session_factory,
            session_id=session_text,
            question=question_text,
            snapshot=snapshot,
            index_build_id=build.id,
            model=model_name,
        )
        raise _upstream_error(
            "answer cites chunk_id outside the retrieval hits",
            retryable=False,
            details={"unknown_chunk_ids": unknown_chunk_ids[:10]},
        )

    citations = [
        QaCitation(
            chunk_id=hit.chunk_id,
            card_id=hit.card_id,
            paper_id=hit.paper_id,
            block_id=hit.block_id,
            anchor_ids=tuple(anchor.anchor_id for anchor in hit.anchors),
        )
        for hit in (hit_by_chunk[chunk_id] for chunk_id in output.citations)
    ]
    chat_log_id = _write_chat_log(
        session_factory,
        session_id=session_text,
        question=question_text,
        answer=output.answer,
        retrieval_snapshot=snapshot,
        index_build_id=build.id,
        model=model_name,
    )
    return QaResult(
        chat_log_id=chat_log_id,
        session_id=session_text,
        answer=output.answer,
        citations=citations,
        index_build_id=build.id,
        model=model_name,
        retrieval=snapshot,
    )
