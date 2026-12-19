"""阶段 3 自动校验、失败重试与读取接口测试（全部使用 fake LLM）。"""

from __future__ import annotations

import copy
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM, make_card_output

from clb.adapters.extractors.base import ExtractResult
from clb.adapters.llm import LLMError
from clb.config import Settings
from clb.db.models import Anchor, Card, Check, Failure, Paper
from clb.domain.checks import advance_checks, check_anchor
from clb.main import create_app


def _upload(settings: Settings, sample_result: ExtractResult, llm: FakeLLM) -> dict[str, Any]:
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


def _anchors_by_block(session: Session) -> dict[str, Anchor]:
    return {anchor.block_id: anchor for anchor in session.scalars(select(Anchor)).all()}


def _checks_for_anchor(session: Session, anchor_id: str) -> list[Check]:
    return list(
        session.scalars(
            select(Check)
            .where(Check.anchor_id == anchor_id)
            .order_by(Check.at.desc(), Check.id.desc())
        ).all()
    )


def test_pass_verdict_verifies_anchors_and_api_401_402(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    fake_llm: FakeLLM,
) -> None:
    app = create_app(settings, extractor=FakeExtractor(sample_result), llm=fake_llm)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intake/file",
            files={"file": ("paper.pdf", SAMPLE_PDF_BYTES, "application/pdf")},
            data={"actor": "alice"},
        )
        assert response.status_code == 202
        intake_id = response.json()["intake_id"]
        intake = client.get(f"/api/v1/intakes/{intake_id}").json()
        paper_id = intake["paper_id"]

        cards_body = client.get(f"/api/v1/papers/{paper_id}/cards").json()
        assert len(cards_body["items"]) == 1
        card_summary = cards_body["items"][0]
        card_id = card_summary["card_id"]
        assert card_summary["indexable"] is True

        card_detail = client.get(f"/api/v1/cards/{card_id}").json()
        assert [anchor["state"] for anchor in card_detail["anchors"]] == ["verified"] * 4

        checks_response = client.get("/api/v1/checks", params={"card_id": card_id})
        assert checks_response.status_code == 200
        checks_body = checks_response.json()
        assert checks_body["next_cursor"] is None
        assert len(checks_body["items"]) == 4
        assert set(checks_body["items"][0]) == {
            "id",
            "anchor_id",
            "card_text",
            "source_text",
            "model",
            "verdict",
            "source",
            "reason",
            "at",
        }
        assert {item["verdict"] for item in checks_body["items"]} == {"pass"}
        assert {item["source"] for item in checks_body["items"]} == {"llm"}
        assert {item["model"] for item in checks_body["items"]} == {settings.models.card.name}
        assert {item["reason"] for item in checks_body["items"]} == {"与原文一致"}

        # 过滤：paper_id + verdict + source
        filtered = client.get(
            "/api/v1/checks",
            params={"paper_id": paper_id, "verdict": "pass", "source": "llm"},
        ).json()
        assert len(filtered["items"]) == 4

        # 分页：limit=2 返回游标，下一页取剩余 2 条
        page1 = client.get("/api/v1/checks", params={"card_id": card_id, "limit": 2}).json()
        assert len(page1["items"]) == 2
        assert page1["next_cursor"] is not None
        page2 = client.get(
            "/api/v1/checks",
            params={"card_id": card_id, "limit": 2, "cursor": page1["next_cursor"]},
        ).json()
        assert len(page2["items"]) == 2
        assert page2["next_cursor"] is None
        ids1 = {item["id"] for item in page1["items"]}
        ids2 = {item["id"] for item in page2["items"]}
        assert ids1.isdisjoint(ids2)
        assert ids1 | ids2 == {item["id"] for item in checks_body["items"]}

        invalid_cursor = client.get("/api/v1/checks", params={"cursor": "not-a-cursor"})
        assert invalid_cursor.status_code == 400
        assert invalid_cursor.json()["error"]["code"] == "INVALID_ARGUMENT"
        invalid_verdict = client.get("/api/v1/checks", params={"verdict": "maybe"})
        assert invalid_verdict.status_code == 400

    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"verified"}
        assert len(session.scalars(select(Check)).all()) == 4

        by_block = {anchor.block_id: anchor for anchor in anchors.values()}
        expected_snapshots = {
            "b1": ("TfR1 是转铁蛋白受体。", "TfR1 antibody binding"),
            "b2": ("研究发表于 2026 年。", "Published 2026 in Journal of Tests."),
            "b3": ("列表包含两个条目。", "one item\ntwo item"),
            "b4": ("第二页给出了段落内容。", "Second page paragraph."),
        }
        for block_id, (card_text, source_text) in expected_snapshots.items():
            rows = _checks_for_anchor(session, by_block[block_id].anchor_id)
            assert len(rows) == 1
            assert rows[0].card_text == card_text
            assert rows[0].source_text == source_text
            assert rows[0].verdict == "pass"

        first_check_id = session.scalars(select(Check.id).limit(1)).one()
        assert session.scalars(select(Failure).where(Failure.module == "checks")).all() == []

        with TestClient(
            create_app(settings, extractor=FakeExtractor(error=RuntimeError("x")), llm=fake_llm)
        ) as client:
            detail = client.get(f"/api/v1/checks/{first_check_id}")
            assert detail.status_code == 200
            assert detail.json()["id"] == first_check_id
            missing = client.get("/api/v1/checks/01JUNKNOWN00000000000000001")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "NOT_FOUND"

    assert len(fake_llm.check_calls) == 4
    expected_quotes = [
        "TfR1 antibody binding",
        "Published 2026",
        "one item two item",
        "Second page paragraph.",
    ]
    for (system, user), quote in zip(fake_llm.check_calls, expected_quotes, strict=True):
        assert "本次只核对与锚点对应的那一部分陈述" in system
        assert "CARD" in user and "SOURCE" in user
        assert f"<<<QUOTE\n{quote}\nQUOTE" in user


