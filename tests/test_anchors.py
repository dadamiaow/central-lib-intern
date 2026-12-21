"""锚点定位与卡片输出结构校验的单元测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from support import make_card_output

from clb.adapters.extractors.base import ExtractResult
from clb.domain.anchors import (
    AnchorResolutionError,
    build_card_body_and_anchors,
    normalize_for_match,
)
from clb.domain.card_schema import CardOutput


def test_normalize_for_match_handles_whitespace_dashes_and_linebreak_hyphen() -> None:
    assert normalize_for_match("one item\ntwo   item") == "one item two item"
    assert normalize_for_match("TfR1‐Mediated  Dimer") == normalize_for_match(
        "TfR1 - Mediated Dimer"
    )
    assert normalize_for_match("transfer-\nrin") == "transferrin"
    assert normalize_for_match("A" + chr(0x00AD) + "B" + chr(0x200B) + "C") == "ABC"


def test_card_output_schema_rejects_missing_section_and_bad_evidence() -> None:
    missing_section = make_card_output()
    sections = missing_section["sections"]
    assert isinstance(sections, dict)
    del sections["conclusion"]
    with pytest.raises(ValidationError):
        CardOutput.model_validate(missing_section)

    bad_number = make_card_output()
    sections = bad_number["sections"]
    assert isinstance(sections, dict)
    evidence = sections["methods"]["blocks"][0]["evidence"][0]
    del evidence["value"]
    with pytest.raises(ValidationError):
        CardOutput.model_validate(bad_number)

    bad_tags = make_card_output(tags=["only", "two"])
    with pytest.raises(ValidationError):
        CardOutput.model_validate(bad_tags)


def test_build_card_body_and_anchors_locates_every_evidence(
    sample_result: ExtractResult,
) -> None:
    output = CardOutput.model_validate(make_card_output())

    body_json, anchors = build_card_body_and_anchors(
        card_id="01JCARD0000000000000000000",
        source_file_id="01JFILE0000000000000000000",
        layout=sample_result.layout,
        sections=output.sections,
    )

    assert body_json["schema"] == 1
    sections = body_json["sections"]
    assert [section["key"] for section in sections] == [
        "background",
        "methods",
        "results",
        "conclusion",
    ]
    assert [section["heading"] for section in sections] == ["背景", "方法", "结果", "结论"]
    body_blocks = [block for section in sections for block in section["blocks"]]
    assert [block["id"] for block in body_blocks] == ["b1", "b2", "b3", "b4"]
    assert all(len(block["refs"]) == 1 for block in body_blocks)
    assert [ref for block in body_blocks for ref in block["refs"]] == [
        anchor.anchor_id for anchor in anchors
    ]

    assert len(anchors) == 4
    first, second, third, fourth = anchors
    assert all(anchor.state == "extracted" for anchor in anchors)
    assert all(anchor.card_id == "01JCARD0000000000000000000" for anchor in anchors)
    assert all(anchor.source_file_id == "01JFILE0000000000000000000" for anchor in anchors)
    assert [anchor.block_id for anchor in anchors] == ["b1", "b2", "b3", "b4"]
    assert [anchor.kind for anchor in anchors] == ["text", "number", "text", "text"]
    assert first.source_page == 1
    assert first.source_rect == [61.2, 79.2, 550.8, 158.4]
    assert first.quote == "TfR1 antibody binding"
    assert second.value == 2026
    assert second.unit == "year"
    assert second.source_page == 1
    assert second.source_rect == [61.2, 174.24, 550.8, 205.92]
    assert third.quote == "one item two item"
    assert third.source_rect == [61.2, 237.6, 306.0, 316.8]
    assert fourth.source_page == 2
    assert fourth.source_rect == [153.0, 198.0, 306.0, 396.0]


def test_missing_block_or_quote_raises_resolution_error(sample_result: ExtractResult) -> None:
    missing_block = make_card_output()
    missing_block["sections"]["background"]["blocks"][0]["evidence"][0]["source_block_id"] = "p9-b9"
    with pytest.raises(AnchorResolutionError, match="source_block_id not found: p9-b9"):
        build_card_body_and_anchors(
            card_id="card",
            source_file_id="file",
            layout=sample_result.layout,
            sections=CardOutput.model_validate(missing_block).sections,
        )

    bad_quote = make_card_output()
    bad_quote["sections"]["background"]["blocks"][0]["evidence"][0]["quote"] = (
        "totally fabricated quote"
    )
    with pytest.raises(AnchorResolutionError, match="quote not found in block p1-b1") as exc_info:
        build_card_body_and_anchors(
            card_id="card",
            source_file_id="file",
            layout=sample_result.layout,
            sections=CardOutput.model_validate(bad_quote).sections,
        )
    assert "totally fabricated quote" in str(exc_info.value)


def test_resolution_error_previews_long_quote(sample_result: ExtractResult) -> None:
    long_quote = "fabricated " + "word " * 40
    bad_quote = make_card_output()
    bad_quote["sections"]["background"]["blocks"][0]["evidence"][0]["quote"] = long_quote

    with pytest.raises(AnchorResolutionError) as exc_info:
        build_card_body_and_anchors(
            card_id="card",
            source_file_id="file",
            layout=sample_result.layout,
            sections=CardOutput.model_validate(bad_quote).sections,
        )

    message = str(exc_info.value)
    assert message.startswith("quote not found in block p1-b1: ")
    assert "fabricated word word" in message
    assert "…" in message
    assert len(message) < len(long_quote) + 50
