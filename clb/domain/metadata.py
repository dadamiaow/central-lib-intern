"""从 MinerU 结果中做最小元数据提取（MVP 子集）。

只提取 title、kind、year；其余固定 8 键保留为空值。必填缺失时
返回 ``incomplete``，由调用方写 metadata_status='incomplete' 与
decision='incomplete_metadata'，不建 papers。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from clb.adapters.extractors.base import ExtractResult

_YEAR_RE = re.compile(r"(?<![\d.:/])(19\d{2}|20\d{2})(?!\d)")
# 页眉/页脚里的版权年份（如 "© The Author(s) 2026"）最接近发表年份，优先采用。
_COPYRIGHT_YEAR_RE = re.compile(r"©[^\d\n]{0,40}((?:19|20)\d{2})")
_YEAR_SEARCH_CHARS = 4000


@dataclass(frozen=True)
class MinimalMetadata:
    metadata_json: dict[str, Any]
    status: str
    missing: tuple[str, ...]


def _normalize_title(text: str) -> str:
    return " ".join(text.replace("#", " ").split()).strip()


def _extract_title(result: ExtractResult) -> str | None:
    blocks = result.layout.get("blocks")
    if isinstance(blocks, list):
        for block in blocks:
            if isinstance(block, dict) and block.get("type") == "title":
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    title = _normalize_title(text)
                    if title:
                        return title
    for line in result.markdown.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            title = _normalize_title(stripped)
            if title:
                return title
    return None


def _extract_year(result: ExtractResult) -> int | None:
    """优先取版权声明年份；否则在文首区域找第一个独立年份。"""
    if result.metadata_text:
        copyright_match = _COPYRIGHT_YEAR_RE.search(result.metadata_text)
        if copyright_match:
            return int(copyright_match.group(1))
    pieces: list[str] = []
    blocks = result.layout.get("blocks")
    if isinstance(blocks, list):
        for block in blocks:
            if isinstance(block, dict) and block.get("type") in {"title", "text", "list"}:
                text = block.get("text")
                if isinstance(text, str):
                    pieces.append(text)
    head = (
        "\n".join(pieces)[:_YEAR_SEARCH_CHARS] if pieces else result.markdown[:_YEAR_SEARCH_CHARS]
    )
    match = _YEAR_RE.search(head)
    return int(match.group(1)) if match else None


def extract_minimal_metadata(result: ExtractResult) -> MinimalMetadata:
    title = _extract_title(result)
    year = _extract_year(result)
    metadata: dict[str, Any] = {
        "title": title,
        "kind": "paper",
        "doi": None,
        "year": year,
        "authors": [],
        "journal": None,
        "pmid": None,
        "arxiv_id": None,
    }
    missing = tuple(field for field in ("title", "kind", "year") if metadata[field] in (None, ""))
    status = "ok" if not missing else "incomplete"
    return MinimalMetadata(metadata_json=metadata, status=status, missing=missing)
