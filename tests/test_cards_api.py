"""阶段 2 卡片生成、锚点定位、失败记录与 API-303/304 测试。"""

from __future__ import annotations

import copy
import hashlib
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM, make_card_output

from clb.adapters.extractors.base import ExtractResult
from clb.adapters.llm import LLMError, LLMResponseFormatError
from clb.config import Settings
from clb.core.ids import new_id
from clb.db.models import Anchor, Card, Extraction, Failure, File, Paper
from clb.domain.cards import compute_indexable, compute_indexable_many
from clb.domain.pipeline import advance_paper
from clb.main import create_app


def _upload(settings: Settings, sample_result: ExtractResult, llm: FakeLLM) -> dict[str, Any]:
    extractor = FakeExtractor(sample_result)
    app = create_app(settings, extractor=extractor, llm=llm)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intakes/file",
            files={"file": ("paper.pdf", SAMPLE_PDF_BYTES, "application/pdf")},
            data={"actor": "alice"},
        )
        assert response.status_code == 202
        intake_id = response.json()["id"]
        return client.get(f"/api/v1/intakes/{intake_id}").json()


def _card_failures(session: Session) -> list[Failure]:
    return list(
        session.scalars(
            select(Failure).where(Failure.module == "cards").order_by(Failure.first_seen_at)
        ).all()
    )


def test_upload_generates_card_with_anchors_and_api_303_304(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    fake_llm: FakeLLM,
) -> None:
    extractor = FakeExtractor(sample_result)
    app = create_app(settings, extractor=extractor, llm=fake_llm)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intakes/file",
            files={"file": ("paper.pdf", SAMPLE_PDF_BYTES, "application/pdf")},
            data={"actor": "alice"},
        )
        assert response.status_code == 202
        intake_id = response.json()["id"]
        intake = client.get(f"/api/v1/intakes/{intake_id}").json()
        paper_id = intake["paper_id"]

        list_response = client.get(f"/api/v1/papers/{paper_id}/cards")
        assert list_response.status_code == 200
        list_body = list_response.json()
        assert list_body["next_cursor"] is None
        assert len(list_body["items"]) == 1
        summary = list_body["items"][0]
        assert set(summary) == {
            "card_id",
            "paper_id",
            "lang",
            "version",
            "status",
            "title",
            "tldr",
            "source_extraction_id",
            "created_at",
            "review_status",
            "indexable",
        }
        assert summary["paper_id"] == paper_id
        assert summary["lang"] == "zh"
        assert summary["version"] == 1
        assert summary["status"] == "ok"
        assert summary["title"] == "TfR1 抗体结合研究"
        assert summary["tldr"] == "该文报道了 TfR1 抗体结合及 2026 年发表信息。"
        assert summary["review_status"] == "none"
        # 卡片生成后自动校验通过（锚点 verified），按 PRD 3.5 可索引。
        assert summary["indexable"] is True

        card_id = summary["card_id"]
        detail_response = client.get(f"/api/v1/cards/{card_id}")
        assert detail_response.status_code == 200
        detail = detail_response.json()

    assert detail["card_id"] == card_id
    assert detail["body_json"] is not None
    body_json = detail["body_json"]
    assert body_json["schema"] == 1
    assert [section["key"] for section in body_json["sections"]] == [
        "background",
        "methods",
        "results",
        "conclusion",
    ]
    assert [section["heading"] for section in body_json["sections"]] == [
        "背景",
        "方法",
        "结果",
        "结论",
    ]
    body_blocks = [block for section in body_json["sections"] for block in section["blocks"]]
    assert [block["id"] for block in body_blocks] == ["b1", "b2", "b3", "b4"]
    assert all(block["text"] for block in body_blocks)

    anchors = detail["anchors"]
    assert len(anchors) == 4
    assert [anchor["block_id"] for anchor in anchors] == ["b1", "b2", "b3", "b4"]
    assert [anchor["kind"] for anchor in anchors] == ["text", "number", "text", "text"]
    assert [anchor["state"] for anchor in anchors] == ["verified"] * 4
    for block, anchor in zip(body_blocks, anchors, strict=True):
        assert block["refs"] == [anchor["anchor_id"]]
        assert anchor["card_id"] == card_id
        assert anchor["source_page"] in (1, 2)
    assert anchors[0]["quote"] == "TfR1 antibody binding"
    assert anchors[0]["source_page"] == 1
    assert anchors[0]["source_rect"] == [61.2, 79.2, 550.8, 158.4]
    assert anchors[1]["value"] == 2026.0
    assert anchors[1]["unit"] == "year"
    assert anchors[1]["source_rect"] == [61.2, 174.24, 550.8, 205.92]
    assert anchors[2]["quote"] == "one item two item"
    assert anchors[3]["source_page"] == 2
    assert anchors[3]["source_rect"] == [153.0, 198.0, 306.0, 396.0]

    assert len(fake_llm.calls) == 1
    system_prompt, user_prompt = fake_llm.calls[0]
    assert "JSON" in system_prompt
    assert "[p1-b1] (title) TfR1 antibody binding" in user_prompt
    assert "[p1-b2] (text) Published 2026 in Journal of Tests." in user_prompt
    assert "[p2-b1] (text) Second page paragraph." in user_prompt
    assert "transferrin-receptor" in user_prompt

    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"
        assert paper.tags == ["tfr1", "抗体", "布局测试", "transferrin-receptor"]

        cards = session.scalars(select(Card)).all()
        assert len(cards) == 1
        card = cards[0]
        assert card.status == "ok"
        assert card.lang == "zh"
        assert card.version == 1
        assert card.model == settings.models.card.name
        assert card.body_json == body_json

        extraction = session.get(Extraction, card.source_extraction_id)
        assert extraction is not None
        text_file = session.get(File, extraction.text_file_id)
        assert text_file is not None
        expected_hash = hashlib.sha256(Path(text_file.path).read_bytes()).hexdigest()
        assert card.source_hash == expected_hash == text_file.sha256
        pdf_file_id = extraction.source_file_id

        anchor_rows = session.scalars(select(Anchor)).all()
        assert len(anchor_rows) == 4
        assert all(anchor.card_id == card_id for anchor in anchor_rows)
        assert all(anchor.source_file_id == pdf_file_id for anchor in anchor_rows)
        assert _card_failures(session) == []


