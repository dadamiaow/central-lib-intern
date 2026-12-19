"""自动校验领域服务（表 checks）。

对 ok 卡片的锚点逐一调用 LLM 判定，保存两侧文本快照与判定历史，并按最新结论
更新 anchors.state。调用失败与判定失败分开：前者只写 failures，不写 checks。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.llm import LLMClient
from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import Anchor, Card, Check, Extraction, File, Paper
from clb.domain import failures as failures_domain
from clb.domain import papers as papers_domain
from clb.domain.anchors import normalize_for_match
from clb.domain.check_schema import CheckOutput
from clb.prompts.check_v1 import build_check_prompt

SessionFactory = sessionmaker[Session]

VERDICT_TO_STATE = {
    "pass": "verified",
    "fail": "disputed",
    "uncertain": "extracted",
}
MAX_ERROR_LENGTH = 2048


class CheckSchemaError(ValueError):
    """校验模型输出不符合 {"verdict", "reason"} 契约。"""


@dataclass(frozen=True)
class _AnchorSnapshot:
    anchor_id: str
    card_id: str
    block_id: str
    kind: str
    value: float | None
    unit: str | None
    source_page: int
    source_rect: list[float] | None
    quote: str
    state: str


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        parts.append(f"{loc}: {message}" if loc else message)
    return ("; ".join(parts) or "invalid check output")[:MAX_ERROR_LENGTH]


def _record_check_failure(
    session_factory: SessionFactory,
    settings: Settings,
    ref_id: str,
    error: str,
) -> None:
    with session_factory() as session:
        failures_domain.record_failure(
            session,
            module="checks",
            ref_id=ref_id,
            error=error,
            max_auto_attempts=settings.failure.max_auto_attempts,
            backoff_seconds=settings.failure.backoff_seconds,
        )
        session.commit()


def _card_text_map(card: Card) -> dict[str, str]:
    mapping: dict[str, str] = {}
    body_json = card.body_json
    if not isinstance(body_json, dict):
        return mapping
    sections = body_json.get("sections")
    if not isinstance(sections, list):
        return mapping
    for section in sections:
        if not isinstance(section, dict):
            continue
        blocks = section.get("blocks")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict):
                continue
            block_id = block.get("id")
            text = block.get("text")
            if isinstance(block_id, str) and isinstance(text, str):
                mapping[block_id] = text
    return mapping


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


def _load_anchor_snapshot(
    session_factory: SessionFactory,
    anchor_id: str,
) -> tuple[_AnchorSnapshot, dict[str, str], str | None] | None:
    with session_factory() as session:
        anchor = session.get(Anchor, anchor_id)
        if anchor is None:
            return None
        card = session.get(Card, anchor.card_id)
        if card is None:
            return None
        layout_path: str | None = None
        extraction = session.get(Extraction, card.source_extraction_id)
        if extraction is not None and extraction.layout_file_id is not None:
            layout_file = session.get(File, extraction.layout_file_id)
            if layout_file is not None:
                layout_path = layout_file.path
        snapshot = _AnchorSnapshot(
            anchor_id=anchor.anchor_id,
            card_id=anchor.card_id,
            block_id=anchor.block_id,
            kind=anchor.kind,
            value=anchor.value,
            unit=anchor.unit,
            source_page=anchor.source_page,
            source_rect=anchor.source_rect,
            quote=anchor.quote,
            state=anchor.state,
        )
        return snapshot, _card_text_map(card), layout_path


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


def _source_text_for_anchor(layout: dict[str, Any], snapshot: _AnchorSnapshot) -> str:
    """按锚点页码/坐标从 layout.json 取原文块文本；找不到时退回锚点 quote。"""
    blocks = layout.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("layout.json has no blocks list")  # noqa: TRY004
    page_blocks = [
        block
        for block in blocks
        if isinstance(block, dict)
        and block.get("page") == snapshot.source_page
        and isinstance(block.get("text"), str)
    ]
    quote_norm = normalize_for_match(snapshot.quote)
    exact = [
        block for block in page_blocks if _bbox_matches(block.get("bbox"), snapshot.source_rect)
    ]
    for group in (exact, page_blocks):
        for block in group:
            text = block.get("text")
            if quote_norm and isinstance(text, str) and quote_norm in normalize_for_match(text):
                return text
    if exact:
        text = exact[0].get("text")
        if isinstance(text, str):
            return text
    return snapshot.quote


def _ordered_anchor_ids(card: Card, anchor_ids: list[str]) -> list[str]:
    """优先按 body_json 段落顺序排列，未在 refs 中出现的按 anchor_id 排序。"""
    known = set(anchor_ids)
    order: list[str] = []
    body_json = card.body_json
    if isinstance(body_json, dict):
        sections = body_json.get("sections")
        if isinstance(sections, list):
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
                        if isinstance(ref, str) and ref in known and ref not in order:
                            order.append(ref)
    for anchor_id in sorted(anchor_ids):
        if anchor_id not in order:
            order.append(anchor_id)
    return order


def check_anchor(
    session_factory: SessionFactory,
    settings: Settings,
    anchor_id: str,
    llm: LLMClient,
) -> Check | None:
    """对单个锚点执行一轮校验；模型/格式/数据异常写 failures 并返回 None。

    成功时新增一行 checks（历史保留），按 verdict 更新 anchors.state，
    并解决该锚点之前未解决的 checks 失败记录。
    """
    try:
        loaded = _load_anchor_snapshot(session_factory, anchor_id)
        if loaded is None:
            raise ValueError(f"anchor not found: {anchor_id}")
        snapshot, card_text_map, layout_path = loaded
        card_text = card_text_map.get(snapshot.block_id)
        if card_text is None:
            raise ValueError(f"card block not found in body_json: {snapshot.block_id}")
        if layout_path is None:
            raise FileNotFoundError("source extraction has no layout file")
        layout = _load_layout(Path(layout_path))
        source_text = _source_text_for_anchor(layout, snapshot)
        prompt = build_check_prompt(
            card_text=card_text,
            source_text=source_text,
            anchor_quote=snapshot.quote,
            anchor_kind=snapshot.kind,
            value=snapshot.value,
            unit=snapshot.unit,
        )
        raw = llm.check_anchor(system=prompt.system, user=prompt.user)
        try:
            output = CheckOutput.model_validate(raw)
        except ValidationError as exc:
            raise CheckSchemaError(_format_validation_error(exc)) from exc
        reason = output.reason.strip() or None
    except Exception as exc:  # noqa: BLE001 任务边界：调用/格式失败只写 failures，不写 checks
        _record_check_failure(
            session_factory,
            settings,
            anchor_id,
            failures_domain.summarize_error(exc),
        )
        return None

    with session_factory() as session:
        anchor_row = session.get(Anchor, anchor_id)
        if anchor_row is None:
            return None
        check = Check(
            id=new_id(),
            anchor_id=anchor_id,
            card_text=card_text,
            source_text=source_text,
            model=settings.models.card.name,
            verdict=output.verdict,
            source="llm",
            reason=reason,
            at=now_utc(),
        )
        session.add(check)
        anchor_row.state = VERDICT_TO_STATE[output.verdict]
        failures_domain.resolve_failures(session, module="checks", ref_id=anchor_id)
        session.commit()
        return check


def _advance_to_checked(session_factory: SessionFactory, card_id: str) -> None:
    """卡片仍为 ok 且全部锚点 verified（无锚点视为通过）时推进 papers.stage。"""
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


def advance_checks(
    session_factory: SessionFactory,
    settings: Settings,
    card_id: str,
    llm: LLMClient,
) -> None:
    """推进一张卡片的校验：按段落顺序校验 extracted 锚点，全部 verified 后推进 checked。"""
    try:
        with session_factory() as session:
            card = session.get(Card, card_id)
            if card is None or card.status != "ok":
                return
            anchors = session.scalars(select(Anchor).where(Anchor.card_id == card_id)).all()
            states = {anchor.anchor_id: anchor.state for anchor in anchors}
            order = _ordered_anchor_ids(card, list(states))
            for anchor in anchors:
                if anchor.state in {"verified", "disputed"}:
                    failures_domain.resolve_failures(
                        session, module="checks", ref_id=anchor.anchor_id
                    )
            session.commit()

        for anchor_id in order:
            if states.get(anchor_id) in {"verified", "disputed"}:
                continue
            check = check_anchor(session_factory, settings, anchor_id, llm)
            if check is None:
                # 调用失败已写 failures；停在这里，下次从最早的未完成锚点继续。
                return
        _advance_to_checked(session_factory, card_id)
    except Exception as exc:  # noqa: BLE001 任务边界：兜底写 failures，不产生假结论
        _record_check_failure(
            session_factory,
            settings,
            card_id,
            failures_domain.summarize_error(exc),
        )
