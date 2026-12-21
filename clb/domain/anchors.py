"""锚点定位：把卡片 evidence 在 layout.json 的原文块中重新核实并生成 anchors 行。

模型给出的 quote 只是候选；只有在该 source_block_id 对应块的归一化文本中
能找到 quote，才生成锚点；任何一条找不到都抛 AnchorResolutionError，
由上层把整张卡片判为失败，不静默丢弃证据。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from clb.core.ids import new_id
from clb.db.models import Anchor
from clb.domain.card_schema import SECTION_HEADINGS_ZH, SECTION_KEYS, SectionsOutput

_ZERO_WIDTH_TRANSLATION = dict.fromkeys((0x00AD, 0x200B, 0x200C, 0x200D, 0xFEFF), None)
_DASH_RE = re.compile(r"[‐‑‒–—―−]")
_HYPHEN_LINEBREAK_RE = re.compile(r"[-‐-―−]\s*\n\s*")
_SPACES_AROUND_HYPHEN_RE = re.compile(r"\s*-\s*")
MAX_QUOTE_PREVIEW_CHARS = 120


def _quote_preview(quote: str) -> str:
    """把模型给出的 quote 压成单行并截断，供失败信息定位问题。"""
    normalized = " ".join(quote.split())
    if len(normalized) <= MAX_QUOTE_PREVIEW_CHARS:
        return normalized
    return normalized[:MAX_QUOTE_PREVIEW_CHARS] + "…"


class AnchorResolutionError(ValueError):
    """证据无法定位到 layout.json 的原文字块。"""


@dataclass(frozen=True)
class AnchorLocation:
    page: int
    rect: list[float] | None


def normalize_for_match(text: str) -> str:
    """基础归一化：NFKC、合并空白、统一连字符、处理换行连字符。"""
    value = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH_TRANSLATION)
    value = _HYPHEN_LINEBREAK_RE.sub("", value)
    value = _DASH_RE.sub("-", value)
    value = re.sub(r"\s+", " ", value)
    value = _SPACES_AROUND_HYPHEN_RE.sub("-", value)
    return value.strip()


def build_block_index(layout: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """建立 layout.json 的 block_id -> 块索引。"""
    blocks = layout.get("blocks")
    if not isinstance(blocks, list):
        raise AnchorResolutionError("layout.json has no blocks list")
    index: dict[str, dict[str, Any]] = {}
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_id = block.get("block_id")
        if isinstance(block_id, str) and block_id:
            index[block_id] = block
    return index


def locate_evidence(
    *,
    quote: str,
    source_block_id: str,
    block_index: dict[str, dict[str, Any]],
) -> AnchorLocation:
    """在指定原文块中定位 quote，返回页码与 PDF 点坐标矩形。"""
    block = block_index.get(source_block_id)
    if block is None:
        raise AnchorResolutionError(
            f"source_block_id not found: {source_block_id}; quote={_quote_preview(quote)!r}"
        )
    text = block.get("text")
    if not isinstance(text, str):
        raise AnchorResolutionError(
            f"block has no text: {source_block_id}; quote={_quote_preview(quote)!r}"
        )
    normalized_quote = normalize_for_match(quote)
    if not normalized_quote or normalized_quote not in normalize_for_match(text):
        raise AnchorResolutionError(
            f"quote not found in block {source_block_id}: {_quote_preview(quote)!r}"
        )

    page = block.get("page")
    if not isinstance(page, int) or isinstance(page, bool):
        raise AnchorResolutionError(f"block has invalid page: {source_block_id}")
    bbox = block.get("bbox")
    rect: list[float] | None = None
    if (
        isinstance(bbox, list)
        and len(bbox) == 4
        and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in bbox)
    ):
        rect = [float(value) for value in bbox]
    return AnchorLocation(page=page, rect=rect)


def build_card_body_and_anchors(
    *,
    card_id: str,
    source_file_id: str,
    layout: dict[str, Any],
    sections: SectionsOutput,
) -> tuple[dict[str, Any], list[Anchor]]:
    """构建 body_json 与待写入的 Anchor 行；任一证据定位失败即抛错。"""
    block_index = build_block_index(layout)
    body_sections: list[dict[str, Any]] = []
    anchors: list[Anchor] = []
    block_counter = 0

    for key in SECTION_KEYS:
        section = getattr(sections, key)
        body_blocks: list[dict[str, Any]] = []
        for block in section.blocks:
            block_counter += 1
            body_block_id = f"b{block_counter}"
            refs: list[str] = []
            for evidence in block.evidence:
                location = locate_evidence(
                    quote=evidence.quote,
                    source_block_id=evidence.source_block_id,
                    block_index=block_index,
                )
                anchor_id = new_id()
                is_number = evidence.kind == "number"
                anchors.append(
                    Anchor(
                        anchor_id=anchor_id,
                        card_id=card_id,
                        block_id=body_block_id,
                        kind=evidence.kind,
                        value=evidence.value if is_number else None,
                        unit=evidence.unit if is_number else None,
                        source_file_id=source_file_id,
                        source_page=location.page,
                        source_rect=location.rect,
                        quote=evidence.quote,
                        state="extracted",
                    )
                )
                refs.append(anchor_id)
            body_blocks.append({"id": body_block_id, "text": block.text, "refs": refs})
        body_sections.append(
            {
                "key": key,
                "heading": SECTION_HEADINGS_ZH[key],
                "blocks": body_blocks,
            }
        )

    return {"schema": 1, "sections": body_sections}, anchors
