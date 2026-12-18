"""提取记录服务（表 extractions）。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import Extraction


def create_extraction(
    session: Session,
    *,
    paper_id: str,
    source_file_id: str,
    engine: str,
    engine_version: str | None,
    pages: int | None,
) -> Extraction:
    """新建一次提取尝试，初始状态 running。"""
    row = Extraction(
        id=new_id(),
        paper_id=paper_id,
        source_file_id=source_file_id,
        engine=engine,
        table_engine=None,
        engine_version=engine_version,
        pages=pages,
        text_file_id=None,
        layout_file_id=None,
        assets=None,
        status="running",
        at=now_utc(),
    )
    session.add(row)
    return row


def mark_failed(session: Session, extraction_id: str) -> None:
    """只把仍在 running 的提取标为 failed，不覆盖已成功的结果。"""
    row = session.get(Extraction, extraction_id)
    if row is not None and row.status == "running":
        row.status = "failed"


def find_current_ok_extraction(
    session: Session,
    *,
    paper_id: str,
    source_file_id: str,
) -> Extraction | None:
    """当前成功提取：同篇、同源文件、status=ok 且正文非空，取最新一条。"""
    return session.scalars(
        select(Extraction)
        .where(
            Extraction.paper_id == paper_id,
            Extraction.source_file_id == source_file_id,
            Extraction.status == "ok",
            Extraction.text_file_id.is_not(None),
        )
        .order_by(Extraction.at.desc(), Extraction.id.desc())
        .limit(1)
    ).first()
