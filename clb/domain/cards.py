"""卡片生成与读取服务（表 cards / anchors）。

流程：先写 cards(status=generating) 并提交，再在无数据库事务状态下调 LLM；
模型输出经 Pydantic 契约校验与锚点定位后，用一个短事务写入 anchors、
body_json、卡片状态并推进 papers.stage='carded'。任何失败都写 failures。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.llm import LLMClient
from clb.adapters.storage import sha256_file
from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import Anchor, Card, Extraction, File, Paper, Review
from clb.domain import checks as checks_domain
from clb.domain import failures as failures_domain
from clb.domain import papers as papers_domain
from clb.domain.anchors import build_card_body_and_anchors
from clb.domain.card_schema import CardOutput
from clb.prompts.card_v1 import build_card_prompt

SessionFactory = sessionmaker[Session]

CARD_LANG = "zh"
MAX_ERROR_LENGTH = 2048


class CardValidationError(ValueError):
    """卡片输出不符合结构契约或标签规则。"""


@dataclass(frozen=True)
class _CardContext:
    paper_id: str
    extraction_id: str
    source_file_id: str
    text_path: str | None
    text_sha256: str | None
    layout_path: str | None


@dataclass(frozen=True)
class _LatestCard:
    card_id: str
    version: int
    status: str
    source_extraction_id: str
    source_hash: str | None


def _normalize_tag(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _format_validation_error(exc: ValidationError) -> str:
    """只保留字段路径与错误原因，避免把模型输出的原文带进 failures。"""
    parts: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        parts.append(f"{loc}: {message}" if loc else message)
    return ("CardSchemaError: " + "; ".join(parts))[:MAX_ERROR_LENGTH]


def _validate_and_prepare_output(
    raw: Any,
    configured_domains: list[str],
) -> tuple[CardOutput, list[str]]:
    try:
        output = CardOutput.model_validate(raw)
    except ValidationError as exc:
        raise CardValidationError(_format_validation_error(exc)) from exc

    free_tags: list[str] = []
    for raw_tag in output.tags:
        tag = _normalize_tag(raw_tag)
        if tag and tag not in free_tags:
            free_tags.append(tag)
    if not 3 <= len(free_tags) <= 5:
        raise CardValidationError(
            "CardSchemaError: tags must contain 3 to 5 distinct non-empty items"
        )

    allowed_domains = {
        _normalize_tag(domain): domain
        for domain in configured_domains
        if isinstance(domain, str) and domain.strip()
    }
    domain_tags: list[str] = []
    for raw_tag in output.domain_tags:
        normalized = _normalize_tag(raw_tag)
        if normalized not in allowed_domains:
            raise CardValidationError(
                f"CardSchemaError: domain_tags contains unknown domain: {raw_tag}"
            )
        value = allowed_domains[normalized]
        if value not in domain_tags:
            domain_tags.append(value)

    merged: list[str] = []
    for tag in [*free_tags, *domain_tags]:
        if tag not in merged:
            merged.append(tag)
    return output, merged


def _load_layout(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"layout file is missing: {path}")
    try:
        layout = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"layout.json is unreadable or invalid JSON: {exc}") from exc
    if not isinstance(layout, dict) or not isinstance(layout.get("blocks"), list):
        raise ValueError("layout.json must contain a blocks list")  # noqa: TRY004
    return layout


def _load_context_and_latest(
    session_factory: SessionFactory,
    paper_id: str,
) -> tuple[_CardContext | None, _LatestCard | None, int]:
    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        if paper is None or paper.retracted_at is not None:
            return None, None, 0
        if not _is_current_version(session, paper):
            return None, None, 0
        extraction = session.scalars(
            select(Extraction)
            .where(
                Extraction.paper_id == paper_id,
                Extraction.status == "ok",
                Extraction.text_file_id.is_not(None),
            )
            .order_by(Extraction.at.desc(), Extraction.id.desc())
            .limit(1)
        ).first()
        if extraction is None or extraction.text_file_id is None:
            return None, None, 0
        text_file = session.get(File, extraction.text_file_id)
        layout_file = (
            session.get(File, extraction.layout_file_id)
            if extraction.layout_file_id is not None
            else None
        )
        latest = session.scalars(
            select(Card)
            .where(Card.paper_id == paper_id, Card.lang == CARD_LANG)
            .order_by(Card.version.desc())
            .limit(1)
        ).first()
        max_version = (
            session.scalar(
                select(func.max(Card.version)).where(
                    Card.paper_id == paper_id, Card.lang == CARD_LANG
                )
            )
            or 0
        )
        context = _CardContext(
            paper_id=paper_id,
            extraction_id=extraction.id,
            source_file_id=extraction.source_file_id,
            text_path=text_file.path if text_file is not None else None,
            text_sha256=text_file.sha256 if text_file is not None else None,
            layout_path=layout_file.path if layout_file is not None else None,
        )
        latest_info: _LatestCard | None = None
        if latest is not None:
            latest_info = _LatestCard(
                card_id=latest.card_id,
                version=latest.version,
                status=latest.status,
                source_extraction_id=latest.source_extraction_id,
                source_hash=latest.source_hash,
            )
        return context, latest_info, max_version


def _create_generating_card(
    session_factory: SessionFactory,
    settings: Settings,
    context: _CardContext,
    version: int,
    source_hash: str | None,
) -> str:
    card_id = new_id()
    with session_factory() as session:
        session.add(
            Card(
                card_id=card_id,
                paper_id=context.paper_id,
                source_extraction_id=context.extraction_id,
                lang=CARD_LANG,
                version=version,
                title=None,
                tldr=None,
                body_json=None,
                source_hash=source_hash,
                model=settings.models.card.name,
                status="generating",
                created_at=now_utc(),
            )
        )
        session.commit()
    return card_id


def _resolve_card_failures(session: Session, paper_id: str, current_card_id: str) -> None:
    """新卡片成功后，把本卡与同篇同语言旧卡（如失败的上一版）的失败标记为已解决。"""
    card_ids = set(
        session.scalars(
            select(Card.card_id).where(Card.paper_id == paper_id, Card.lang == CARD_LANG)
        ).all()
    )
    card_ids.add(current_card_id)
    for card_id in card_ids:
        failures_domain.resolve_failures(session, module="cards", ref_id=card_id)


def _persist_card_success(
    session_factory: SessionFactory,
    settings: Settings,
    card_id: str,
    context: _CardContext,
    output: CardOutput,
    merged_tags: list[str],
    body_json: dict[str, Any],
    anchors: list[Anchor],
) -> bool:
    with session_factory() as session:
        card = session.get(Card, card_id)
        if card is None or card.status != "generating":
            # 写入前复查：若已被判失败或替换，丢弃旧结果。
            return False
        for anchor in anchors:
            session.add(anchor)
        card.title = output.title
        card.tldr = output.tldr
        card.body_json = body_json
        card.model = settings.models.card.name
        card.status = "ok"

        old_ok_cards = session.scalars(
            select(Card).where(
                Card.paper_id == context.paper_id,
                Card.lang == CARD_LANG,
                Card.status == "ok",
                Card.card_id != card_id,
            )
        ).all()
        for old in old_ok_cards:
            old.status = "superseded"

        paper = session.get(Paper, context.paper_id)
        if paper is not None:
            papers_domain.fill_tags_if_empty(session, paper, merged_tags)
            papers_domain.advance_stage(session, paper, "carded")

        _resolve_card_failures(session, context.paper_id, card_id)
        session.commit()
        return True


def _fail_card(
    session_factory: SessionFactory,
    settings: Settings,
    card_id: str,
    error: str,
) -> None:
    with session_factory() as session:
        card = session.get(Card, card_id)
        if card is None or card.status != "generating":
            return
        card.status = "failed"
        failures_domain.record_failure(
            session,
            module="cards",
            ref_id=card_id,
            error=error,
            max_auto_attempts=settings.failure.max_auto_attempts,
            backoff_seconds=settings.failure.backoff_seconds,
        )
        session.commit()


def _record_paper_card_failure(
    session_factory: SessionFactory,
    settings: Settings,
    paper_id: str,
    error: str,
) -> None:
    """卡片行尚未创建就出错时的兜底记录（例如数据库读取异常）。"""
    with session_factory() as session:
        failures_domain.record_failure(
            session,
            module="cards",
            ref_id=paper_id,
            error=error,
            max_auto_attempts=settings.failure.max_auto_attempts,
            backoff_seconds=settings.failure.backoff_seconds,
        )
        session.commit()


def advance_paper(
    session_factory: SessionFactory,
    settings: Settings,
    paper_id: str,
    llm: LLMClient,
) -> None:
    """推进一篇文献的卡片步骤（目前只生成 zh 卡片，幂等重跑）。

    - 已存在与当前正文哈希一致的 ok 卡片：直接返回；
    - 最新卡片仍是 generating：视为仍在进行，跳过；
    - 否则新建一版 cards(generating)，调 LLM 校验并定位锚点后落库。
    """
    try:
        context, latest, max_version = _load_context_and_latest(session_factory, paper_id)
    except Exception as exc:  # noqa: BLE001 任务边界：写失败记录而不是抛给后台线程
        _record_paper_card_failure(
            session_factory,
            settings,
            paper_id,
            failures_domain.summarize_error(exc),
        )
        return
    if context is None:
        return
    if latest is not None and latest.status == "generating":
        return

    source_hash: str | None = None
    hash_error: Exception | None = None
    if context.text_path is None:
        hash_error = ValueError("text file record not found for current extraction")
    else:
        try:
            source_hash = sha256_file(Path(context.text_path))
        except Exception as exc:  # noqa: BLE001 文件不存在/不可读都要进入卡片失败流程
            hash_error = exc

    if (
        latest is not None
        and latest.status == "ok"
        and source_hash is not None
        and latest.source_extraction_id == context.extraction_id
        and latest.source_hash == source_hash
    ):
        # 卡片已完成；幂等重跑仍继续推进可能未完成的校验。
        checks_domain.advance_checks(session_factory, settings, latest.card_id, llm)
        return

    try:
        card_id = _create_generating_card(
            session_factory,
            settings,
            context,
            max_version + 1,
            source_hash,
        )
    except Exception as exc:  # noqa: BLE001 任务边界：写失败记录
        _record_paper_card_failure(
            session_factory,
            settings,
            paper_id,
            failures_domain.summarize_error(exc),
        )
        return

    card_ok = False
    try:
        if hash_error is not None:
            raise hash_error
        if source_hash is None:
            raise ValueError("source_hash unavailable")
        if context.text_sha256 is not None and source_hash != context.text_sha256:
            raise ValueError("text file sha256 does not match files.sha256")
        if context.layout_path is None:
            raise ValueError("extraction has no layout file")
        layout = _load_layout(Path(context.layout_path))
        prompt = build_card_prompt(layout, settings.domains, lang=CARD_LANG)
        raw = llm.generate_card(system=prompt.system, user=prompt.user)
        output, merged_tags = _validate_and_prepare_output(raw, settings.domains)
        body_json, anchors = build_card_body_and_anchors(
            card_id=card_id,
            source_file_id=context.source_file_id,
            layout=layout,
            sections=output.sections,
        )
        card_ok = _persist_card_success(
            session_factory,
            settings,
            card_id,
            context,
            output,
            merged_tags,
            body_json,
            anchors,
        )
    except ValidationError as exc:
        _fail_card(session_factory, settings, card_id, _format_validation_error(exc))
    except Exception as exc:  # noqa: BLE001 任务边界：统一写 failures，无假 ok 卡片
        _fail_card(session_factory, settings, card_id, failures_domain.summarize_error(exc))

    if card_ok:
        # 卡片生成成功后自动进入校验；校验内部失败只写 failures，不影响卡片状态。
        checks_domain.advance_checks(session_factory, settings, card_id, llm)


def compute_review_status(session: Session, card_id: str) -> str:
    """按该卡片全部工单计算 review_status（接口补充字段）。"""
    statuses = set(session.scalars(select(Review.status).where(Review.card_id == card_id)).all())
    if not statuses:
        return "none"
    if statuses & {"pending", "in_review"}:
        return "open"
    if "rejected" in statuses:
        return "rejected"
    return "approved"


def _is_current_version(session: Session, paper: Paper) -> bool:
    """按版本规则推导是否同族当前版本：kind=paper 优先，其次 year；唯一最新才算。"""
    root_id = paper.parent_id or paper.paper_id
    family = session.scalars(
        select(Paper).where(or_(Paper.paper_id == root_id, Paper.parent_id == root_id))
    ).all()
    if len(family) <= 1:
        return True

    def rank(item: Paper) -> tuple[int, int]:
        return (1 if item.kind == "paper" else 0, item.year)

    best = max(rank(item) for item in family)
    return rank(paper) == best and sum(1 for item in family if rank(item) == best) == 1


def compute_indexable(session: Session, card: Card) -> bool:
    """按 PRD 3.5 的六条谓词计算卡片当前是否可进入索引。"""
    if card.status != "ok":
        return False
    has_bad_anchor = session.scalar(
        select(Anchor.anchor_id)
        .where(Anchor.card_id == card.card_id, Anchor.state != "verified")
        .limit(1)
    )
    if has_bad_anchor is not None:
        return False
    has_open_review = session.scalar(
        select(Review.review_id)
        .where(Review.card_id == card.card_id, Review.status.in_(("pending", "in_review")))
        .limit(1)
    )
    if has_open_review is not None:
        return False
    paper = session.get(Paper, card.paper_id)
    if paper is None or paper.retracted_at is not None:
        return False
    extraction = session.get(Extraction, card.source_extraction_id)
    if extraction is None or extraction.text_file_id is None:
        return False
    text_file = session.get(File, extraction.text_file_id)
    if text_file is None or text_file.sha256 is None or card.source_hash != text_file.sha256:
        return False
    return _is_current_version(session, paper)