def test_fail_verdict_disputes_anchor_and_blocks_indexable(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    llm = FakeLLM(
        check_responses=[
            {"verdict": "fail", "reason": "原文数字不一致"},
            {"verdict": "pass", "reason": "一致"},
        ]
    )
    intake = _upload(settings, sample_result, llm)
    paper_id = intake["paper_id"]

    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        assert paper.stage == "carded"
        anchors = _anchors_by_block(session)
        assert anchors["b1"].state == "disputed"
        assert anchors["b2"].state == "verified"
        assert anchors["b3"].state == "verified"
        assert anchors["b4"].state == "verified"
        checks = session.scalars(select(Check)).all()
        assert len(checks) == 4
        failed_checks = [row for row in checks if row.verdict == "fail"]
        assert len(failed_checks) == 1
        assert failed_checks[0].anchor_id == anchors["b1"].anchor_id
        assert failed_checks[0].reason == "原文数字不一致"
        assert session.scalars(select(Failure)).all() == []

    app = create_app(settings, extractor=FakeExtractor(error=RuntimeError("x")), llm=llm)
    with TestClient(app) as client:
        summary = client.get(f"/api/v1/papers/{paper_id}/cards").json()["items"][0]
        assert summary["indexable"] is False

    # 再跑一次 advance_checks：disputed / verified 都不重复调用模型。
    calls_before = len(llm.check_calls)
    advance_checks(session_factory, settings, summary["card_id"], llm)
    assert len(llm.check_calls) == calls_before
    with session_factory() as session:
        assert len(session.scalars(select(Check)).all()) == 4


def test_uncertain_keeps_extracted_then_second_round_can_pass(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    uncertain_llm = FakeLLM(check_response={"verdict": "uncertain", "reason": "原文证据不足"})
    intake = _upload(settings, sample_result, uncertain_llm)
    paper_id = intake["paper_id"]

    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        assert paper.stage == "carded"
        card = session.scalars(select(Card)).one()
        card_id = card.card_id
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"extracted"}
        checks = session.scalars(select(Check)).all()
        assert len(checks) == 4
        assert {row.verdict for row in checks} == {"uncertain"}
        assert session.scalars(select(Failure)).all() == []

    app = create_app(settings, extractor=FakeExtractor(error=RuntimeError("x")), llm=uncertain_llm)
    with TestClient(app) as client:
        summary = client.get(f"/api/v1/papers/{paper_id}/cards").json()["items"][0]
        assert summary["indexable"] is False

    # 第二轮（uncertain 保持 extracted，所以会被重新校验）改为 pass。
    good_llm = FakeLLM()
    advance_checks(session_factory, settings, card_id, good_llm)
    with session_factory() as session:
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"verified"}
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"
        checks = session.scalars(select(Check)).all()
        assert len(checks) == 8
        for anchor in anchors.values():
            rows = _checks_for_anchor(session, anchor.anchor_id)
            assert [row.verdict for row in rows] == ["pass", "uncertain"]

    with TestClient(
        create_app(settings, extractor=FakeExtractor(error=RuntimeError("x")), llm=good_llm)
    ) as client:
        summary = client.get(f"/api/v1/papers/{paper_id}/cards").json()["items"][0]
        assert summary["indexable"] is True


