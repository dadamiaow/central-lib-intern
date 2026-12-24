"""测试共用数据与测试替身（不访问网络，不依赖本机样本）。"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from pypdf import PdfWriter

from clb.adapters.extractors.base import ExtractResult
from clb.adapters.metadata.pdf import PdfMetadataEvidence


def _build_sample_pdf_bytes() -> bytes:
    """生成一个可被 pypdf 读取的最小 PDF，供上传与轻量元数据测试共用。"""
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata(
        {
            "/Title": "TfR1 antibody binding",
            "/Subject": "Journal of Tests",
            "/CreationDate": "D:20260101000000Z",
            "/ModDate": "D:20260101000000Z",
        }
    )
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


SAMPLE_PDF_BYTES = _build_sample_pdf_bytes()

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


class FakePdfEvidenceReader:
    """固定返回或抛错的 PDF evidence reader 替身。"""

    def __init__(
        self,
        evidence: PdfMetadataEvidence | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.evidence = evidence
        self.error = error
        self.calls: list[Path] = []

    def read(self, pdf_path: Path) -> PdfMetadataEvidence:
        self.calls.append(pdf_path)
        if self.error is not None:
            raise self.error
        if self.evidence is None:
            raise AssertionError("FakePdfEvidenceReader needs evidence or error")
        return self.evidence


SAMPLE_CARD_OUTPUT: dict[str, object] = {
    "title": "TfR1 抗体结合研究",
    "tldr": "该文报道了 TfR1 抗体结合及 2026 年发表信息。",
    "sections": {
        "background": {
            "blocks": [
                {
                    "text": "TfR1 是转铁蛋白受体。",
                    "evidence": [
                        {
                            "kind": "text",
                            "quote": "TfR1 antibody binding",
                            "source_block_id": "p1-b1",
                        }
                    ],
                }
            ]
        },
        "methods": {
            "blocks": [
                {
                    "text": "研究发表于 2026 年。",
                    "evidence": [
                        {
                            "kind": "number",
                            "quote": "Published 2026",
                            "source_block_id": "p1-b2",
                            "value": 2026,
                            "unit": "year",
                        }
                    ],
                }
            ]
        },
        "results": {
            "blocks": [
                {
                    "text": "列表包含两个条目。",
                    "evidence": [
                        {
                            "kind": "text",
                            "quote": "one item two item",
                            "source_block_id": "p1-b3",
                        }
                    ],
                }
            ]
        },
        "conclusion": {
            "blocks": [
                {
                    "text": "第二页给出了段落内容。",
                    "evidence": [
                        {
                            "kind": "text",
                            "quote": "Second page paragraph.",
                            "source_block_id": "p2-b1",
                        }
                    ],
                }
            ]
        },
    },
    "tags": ["TfR1", "抗体", "布局测试"],
    "domain_tags": ["transferrin-receptor"],
}


def make_card_output(**overrides: object) -> dict[str, object]:
    """返回深拷贝的合法卡片输出，便于测试按需覆盖字段。"""
    import copy

    data = copy.deepcopy(SAMPLE_CARD_OUTPUT)
    data.update(overrides)
    return data


class FakeLLM:
    """固定返回卡片 JSON 或固定抛错的 LLM 替身。"""

    def __init__(
        self,
        response: dict[str, object] | None = None,
        *,
        error: Exception | None = None,
        generate_responses: list[dict[str, object] | Exception] | None = None,
        check_response: dict[str, object] | None = None,
        check_responses: list[dict[str, object] | Exception] | None = None,
        check_error: Exception | None = None,
        qa_response: dict[str, object] | None = None,
        qa_responses: list[dict[str, object] | Exception] | None = None,
        qa_error: Exception | None = None,
    ) -> None:
        self.response = response if response is not None else make_card_output()
        self.error = error
        self.generate_responses = generate_responses
        self.check_response: dict[str, object] = (
            check_response
            if check_response is not None
            else {"verdict": "pass", "reason": "与原文一致"}
        )
        self.check_responses = check_responses
        self.check_error = check_error
        self.qa_response: dict[str, object] = (
            qa_response if qa_response is not None else {"answer": "测试回答", "citations": []}
        )
        self.qa_responses = qa_responses
        self.qa_error = qa_error
        self.calls: list[tuple[str, str]] = []
        self.check_calls: list[tuple[str, str]] = []
        self.qa_calls: list[tuple[str, str]] = []

    def generate_card(self, *, system: str, user: str) -> dict[str, object]:
        self.calls.append((system, user))
        if self.generate_responses is not None:
            item = self.generate_responses[
                min(len(self.calls) - 1, len(self.generate_responses) - 1)
            ]
            if isinstance(item, Exception):
                raise item
            return item
        if self.error is not None:
            raise self.error
        return self.response

    def check_anchor(self, *, system: str, user: str) -> dict[str, object]:
        self.check_calls.append((system, user))
        if self.check_responses is not None:
            item = self.check_responses[
                min(len(self.check_calls) - 1, len(self.check_responses) - 1)
            ]
            if isinstance(item, Exception):
                raise item
            return item
        if self.check_error is not None:
            raise self.check_error
        return self.check_response

    def answer_question(self, *, system: str, user: str) -> dict[str, object]:
        self.qa_calls.append((system, user))
        if self.qa_responses is not None:
            item = self.qa_responses[min(len(self.qa_calls) - 1, len(self.qa_responses) - 1)]
            if isinstance(item, Exception):
                raise item
            return item
        if self.qa_error is not None:
            raise self.qa_error
        return self.qa_response
