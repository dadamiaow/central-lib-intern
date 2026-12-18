"""文件登记表服务（表 files）与原件路径命名。"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import File

ORIGINAL_ROLES = ("pdf", "supplement", "dataset", "code")
DERIVED_ROLES = ("text", "layout", "figure", "table")


def create_file_record(
    session: Session,
    *,
    paper_id: str,
    role: str,
    path: Path,
    sha256: str,
    size: int,
    extraction_id: str | None = None,
) -> File:
    """登记一条完整文件记录；原件文件名按存储路径规范生成后传入。"""
    record = File(
        file_id=new_id(),
        paper_id=paper_id,
        role=role,
        extraction_id=extraction_id,
        path=str(path),
        sha256=sha256,
        bytes=size,
        stored_at=now_utc(),
    )
    session.add(record)
    return record


def next_original_target(
    settings: Settings,
    slug: str,
    role: str,
    suffix: str,
    taken_paths: set[str],
) -> Path:
    """按数据设计命名原件：pdf 为 main.pdf / main-2.pdf，其余角色为 role-01.ext。"""
    directory = settings.storage.raw_root / slug
    if role == "pdf":
        sequence = 1
        while True:
            name = "main.pdf" if sequence == 1 else f"main-{sequence}.pdf"
            candidate = (directory / name).resolve()
            if str(candidate) not in taken_paths and not candidate.exists():
                return candidate
            sequence += 1

    extension = suffix.lower() if suffix else ".bin"
    sequence = 1
    while True:
        candidate = (directory / f"{role}-{sequence:02d}{extension}").resolve()
        if str(candidate) not in taken_paths and not candidate.exists():
            return candidate
        sequence += 1