def test_direct_check_anchor_appends_history_and_latest_conclusion_wins(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    fail_llm = FakeLLM(check_response={"verdict": "fail", "reason": "不一致"})
    intake = _upload(settings, sample_result, fail_llm)
    paper_id = intake["paper_id"]

    with session_factory() as session:
        anchors = _anchors_by_block(session)
        anchor_id = anchors["b1"].anchor_id
        assert anchors["b1"].state == "disputed"
        assert len(_checks_for_anchor(session, anchor_id)) == 1

    check = check_anchor(session_factory, settings, anchor_id, FakeLLM())
    assert check is not None
    assert check.verdict == "pass"

    with session_factory() as session:
        anchors = _anchors_by_block(session)
        assert anchors["b1"].state == "verified"
        rows = _checks_for_anchor(session, anchor_id)
        assert [row.verdict for row in rows] == ["pass", "fail"]
        assert len(session.scalars(select(Check)).all()) == 5
        # 其他锚点仍是 disputed，卡片未全部 verified，stage 不推进
        paper = session.get(Paper, paper_id)
        assert paper.stage == "carded"


def test_llm_call_failure_writes_failures_only_and_api_903_retry_resolves(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    failing_llm = FakeLLM(check_error=LLMError("LLM request failed: HTTP 503"))
    _upload(settings, sample_result, failing_llm)

    with session_factory() as session:
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"extracted"}
        assert session.scalars(select(Check)).all() == []
        failures = session.scalars(select(Failure)).all()
        assert len(failures) == 1
        failure = failures[0]
        failure_id = failure.id
        assert failure.module == "checks"
        assert failure.ref_id == anchors["b1"].anchor_id
        assert failure.attempts == 1
        assert failure.resolved_at is None
        assert "LLMError" in failure.error
        card = session.scalars(select(Card)).one()
        card_id = card.card_id
        paper_id = card.paper_id
        paper = session.get(Paper, paper_id)
        assert paper.stage == "carded"
    assert len(failing_llm.check_calls) == 1

    good_llm = FakeLLM()
    app = create_app(settings, extractor=FakeExtractor(error=RuntimeError("unused")), llm=good_llm)
    with TestClient(app) as client:
        list_response = client.get("/api/v1/failures", params={"module": "checks"})
        assert list_response.status_code == 200
        assert len(list_response.json()["items"]) == 1
        assert client.get("/api/v1/failures", params={"module": "cards"}).json()["items"] == []
        assert client.get("/api/v1/failures", params={"pending_manual": True}).json()["items"] == []
        assert len(client.get("/api/v1/failures", params={"resolved": False}).json()["items"]) == 1
        detail = client.get(f"/api/v1/failures/{failure_id}")
        assert detail.status_code == 200
        assert detail.json()["id"] == failure_id
        assert client.get("/api/v1/failures/01JUNKNOWN00000000000000001").status_code == 404

        retry_response = client.post(f"/api/v1/failures/{failure_id}/retry")
        assert retry_response.status_code == 202
        assert retry_response.json()["next_retry_at"] is not None

        after = client.get(f"/api/v1/failures/{failure_id}").json()
        assert after["resolved_at"] is not None
        assert after["attempts"] == 2
        assert after["next_retry_at"] is None

        again = client.post(f"/api/v1/failures/{failure_id}/retry")
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "INVALID_STATE"

    with session_factory() as session:
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"verified"}
        assert len(session.scalars(select(Check)).all()) == 4
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"
        card = session.get(Card, card_id)
        assert card is not None
        assert len(session.scalars(select(Check)).all()) == 4
    assert len(good_llm.check_calls) == 4


