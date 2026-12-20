"""卡片切块：按卡片段落生成 card_chunks，长段落按 token 上限拆分。

文本只来自 ``cards.body_json`` 的段落（不取 PDF 原文），每块保留 ``block_id``
以回到卡片段落与锚点。token 数使用确定性近似估算（不依赖外部 tokenizer），
估算规则纳入 ``CHUNKING_VERSION``，变更时通过 config_hash 触发全量重建。
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import Card, CardChunk, CardVector

CHUNKING_VERSION = "paragraph-v1"
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")


class ChunkingError(ValueError):
    """卡片正文无法按契约切块。"""


@dataclass(frozen=True)
class ChunkSpec:
    block_id: str
    seq: int
    text: str
    tokens: int
    content_hash: str


def estimate_tokens(text: str) -> int:
    """确定性 token 估算：非 ASCII 字符约 1 token，ASCII 字符约 4 字符 1 token。"""
    if not text:
        return 0
    ascii_chars = sum(1 for char in text if ord(char) < 128)
    non_ascii_chars = len(text) - ascii_chars
    return max(1, non_ascii_chars + math.ceil(ascii_chars / 4))


def _split_long_unit(unit: str, max_tokens: int) -> list[str]:
    """把超过上限的单个句子按字符边界切开，保证每片不超过 max_tokens。"""
    if estimate_tokens(unit) <= max_tokens:
        return [unit]
    pieces: list[str] = []
    start = 0
    length = len(unit)
    while start < length:
        low = start + 1
        high = length
        best = start + 1
        while low <= high:
            mid = (low + high) // 2
            if estimate_tokens(unit[start:mid]) <= max_tokens:
                best = mid
                low = mid + 1
            else:
                high = mid - 1
        pieces.append(unit[start:best])
        start = best
    return pieces


def split_text_by_tokens(text: str, *, max_tokens: int, overlap_tokens: int) -> list[str]:
    """按 token 上限切分单段文本；优先在句末切，长句再按字符切，可选尾部重叠。"""
    stripped = text.strip()
    if not stripped:
        return []
    if estimate_tokens(stripped) <= max_tokens:
        return [stripped]

    units: list[str] = []
    for raw_unit in _SENTENCE_SPLIT_RE.split(text):
        if raw_unit.strip():
            units.extend(_split_long_unit(raw_unit, max_tokens))

    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for unit in units:
        unit_tokens = estimate_tokens(unit)
        if current and current_tokens + unit_tokens > max_tokens:
            chunk_text = "".join(current).strip()
            if chunk_text:
                chunks.append(chunk_text)
            overlap: list[str] = []
            overlap_total = 0
            if overlap_tokens > 0:
                for previous in reversed(current):
                    previous_tokens = estimate_tokens(previous)
                    if overlap_total + previous_tokens > overlap_tokens:
                        break
                    if overlap_total + previous_tokens + unit_tokens > max_tokens:
                        break
                    overlap.insert(0, previous)
                    overlap_total += previous_tokens
            current = overlap
            current_tokens = overlap_total
        current.append(unit)
        current_tokens += unit_tokens

    if current:
        chunk_text = "".join(current).strip()
        if chunk_text:
            chunks.append(chunk_text)
    return chunks


def build_card_chunk_specs(card: Card, settings: Settings) -> list[ChunkSpec]:
    """从 cards.body_json 生成确定性的切块列表（seq 从 1 开始并跨节递增）。"""
    body_json = card.body_json
    if not isinstance(body_json, dict):
        raise ChunkingError(f"card {card.card_id} has no body_json")
    sections = body_json.get("sections")
    if not isinstance(sections, list):
        raise ChunkingError(f"card {card.card_id} body_json has no sections list")

    specs: list[ChunkSpec] = []
    seq = 0
    max_tokens = settings.search.chunk_max_tokens
    overlap_tokens = settings.search.chunk_overlap_tokens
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
            if not isinstance(block_id, str) or not block_id.strip():
                continue
            if not isinstance(text, str) or not text.strip():
                continue
            for piece in split_text_by_tokens(
                text, max_tokens=max_tokens, overlap_tokens=overlap_tokens
            ):
                seq += 1
                specs.append(
                    ChunkSpec(
                        block_id=block_id,
                        seq=seq,
                        text=piece,
                        tokens=estimate_tokens(piece),
                        content_hash=hashlib.sha256(piece.encode("utf-8")).hexdigest(),
                    )
                )
    if not specs:
        raise ChunkingError(f"card {card.card_id} body_json has no non-empty blocks")
    return specs


def _matches(existing: list[CardChunk], specs: list[ChunkSpec]) -> bool:
    if len(existing) != len(specs):
        return False
    return all(
        row.seq == spec.seq
        and row.block_id == spec.block_id
        and row.text == spec.text
        and row.tokens == spec.tokens
        and row.content_hash == spec.content_hash
        for row, spec in zip(existing, specs, strict=True)
    )


def ensure_card_chunks(session: Session, card: Card, settings: Settings) -> list[CardChunk]:
    """复用与当前切块一致的 card_chunks；没有或被旧配置替换时写入新行。

    既有分块若已被旧构建的 card_vectors 引用，不能原地替换（会破坏旧构建映射），
    此时明确报错，由索引构建失败而不影响当前索引。
    """
    specs = build_card_chunk_specs(card, settings)
    existing = list(
        session.scalars(
            select(CardChunk).where(CardChunk.card_id == card.card_id).order_by(CardChunk.seq)
        ).all()
    )
    if existing and _matches(existing, specs):
        return existing
    if existing:
        chunk_ids = [row.chunk_id for row in existing]
        referenced = session.scalar(
            select(CardVector.vector_id).where(CardVector.chunk_id.in_(chunk_ids)).limit(1)
        )
        if referenced is not None:
            raise ChunkingError(
                "existing card_chunks differ from current chunking config "
                "and are referenced by existing index builds"
            )
        for row in existing:
            session.delete(row)
        session.flush()

    created_at = now_utc()
    rows = [
        CardChunk(
            chunk_id=new_id(),
            card_id=card.card_id,
            block_id=spec.block_id,
            seq=spec.seq,
            text=spec.text,
            tokens=spec.tokens,
            content_hash=spec.content_hash,
            created_at=created_at,
        )
        for spec in specs
    ]
    session.add_all(rows)
    session.flush()
    return rows
