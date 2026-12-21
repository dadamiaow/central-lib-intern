"""MinerU 适配器与结果归一化测试（httpx.MockTransport，不访问网络）。"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from clb.adapters.extractors.base import ExtractResult
from clb.adapters.extractors.mineru import (
    MineruError,
    MineruExtractor,
    MineruParseError,
    normalize_content_list,
    parse_mineru_zip,
)
from clb.config import Settings, TimeoutSettings
from clb.domain.metadata import extract_minimal_metadata


def _make_zip(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_parse_mineru_zip_normalizes_text_title_list_and_bbox(sample_zip_bytes: bytes) -> None:
    result = parse_mineru_zip(sample_zip_bytes)

    assert result.engine == "mineru"
    assert result.pages == 2
    assert result.raw_zip == sample_zip_bytes
    assert result.markdown.startswith("# TfR1 antibody binding")

    layout = result.layout
    assert layout["source"] == "mineru"
    assert layout["coord"] == "pdf_points"
    assert layout["page_size"] == {"0": [612.0, 792.0], "1": [306.0, 396.0]}
    blocks = layout["blocks"]
    assert [block["block_id"] for block in blocks] == ["p1-b1", "p1-b2", "p1-b3", "p2-b1"]
    assert [block["type"] for block in blocks] == ["title", "text", "list", "text"]

    first = blocks[0]
    assert first["page"] == 1
    assert first["bbox"] == [61.2, 79.2, 550.8, 158.4]
    assert first["caption"] is None
    assert first["asset_ref"] is None
    assert first["source_ref"] == "abc_content_list.json#0"

    assert blocks[1]["bbox"] == [61.2, 174.24, 550.8, 205.92]
    assert blocks[2]["bbox"] == [61.2, 237.6, 306.0, 316.8]
    assert blocks[2]["text"] == "one item\ntwo item"

    second_page = blocks[3]
    assert second_page["page"] == 2
    assert second_page["bbox"] == [153.0, 198.0, 306.0, 396.0]


def _normalize_text_item(text: str, *, text_level: int | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "type": "text",
        "text": text,
        "bbox": [100, 100, 900, 120],
        "page_idx": 0,
    }
    if text_level is not None:
        item["text_level"] = text_level
    blocks = normalize_content_list([item], {"0": [612, 792]}, "a_content_list.json")
    assert len(blocks) == 1
    return blocks[0]


def test_parse_mineru_zip_extracts_figure_and_table_assets_in_reading_order() -> None:
    content_list = [
        {
            "type": "text",
            "text": "TfR1 antibody binding",
            "bbox": [100, 100, 900, 120],
            "page_idx": 0,
        },
        {
            "type": "image",
            "img_path": "images/first.jpg",
            "image_caption": ["Figure 1.", "Overview"],
            "bbox": [100, 200, 500, 400],
            "page_idx": 0,
        },
        {
            "type": "chart",
            "img_path": "images/second.jpg",
            "chart_caption": [],
            "bbox": [100, 450, 500, 650],
            "page_idx": 0,
        },
        {
            "type": "table",
            "img_path": "images/third.PNG",
            "table_caption": ["Table 1.", "Binding data"],
            "table_body": "<table><tr><td>1</td></tr></table>",
            "bbox": [100, 100, 900, 400],
            "page_idx": 1,
        },
        {
            "type": "image",
            "bbox": [100, 500, 200, 600],
            "page_idx": 1,
        },
    ]
    layout = json.dumps(
        {
            "pdf_info": [
                {"page_idx": 0, "page_size": [612, 792]},
                {"page_idx": 1, "page_size": [612, 792]},
            ]
        }
    )
    result = parse_mineru_zip(
        _make_zip(
            {
                "full.md": "# TfR1 antibody binding\n",
                "a_content_list.json": json.dumps(content_list),
                "layout.json": layout,
                "images/first.jpg": b"first-image",
                "images/second.jpg": b"second-image",
                "images/third.PNG": b"third-image",
                "images/unused.jpg": b"unused-image",
            }
        )
    )

    assert [
        (asset.kind, asset.page, asset.caption, asset.suffix, asset.data) for asset in result.assets
    ] == [
        ("figure", 1, "Figure 1. Overview", ".jpg", b"first-image"),
        ("figure", 1, "", ".jpg", b"second-image"),
        ("table", 2, "Table 1. Binding data", ".png", b"third-image"),
    ]


def test_parse_mineru_zip_rejects_unsafe_or_missing_asset_image() -> None:
    layout = json.dumps({"pdf_info": [{"page_idx": 0, "page_size": [612, 792]}]})
    text_item = {
        "type": "text",
        "text": "Title",
        "bbox": [100, 100, 900, 120],
        "page_idx": 0,
    }

    unsafe_item = {
        "type": "image",
        "img_path": "../escape.jpg",
        "bbox": [100, 200, 500, 400],
        "page_idx": 0,
    }
    with pytest.raises(MineruParseError, match="unsafe img_path"):
        parse_mineru_zip(
            _make_zip(
                {
                    "full.md": "# T\n",
                    "a_content_list.json": json.dumps([text_item, unsafe_item]),
                    "layout.json": layout,
                }
            )
        )

    missing_item = {
        "type": "table",
        "img_path": "images/missing.jpg",
        "table_caption": ["Table 1."],
        "bbox": [100, 200, 500, 400],
        "page_idx": 0,
    }
    with pytest.raises(MineruParseError, match="asset image missing from zip"):
        parse_mineru_zip(
            _make_zip(
                {
                    "full.md": "# T\n",
                    "a_content_list.json": json.dumps([text_item, missing_item]),
                    "layout.json": layout,
                }
            )
        )


def test_title_heuristic_warns_without_overwriting_parser_type() -> None:
    clean = _normalize_text_item("PK analysis of the mouse PK data", text_level=1)
    assert clean["type"] == "title"
    assert "type_warning" not in clean

    no_text_level = _normalize_text_item("Results")
    assert no_text_level["type"] == "text"
    assert "type_warning" not in no_text_level

    boundary = _normalize_text_item("x" * 160, text_level=1)
    assert boundary["type"] == "title"
    assert "type_warning" not in boundary

    suspicious_texts = [
        "Short body sentence was mislabeled by the parser.",
        "Is this a body question?",
        "中文正文句子。",
        "这是问号结尾的正文？",
        'A quoted sentence."',
        "A parenthetical statement.)",
        "A sentence with markup.<sup>12</sup>",
        "省略号结尾……",
        "x" * 161,
    ]
    for text in suspicious_texts:
        block = _normalize_text_item(text, text_level=1)
        assert block["type"] == "title"
        assert block.get("type_warning") == "title_looks_like_body", text


def test_title_warning_does_not_break_metadata_title_extraction() -> None:
    content_list = [
        {
            "type": "text",
            "text_level": 1,
            "text": "A long genuine title ending with a period.",
            "bbox": [100, 100, 900, 120],
            "page_idx": 0,
        }
    ]
    layout = json.dumps({"pdf_info": [{"page_idx": 0, "page_size": [612, 792]}]})
    result = parse_mineru_zip(
        _make_zip(
            {
                "full.md": "# Abstract\n",
                "a_content_list.json": json.dumps(content_list),
                "layout.json": layout,
            }
        )
    )
    assert result.layout["blocks"][0]["type"] == "title"
    assert result.layout["blocks"][0]["type_warning"] == "title_looks_like_body"
    minimal = extract_minimal_metadata(result)
    assert minimal.metadata_json["title"] == "A long genuine title ending with a period."


def test_parse_mineru_zip_rejects_missing_or_invalid_parts() -> None:
    with pytest.raises(MineruParseError, match="full.md"):
        parse_mineru_zip(_make_zip({"abc_content_list.json": "[]", "layout.json": "{}"}))

    with pytest.raises(MineruParseError, match="content_list"):
        parse_mineru_zip(_make_zip({"full.md": "# T", "layout.json": "{}"}))

    with pytest.raises(MineruParseError, match="original layout.json"):
        parse_mineru_zip(_make_zip({"full.md": "# T", "abc_content_list.json": "[]"}))

    layout = json.dumps({"pdf_info": [{"page_idx": 0, "page_size": [612, 792]}]})
    with pytest.raises(MineruParseError, match="invalid content_list"):
        parse_mineru_zip(
            _make_zip({"full.md": "# T", "a_content_list.json": "{bad", "layout.json": layout})
        )

    only_header = json.dumps([{"type": "header", "text": "H", "bbox": [0, 0, 1, 1], "page_idx": 0}])
    with pytest.raises(MineruParseError, match="no usable text blocks"):
        parse_mineru_zip(
            _make_zip({"full.md": "# T", "a_content_list.json": only_header, "layout.json": layout})
        )

    with pytest.raises(MineruParseError, match="valid zip"):
        parse_mineru_zip(b"not a zip")


def _mock_transport(
    zip_bytes: bytes,
    *,
    states: tuple[str, ...] = ("running", "done"),
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    calls: list[httpx.Request] = []
    state_index = {"value": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = str(request.url)
        if request.method == "POST" and url.endswith("/api/v4/file-urls/batch"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "batch_id": "batch-1",
                        "file_urls": ["https://upload.test/file"],
                    },
                },
            )
        if request.method == "PUT" and url == "https://upload.test/file":
            return httpx.Response(200)
        if request.method == "GET" and url.endswith("/api/v4/extract-results/batch/batch-1"):
            state = states[min(state_index["value"], len(states) - 1)]
            state_index["value"] += 1
            if state == "failed":
                item: dict[str, Any] = {
                    "file_name": "paper.pdf",
                    "state": "failed",
                    "err_msg": "remote boom",
                }
            else:
                item = {"file_name": "paper.pdf", "state": state}
                if state == "done":
                    item["full_zip_url"] = "https://cdn.test/result.zip"
            return httpx.Response(200, json={"code": 0, "data": {"extract_result": [item]}})
        if request.method == "GET" and url == "https://cdn.test/result.zip":
            return httpx.Response(200, content=zip_bytes)
        raise AssertionError(f"unexpected request: {request.method} {url}")

    return httpx.MockTransport(handler), calls


def test_mineru_client_full_flow(
    settings: Settings,
    sample_pdf_bytes: bytes,
    sample_zip_bytes: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MINERU_API_KEY", "test-key")
    transport, calls = _mock_transport(sample_zip_bytes)
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(sample_pdf_bytes)

    extractor = MineruExtractor(settings, transport=transport, sleep=lambda _: None)
    result = extractor.extract(pdf_path)

    assert isinstance(result, ExtractResult)
    assert result.pages == 2
    assert len(result.layout["blocks"]) == 4
    assert result.engine_version == settings.extraction.model_version

    assert [request.method for request in calls] == ["POST", "PUT", "GET", "GET", "GET"]
    batch_request = calls[0]
    assert batch_request.headers["authorization"] == "Bearer test-key"
    payload = json.loads(batch_request.content)
    assert payload["model_version"] == "pipeline"
    assert payload["language"] == "en"
    assert payload["enable_formula"] is True
    assert payload["enable_table"] is True
    assert payload["files"][0]["is_ocr"] is False
    assert payload["files"][0]["name"] == "paper.pdf"

    upload_request = calls[1]
    assert upload_request.content == sample_pdf_bytes
    assert "authorization" not in upload_request.headers
    assert upload_request.headers.get("content-type", "") == ""

    zip_request = calls[-1]
    assert "authorization" not in zip_request.headers


def test_mineru_client_reports_remote_failure_without_leaking_key(
    settings: Settings,
    sample_pdf_bytes: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MINERU_API_KEY", "super-secret-key")
    transport, _ = _mock_transport(b"", states=("failed",))
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(sample_pdf_bytes)

    extractor = MineruExtractor(settings, transport=transport, sleep=lambda _: None)
    with pytest.raises(MineruError, match="remote boom") as exc_info:
        extractor.extract(pdf_path)
    assert "super-secret-key" not in str(exc_info.value)


def test_mineru_client_times_out_while_polling(
    settings: Settings,
    sample_pdf_bytes: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MINERU_API_KEY", "test-key")
    transport, calls = _mock_transport(b"", states=("running",))
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(sample_pdf_bytes)
    clock = {"now": 0.0}

    def fake_sleep(seconds: float) -> None:
        clock["now"] += seconds

    short_settings = settings.model_copy(
        update={"timeouts": TimeoutSettings(extraction_seconds=5.0)}
    )
    extractor = MineruExtractor(
        short_settings,
        transport=transport,
        sleep=fake_sleep,
        monotonic=lambda: clock["now"],
    )
    with pytest.raises(MineruError, match="timed out"):
        extractor.extract(pdf_path)
    poll_requests = [request for request in calls if "/extract-results/" in str(request.url)]
    assert len(poll_requests) == 2


def test_mineru_client_requires_api_key_env(
    settings: Settings,
    sample_pdf_bytes: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MINERU_API_KEY", raising=False)
    transport, _ = _mock_transport(b"")
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(sample_pdf_bytes)

    extractor = MineruExtractor(settings, transport=transport, sleep=lambda _: None)
    with pytest.raises(MineruError, match="MINERU_API_KEY"):
        extractor.extract(pdf_path)
