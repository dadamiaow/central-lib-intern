"""卡片 evidence 的定位解析、确定性唯一块修正与定向修复。

解析顺序：
1. 先在声明的 source_block_id 内严格定位 quote；
2. 找不到时，如果 quote 在当前归一化下唯一出现在另一个 block，做确定性改挂并记录日志；
3. 仍有失败项时，只把这些失败项交给一次性/少量 LLM 修复，再严格走锚点定位。

本模块不改变 anchors 表或 body_json 结构；最终仍由 build_card_body_and_anchors 严格校验。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from clb.adapters.llm import LLMClient
from clb.domain.anchors import (
    AnchorResolutionError,
    build_block_index,
    locate_evidence,
    normalize_for_match,
)
from clb.domain.card_schema import SECTION_KEYS, EvidenceOutput, SectionsOutput
from clb.domain.repair_schema import RepairOutput
from clb.prompts.repair_v1 import RepairIssue, build_repair_prompt

logger = logging.getLogger(__name__)

MAX_REPAIR_ATTEMPTS = 2
PREVIEW_CHARS = 120


@dataclass(frozen=True)
class _EvidenceIssue:
    issue_id: str
    section: str
    block_index: int
    evidence_index: int
    card_text: str
    evidence: EvidenceOutput
    error: str
    candidate_block_ids: tuple[str, ...] = ()


def _quote_preview(quote: str) -> str:
    """单行截断 quote，供日志和失败信息定位。"""
    normalized = " ".join(quote.split())
    if len(normalized) <= PREVIEW_CHARS:
        return normalized
    return normalized[:PREVIEW_CHARS] + "…"


def _normalized_blocks(block_index: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {
        block_id: normalize_for_match(block.get("text", ""))
        for block_id, block in block_index.items()
        if isinstance(block, dict)
    }


def _find_quote_blocks(quote: str, normalized_blocks: dict[str, str]) -> list[str]:
    quote_norm = normalize_for_match(quote)
    if not quote_norm:
        return []
    return [
        block_id
        for block_id, block_norm in normalized_blocks.items()
        if quote_norm and quote_norm in block_norm
    ]


def _locate_or_unique_fallback(
    *,
    quote: str,
    source_block_id: str,
    block_index: dict[str, dict[str, Any]],
    normalized_blocks: dict[str, str],
) -> tuple[str, bool]:
    """严格定位 quote；失败时只在唯一其他块匹配时返回修正后的块号。

    返回 ``(effective_block_id, corrected)``；仍无法定位则抛出原始
    ``AnchorResolutionError``。这里只校验可定位性，不负责写回模型。
    """
    try:
        locate_evidence(quote=quote, source_block_id=source_block_id, block_index=block_index)
    except AnchorResolutionError:
        matches = _find_quote_blocks(quote, normalized_blocks)
        if len(matches) != 1 or matches[0] == source_block_id:
            raise
        candidate = matches[0]
        locate_evidence(quote=quote, source_block_id=candidate, block_index=block_index)
        return candidate, True
    return source_block_id, False


def _issue_from_evidence(
    *,
    issue_id: str,
    section: str,
    block_index_in_card: int,
    evidence_index: int,
    card_text: str,
    evidence: EvidenceOutput,
    error: str,
    candidate_block_ids: tuple[str, ...],
) -> _EvidenceIssue:
    return _EvidenceIssue(
        issue_id=issue_id,
        section=section,
        block_index=block_index_in_card,
        evidence_index=evidence_index,
        card_text=card_text,
        evidence=evidence,
        error=error,
        candidate_block_ids=candidate_block_ids,
    )


def _collect_issues(
    sections: SectionsOutput,
    *,
    layout: dict[str, Any],
    card_id: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[_EvidenceIssue]]:
    """扫描全部 evidence，应用确定性唯一块修正并返回仍未解决的项。"""
    block_index = build_block_index(layout)
    normalized_blocks = _normalized_blocks(block_index)
    issues: list[_EvidenceIssue] = []
    issue_seq = 0

    for section_key in SECTION_KEYS:
        section = getattr(sections, section_key)
        for block_index_in_card, block in enumerate(section.blocks):
            for evidence_index, evidence in enumerate(block.evidence):
                try:
                    effective_block, corrected = _locate_or_unique_fallback(
                        quote=evidence.quote,
                        source_block_id=evidence.source_block_id,
                        block_index=block_index,
                        normalized_blocks=normalized_blocks,
                    )
                except AnchorResolutionError as exc:
                    matches = _find_quote_blocks(evidence.quote, normalized_blocks)
                    candidates = tuple(matches) if len(matches) > 1 else ()
                    issue_seq += 1
                    issues.append(
                        _issue_from_evidence(
                            issue_id=f"f{issue_seq}",
                            section=section_key,
                            block_index_in_card=block_index_in_card,
                            evidence_index=evidence_index,
                            card_text=block.text,
                            evidence=evidence,
                            error=str(exc),
                            candidate_block_ids=candidates,
                        )
                    )
                    continue

                if corrected:
                    old_block = evidence.source_block_id
                    evidence.source_block_id = effective_block
                    logger.warning(
                        "evidence block corrected: card_id=%s section=%s old_block=%s "
                        "new_block=%s quote=%r",
                        card_id,
                        section_key,
                        old_block,
                        effective_block,
                        _quote_preview(evidence.quote),
                    )

    return block_index, normalized_blocks, issues


def _to_prompt_issues(issues: list[_EvidenceIssue]) -> list[RepairIssue]:
    return [
        RepairIssue(
            id=issue.issue_id,
            section=issue.section,
            card_text=issue.card_text,
            quote=issue.evidence.quote,
            source_block_id=issue.evidence.source_block_id,
            kind=issue.evidence.kind,
            value=issue.evidence.value,
            unit=issue.evidence.unit,
            error=issue.error,
            candidate_block_ids=issue.candidate_block_ids,
        )
        for issue in issues
    ]


def _apply_repairs(
    *,
    sections: SectionsOutput,
    repairs: RepairOutput,
    issues: list[_EvidenceIssue],
    block_index: dict[str, dict[str, Any]],
    normalized_blocks: dict[str, str],
    card_id: str,
) -> int:
    """应用一轮模型修复；非法或仍不能定位的修复项跳过。"""
    issue_by_id = {issue.issue_id: issue for issue in issues}
    repairs_by_id = {item.id: item for item in repairs.repairs}
    unknown = sorted(set(repairs_by_id) - set(issue_by_id))
    if unknown:
        raise ValueError(f"repair returned unknown issue id(s): {', '.join(unknown)}")

    applied = 0
    for issue_id, item in repairs_by_id.items():
        issue = issue_by_id[issue_id]
        try:
            effective_block, corrected = _locate_or_unique_fallback(
                quote=item.quote,
                source_block_id=item.source_block_id,
                block_index=block_index,
                normalized_blocks=normalized_blocks,
            )
        except AnchorResolutionError as exc:
            logger.warning(
                "repair candidate rejected: card_id=%s issue=%s error=%s quote=%r",
                card_id,
                issue_id,
                exc,
                _quote_preview(item.quote),
            )
            continue

        block = getattr(sections, issue.section).blocks[issue.block_index]
        evidence = block.evidence[issue.evidence_index]
        old_block = evidence.source_block_id
        old_quote = evidence.quote
        evidence.quote = item.quote
        evidence.source_block_id = effective_block
        applied += 1
        logger.warning(
            "evidence repaired by LLM: card_id=%s issue=%s section=%s old_block=%s "
            "new_block=%s corrected_block=%s old_quote=%r new_quote=%r",
            card_id,
            issue_id,
            issue.section,
            old_block,
            effective_block,
            corrected,
            _quote_preview(old_quote),
            _quote_preview(item.quote),
        )
    return applied


def resolve_evidence_sections(
    *,
    sections: SectionsOutput,
    layout: dict[str, Any],
    llm: LLMClient,
    card_id: str,
) -> SectionsOutput:
    """解析一张卡片的 evidence：确定性唯一块修正 + 失败项定向 LLM 修复。"""
    work = sections.model_copy(deep=True)
    _, _, issues = _collect_issues(work, layout=layout, card_id=card_id)
    if not issues:
        return work

    for attempt in range(1, MAX_REPAIR_ATTEMPTS + 1):
        prompt = build_repair_prompt(_to_prompt_issues(issues), layout)
        try:
            raw = llm.generate_card(system=prompt.system, user=prompt.user)
            repair_output = RepairOutput.model_validate(raw)
        except Exception as exc:  # noqa: BLE001 修复调用失败由日志记录，最终仍报锚点失败
            logger.warning(
                "evidence repair attempt failed: card_id=%s attempt=%s error=%s",
                card_id,
                attempt,
                exc,
            )
            continue

        block_index = build_block_index(layout)
        normalized_blocks = _normalized_blocks(block_index)
        try:
            applied = _apply_repairs(
                sections=work,
                repairs=repair_output,
                issues=issues,
                block_index=block_index,
                normalized_blocks=normalized_blocks,
                card_id=card_id,
            )
        except ValueError as exc:
            logger.warning(
                "evidence repair attempt rejected: card_id=%s attempt=%s error=%s",
                card_id,
                attempt,
                exc,
            )
            continue
        if applied == 0:
            logger.warning(
                "evidence repair attempt made no changes: card_id=%s attempt=%s remaining=%s",
                card_id,
                attempt,
                len(issues),
            )

        _, _, issues = _collect_issues(work, layout=layout, card_id=card_id)
        if not issues:
            return work

    logger.warning(
        "evidence repair exhausted: card_id=%s remaining=%s first_error=%s",
        card_id,
        len(issues),
        issues[0].error,
    )
    raise AnchorResolutionError(issues[0].error)
