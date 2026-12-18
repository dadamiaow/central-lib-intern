"""最小元数据提取测试。"""

from __future__ import annotations

from clb.adapters.extractors.base import ExtractResult
from clb.domain.metadata import extract_minimal_metadata


def test_extract_minimal_metadata_from_result(sample_result: ExtractResult) -> None:
    minimal = extract_minimal_metadata(sample_result)

    assert minimal.status == "ok"
    assert minimal.missing == ()
    assert minimal.metadata_json == {
        "title": "TfR1 antibody binding",
        "kind": "paper",
        "doi": None,
        "year": 2026,
        "authors": [],
        "journal": None,
        "pmid": None,
        "arxiv_id": None,
    }


def test_missing_year_marks_incomplete() -> None:
    result = ExtractResult(
        markdown="# Title only\n\nNo year here.",
        layout={
            "blocks": [
                {
                    "block_id": "p1-b1",
                    "page": 1,
                    "type": "title",
                    "text": "Title only",
                    "bbox": [0, 0, 1, 1],
                    "caption": None,
                    "asset_ref": None,
                    "source_ref": "x#0",
                }
            ]
        },
        pages=1,
    )
    minimal = extract_minimal_metadata(result)

    assert minimal.status == "incomplete"
    assert minimal.missing == ("year",)
    assert minimal.metadata_json["title"] == "Title only"
    assert minimal.metadata_json["year"] is None


def test_title_falls_back_to_markdown_first_line() -> None:
    result = ExtractResult(
        markdown="# A markdown title\n\nbody 2025", layout={"blocks": []}, pages=1
    )
    minimal = extract_minimal_metadata(result)

    assert minimal.metadata_json["title"] == "A markdown title"
    assert minimal.metadata_json["year"] == 2025


def test_copyright_year_takes_precedence_over_received_year() -> None:
    result = ExtractResult(
        markdown="# A markdown title\n\nbody has 1:2000 dilution",
        layout={
            "blocks": [
                {
                    "block_id": "p1-b1",
                    "page": 1,
                    "type": "title",
                    "text": "A markdown title",
                    "bbox": [0, 0, 1, 1],
                    "caption": None,
                    "asset_ref": None,
                    "source_ref": "x#0",
                }
            ]
        },
        pages=1,
        metadata_text="Received: December 12, 2024. © The Author(s) 2026. Published by OUP.",
    )
    minimal = extract_minimal_metadata(result)

    assert minimal.status == "ok"
    assert minimal.metadata_json["year"] == 2026
