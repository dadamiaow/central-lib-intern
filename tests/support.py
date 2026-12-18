"""测试共用数据与测试替身（不访问网络，不依赖本机样本）。"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from clb.adapters.extractors.base import ExtractResult

SAMPLE_PDF_BYTES = b"%PDF-1.4\n% synthetic test pdf\n%%EOF\n"

SAMPLE_MARKDOWN = "# TfR1 antibody binding\n\nPublished 2026 in Journal of Tests.\n\nBody text.\n"

SAMPLE_CONTENT_LIST = [
    {
        "type": "text",
        "text": "TfR1 antibody binding",
        "text_level": 1,
        "bbox": [100, 100, 900, 200],
        "page_idx": 0,
    },
    {
        "type": "header",
        "text": "Journal header",
        "bbox": [0, 0, 1000, 50],
        "page_idx": 0,
    },
    {
        "type": "text",
        "text": "Published 2026 in Journal of Tests.",
        "bbox": [100, 220, 900, 260],
        "page_idx": 0,
    },
    {
        "type": "list",
        "sub_type": "text_list",
        "list_items": ["one item", "two item"],
        "bbox": [100, 300, 500, 400],
        "page_idx": 0,
    },
    {
        "type": "list",
        "sub_type": "ref_text",
        "list_items": ["1. Ref 2020"],
        "bbox": [100, 500, 900, 600],
        "page_idx": 0,
    },
    {
        "type": "text",
        "text": "Second page paragraph.",
        "bbox": [500, 500, 1000, 1000],
        "page_idx": 1,
    },
]

SAMPLE_ORIGINAL_LAYOUT = {
    "pdf_info": [
        {"page_idx": 0, "page_size": [612, 792]},
        {"page_idx": 1, "page_size": [306, 396]},
    ]
}


def build_sample_zip_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("full.md", SAMPLE_MARKDOWN)
        archive.writestr("abc_content_list.json", json.dumps(SAMPLE_CONTENT_LIST))
        archive.writestr("layout.json", json.dumps(SAMPLE_ORIGINAL_LAYOUT))
        archive.writestr("images/example.jpg", b"\xff\xd8\xff\xd9")
    return buffer.getvalue()


class FakeExtractor:
    """固定返回或固定抛错的提取器替身。"""

    def __init__(
        self,
        result: ExtractResult | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[Path] = []

    def extract(self, pdf_path: Path) -> ExtractResult:
        self.calls.append(pdf_path)
        if self.error is not None:
            raise self.error
        if self.result is None:
            raise AssertionError("FakeExtractor needs a result or an error")
        return self.result
