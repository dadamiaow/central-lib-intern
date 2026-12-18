"""文献主表服务：标题归一化、slug 生成、建行与 stage 推进。"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import Paper

STAGE_ORDER = (
    "identified",
    "archived",
    "extracted",
    "carded",
    "checked",
    "reviewed",
    "indexed",
)
_KIND_SUFFIX = {
    "paper": "",
    "preprint": "-preprint",
    "patent": "-patent",
    "dataset": "-dataset",
}


def normalize_title_key(title: str) -> str:
    """NFKC 规范化、转小写、标点与破折号替换为空格并合并多余空白。"""
    normalized = unicodedata.normalize("NFKC", title)
    chars = [char.lower() if char.isalnum() else " " for char in normalized]
    return " ".join("".join(chars).split())


def _ascii_token(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return normalized.lower()


def _surname_token(author: Any) -> str | None:
    if not isinstance(author, dict):
        return None
    name = author.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    raw = name.strip()
    if "," in raw:
        raw = raw.split(",", 1)[0]
    else:
        raw = raw.split()[0]
    token = re.sub(r"[^a-z0-9-]+", "", _ascii_token(raw)).strip("-")
    return token or None


def _doi_token(doi: Any) -> str | None:
    if not isinstance(doi, str) or not doi.strip():
        return None
    tail = doi.strip().rsplit("/", 1)[-1]
    token = re.sub(r"[^a-z0-9]+", "-", _ascii_token(tail)).strip("-")[:40]
    return token or None


def build_slug_base(metadata: dict[str, Any], paper_id: str) -> str:
    """按数据设计生成 slug 基础名（不含重名序号）。"""
    kind = str(metadata.get("kind") or "paper")
    suffix = _KIND_SUFFIX.get(kind, "")
    authors = metadata.get("authors")
    prefix: str | None = None
    if isinstance(authors, list) and authors:
        prefix = _surname_token(authors[0])
    if prefix is None:
        prefix = _doi_token(metadata.get("doi"))
    if prefix is None:
        return f"paper-{paper_id[:8].lower()}{suffix}"

    year = metadata.get("year")
    year_text = str(year) if isinstance(year, int) else "nd"
    return f"{prefix}{year_text}{suffix}"


def generate_unique_slug(session: Session, metadata: dict[str, Any], paper_id: str) -> str:
    """生成唯一 slug：重名时末尾依次加 ``-2``、``-3``。"""
    base = build_slug_base(metadata, paper_id)
    candidate = base
    sequence = 2
    while session.scalar(select(Paper.paper_id).where(Paper.slug == candidate)) is not None:
        candidate = f"{base}-{sequence}"
        sequence += 1
    return candidate


def create_paper_record(
    session: Session,
    *,
    metadata: dict[str, Any],
    paper_id: str | None = None,
) -> Paper:
    """根据规范化的 metadata_json 建立一行 papers（stage=identified）。"""
    new_paper_id = paper_id or new_id()
    title = str(metadata.get("title") or "").strip()
    kind = str(metadata.get("kind") or "paper")
    raw_year = metadata.get("year")
    if not title or not isinstance(raw_year, int):
        raise ValueError("title and year are required to create a paper")

    authors = metadata.get("authors")
    now = now_utc()
    paper = Paper(
        paper_id=new_paper_id,
        slug=generate_unique_slug(session, metadata, new_paper_id),
        title=title,
        title_key=normalize_title_key(title),
        kind=kind,
        doi=metadata.get("doi") or None,
        pmid=metadata.get("pmid") or None,
        arxiv_id=metadata.get("arxiv_id") or None,
        journal=metadata.get("journal") or None,
        year=raw_year,
        authors=authors if isinstance(authors, list) and authors else None,
        tags=None,
        stage="identified",
        added_at=now,
        updated_at=now,
    )
    session.add(paper)
    return paper


def advance_stage(session: Session, paper: Paper, target: str) -> None:
    """stage 只前进不后退。"""
    current_index = STAGE_ORDER.index(paper.stage)
    target_index = STAGE_ORDER.index(target)
    if target_index > current_index:
        paper.stage = target
        paper.updated_at = now_utc()


def fill_tags_if_empty(session: Session, paper: Paper, tags: list[str]) -> None:
    """tags 为空时由成功卡片写入；非空后不再覆盖。"""
    if not tags or paper.tags:
        return
    paper.tags = list(tags)
    paper.updated_at = now_utc()
