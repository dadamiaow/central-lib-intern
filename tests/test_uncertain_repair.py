"""uncertain 锚点自动局部修复测试：改写、拆句补锚点、回滚与非文本跳过。"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM, make_card_output

from clb.adapters.extractors.base import ExtractResult
from clb.config import Settings
from clb.db.models import Anchor, Card, Check, Paper
from clb.domain.cards import compute_indexable
from clb.main import create_app

UNCERTAIN = {"verdict": "uncertain", "reason": "卡片陈述超出原文支持范围"}
PASS = {"verdict": "pass", "reason": "与原文一致"}


def _single_evidence_card(
    *,
    block_text: str = "旧句子。",
    quote: str = "TfR1 antibody binding",
    source_block_id: str = "p1-b1",
    kind: str = "text",
    value: float | None = None,
    unit: str | None = None,
) -> dict[str, object]:
    payload = make_card_output()
    evidence: dict[str, object] = {
        "kind": kind,
        "quote": quote,
        "source_block_id": source_block_id,
    }
    if kind == "number":
        evidence["value"] = value
        evidence["unit"] = unit
    payload["sections"]["background"]["blocks"] = [{"text": block_text, "evidence": [evidence]}]
    for section in ("methods", "results", "conclusion"):
        payload["sections"][section]["blocks"] = [{"text": f"{section} 概括。", "evidence": []}]
    return payload


def _upload(
    settings: Settings,
    sample_result: ExtractResult,
    llm: FakeLLM,
) -> dict[str, object]:
    app = create_app(settings, extractor=FakeExtractor(sample_result), llm=llm)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intake/file",
            files={"file": ("paper.pdf", SAMPLE_PDF_BYTES, "application/pdf")},
            data={"actor": "alice"},
        )
        assert response.status_code == 202
        intake_id = response.json()["intake_id"]
        return client.get(f"/api/v1/intakes/{intake_id}").json()


def test_uncertain_repair_rewrites_sentence_and_rechecks_block(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    caplog: pytest.LogCaptureFixture,
) -> None:
    card_payload = _single_evidence_card(block_text="旧句子。")
    repair_payload = {
        "repairs": [
            {
                "id": "u1",
                "block_id": "b1",
                "old_sentence": "旧句子。",
                "new_sentences": [
                    {
                        "text": "TfR1 抗体结合研究。",
                        "quote": "TfR1 antibody binding",
                        "source_block_id": "p1-b1",
                    }
                ],
            }
        ]
    }
    llm = FakeLLM(
        generate_responses=[card_payload, repair_payload],
        check_responses=[UNCERTAIN, PASS],
    )

    with caplog.at_level(logging.WARNING):
        intake = _upload(settings, sample_result, llm)

    with session_factory() as session:
        paper = session.get(Paper, intake["paper_id"])
        assert paper is not None and paper.stage == "checked"
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        block = card.body_json["sections"][0]["blocks"][0]
        assert block["text"] == "TfR1 抗体结合研究。"
        anchors = session.scalars(select(Anchor)).all()
        assert len(anchors) == 1
        assert anchors[0].state == "verified"
        assert anchors[0].quote == "TfR1 antibody binding"
        checks = session.scalars(select(Check)).all()
        assert [row.verdict for row in checks] == ["uncertain", "pass"]
        assert compute_indexable(session, card) is True

    assert len(llm.calls) == 2
    assert len(llm.check_calls) == 2
    assert "卡片段落：旧句子。" in llm.calls[1][1]
    assert "校验理由：卡片陈述超出原文支持范围" in llm.calls[1][1]
    assert "uncertain evidence repaired" in caplog.text
    assert "旧句子。" in caplog.text


def test_uncertain_repair_can_split_sentence_and_add_anchor(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    card_payload = _single_evidence_card(block_text="旧句子。")
    repair_payload = {
        "repairs": [
            {
                "id": "u1",
                "block_id": "b1",
                "old_sentence": "旧句子。",
                "new_sentences": [
                    {
                        "text": "TfR1 抗体结合研究。",
                        "quote": "TfR1 antibody binding",
                        "source_block_id": "p1-b1",
                    },
                    {
                        "text": "该研究发表于 Published 2026 in Journal of Tests。",
                        "quote": "Published 2026 in Journal of Tests.",
                        "source_block_id": "p1-b2",
                    },
                ],
            }
        ]
    }
    llm = FakeLLM(
        generate_responses=[card_payload, repair_payload],
        check_responses=[UNCERTAIN, PASS, PASS],
    )

    _upload(settings, sample_result, llm)

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        block = card.body_json["sections"][0]["blocks"][0]
        assert (
            block["text"] == "TfR1 抗体结合研究。该研究发表于 Published 2026 in Journal of Tests。"
        )
        assert len(block["refs"]) == 2
        anchors = {anchor.anchor_id: anchor for anchor in session.scalars(select(Anchor)).all()}
        assert len(anchors) == 2
        ordered = [anchors[ref] for ref in block["refs"]]
        assert [anchor.quote for anchor in ordered] == [
            "TfR1 antibody binding",
            "Published 2026 in Journal of Tests.",
        ]
        assert all(anchor.state == "verified" for anchor in ordered)
        assert ordered[1].source_page == 1
        assert compute_indexable(session, card) is True

    assert len(llm.calls) == 2
    assert len(llm.check_calls) == 3


def test_uncertain_repair_rolls_back_when_recheck_still_uncertain(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    caplog: pytest.LogCaptureFixture,
) -> None:
    card_payload = _single_evidence_card(block_text="旧句子。")
    repair_payload = {
        "repairs": [
            {
                "id": "u1",
                "block_id": "b1",
                "old_sentence": "旧句子。",
                "new_sentences": [
                    {
                        "text": "改写后的句子。",
                        "quote": "TfR1 antibody binding",
                        "source_block_id": "p1-b1",
                    }
                ],
            }
        ]
    }
    llm = FakeLLM(
        generate_responses=[card_payload, repair_payload],
        check_responses=[UNCERTAIN, UNCERTAIN, UNCERTAIN],
    )

    with caplog.at_level(logging.WARNING):
        _upload(settings, sample_result, llm)

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        block = card.body_json["sections"][0]["blocks"][0]
        assert block["text"] == "旧句子。"
        anchors = session.scalars(select(Anchor)).all()
        assert len(anchors) == 1
        assert anchors[0].state == "extracted"
        assert anchors[0].quote == "TfR1 antibody binding"
        assert session.scalars(select(Check)).all()[0].verdict == "uncertain"
        assert len(session.scalars(select(Check)).all()) == 1
        assert compute_indexable(session, card) is False

    assert len(llm.calls) == 3
    assert len(llm.check_calls) == 3
    assert "uncertain repair rolled back" in caplog.text


def test_uncertain_number_anchor_is_not_sent_to_text_repair(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    card_payload = _single_evidence_card(
        block_text="研究发表于2026年。",
        quote="Published 2026 in Journal of Tests.",
        source_block_id="p1-b2",
        kind="number",
        value=2026,
        unit="year",
    )
    llm = FakeLLM(
        generate_responses=[card_payload],
        check_responses=[UNCERTAIN],
    )

    _upload(settings, sample_result, llm)

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        block = card.body_json["sections"][0]["blocks"][0]
        assert block["text"] == "研究发表于2026年。"
        anchor = session.scalars(select(Anchor)).one()
        assert anchor.kind == "number"
        assert anchor.state == "extracted"
        assert compute_indexable(session, card) is False

    assert len(llm.calls) == 1
    assert len(llm.check_calls) == 1
