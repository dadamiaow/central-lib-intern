"""阶段 5 真实数据回归：标题/正文混淆、text_level 误标、多锚点段落和数字证据。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM

from clb.adapters.embeddings import FakeEmbedder
from clb.adapters.extractors.base import ExtractResult
from clb.adapters.extractors.mineru import normalize_content_list
from clb.config import Settings
from clb.db.models import Anchor, Card, Check
from clb.domain.anchors import (
    AnchorResolutionError,
    build_card_body_and_anchors,
    normalize_for_match,
)
from clb.domain.card_schema import CardOutput
from clb.domain.cards import compute_indexable
from clb.domain.metadata import extract_minimal_metadata
from clb.main import create_app
from clb.prompts.card_v1 import build_card_prompt

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "prompt_regression.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _blocks_by_id(fixture: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {block["block_id"]: block for block in fixture["layout_blocks"]}


def _card_payload(card_text: str, evidence: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "title": "回归测试卡片",
        "tldr": "回归测试摘要",
        "sections": {
            "background": {"blocks": [{"text": card_text, "evidence": evidence}]},
            "methods": {"blocks": [{"text": "方法概括。", "evidence": []}]},
            "results": {"blocks": [{"text": "结果概括。", "evidence": []}]},
            "conclusion": {"blocks": [{"text": "结论概括。", "evidence": []}]},
        },
        "tags": ["TfR1", "回归", "测试"],
        "domain_tags": [],
    }


def _extract_result(fixture: dict[str, Any]) -> ExtractResult:
    return ExtractResult(
        markdown="# Fixture paper\n\n© 2026\n",
        layout={
            "source": "mineru",
            "coord": "pdf_points",
            "page_size": {
                "1": [612, 792],
                "2": [612, 792],
                "7": [612, 792],
                "12": [612, 792],
                "13": [612, 792],
                "15": [612, 792],
            },
            "blocks": fixture["layout_blocks"],
        },
        pages=13,
        raw_zip=b"",
        engine="mineru",
        metadata_text="© 2026",
    )


def _upload(
    settings: Settings,
    fixture: dict[str, Any],
    llm: FakeLLM,
) -> dict[str, Any]:
    app = create_app(
        settings,
        extractor=FakeExtractor(_extract_result(fixture)),
        llm=llm,
        embedder=FakeEmbedder(),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intake/file",
            files={"file": ("paper.pdf", SAMPLE_PDF_BYTES, "application/pdf")},
            data={"actor": "alice"},
        )
        assert response.status_code == 202
        intake_id = response.json()["intake_id"]
        return client.get(f"/api/v1/intakes/{intake_id}").json()


def test_fixture_layout_blocks_keep_real_provenance() -> None:
    fixture = _fixture()
    by_id = _blocks_by_id(fixture)

    stage5_ref = "d992452c-a85c-4a56-9898-59ea574baa04_content_list.json"
    stage6a_ref = "0c851e5b-7865-4212-b88d-055d5693a506_content_list.json"
    assert {block_id: block["source_ref"] for block_id, block in by_id.items()} == {
        "p13-b7": f"{stage5_ref}#132",
        "p13-b8": f"{stage5_ref}#133",
        "p2-b5": f"{stage5_ref}#23",
        "p12-b3": f"{stage5_ref}#113",
        "p12-b11": f"{stage5_ref}#121",
        "p1-b7": f"{stage6a_ref}#6",
        "p1-b8": f"{stage6a_ref}#7",
        "p2-b4": f"{stage6a_ref}#21",
        "p2-b6": f"{stage6a_ref}#24",
        "p7-b4": f"{stage6a_ref}#125",
        "p15-b4": f"{stage6a_ref}#243",
    }
    for case in fixture["cases"].values():
        if "evidence" not in case:
            continue
        evidences = case["evidence"] if isinstance(case["evidence"], list) else [case["evidence"]]
        for evidence in evidences:
            block_text = by_id[evidence["source_block_id"]]["text"]
            assert normalize_for_match(evidence["quote"]) in normalize_for_match(block_text)


def test_real_fixture_prompt_treats_block_types_as_advisory() -> None:
    fixture = _fixture()
    prompt = build_card_prompt({"blocks": fixture["layout_blocks"]}, [])

    assert "[p13-b7] (title) PK analysis of the mouse PK data" in prompt.user
    assert (
        "[p13-b8] (text) Since the long-term PK study employed destructive sampling" in prompt.user
    )
    assert "只是解析器给出的类型提示，可能有误" in prompt.user
    assert "标有“类型可疑”的块尤其要以块内文本为准" in prompt.user
    assert "判断依据是 quote 是否逐字出现在该块文本中" in prompt.user
    assert "不要把同页标题块当作正文块" not in prompt.user

    suspicious = {**fixture["layout_blocks"][0], "type_warning": "title_looks_like_body"}
    warned_prompt = build_card_prompt({"blocks": [suspicious]}, [])
    assert "[p13-b7] (title，类型可疑) PK analysis of the mouse PK data" in warned_prompt.user


def test_real_fixture_misclassified_text_level_keeps_type_and_warns() -> None:
    fixture = _fixture()
    case = fixture["cases"]["misclassified_body_text"]

    blocks = normalize_content_list(
        [case["content_list_item"]],
        {"12": case["page_size"]},
        "a_content_list.json",
    )

    assert len(blocks) == 1
    assert blocks[0]["type"] == case["expected_type"]
    assert blocks[0]["type_warning"] == case["expected_warning"]
    assert blocks[0]["text"] == case["content_list_item"]["text"]
    assert blocks[0]["page"] == 13
    assert blocks[0]["source_ref"] == "a_content_list.json#0"


def test_title_warning_does_not_break_metadata_title_extraction() -> None:
    result = ExtractResult(
        markdown="REPORT\n\nABSTRACT\n",
        layout={
            "blocks": [
                {
                    "block_id": "p1-b1",
                    "page": 1,
                    "type": "title",
                    "type_warning": "title_looks_like_body",
                    "text": "A long genuine paper title ending with a period.",
                    "bbox": [0, 0, 100, 10],
                    "source_ref": "x#0",
                },
                {
                    "block_id": "p1-b2",
                    "page": 1,
                    "type": "title",
                    "text": "ABSTRACT",
                    "bbox": [0, 20, 100, 30],
                    "source_ref": "x#1",
                },
            ]
        },
        pages=1,
        metadata_text="© 2026",
    )
    minimal = extract_minimal_metadata(result)

    assert minimal.metadata_json["title"] == "A long genuine paper title ending with a period."


def test_real_fixture_title_body_quote_must_match_source_block() -> None:
    fixture = _fixture()
    layout = {"blocks": fixture["layout_blocks"]}
    case = fixture["cases"]["title_body_confusion"]
    wrong_evidence = {
        "kind": "text",
        "quote": case["quote"],
        "source_block_id": case["wrong_source_block_id"],
    }
    with pytest.raises(AnchorResolutionError, match="quote not found in block p13-b7"):
        build_card_body_and_anchors(
            card_id="card-regression",
            source_file_id="file-regression",
            layout=layout,
            sections=CardOutput.model_validate(
                _card_payload("标题与正文混淆的回归段落。", [wrong_evidence])
            ).sections,
        )

    right_evidence = {**wrong_evidence, "source_block_id": case["correct_source_block_id"]}
    _body, anchors = build_card_body_and_anchors(
        card_id="card-regression",
        source_file_id="file-regression",
        layout=layout,
        sections=CardOutput.model_validate(
            _card_payload("脑/血浆比值通过将脑内抗体浓度除以血浆浓度计算。", [right_evidence])
        ).sections,
    )
    assert len(anchors) == 1
    assert anchors[0].source_page == 13
    assert anchors[0].source_rect == [66.64, 647.88, 525.98, 739.87]
    assert anchors[0].quote == case["quote"]


def test_real_fixture_multi_anchor_check_flow(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    fixture = _fixture()
    by_id = _blocks_by_id(fixture)
    case = fixture["cases"]["multi_anchor_paragraph"]
    llm = FakeLLM(response=_card_payload(case["card_text"], case["evidence"]))

    intake = _upload(settings, fixture, llm)
    assert intake["decision"] == "create_paper"
    paper_id = intake["paper_id"]

    with session_factory() as session:
        card = session.scalars(select(Card).where(Card.paper_id == paper_id)).one()
        assert card.status == "ok"
        anchors = session.scalars(select(Anchor).where(Anchor.card_id == card.card_id)).all()
        assert len(anchors) == 2
        assert [anchor.kind for anchor in anchors] == ["text", "number"]
        number_anchor = next(anchor for anchor in anchors if anchor.kind == "number")
        assert number_anchor.value == 2.0
        assert number_anchor.unit == "mg/kg"
        assert all(anchor.state == "verified" for anchor in anchors)
        assert compute_indexable(session, card) is True
        body_block = card.body_json["sections"][0]["blocks"][0]
        assert body_block["refs"] == [anchor.anchor_id for anchor in anchors]

        anchors_by_id = {anchor.anchor_id: anchor for anchor in anchors}
        evidence_by_quote = {item["quote"]: item for item in case["evidence"]}
        checks = session.scalars(
            select(Check).where(Check.anchor_id.in_(list(anchors_by_id)))
        ).all()
        assert len(checks) == 2
        assert all(check.verdict == "pass" for check in checks)
        assert all(check.card_text == case["card_text"] for check in checks)
        for check in checks:
            evidence_item = evidence_by_quote[anchors_by_id[check.anchor_id].quote]
            assert check.source_text == by_id[evidence_item["source_block_id"]]["text"]

    assert len(llm.check_calls) == 2
    for (system, user), evidence in zip(llm.check_calls, case["evidence"], strict=True):
        assert "段落其余内容由其他锚点或人工复核负责" in system
        assert f"<<<QUOTE\n{evidence['quote']}\nQUOTE" in user
        assert by_id[evidence["source_block_id"]]["text"] in user
        assert case["card_text"] in user
        assert f"锚点类型：{evidence['kind']}" in user
        if evidence["kind"] == "number":
            assert "卡片标注数值：2.0" in user
            assert "卡片标注单位：mg/kg" in user


def test_real_fixture_multi_sentence_paragraph_keeps_ordered_anchors(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    """新段落粒度回归：3 句主题段落、2 句有证据、1 句过渡无锚点，证据顺序对应句序。"""
    fixture = _fixture()
    by_id = _blocks_by_id(fixture)
    card_text = (
        "铁死亡是由过量膜脂质过氧化引起的铁依赖性细胞死亡。"
        "体内检测铁死亡细胞仍具挑战。"
        "TfR1 的 3R 二聚体是脂质过氧化的特异性指标。"
    )
    evidence = [
        {
            "kind": "text",
            "quote": (
                "Ferroptosis is an iron-dependent type of cell death caused by "
                "excessive membrane lipid peroxidation."
            ),
            "source_block_id": "p1-b7",
        },
        {
            "kind": "text",
            "quote": (
                "Here we discover that a reducing reagent-resistant (3R) dimer of the "
                "transferrin receptor 1 (TfR1) is a highly specific indicator for lipid "
                "peroxidation."
            ),
            "source_block_id": "p1-b7",
        },
    ]
    for item in evidence:
        assert normalize_for_match(item["quote"]) in normalize_for_match(
            by_id[item["source_block_id"]]["text"]
        )

    llm = FakeLLM(response=_card_payload(card_text, evidence))
    intake = _upload(settings, fixture, llm)
    assert intake["decision"] == "create_paper"
    paper_id = intake["paper_id"]

    with session_factory() as session:
        card = session.scalars(select(Card).where(Card.paper_id == paper_id)).one()
        assert card.status == "ok"
        body_block = card.body_json["sections"][0]["blocks"][0]
        assert body_block["text"] == card_text
        anchors = session.scalars(select(Anchor).where(Anchor.card_id == card.card_id)).all()
        anchors_by_id = {anchor.anchor_id: anchor for anchor in anchors}
        ordered = [anchors_by_id[ref] for ref in body_block["refs"]]
        assert [anchor.quote for anchor in ordered] == [item["quote"] for item in evidence]
        assert all(anchor.state == "verified" for anchor in anchors)
        checks = session.scalars(
            select(Check).where(Check.anchor_id.in_(list(anchors_by_id)))
        ).all()
        assert len(checks) == 2
        assert all(check.card_text == card_text for check in checks)

    assert len(llm.check_calls) == 2
    for _system, user in llm.check_calls:
        assert card_text in user
        assert by_id["p1-b7"]["text"] in user


def test_real_fixture_unmentioned_number_check_flow(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    fixture = _fixture()
    by_id = _blocks_by_id(fixture)
    case = fixture["cases"]["unmentioned_number_evidence"]
    evidence = case["evidence"]
    assert "25" not in case["card_text"]
    assert "mmol/L" not in case["card_text"]

    prompt = build_card_prompt({"blocks": fixture["layout_blocks"]}, [])
    assert "kind=number 的 value 和 unit 必须在段落正文中明确写出" in prompt.user

    llm = FakeLLM(
        response=_card_payload(case["card_text"], [evidence]),
        check_response={"verdict": "uncertain", "reason": "卡片段落未出现 25 mmol/L 数值"},
    )
    intake = _upload(settings, fixture, llm)
    assert intake["decision"] == "create_paper"
    paper_id = intake["paper_id"]

    with session_factory() as session:
        card = session.scalars(select(Card).where(Card.paper_id == paper_id)).one()
        assert card.status == "ok"
        anchor = session.scalars(select(Anchor).where(Anchor.card_id == card.card_id)).one()
        assert anchor.kind == "number"
        assert anchor.value == 25.0
        assert anchor.unit == "mmol/L"
        assert anchor.state == "extracted"
        assert anchor.quote == evidence["quote"]
        check = session.scalars(select(Check).where(Check.anchor_id == anchor.anchor_id)).one()
        assert check.verdict == "uncertain"
        assert check.card_text == case["card_text"]
        assert compute_indexable(session, card) is False

    assert len(llm.check_calls) == 1
    system, user = llm.check_calls[0]
    assert "段落其余内容由其他锚点或人工复核负责" in system
    assert case["card_text"] in user
    assert f"<<<QUOTE\n{evidence['quote']}\nQUOTE" in user
    assert by_id[evidence["source_block_id"]]["text"] in user
    assert "锚点类型：number" in user
    assert "卡片标注数值：25.0" in user
    assert "卡片标注单位：mmol/L" in user


VERDICT_TO_STATE = {
    "pass": "verified",
    "fail": "disputed",
    "uncertain": "extracted",
}


@pytest.mark.parametrize(
    "case_name",
    [
        "multi_evidence_same_sentence",
        "condition_comparison",
        "partial_evidence",
        "unmentioned_text_evidence",
        "ratio_wording",
    ],
)
def test_real_fixture_stage6a_check_flow(
    settings: Settings,
    session_factory: sessionmaker[Session],
    case_name: str,
) -> None:
    fixture = _fixture()
    by_id = _blocks_by_id(fixture)
    case = fixture["cases"][case_name]
    evidence = case["evidence"]
    recorded_checks = case["recorded_checks"]
    assert len(recorded_checks) == len(evidence)

    llm = FakeLLM(
        response=_card_payload(case["card_text"], evidence),
        check_responses=recorded_checks,
    )
    intake = _upload(settings, fixture, llm)
    assert intake["decision"] == "create_paper"
    paper_id = intake["paper_id"]

    with session_factory() as session:
        card = session.scalars(select(Card).where(Card.paper_id == paper_id)).one()
        assert card.status == "ok"
        body_block = card.body_json["sections"][0]["blocks"][0]
        assert body_block["text"] == case["card_text"]
        anchors = session.scalars(select(Anchor).where(Anchor.card_id == card.card_id)).all()
        anchors_by_id = {anchor.anchor_id: anchor for anchor in anchors}
        ordered = [anchors_by_id[ref] for ref in body_block["refs"]]
        assert len(ordered) == len(evidence)
        checks = session.scalars(
            select(Check).where(Check.anchor_id.in_(list(anchors_by_id)))
        ).all()
        checks_by_anchor = {row.anchor_id: row for row in checks}
        assert len(checks_by_anchor) == len(evidence)

        for anchor, item, recorded in zip(ordered, evidence, recorded_checks, strict=True):
            assert anchor.quote == item["quote"]
            assert anchor.state == VERDICT_TO_STATE[recorded["verdict"]]
            check = checks_by_anchor[anchor.anchor_id]
            assert check.verdict == recorded["verdict"]
            assert check.reason == recorded["reason"]
            assert check.card_text == case["card_text"]
            assert check.source_text == by_id[item["source_block_id"]]["text"]

        assert compute_indexable(session, card) is False
        if case_name == "unmentioned_text_evidence":
            assert evidence[0]["quote"] not in case["card_text"]

    assert len(llm.check_calls) == len(evidence)
    for system, user in llm.check_calls:
        matching = [item for item in evidence if f"<<<QUOTE\n{item['quote']}\nQUOTE" in user]
        assert len(matching) == 1
        item = matching[0]
        assert case["card_text"] in user
        assert by_id[item["source_block_id"]]["text"] in user
        assert "本次只核对与锚点对应的那一部分陈述" in system
