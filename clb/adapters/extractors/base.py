"""提取器适配器共用的返回结构与协议。

领域层只依赖这里的 ``Extractor`` 协议与 ``ExtractResult``，不关心具体服务。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class ExtractedAsset:
    """一次提取产出的单个图表资产：图片字节 + 登记所需元数据。"""

    kind: str  # figure 或 table
    page: int  # 1 起始页码
    caption: str  # 图注/表注，缺失时为空字符串
    suffix: str  # 小写扩展名（含点），如 .jpg
    data: bytes


@dataclass(frozen=True)
class ExtractResult:
    """一次 PDF 提取的结构化产物。"""

    markdown: str
    layout: dict[str, Any]
    pages: int
    raw_zip: bytes = b""
    engine: str = "mineru"
    engine_version: str | None = None
    # content_list 全部文本（含页眉页脚），仅供最小元数据提取内部参考，不写入 layout.json。
    metadata_text: str = ""
    # 图表资产，按原文阅读顺序排列；不启用图表提取的适配器可为空。
    assets: tuple[ExtractedAsset, ...] = ()


class Extractor(Protocol):
    """提取器协议：只做一次调用尝试，失败直接抛异常。"""

    def extract(self, pdf_path: Path) -> ExtractResult: ...