def test_card_api_unknown_resources_return_404(
    settings: Settings,
    fake_llm: FakeLLM,
) -> None:
    app = create_app(settings, extractor=FakeExtractor(error=RuntimeError("unused")), llm=fake_llm)
    with TestClient(app) as client:
        paper_response = client.get("/api/v1/papers/01JUNKNOWN00000000000000001/cards")
        card_response = client.get("/api/v1/cards/01JUNKNOWN00000000000000001")

    assert paper_response.status_code == 404
    assert paper_response.json()["error"]["code"] == "NOT_FOUND"
    assert card_response.status_code == 404
    assert card_response.json()["error"]["code"] == "NOT_FOUND"


def test_bad_schema_marks_card_failed_and_records_failure(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    bad_output = make_card_output()
    sections = bad_output["sections"]
    assert isinstance(sections, dict)
    del sections["conclusion"]
    llm = FakeLLM(bad_output)

    intake = _upload(settings, sample_result, llm)
    assert intake["decision"] == "create_paper"

    with session_factory() as session:
        paper = session.get(Paper, intake["paper_id"])
        assert paper.stage == "extracted"
        assert paper.tags is None
        card = session.scalars(select(Card)).one()
        assert card.status == "failed"
        assert card.title is None
        assert card.tldr is None
        assert card.body_json is None
        assert card.version == 1
        assert session.scalars(select(Anchor)).all() == []
        failures = _card_failures(session)
        assert len(failures) == 1
        failure = failures[0]
        assert failure.ref_id == card.card_id
        assert failure.attempts == 1
        assert failure.resolved_at is None
        assert failure.next_retry_at is not None
        assert "CardSchemaError" in failure.error
        assert "conclusion" in failure.error


def test_invalid_domain_tag_fails_schema(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    bad_domain = FakeLLM(make_card_output(domain_tags=["not-in-config"]))
    intake = _upload(settings, sample_result, bad_domain)
    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "failed"
        failure = _card_failures(session)[0]
        assert "unknown domain" in failure.error
        paper = session.get(Paper, intake["paper_id"])
        assert paper.stage == "extracted"


def test_bad_number_evidence_fails_schema(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    bad_number = make_card_output()
    sections = bad_number["sections"]
    assert isinstance(sections, dict)
    del sections["methods"]["blocks"][0]["evidence"][0]["value"]
    llm = FakeLLM(bad_number)
    _upload(settings, sample_result, llm)
    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "failed"
        failure = _card_failures(session)[0]
        assert "value" in failure.error


def test_unlocatable_anchor_fails_whole_card_without_ok(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    bad_quote = make_card_output()
    bad_quote["sections"]["background"]["blocks"][0]["evidence"][0]["quote"] = "fabricated quote"
    intake = _upload(settings, sample_result, FakeLLM(bad_quote))

    with session_factory() as session:
        paper = session.get(Paper, intake["paper_id"])
        assert paper.stage == "extracted"
        card = session.scalars(select(Card)).one()
        assert card.status == "failed"
        assert session.scalars(select(Anchor)).all() == []
        failure = _card_failures(session)[0]
        assert failure.ref_id == card.card_id
        assert "AnchorResolutionError" in failure.error
        assert "quote not found in block p1-b1" in failure.error
        assert "fabricated quote" in failure.error


def test_unknown_block_id_is_corrected_when_quote_is_unique(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad_block = make_card_output()
    bad_block["sections"]["results"]["blocks"][0]["evidence"][0]["source_block_id"] = "p9-b9"
    llm = FakeLLM(bad_block)
    with caplog.at_level(logging.WARNING):
        _upload(settings, sample_result, llm)

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        anchors = session.scalars(select(Anchor).order_by(Anchor.block_id)).all()
        assert len(anchors) == 4
        corrected = next(anchor for anchor in anchors if anchor.quote == "one item two item")
        assert corrected.block_id == "b3"
        assert corrected.source_page == 1
        assert corrected.source_rect == [61.2, 237.6, 306.0, 316.8]
        assert compute_indexable(session, card) is True
        assert _card_failures(session) == []

    assert len(llm.calls) == 1
    assert "evidence block corrected" in caplog.text
    assert "p9-b9" in caplog.text
    assert "p1-b3" in caplog.text


def test_targeted_repair_fixes_failed_evidence_only(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = make_card_output()
    broken["sections"]["background"]["blocks"][0]["evidence"][0]["quote"] = "fabricated quote"
    repair = {
        "repairs": [
            {
                "id": "f1",
                "quote": "TfR1 antibody binding",
                "source_block_id": "p1-b1",
            }
        ]
    }
    llm = FakeLLM(generate_responses=[broken, repair])
    with caplog.at_level(logging.WARNING):
        _upload(settings, sample_result, llm)

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        anchors = session.scalars(select(Anchor).order_by(Anchor.block_id)).all()
        assert len(anchors) == 4
        fixed = next(anchor for anchor in anchors if anchor.block_id == "b1")
        assert fixed.quote == "TfR1 antibody binding"
        assert fixed.source_page == 1
        assert card.body_json["sections"][0]["blocks"][0]["refs"] == [fixed.anchor_id]
        assert compute_indexable(session, card) is True
        assert _card_failures(session) == []

    assert len(llm.calls) == 2
    first_system, _first_user = llm.calls[0]
    second_system, second_user = llm.calls[1]
    assert "知识卡片撰写助手" in first_system
    assert "文献引用校对助手" in second_system
    assert "[f1]" in second_user
    assert "fabricated quote" in second_user
    assert "TfR1 antibody binding" in second_user
    assert "evidence repaired by LLM" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        LLMError("LLM request failed: HTTP 502"),
        LLMResponseFormatError("LLM content is not valid JSON"),
    ],
)
def test_llm_failure_marks_card_failed_and_records_failure(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    error: Exception,
) -> None:
    _upload(settings, sample_result, FakeLLM(error=error))

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "failed"
        assert card.body_json is None
        assert session.scalars(select(Anchor)).all() == []
        failure = _card_failures(session)[0]
        assert failure.ref_id == card.card_id
        assert type(error).__name__ in failure.error
        assert failure.resolved_at is None
        paper = session.scalars(select(Paper)).one()
        assert paper.stage == "extracted"
        assert paper.tags is None


def test_advance_paper_is_idempotent_and_retry_creates_new_ok_version(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    _upload(settings, sample_result, FakeLLM(error=LLMError("temporary failure")))
    with session_factory() as session:
        paper = session.scalars(select(Paper)).one()
        paper_id = paper.paper_id
        failed_card = session.scalars(select(Card)).one()
        assert failed_card.status == "failed"
        assert _card_failures(session)[0].resolved_at is None

    good_llm = FakeLLM()
    advance_paper(session_factory, settings, paper_id, good_llm)

    with session_factory() as session:
        cards = session.scalars(select(Card).order_by(Card.version)).all()
        assert [card.version for card in cards] == [1, 2]
        assert cards[0].status == "failed"
        assert cards[1].status == "ok"
        assert cards[1].card_id != cards[0].card_id
        anchors = session.scalars(select(Anchor)).all()
        assert len(anchors) == 4
        assert all(anchor.card_id == cards[1].card_id for anchor in anchors)
        assert _card_failures(session)[0].resolved_at is not None
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"

    calls_before = len(good_llm.calls)
    advance_paper(session_factory, settings, paper_id, good_llm)
    assert len(good_llm.calls) == calls_before
    with session_factory() as session:
        assert len(session.scalars(select(Card)).all()) == 2
        assert len(session.scalars(select(Anchor)).all()) == 4


def test_new_ok_card_supersedes_old_ok_card_when_source_hash_changes(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    fake_llm: FakeLLM,
) -> None:
    intake = _upload(settings, sample_result, fake_llm)
    paper_id = intake["paper_id"]
    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        card.source_hash = "stale-hash"
        session.commit()

    second_llm = FakeLLM()
    advance_paper(session_factory, settings, paper_id, second_llm)

    with session_factory() as session:
        cards = session.scalars(select(Card).order_by(Card.version)).all()
        assert [card.version for card in cards] == [1, 2]
        assert cards[0].status == "superseded"
        assert cards[1].status == "ok"
        assert len(session.scalars(select(Anchor)).all()) == 8
        assert cards[1].source_hash != "stale-hash"


def test_batched_indexability_selects_current_version_in_family(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    fake_llm: FakeLLM,
) -> None:
    _upload(settings, sample_result, fake_llm)
    with session_factory() as session:
        root_paper = session.scalars(select(Paper)).one()
        root_card = session.scalars(select(Card)).one()
        root_paper.kind = "preprint"
        root_paper.year = 2026

        version_paper = Paper(
            paper_id=new_id(),
            slug=f"{root_paper.slug}-published",
            title=root_paper.title,
            title_key=root_paper.title_key,
            kind="paper",
            year=2025,
            stage="carded",
            parent_id=root_paper.paper_id,
            added_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )
        session.add(version_paper)
        session.flush()
        version_card = Card(
            card_id=new_id(),
            paper_id=version_paper.paper_id,
            source_extraction_id=root_card.source_extraction_id,
            lang="zh",
            version=1,
            title=root_card.title,
            tldr=root_card.tldr,
            body_json=root_card.body_json,
            source_hash=root_card.source_hash,
            model=root_card.model,
            status="ok",
            created_at="2026-01-01T00:00:00Z",
        )
        session.add(version_card)
        session.commit()

        assert compute_indexable(session, root_card) is False
        assert compute_indexable(session, version_card) is True
        assert compute_indexable_many(session, [root_card, version_card]) == {version_card.card_id}


def test_multi_evidence_block_gets_multiple_refs_and_anchors(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    output = copy.deepcopy(make_card_output())
    background = output["sections"]["background"]["blocks"][0]
    background["evidence"].append(
        {
            "kind": "text",
            "quote": "2026 in Journal of Tests",
            "source_block_id": "p1-b2",
        }
    )
    _upload(settings, sample_result, FakeLLM(output))

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        first_block = card.body_json["sections"][0]["blocks"][0]
        assert len(first_block["refs"]) == 2
        anchors = session.scalars(select(Anchor)).all()
        assert len(anchors) == 5
        assert {
            anchor.block_id for anchor in anchors if anchor.anchor_id in first_block["refs"]
        } == {first_block["id"]}
