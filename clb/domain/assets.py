"""提取产出的图表资产：按存储规范落盘，并登记到 files 与 extractions.assets。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from clb.adapters.extractors.base import ExtractedAsset
from clb.adapters.storage import write_new_file_atomic
from clb.domain import files as files_domain

# 资产角色 -> (目录名, 文件名前缀)，对应数据设计的存储路径规范。
_ASSET_LAYOUT: dict[str, tuple[str, str]] = {
    "figure": ("figures", "fig"),
    "table": ("tables", "table"),
}


@dataclass(frozen=True)
class StoredAsset:
    """已按规范写入磁盘、等待登记数据库的单个图表资产。"""

    kind: str
    page: int
    caption: str
    path: Path
    sha256: str
    size: int


def store_assets(extracted_dir: Path, assets: Sequence[ExtractedAsset]) -> list[StoredAsset]:
    """把图表图片写入 ``figures/``、``tables/``，按类型从 01 顺序编号。

    磁盘写入在数据库事务外完成；失败时由调用方清理整个 extraction 目录。
    """
    counters = {"figure": 0, "table": 0}
    stored: list[StoredAsset] = []
    for asset in assets:
        layout = _ASSET_LAYOUT.get(asset.kind)
        if layout is None:
            raise ValueError(f"unsupported asset kind: {asset.kind}")
        directory, prefix = layout
        counters[asset.kind] += 1
        path = extracted_dir / directory / f"{prefix}-{counters[asset.kind]:02d}{asset.suffix}"
        sha256, size = write_new_file_atomic(path, asset.data)
        stored.append(
            StoredAsset(
                kind=asset.kind,
                page=asset.page,
                caption=asset.caption,
                path=path,
                sha256=sha256,
                size=size,
            )
        )
    return stored


def register_assets(
    session: Session,
    *,
    paper_id: str,
    extraction_id: str,
    assets: Sequence[StoredAsset],
) -> list[dict[str, Any]]:
    """登记图表资产：创建 ``files`` 行并返回 ``extractions.assets`` 的 JSON 清单。

    调用方须在同一个数据库事务里把返回值写入 ``extractions.assets``，
    以保证文件记录与资产清单一一对应、同时生效。
    """
    entries: list[dict[str, Any]] = []
    for asset in assets:
        record = files_domain.create_file_record(
            session,
            paper_id=paper_id,
            role=asset.kind,
            path=asset.path,
            sha256=asset.sha256,
            size=asset.size,
            extraction_id=extraction_id,
        )
        entries.append(
            {
                "file_id": record.file_id,
                "kind": asset.kind,
                "page": asset.page,
                "caption": asset.caption,
            }
        )
    return entries
