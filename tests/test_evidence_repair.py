"""evidence 解析测试：确定性唯一块修正、歧义处理和定向 LLM 修复。"""

from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError
from support import FakeLLM

from clb.domain.anchors import AnchorResolutionError
from clb.domain.card_schema import CardOutput, SectionsOutput
from clb.domain.evidence_repair import MAX_REPAIR_ATTEMPTS, resolve_evidence_sections
from clb.domain.repair_schema import RepairOutput


def _layout() -> dict[str, object]:
    return {
        "blocks": [
            {
                "block_id": "p1-b1",
                "page": 1,
                "bbox": [0.0, 0.0, 10.0, 10.0],
                "text": "Alpha beta gamma.",
            },
            {
                "block_id": "p1-b2",
                "page": 1,
                "bbox": [0.0, 10.0, 10.0, 20.0],
                "text": "Delta epsilon zeta.",
            },
        ]
    }


def _sections(*, quote: str, source_block_id: str) -> SectionsOutput:
    payload = {
        "title": "测试卡片",
        "tldr": "测试摘要",
        "sections": {
            "background": {
                "blocks": [
                    {
                        "text": "卡片段落正文。",
                        "evidence": [
                            {
                                "kind": "text",
                                "quote": quote,
                                "source_block_id": source_block_id,
                            }
                        ],
                    }
                ]
            },
            "methods": {"blocks": [{"text": "方法段落。", "evidence": []}]},
            "results": {"blocks": [{"text": "结果段落。", "evidence": []}]},
            "conclusion": {"blocks": [{"text": "结论段落。", "evidence": []}]},
        },
        "tags": ["标签一", "标签二", "标签三"],
        "domain_tags": [],
    }
    return CardOutput.model_validate(payload).sections


def test_unique_other_block_is_corrected_without_llm(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sections = _sections(quote="Delta epsilon zeta.", source_block_id="p1-b1")
    llm = FakeLLM()

    with caplog.at_level(logging.WARNING):
        resolved = resolve_evidence_sections(
            sections=sections,
            layout=_layout(),
            llm=llm,
            card_id="card-test",
        )

    assert resolved.background.blocks[0].evidence[0].source_block_id == "p1-b2"
    assert llm.calls == []
    assert "evidence block corrected" in caplog.text
    assert "p1-b1" in caplog.text
    assert "p1-b2" in caplog.text


def test_ambiguous_quote_uses_repair_prompt_and_accepts_repair() -> None:
    layout = {
        "blocks": [
            {
                "block_id": "p1-b1",
                "page": 1,
                "bbox": [0.0, 0.0, 10.0, 10.0],
                "text": "Alpha beta gamma.",
            },
            {
                "block_id": "p1-b2",
                "page": 1,
                "bbox": [0.0, 10.0, 10.0, 20.0],
                "text": "Alpha beta gamma.",
            },
            {
                "block_id": "p1-b3",
                "page": 1,
                "bbox": [0.0, 20.0, 10.0, 30.0],
                "text": "Delta epsilon.",
            },
        ]
    }
    sections = _sections(quote="Alpha beta gamma.", source_block_id="p1-b3")
    llm = FakeLLM(
        generate_responses=[
            {
                "repairs": [
                    {
                        "id": "f1",
                        "quote": "Alpha beta gamma.",
                        "source_block_id": "p1-b2",
                    }
                ]
            }
        ]
    )

    resolved = resolve_evidence_sections(
        sections=sections,
        layout=layout,
        llm=llm,
        card_id="card-ambiguous",
    )

    assert resolved.background.blocks[0].evidence[0].source_block_id == "p1-b2"
    assert len(llm.calls) == 1
    assert "匹配到多个候选块" in llm.calls[0][1]
    assert "p1-b1" in llm.calls[0][1]
    assert "p1-b2" in llm.calls[0][1]


def test_unmatched_quote_is_repaired_by_llm(caplog: pytest.LogCaptureFixture) -> None:
    sections = _sections(quote="Missing quote.", source_block_id="p1-b1")
    llm = FakeLLM(
        generate_responses=[
            {
                "repairs": [
                    {
                        "id": "f1",
                        "quote": "Alpha beta gamma.",
                        "source_block_id": "p1-b1",
                    }
                ]
            }
        ]
    )

    with caplog.at_level(logging.WARNING):
        resolved = resolve_evidence_sections(
            sections=sections,
            layout=_layout(),
            llm=llm,
            card_id="card-repair",
        )

    evidence = resolved.background.blocks[0].evidence[0]
    assert evidence.quote == "Alpha beta gamma."
    assert evidence.source_block_id == "p1-b1"
    assert len(llm.calls) == 1
    assert "evidence repaired by LLM" in caplog.text


def test_repair_exhausts_attempts_and_keeps_anchor_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sections = _sections(quote="Missing quote.", source_block_id="p1-b1")
    llm = FakeLLM(generate_responses=[{"repairs": []}, {"repairs": []}])

    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(AnchorResolutionError, match="quote not found in block p1-b1") as exc,
    ):
        resolve_evidence_sections(
            sections=sections,
            layout=_layout(),
            llm=llm,
            card_id="card-fail",
        )

    assert "Missing quote." in str(exc.value)
    assert len(llm.calls) == MAX_REPAIR_ATTEMPTS
    assert "evidence repair exhausted" in caplog.text


def test_repair_output_rejects_duplicate_ids() -> None:
    with pytest.raises(ValidationError, match="duplicate repair id"):
        RepairOutput.model_validate(
            {
                "repairs": [
                    {"id": "f1", "quote": "Alpha", "source_block_id": "p1-b1"},
                    {"id": "f1", "quote": "Beta", "source_block_id": "p1-b2"},
                ]
            }
        )
