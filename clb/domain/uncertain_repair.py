"""uncertain 锚点的自动局部修复：改写句子、拆分句子、补/换锚点，失败则回滚。

流程与 evidence_repair 对齐：只处理被判 uncertain 的文本锚点，把卡片段落、
校验理由以及当前/相邻原文块交给 ``repair_uncertain_v1``；修复后的新句子仍
必须通过 ``locate_evidence`` 严格定位，且所在段落全部锚点重新校验通过才保留；
任一失败则回滚到修复前的 body_json、锚点和校验状态，并记录修正历史日志。
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.llm import LLMClient
from clb.config import Settings
from clb.core.ids import new_id
from clb.db.models import Anchor, Card, Check, Extraction, Failure, File, Paper
from clb.domain import checks as checks_domain
from clb.domain import papers as papers_domain
from clb.domain.anchors import (
    AnchorResolutionError,
    build_block_index,
    locate_evidence,
    normalize_for_match,
)
from clb.domain.repair_uncertain_schema import (
    NewSentenceOutput,
    UncertainRepairItemOutput,
    UncertainRepairOutput,
)
from clb.prompts.repair_uncertain_v1 import (
    ContextBlock,
    UncertainIssue,
    build_uncertain_repair_prompt,
)

logger = logging.getLogger(__name__)

SessionFactory = sessionmaker[Session]
MAX_REPAIR_ATTEMPTS = 2
MAX_NEIGHBORS_EACH_SIDE = 2
PREVIEW_CHARS = 120


@dataclass(frozen=True)
class UncertainRepairResult:
    """一次 uncertain 修复调用的结果摘要。"""

    card_id: str
    repaired_issue_ids: tuple[str, ...]
    remaining_uncertain: int
    applied: bool


@dataclass(frozen=True)
class _CollectedIssue:
    issue: UncertainIssue
    anchor_id: str


def _quote_preview(quote: str) -> str:
    normalized = " ".join(quote.split())
    if len(normalized) <= PREVIEW_CHARS:
        return normalized
    return normalized[:PREVIEW_CHARS] + "…"


def _bbox_matches(bbox: Any, rect: list[float] | None) -> bool:
    if rect is None or not isinstance(bbox, list) or len(bbox) != len(rect):
        return False
    return all(
        isinstance(left, (int, float))
        and not isinstance(left, bool)
        and isinstance(right, (int, float))
        and abs(float(left) - float(right)) < 1e-6
        for left, right in zip(bbox, rect, strict=True)
    )


def _find_source_block(layout: dict[str, Any], anchor: Anchor) -> dict[str, Any] | None:
    """按锚点页码/矩形/quote 在 layout 中找回原文块（与 checks 取块逻辑一致）。"""
    blocks = layout.get("blocks")
    if not isinstance(blocks, list):
        return None
    page_blocks = [
        block
        for block in blocks
        if isinstance(block, dict)
        and block.get("page") == anchor.source_page
        and isinstance(block.get("text"), str)
    ]
    quote_norm = normalize_for_match(anchor.quote)
    exact = [block for block in page_blocks if _bbox_matches(block.get("bbox"), anchor.source_rect)]
    for group in (exact, page_blocks):
        for block in group:
            text = block.get("text")
            if quote_norm and isinstance(text, str) and quote_norm in normalize_for_match(text):
                return block
    return exact[0] if exact else None


def _neighbor_blocks(
    layout: dict[str, Any],
    source_block: dict[str, Any],
) -> tuple[ContextBlock, ...]:
    blocks = layout.get("blocks")
    if not isinstance(blocks, list):
        return ()
    source_id = source_block.get("block_id")
    source_index: int | None = None
    for index, block in enumerate(blocks):
        if isinstance(block, dict) and block.get("block_id") == source_id:
            source_index = index
            break
    if source_index is None:
        return ()
    result: list[ContextBlock] = []
    start = max(0, source_index - MAX_NEIGHBORS_EACH_SIDE)
    end = min(len(blocks), source_index + MAX_NEIGHBORS_EACH_SIDE + 1)
    for index in range(start, end):
        if index == source_index:
            continue
        block = blocks[index]
        if not isinstance(block, dict):
            continue
        block_id = block.get("block_id")
        text = block.get("text")
        if not isinstance(block_id, str) or not block_id:
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        raw_type = block.get("type")
        block_type: str = raw_type if isinstance(raw_type, str) else ""
        result.append(ContextBlock(block_id=block_id, block_type=block_type, text=text))
    return tuple(result)


def _load_layout_for_card(session: Session, card: Card) -> dict[str, Any] | None:
    extraction = session.get(Extraction, card.source_extraction_id)
    if extraction is None or extraction.layout_file_id is None:
        return None
    layout_file = session.get(File, extraction.layout_file_id)
    if layout_file is None:
        return None
    path = Path(layout_file.path)
    if not path.is_file():
        return None
    try:
        layout = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(layout, dict) or not isinstance(layout.get("blocks"), list):
        return None
    return layout


def _body_text_map(card: Card) -> dict[str, str]:
    mapping: dict[str, str] = {}
    body = card.body_json
    if not isinstance(body, dict):
        return mapping
    for section in body.get("sections", []):
        if not isinstance(section, dict):
            continue
        for block in section.get("blocks", []):
            if not isinstance(block, dict):
                continue
            block_id = block.get("id")
            text = block.get("text")
            if isinstance(block_id, str) and isinstance(text, str):
                mapping[block_id] = text
    return mapping


def _find_body_block(body: dict[str, Any], block_id: str) -> dict[str, Any] | None:
    for section in body.get("sections", []):
        if not isinstance(section, dict):
            continue
        for block in section.get("blocks", []):
            if isinstance(block, dict) and block.get("id") == block_id:
                return block
    return None


def _latest_check(session: Session, anchor_id: str) -> Check | None:
    return session.scalars(
        select(Check)
        .where(Check.anchor_id == anchor_id)
        .order_by(Check.at.desc(), Check.id.desc())
        .limit(1)
    ).first()


def _collect_issues(
    session_factory: SessionFactory,
    card_id: str,
) -> tuple[dict[str, Any] | None, list[_CollectedIssue]]:
    with session_factory() as session:
        card = session.get(Card, card_id)
        if card is None or card.status != "ok" or not isinstance(card.body_json, dict):
            return None, []
        layout = _load_layout_for_card(session, card)
        if layout is None:
            return None, []
        text_map = _body_text_map(card)
        anchors = session.scalars(
            select(Anchor)
            .where(Anchor.card_id == card_id)
            .order_by(Anchor.block_id, Anchor.anchor_id)
        ).all()
        collected: list[_CollectedIssue] = []
        seq = 0
        for anchor in anchors:
            if anchor.state != "extracted" or anchor.kind != "text":
                continue
            latest = _latest_check(session, anchor.anchor_id)
            if latest is None or latest.verdict != "uncertain":
                continue
            card_text = text_map.get(anchor.block_id)
            if not card_text:
                continue
            source_block = _find_source_block(layout, anchor)
            if source_block is None:
                continue
            raw_block_type = source_block.get("type")
            block_type: str = raw_block_type if isinstance(raw_block_type, str) else ""
            source_id = source_block.get("block_id")
            source_text = source_block.get("text")
            if not isinstance(source_id, str) or not isinstance(source_text, str):
                continue
            seq += 1
            issue = UncertainIssue(
                id=f"u{seq}",
                block_id=anchor.block_id,
                card_text=card_text,
                anchor_quote=anchor.quote,
                check_reason=latest.reason or "",
                source_block=ContextBlock(
                    block_id=source_id,
                    block_type=block_type,
                    text=source_text,
                ),
                neighbor_blocks=_neighbor_blocks(layout, source_block),
            )
            collected.append(_CollectedIssue(issue=issue, anchor_id=anchor.anchor_id))
        return layout, collected


def _advance_to_checked_if_done(session_factory: SessionFactory, card_id: str) -> None:
    with session_factory() as session:
        card = session.get(Card, card_id)
        if card is None or card.status != "ok":
            return
        anchors = session.scalars(select(Anchor).where(Anchor.card_id == card_id)).all()
        if not all(anchor.state == "verified" for anchor in anchors):
            return
        paper = session.get(Paper, card.paper_id)
        if paper is not None:
            papers_domain.advance_stage(session, paper, "checked")
            session.commit()


def _apply_single_repair(
    *,
    session_factory: SessionFactory,
    settings: Settings,
    card_id: str,
    collected: _CollectedIssue,
    item: UncertainRepairItemOutput,
    layout: dict[str, Any],
    llm: LLMClient,
) -> bool:
    """应用单条局部修复；修复后重检所在段落全部锚点，失败则回滚。"""
    issue = collected.issue
    anchor_id = collected.anchor_id
    if item.block_id != issue.block_id:
        raise ValueError(
            f"repair block_id mismatch: expected {issue.block_id}, got {item.block_id}"
        )
    block_index = build_block_index(layout)
    new_evidences: list[tuple[NewSentenceOutput, Any]] = []
    for new_sentence in item.new_sentences:
        try:
            location = locate_evidence(
                quote=new_sentence.quote,
                source_block_id=new_sentence.source_block_id,
                block_index=block_index,
            )
        except AnchorResolutionError as exc:
            raise ValueError(f"new sentence quote cannot be located: {exc}") from exc
        new_evidences.append((new_sentence, location))

    with session_factory() as session:
        card = session.get(Card, card_id)
        if card is None or card.status != "ok" or not isinstance(card.body_json, dict):
            raise ValueError("card is not available for repair")
        old_anchor = session.get(Anchor, anchor_id)
        if old_anchor is None:
            raise ValueError(f"anchor not found: {anchor_id}")
        body = copy.deepcopy(card.body_json)
        block = _find_body_block(body, issue.block_id)
        if block is None:
            raise ValueError(f"card block not found: {issue.block_id}")
        current_text = block.get("text")
        refs = block.get("refs")
        if not isinstance(current_text, str) or not isinstance(refs, list):
            raise TypeError("card block has invalid text/refs")
        if current_text.count(item.old_sentence) != 1:
            raise ValueError("old_sentence must appear exactly once in card block")
        if anchor_id not in refs:
            raise ValueError("uncertain anchor is not referenced by card block")
        ref_index = refs.index(anchor_id)

        existing_anchor_ids = list(
            session.scalars(
                select(Anchor.anchor_id).where(
                    Anchor.card_id == card_id,
                    Anchor.block_id == issue.block_id,
                )
            ).all()
        )
        before_states: dict[str, str | None] = {}
        for aid in existing_anchor_ids:
            existing_anchor = session.get(Anchor, aid)
            before_states[aid] = existing_anchor.state if existing_anchor is not None else None
        before_check_ids = (
            set(
                session.scalars(
                    select(Check.id).where(Check.anchor_id.in_(existing_anchor_ids))
                ).all()
            )
            if existing_anchor_ids
            else set()
        )
        before_failure_ids = (
            set(
                session.scalars(
                    select(Failure.id).where(
                        Failure.module == "checks",
                        Failure.ref_id.in_(existing_anchor_ids),
                    )
                ).all()
            )
            if existing_anchor_ids
            else set()
        )
        before_body = copy.deepcopy(card.body_json)
        before_anchor = {
            "quote": old_anchor.quote,
            "source_file_id": old_anchor.source_file_id,
            "source_page": old_anchor.source_page,
            "source_rect": old_anchor.source_rect,
            "state": old_anchor.state,
            "kind": old_anchor.kind,
            "value": old_anchor.value,
            "unit": old_anchor.unit,
        }
        anchor_source_file_id = old_anchor.source_file_id

        matched_existing_index: int | None = None
        for index, (new_sentence, location) in enumerate(new_evidences):
            if (
                normalize_for_match(new_sentence.quote) == normalize_for_match(old_anchor.quote)
                and old_anchor.source_page == location.page
                and old_anchor.source_rect == location.rect
            ):
                matched_existing_index = index
                break
        reuse_index = matched_existing_index if matched_existing_index is not None else 0

        new_anchor_ids: list[str] = []
        created_anchor_ids: list[str] = []
        for index, (new_sentence, location) in enumerate(new_evidences):
            if index == reuse_index:
                new_anchor_ids.append(old_anchor.anchor_id)
                if matched_existing_index is None:
                    old_anchor.quote = new_sentence.quote
                    old_anchor.kind = "text"
                    old_anchor.value = None
                    old_anchor.unit = None
                    old_anchor.source_page = location.page
                    old_anchor.source_rect = location.rect
                    old_anchor.state = "extracted"
            else:
                new_anchor_id = new_id()
                session.add(
                    Anchor(
                        anchor_id=new_anchor_id,
                        card_id=card_id,
                        block_id=issue.block_id,
                        kind="text",
                        value=None,
                        unit=None,
                        source_file_id=anchor_source_file_id,
                        source_page=location.page,
                        source_rect=location.rect,
                        quote=new_sentence.quote,
                        state="extracted",
                    )
                )
                new_anchor_ids.append(new_anchor_id)
                created_anchor_ids.append(new_anchor_id)

        replacement = "".join(sentence.text for sentence, _location in new_evidences)
        block["text"] = current_text.replace(item.old_sentence, replacement, 1)
        new_refs = list(refs)
        new_refs[ref_index : ref_index + 1] = new_anchor_ids
        block["refs"] = new_refs
        card.body_json = body
        session.commit()

    affected_ids = list(
        session.scalars(
            select(Anchor.anchor_id).where(
                Anchor.card_id == card_id,
                Anchor.block_id == issue.block_id,
            )
        ).all()
    )
    for affected_id in affected_ids:
        if checks_domain.check_anchor(session_factory, settings, affected_id, llm) is None:
            break

    with session_factory() as session:
        affected_anchors = {aid: session.get(Anchor, aid) for aid in affected_ids}
        all_verified = all(
            anchor is not None and anchor.state == "verified"
            for anchor in affected_anchors.values()
        )
    if all_verified:
        logger.warning(
            "uncertain evidence repaired: card_id=%s issue=%s block_id=%s "
            "old_sentence=%r new_sentences=%r old_anchor_id=%s new_anchor_ids=%s "
            "checked_anchor_ids=%s",
            card_id,
            issue.id,
            issue.block_id,
            item.old_sentence,
            [
                {
                    "text": sentence.text,
                    "quote": _quote_preview(sentence.quote),
                    "source_block_id": sentence.source_block_id,
                }
                for sentence, _location in new_evidences
            ],
            anchor_id,
            new_anchor_ids,
            affected_ids,
        )
        return True

    # 回滚：取消本次尝试的新锚点、新校验和正文/状态变更
    with session_factory() as session:
        card = session.get(Card, card_id)
        if card is not None:
            card.body_json = before_body
        old_anchor = session.get(Anchor, anchor_id)
        if old_anchor is not None:
            for field, value in before_anchor.items():
                setattr(old_anchor, field, value)
        for aid, state in before_states.items():
            anchor = session.get(Anchor, aid)
            if anchor is not None and state is not None:
                anchor.state = state
        if created_anchor_ids:
            session.execute(delete(Check).where(Check.anchor_id.in_(created_anchor_ids)))
            session.execute(delete(Failure).where(Failure.ref_id.in_(created_anchor_ids)))
            session.execute(delete(Anchor).where(Anchor.anchor_id.in_(created_anchor_ids)))
        if existing_anchor_ids:
            for check in session.scalars(
                select(Check).where(Check.anchor_id.in_(existing_anchor_ids))
            ).all():
                if check.id not in before_check_ids:
                    session.delete(check)
            for failure in session.scalars(
                select(Failure).where(
                    Failure.module == "checks",
                    Failure.ref_id.in_(existing_anchor_ids),
                )
            ).all():
                if failure.id not in before_failure_ids:
                    session.delete(failure)
        session.commit()
    logger.warning(
        "uncertain repair rolled back: card_id=%s issue=%s block_id=%s "
        "old_sentence=%r candidate_sentences=%r",
        card_id,
        issue.id,
        issue.block_id,
        item.old_sentence,
        [sentence.text for sentence, _location in new_evidences],
    )
    return False


def repair_uncertain_anchors(
    *,
    session_factory: SessionFactory,
    settings: Settings,
    card_id: str,
    llm: LLMClient,
) -> UncertainRepairResult:
    """自动修复卡片中 uncertain 的文本锚点；全部失败则保留原状交给人工/上层处理。"""
    repaired_issue_ids: list[str] = []
    for attempt in range(1, MAX_REPAIR_ATTEMPTS + 1):
        layout, collected = _collect_issues(session_factory, card_id)
        if layout is None or not collected:
            break
        prompt = build_uncertain_repair_prompt([item.issue for item in collected])
        try:
            raw = llm.generate_card(system=prompt.system, user=prompt.user)
            repair_output = UncertainRepairOutput.model_validate(raw)
        except Exception as exc:  # noqa: BLE001 修复调用失败只记录日志，最终保留原状
            logger.warning(
                "uncertain repair attempt failed: card_id=%s attempt=%s error=%s",
                card_id,
                attempt,
                exc,
            )
            continue
        issue_by_id = {item.issue.id: item for item in collected}
        repairs_by_id = {item.id: item for item in repair_output.repairs}
        unknown = sorted(set(repairs_by_id) - set(issue_by_id))
        if unknown:
            logger.warning(
                "uncertain repair attempt rejected: card_id=%s attempt=%s unknown_ids=%s",
                card_id,
                attempt,
                unknown,
            )
            continue
        if not repairs_by_id:
            logger.warning(
                "uncertain repair attempt made no changes: card_id=%s attempt=%s",
                card_id,
                attempt,
            )
            continue
        for issue_id, item in repairs_by_id.items():
            try:
                applied = _apply_single_repair(
                    session_factory=session_factory,
                    settings=settings,
                    card_id=card_id,
                    collected=issue_by_id[issue_id],
                    item=item,
                    layout=layout,
                    llm=llm,
                )
            except (TypeError, ValueError) as exc:
                logger.warning(
                    "uncertain repair candidate rejected: card_id=%s issue=%s error=%s",
                    card_id,
                    issue_id,
                    exc,
                )
                continue
            if applied and issue_id not in repaired_issue_ids:
                repaired_issue_ids.append(issue_id)

    _advance_to_checked_if_done(session_factory, card_id)
    with session_factory() as session:
        remaining = len(
            session.scalars(
                select(Anchor.anchor_id).where(
                    Anchor.card_id == card_id,
                    Anchor.state == "extracted",
                )
            ).all()
        )
    return UncertainRepairResult(
        card_id=card_id,
        repaired_issue_ids=tuple(repaired_issue_ids),
        remaining_uncertain=remaining,
        applied=bool(repaired_issue_ids),
    )