def test_invalid_check_output_writes_failure_without_check_row(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    bad_llm = FakeLLM(check_response={"verdict": "maybe", "reason": "非法结论"})
    _upload(settings, sample_result, bad_llm)

    with session_factory() as session:
        assert session.scalars(select(Check)).all() == []
        failure = session.scalars(select(Failure).where(Failure.module == "checks")).one()
        assert failure.attempts == 1
        assert failure.resolved_at is None
        assert "CheckSchemaError" in failure.error
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"extracted"}


def test_failed_manual_retry_keeps_failure_unresolved_and_increments_attempts(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    failing_llm = FakeLLM(check_error=LLMError("LLM request timed out"))
    _upload(settings, sample_result, failing_llm)

    with session_factory() as session:
        failure = session.scalars(select(Failure)).one()
        failure_id = failure.id
        anchor_id = failure.ref_id

    still_failing = FakeLLM(check_error=LLMError("LLM request timed out"))
    app = create_app(
        settings, extractor=FakeExtractor(error=RuntimeError("unused")), llm=still_failing
    )
    with TestClient(app) as client:
        retry_response = client.post(f"/api/v1/failures/{failure_id}/retry")
        assert retry_response.status_code == 202
        after = client.get(f"/api/v1/failures/{failure_id}").json()

    assert after["resolved_at"] is None
    assert after["attempts"] == 2
    assert after["next_retry_at"] is None
    with session_factory() as session:
        assert session.scalars(select(Check)).all() == []
        failure = session.scalars(select(Failure)).one()
        assert failure.ref_id == anchor_id
        anchors = _anchors_by_block(session)
        assert {anchor.state for anchor in anchors.values()} == {"extracted"}


def test_no_anchor_card_is_checked_and_indexable(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    output = copy.deepcopy(make_card_output())
    sections = output["sections"]
    assert isinstance(sections, dict)
    for section in sections.values():
        for block in section["blocks"]:
            block["evidence"] = []
    llm = FakeLLM(output)
    intake = _upload(settings, sample_result, llm)
    paper_id = intake["paper_id"]

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        assert session.scalars(select(Anchor)).all() == []
        assert session.scalars(select(Check)).all() == []
        assert session.scalars(select(Failure)).all() == []
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"
    assert llm.check_calls == []

    app = create_app(settings, extractor=FakeExtractor(error=RuntimeError("unused")), llm=llm)
    with TestClient(app) as client:
        summary = client.get(f"/api/v1/papers/{paper_id}/cards").json()["items"][0]
        assert summary["indexable"] is True


def test_multi_source_paragraph_checks_each_anchor_against_its_own_block(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    layout = copy.deepcopy(sample_result.layout)
    layout["blocks"].extend(
        [
            {
                "block_id": "p3-b1",
                "page": 3,
                "type": "text",
                "text": "In HEK293 cells, the KD of TfR1 antibody was 0.8 nM by SPR.",
                "bbox": [100.0, 100.0, 500.0, 140.0],
                "caption": None,
                "asset_ref": None,
                "source_ref": "multi#0",
            },
            {
                "block_id": "p3-b2",
                "page": 3,
                "type": "text",
                "text": "In K562 cells, the KD was 2.1 nM.",
                "bbox": [100.0, 160.0, 500.0, 200.0],
                "caption": None,
                "asset_ref": None,
                "source_ref": "multi#1",
            },
        ]
    )
    page_size = layout.get("page_size")
    assert isinstance(page_size, dict)
    page_size["2"] = [612.0, 792.0]
    multi_source_result = ExtractResult(
        markdown=sample_result.markdown,
        layout=layout,
        pages=3,
        raw_zip=sample_result.raw_zip,
        engine=sample_result.engine,
        engine_version=sample_result.engine_version,
        metadata_text=sample_result.metadata_text,
    )

    output = copy.deepcopy(make_card_output())
    sections = output["sections"]
    assert isinstance(sections, dict)
    results_block = sections["results"]["blocks"][0]
    paragraph_text = "TfR1 抗体在 HEK293 和 K562 细胞中的 KD 分别为 0.8 nM 和 2.1 nM。"
    results_block["text"] = paragraph_text
    results_block["evidence"] = [
        {
            "kind": "number",
            "quote": "KD of TfR1 antibody was 0.8 nM",
            "source_block_id": "p3-b1",
            "value": 0.8,
            "unit": "nM",
            "assay": "SPR",
        },
        {
            "kind": "number",
            "quote": "KD was 2.1 nM",
            "source_block_id": "p3-b2",
            "value": 2.1,
            "unit": "nM",
        },
    ]
    llm = FakeLLM(output)
    intake = _upload(settings, multi_source_result, llm)
    paper_id = intake["paper_id"]

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        body_json = card.body_json
        assert isinstance(body_json, dict)
        results_section = next(
            section for section in body_json["sections"] if section["key"] == "results"
        )
        body_block = results_section["blocks"][0]
        assert body_block["text"] == paragraph_text
        assert len(body_block["refs"]) == 2
        refs: list[str] = body_block["refs"]

        anchor_rows = {
            anchor.anchor_id: anchor
            for anchor in session.scalars(select(Anchor).where(Anchor.block_id == body_block["id"]))
        }
        assert len(anchor_rows) == 2
        assert {anchor.block_id for anchor in anchor_rows.values()} == {body_block["id"]}
        assert [anchor_rows[ref].quote for ref in refs] == [
            "KD of TfR1 antibody was 0.8 nM",
            "KD was 2.1 nM",
        ]
        assert [anchor_rows[ref].source_page for ref in refs] == [3, 3]

        check_rows = session.scalars(select(Check).where(Check.anchor_id.in_(refs))).all()
        assert len(check_rows) == 2
        assert {row.card_text for row in check_rows} == {paragraph_text}
        assert {row.verdict for row in check_rows} == {"pass"}
        by_anchor = {row.anchor_id: row for row in check_rows}
        assert by_anchor[refs[0]].source_text == (
            "In HEK293 cells, the KD of TfR1 antibody was 0.8 nM by SPR."
        )
        assert by_anchor[refs[1]].source_text == "In K562 cells, the KD was 2.1 nM."
        paper = session.get(Paper, paper_id)
        assert paper.stage == "checked"

    assert len(llm.check_calls) == 5
    matching_calls = [
        user for _system, user in llm.check_calls if f"<<<CARD\n{paragraph_text}\nCARD" in user
    ]
    assert len(matching_calls) == 2
    assert any("<<<QUOTE\nKD of TfR1 antibody was 0.8 nM\nQUOTE" in user for user in matching_calls)
    assert any("<<<QUOTE\nKD was 2.1 nM\nQUOTE" in user for user in matching_calls)
    assert any(
        "In HEK293 cells, the KD of TfR1 antibody was 0.8 nM by SPR." in user
        for user in matching_calls
    )
    assert any("In K562 cells, the KD was 2.1 nM." in user for user in matching_calls)

    app = create_app(settings, extractor=FakeExtractor(error=RuntimeError("unused")), llm=llm)
    with TestClient(app) as client:
        summary = client.get(f"/api/v1/papers/{paper_id}/cards").json()["items"][0]
        assert summary["indexable"] is True
