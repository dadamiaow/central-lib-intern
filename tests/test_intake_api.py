"""阶段 1 上传接口、intake 查询、判重、失败记录与状态推进测试。"""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM, FakePdfEvidenceReader

from clb.adapters.extractors.base import ExtractedAsset, ExtractResult
from clb.adapters.metadata.pdf import PdfMetadataEvidence
from clb.config import Settings, UploadSettings
from clb.db.models import Extraction, Failure, File, Intake, Paper
from clb.domain.intake import advance_intake, create_file_intake
from clb.main import create_app


def _post_file(
    client: TestClient,
    *,
    filename: str = "paper.pdf",
    content: bytes = SAMPLE_PDF_BYTES,
    actor: str | None = "alice",
    role: str | None = None,
) -> Any:
    data: dict[str, str] = {}
    if actor is not None:
        data["actor"] = actor
    if role is not None:
        data["role"] = role
    return client.post(
        "/api/v1/intakes/file",
        files={"file": (filename, content, "application/pdf")},
        data=data,
    )


def test_create_file_intake_stages_file_and_writes_pending_row(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_pdf_bytes: bytes,
) -> None:
    intake_id, sha = create_file_intake(
        session_factory,
        settings,
        stream=io.BytesIO(sample_pdf_bytes),
        filename="Study.pdf",
        actor="bob",
        role=None,
    )

    staged_path = settings.storage.incoming_root / intake_id / "study.pdf"
    assert staged_path.read_bytes() == sample_pdf_bytes
    assert sha == hashlib.sha256(sample_pdf_bytes).hexdigest()
    assert list(staged_path.parent.glob(".upload-*")) == []

    with session_factory() as session:
        row = session.get(Intake, intake_id)
        assert row is not None
        assert row.channel == "by_file"
        assert row.actor == "bob"
        assert row.input_value == str(staged_path.resolve())
        assert row.file_sha256 == sha
        assert row.doi_status == "pending"
        assert row.decision is None
        assert row.metadata_json is None
        assert row.paper_id is None
        assert row.at.endswith("Z")


def test_upload_pdf_runs_full_flow_and_api104_returns_intake(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_pdf_bytes: bytes,
    sample_zip_bytes: bytes,
    sample_result: ExtractResult,
    fake_llm: FakeLLM,
) -> None:
    extractor = FakeExtractor(sample_result)
    with TestClient(create_app(settings, extractor=extractor, llm=fake_llm)) as client:
        response = _post_file(client)
        assert response.status_code == 202
        payload = response.json()
        intake_id = payload["id"]
        file_sha256 = payload["file_sha256"]
        assert len(intake_id) == 26
        assert payload["state"] == "processing"
        assert response.headers["location"] == f"/api/v1/intakes/{intake_id}"
        assert file_sha256 == hashlib.sha256(sample_pdf_bytes).hexdigest()
        assert len(fake_llm.calls) == 1

        detail_response = client.get(f"/api/v1/intakes/{intake_id}")
        assert detail_response.status_code == 200
        detail = detail_response.json()

    assert detail["id"] == intake_id
    assert detail["channel"] == "by_file"
    assert detail["actor"] == "alice"
    assert detail["file_sha256"] == file_sha256
    assert detail["input_value"] == str(
        (settings.storage.incoming_root / intake_id / "paper.pdf").resolve()
    )
    assert detail["doi"] is None
    assert detail["doi_status"] == "not_found"
    assert detail["doi_source"] is None
    assert detail["metadata_status"] == "ok"
    assert detail["metadata_json"] == {
        "title": "TfR1 antibody binding",
        "kind": "paper",
        "doi": None,
        "year": 2026,
        "authors": [],
        "journal": "Journal of Tests",
        "pmid": None,
        "arxiv_id": None,
    }
    assert detail["metadata_conflict"] is None
    assert detail["decision"] == "create_paper"
    assert detail["state"] == "completed"
    assert detail["dedup_by"] is None
    assert detail["paper_id"] is not None
    assert "raw_metadata_crossref" not in detail
    assert "raw_metadata_pubmed" not in detail

    assert not (settings.storage.incoming_root / intake_id).exists()
    assert len(extractor.calls) == 1
    assert extractor.calls[0].name == "main.pdf"
    assert extractor.calls[0].is_relative_to(settings.storage.raw_root.resolve())

    with session_factory() as session:
        intake = session.get(Intake, intake_id)
        assert intake is not None
        assert intake.paper_id == detail["paper_id"]
        paper = session.get(Paper, intake.paper_id)
        assert paper is not None
        assert paper.stage == "checked"
        assert paper.title == "TfR1 antibody binding"
        assert paper.title_key == "tfr1 antibody binding"
        assert paper.kind == "paper"
        assert paper.year == 2026
        assert paper.slug == f"paper-{paper.paper_id[:8].lower()}"
        assert paper.doi is None
        assert paper.authors is None

        files = session.scalars(select(File)).all()
        by_role = {row.role: row for row in files}
        assert set(by_role) == {"pdf", "text", "layout"}

        raw_pdf = settings.storage.raw_root / paper.slug / "main.pdf"
        assert by_role["pdf"].path == str(raw_pdf.resolve())
        assert raw_pdf.read_bytes() == sample_pdf_bytes
        assert by_role["pdf"].sha256 == file_sha256
        assert by_role["pdf"].bytes == len(sample_pdf_bytes)
        assert by_role["pdf"].extraction_id is None

        extraction = session.scalars(select(Extraction)).one()
        assert extraction.engine == "mineru"
        assert extraction.engine_version == "pipeline"
        assert extraction.status == "ok"
        assert extraction.pages == 2
        assert extraction.source_file_id == by_role["pdf"].file_id
        assert extraction.text_file_id == by_role["text"].file_id
        assert extraction.layout_file_id == by_role["layout"].file_id
        assert extraction.assets == []
        assert by_role["text"].extraction_id == extraction.id
        assert by_role["layout"].extraction_id == extraction.id

        extracted_dir = settings.storage.extracted_root / paper.slug / extraction.id
        main_path = Path(by_role["text"].path)
        layout_path = Path(by_role["layout"].path)
        assert main_path == (extracted_dir / "main.md").resolve()
        assert layout_path == (extracted_dir / "layout.json").resolve()
        assert by_role["text"].sha256 == hashlib.sha256(main_path.read_bytes()).hexdigest()
        assert by_role["text"].bytes == main_path.stat().st_size
        assert by_role["layout"].sha256 == hashlib.sha256(layout_path.read_bytes()).hexdigest()
        assert main_path.read_text(encoding="utf-8").startswith("# TfR1 antibody binding")

        layout = json.loads(layout_path.read_text(encoding="utf-8"))
        assert layout["coord"] == "pdf_points"
        assert layout["page_size"] == {"0": [612.0, 792.0], "1": [306.0, 396.0]}
        assert layout["blocks"][0]["block_id"] == "p1-b1"
        assert layout["blocks"][0]["page"] == 1
        assert layout["blocks"][0]["bbox"] == [61.2, 79.2, 550.8, 158.4]

        raw_backup = extracted_dir / "mineru"
        assert (raw_backup / "result.zip").read_bytes() == sample_zip_bytes
        assert (raw_backup / "extracted" / "abc_content_list.json").is_file()
        assert (raw_backup / "extracted" / "images" / "example.jpg").is_file()


def test_upload_registers_assets_in_files_and_extraction(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
    fake_llm: FakeLLM,
) -> None:
    assets = (
        ExtractedAsset(
            kind="figure",
            page=1,
            caption="Figure 1. Overview",
            suffix=".jpg",
            data=b"figure-one",
        ),
        ExtractedAsset(
            kind="figure",
            page=2,
            caption="",
            suffix=".png",
            data=b"figure-two",
        ),
        ExtractedAsset(
            kind="table",
            page=2,
            caption="Table 1. Binding",
            suffix=".jpg",
            data=b"table-one",
        ),
    )
    extractor = FakeExtractor(replace(sample_result, assets=assets))
    with TestClient(create_app(settings, extractor=extractor, llm=fake_llm)) as client:
        response = _post_file(client)
        assert response.status_code == 202
        intake_id = response.json()["id"]

    with session_factory() as session:
        intake = session.get(Intake, intake_id)
        assert intake is not None and intake.paper_id is not None
        paper_id = intake.paper_id
        extraction = session.scalars(select(Extraction)).one()
        assert extraction.status == "ok"
        assert extraction.assets is not None
        for entry in extraction.assets:
            assert set(entry) == {"file_id", "kind", "page", "caption"}
        assert [
            (entry["kind"], entry["page"], entry["caption"]) for entry in extraction.assets
        ] == [
            ("figure", 1, "Figure 1. Overview"),
            ("figure", 2, ""),
            ("table", 2, "Table 1. Binding"),
        ]

        files = session.scalars(select(File).where(File.paper_id == paper_id)).all()
        assert sorted(row.role for row in files) == [
            "figure",
            "figure",
            "layout",
            "pdf",
            "table",
            "text",
        ]
        files_by_id = {row.file_id: row for row in files}
        asset_files = [files_by_id[entry["file_id"]] for entry in extraction.assets]
        assert [row.role for row in asset_files] == ["figure", "figure", "table"]
        assert all(row.extraction_id == extraction.id for row in asset_files)
        assert {entry["file_id"] for entry in extraction.assets} == {
            row.file_id for row in files if row.role in ("figure", "table")
        }

        paper = session.get(Paper, paper_id)
        assert paper is not None
        extracted_dir = settings.storage.extracted_root / paper.slug / extraction.id
        expected = [
            ("figures", "fig-01.jpg", b"figure-one"),
            ("figures", "fig-02.png", b"figure-two"),
            ("tables", "table-01.jpg", b"table-one"),
        ]
        for row, (directory, name, data) in zip(asset_files, expected, strict=True):
            expected_path = (extracted_dir / directory / name).resolve()
            assert Path(row.path) == expected_path
            assert expected_path.read_bytes() == data
            assert row.sha256 == hashlib.sha256(data).hexdigest()
            assert row.bytes == len(data)


def test_duplicate_upload_marks_duplicate_without_new_paper(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    extractor = FakeExtractor(sample_result)
    with TestClient(create_app(settings, extractor=extractor, llm=FakeLLM())) as client:
        first = _post_file(client)
        second = _post_file(client)
        assert first.status_code == 202
        assert second.status_code == 202
        first_id = first.json()["id"]
        second_id = second.json()["id"]
        assert first_id != second_id
        assert first.json()["file_sha256"] == second.json()["file_sha256"]

        first_detail = client.get(f"/api/v1/intakes/{first_id}").json()
        second_detail = client.get(f"/api/v1/intakes/{second_id}").json()

    assert first_detail["decision"] == "create_paper"
    assert first_detail["state"] == "completed"
    assert second_detail["decision"] == "duplicate"
    assert second_detail["state"] == "completed"
    assert second_detail["dedup_by"] == "by_file_hash"
    assert second_detail["paper_id"] == first_detail["paper_id"]
    assert second_detail["metadata_status"] == "ok"
    assert len(extractor.calls) == 1

    with session_factory() as session:
        papers = session.scalars(select(Paper)).all()
        assert len(papers) == 1
        files = session.scalars(select(File)).all()
        assert len(files) == 3
        assert len(session.scalars(select(Extraction)).all()) == 1
        assert session.get(Intake, second_id).decision == "duplicate"

    raw_dir = settings.storage.raw_root / papers[0].slug
    assert sorted(path.name for path in raw_dir.iterdir()) == ["main.pdf"]
    assert not (settings.storage.incoming_root / second_id).exists()


def test_duplicate_by_doi_skips_full_extraction(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    extractor = FakeExtractor(sample_result)
    reader = FakePdfEvidenceReader(
        PdfMetadataEvidence(
            doi="https://doi.org/10.1000/ABC",
            doi_source="from_pdf_metadata",
            title="A Study",
            year=2026,
            journal="Journal of Tests",
        )
    )
    with TestClient(
        create_app(settings, extractor=extractor, llm=FakeLLM(), metadata_reader=reader)
    ) as client:
        first = _post_file(client, filename="first.pdf", content=SAMPLE_PDF_BYTES)
        second = _post_file(
            client,
            filename="second.pdf",
            content=SAMPLE_PDF_BYTES + b"\n% regenerated PDF bytes\n",
        )
        assert first.status_code == 202
        assert second.status_code == 202
        first_id = first.json()["id"]
        second_id = second.json()["id"]
        first_detail = client.get(f"/api/v1/intakes/{first_id}").json()
        second_detail = client.get(f"/api/v1/intakes/{second_id}").json()

    assert first_detail["decision"] == "create_paper"
    assert first_detail["doi"] == "10.1000/abc"
    assert first_detail["metadata_json"]["doi"] == "10.1000/abc"
    assert second_detail["decision"] == "duplicate"
    assert second_detail["dedup_by"] == "by_doi"
    assert second_detail["paper_id"] == first_detail["paper_id"]
    assert len(extractor.calls) == 1

    with session_factory() as session:
        assert len(session.scalars(select(Paper)).all()) == 1
        assert len(session.scalars(select(File)).all()) == 3
        assert len(session.scalars(select(Extraction)).all()) == 1
        paper = session.scalars(select(Paper)).one()
        assert paper.doi == "10.1000/abc"


def test_extractor_failure_records_extraction_failure_and_retry_resumes(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    failing = FakeExtractor(error=RuntimeError("MinerU unavailable"))
    with TestClient(create_app(settings, extractor=failing, llm=FakeLLM())) as client:
        response = _post_file(client)
        assert response.status_code == 202
        intake_id = response.json()["id"]
        detail = client.get(f"/api/v1/intakes/{intake_id}").json()

    assert detail["decision"] == "create_paper"
    assert detail["state"] == "completed"
    assert detail["paper_id"] is not None
    assert detail["metadata_status"] == "ok"
    paper_id = detail["paper_id"]

    with session_factory() as session:
        paper = session.get(Paper, paper_id)
        assert paper is not None
        assert paper.stage == "archived"
        assert len(session.scalars(select(File)).all()) == 1
        extractions = session.scalars(select(Extraction)).all()
        assert len(extractions) == 1
        assert extractions[0].status == "failed"
        failure = session.scalars(select(Failure)).one()
        assert failure.module == "extractions"
        assert failure.ref_id == paper_id
        assert failure.attempts == 1
        assert failure.resolved_at is None
        assert failure.next_retry_at is not None
        assert "RuntimeError: MinerU unavailable" in failure.error

    retry_extractor = FakeExtractor(sample_result)
    advance_intake(session_factory, settings, intake_id, retry_extractor)

    with session_factory() as session:
        intake = session.get(Intake, intake_id)
        assert intake is not None
        assert intake.decision == "create_paper"
        assert intake.paper_id == paper_id
        assert intake.metadata_status == "ok"
        failure = session.scalars(select(Failure)).one()
        assert failure.resolved_at is not None
        paper = session.get(Paper, paper_id)
        assert paper is not None
        assert paper.stage == "extracted"
        extractions = session.scalars(select(Extraction)).all()
        assert len(extractions) == 2
        assert sorted(row.status for row in extractions) == ["failed", "ok"]
    assert len(retry_extractor.calls) == 1

    calls_before = len(retry_extractor.calls)
    advance_intake(session_factory, settings, intake_id, retry_extractor)
    assert len(retry_extractor.calls) == calls_before
    with session_factory() as session:
        assert len(session.scalars(select(Paper)).all()) == 1
        assert len(session.scalars(select(Extraction)).all()) == 2
        assert len(session.scalars(select(File)).all()) == 3


def test_extraction_failure_can_retry_via_failures_interface(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    failing = FakeExtractor(error=RuntimeError("MinerU unavailable"))
    retry_extractor = FakeExtractor(sample_result)
    with TestClient(create_app(settings, extractor=failing, llm=FakeLLM())) as client:
        response = _post_file(client)
        assert response.status_code == 202
        intake_id = response.json()["id"]
        failures = client.get("/api/v1/failures", params={"module": "extractions"}).json()["items"]
        assert len(failures) == 1
        failure_id = failures[0]["id"]

        client.app.state.extractor = retry_extractor
        retry_response = client.post(f"/api/v1/failures/{failure_id}/retry")
        assert retry_response.status_code == 202

        detail = client.get(f"/api/v1/intakes/{intake_id}").json()
        failures_after = client.get("/api/v1/failures", params={"module": "extractions"}).json()[
            "items"
        ]

    assert detail["decision"] == "create_paper"
    assert len(retry_extractor.calls) == 1
    assert failures_after[0]["resolved_at"] is not None
    with session_factory() as session:
        paper = session.get(Paper, detail["paper_id"])
        assert paper is not None
        assert paper.stage in {"extracted", "carded", "checked", "indexed"}


def test_incomplete_metadata_does_not_create_paper_or_fake_extraction(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    extractor = FakeExtractor(sample_result)
    reader = FakePdfEvidenceReader(
        PdfMetadataEvidence(title="Title only", journal="Journal of Tests")
    )
    with TestClient(
        create_app(settings, extractor=extractor, llm=FakeLLM(), metadata_reader=reader)
    ) as client:
        response = _post_file(client)
        assert response.status_code == 202
        intake_id = response.json()["id"]
        detail = client.get(f"/api/v1/intakes/{intake_id}").json()

    assert detail["decision"] == "incomplete_metadata"
    assert detail["state"] == "failed"
    assert detail["metadata_status"] == "incomplete"
    assert detail["paper_id"] is None
    assert detail["metadata_json"]["title"] == "Title only"
    assert detail["metadata_json"]["year"] is None
    assert detail["metadata_json"]["kind"] == "paper"
    assert extractor.calls == []

    with session_factory() as session:
        assert session.scalars(select(Paper)).all() == []
        assert session.scalars(select(Extraction)).all() == []
        failure = session.scalars(select(Failure)).one()
        assert failure.module == "intake"
        assert "incomplete metadata" in failure.error
        assert failure.resolved_at is None
        assert failure.attempts == 1
    assert (settings.storage.incoming_root / intake_id / "paper.pdf").is_file()


def test_missing_kind_marks_incomplete_metadata(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    extractor = FakeExtractor(sample_result)
    reader = FakePdfEvidenceReader(PdfMetadataEvidence(title="Title only", year=2025))
    with TestClient(
        create_app(settings, extractor=extractor, llm=FakeLLM(), metadata_reader=reader)
    ) as client:
        response = _post_file(client)
        assert response.status_code == 202
        intake_id = response.json()["id"]
        detail = client.get(f"/api/v1/intakes/{intake_id}").json()

    assert detail["decision"] == "incomplete_metadata"
    assert detail["state"] == "failed"
    assert detail["metadata_status"] == "incomplete"
    assert detail["metadata_json"]["title"] == "Title only"
    assert detail["metadata_json"]["year"] == 2025
    assert detail["metadata_json"]["kind"] is None
    assert detail["paper_id"] is None
    assert extractor.calls == []

    with session_factory() as session:
        assert session.scalars(select(Paper)).all() == []
        failure = session.scalars(select(Failure)).one()
        assert failure.module == "intake"
        assert "kind" in failure.error


def test_legal_non_pdf_role_is_accepted_but_records_failure(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    extractor = FakeExtractor(sample_result)
    with TestClient(create_app(settings, extractor=extractor, llm=FakeLLM())) as client:
        response = client.post(
            "/api/v1/intakes/file",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            data={"actor": "alice", "role": "supplement"},
        )
        assert response.status_code == 202
        intake_id = response.json()["id"]
        detail = client.get(f"/api/v1/intakes/{intake_id}").json()

    assert detail["decision"] == "failed"
    assert detail["state"] == "failed"
    assert extractor.calls == []
    with session_factory() as session:
        assert session.scalars(select(Paper)).all() == []
        failure = session.scalars(select(Failure)).one()
        assert "only PDF files" in failure.error


@pytest.mark.parametrize(
    ("filename", "content", "actor", "role", "expected_status", "expected_code"),
    [
        ("paper.pdf", SAMPLE_PDF_BYTES, None, None, 400, "INVALID_ARGUMENT"),
        ("paper.pdf", b"", "alice", None, 400, "INVALID_ARGUMENT"),
        ("notes.exe", b"MZ", "alice", None, 415, "UNSUPPORTED_FILE_TYPE"),
        ("paper.pdf", SAMPLE_PDF_BYTES, "alice", "ebook", 400, "INVALID_ARGUMENT"),
        ("paper.txt", b"hello", "alice", "pdf", 400, "INVALID_ARGUMENT"),
        ("../paper.pdf", SAMPLE_PDF_BYTES, "alice", None, 400, "INVALID_ARGUMENT"),
        ("sub/paper.pdf", SAMPLE_PDF_BYTES, "alice", None, 400, "INVALID_ARGUMENT"),
        ("paper.pdf", b"not a pdf", "alice", None, 400, "INVALID_ARGUMENT"),
    ],
)
def test_upload_validation_errors_use_error_structure(
    settings: Settings,
    session_factory: sessionmaker[Session],
    filename: str,
    content: bytes,
    actor: str | None,
    role: str | None,
    expected_status: int,
    expected_code: str,
) -> None:
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
        )
    ) as client:
        response = _post_file(
            client,
            filename=filename,
            content=content,
            actor=actor,
            role=role,
        )

    assert response.status_code == expected_status
    body = response.json()
    assert body["error"]["code"] == expected_code
    assert isinstance(body["error"]["message"], str)
    assert body["error"]["retryable"] is False

    with session_factory() as session:
        assert session.scalars(select(Intake)).all() == []
    incoming_root = settings.storage.incoming_root
    assert not incoming_root.exists() or list(incoming_root.iterdir()) == []


def test_upload_too_large_returns_413_and_cleans_up(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    small_settings = settings.model_copy(update={"uploads": UploadSettings(max_bytes=10)})
    with TestClient(
        create_app(
            small_settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
        )
    ) as client:
        response = _post_file(client)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"
    with session_factory() as session:
        assert session.scalars(select(Intake)).all() == []
    assert list(small_settings.storage.incoming_root.iterdir()) == []


def test_missing_file_does_not_create_intake(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
        )
    ) as client:
        response = client.post("/api/v1/intakes/file", data={"actor": "alice"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_ARGUMENT"
    with session_factory() as session:
        assert session.scalars(select(Intake)).all() == []


def test_get_unknown_intake_returns_error_structure(
    settings: Settings,
) -> None:
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
        )
    ) as client:
        response = client.get("/api/v1/intakes/01J00000000000000000000000")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_legacy_intake_file_endpoint_keeps_old_response_shape(
    settings: Settings,
    sample_result: ExtractResult,
) -> None:
    extractor = FakeExtractor(sample_result)
    with TestClient(create_app(settings, extractor=extractor, llm=FakeLLM())) as client:
        response = client.post(
            "/api/v1/intake/file",
            files={"file": ("paper.pdf", SAMPLE_PDF_BYTES, "application/pdf")},
            data={"actor": "alice"},
        )
        assert response.status_code == 202
        payload = response.json()
        assert set(payload) == {"intake_id", "file_sha256"}
        assert len(payload["intake_id"]) == 26
        assert payload["file_sha256"] == hashlib.sha256(SAMPLE_PDF_BYTES).hexdigest()

        detail = client.get(f"/api/v1/intakes/{payload['intake_id']}").json()

    assert detail["decision"] == "create_paper"
    assert detail["state"] == "completed"


def test_list_intakes_filters_derived_state_and_paginates(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    rows = [
        Intake(
            id="01J00000000000000000000001",
            channel="by_file",
            actor="alice",
            input_value="a.pdf",
            at="2026-12-23T00:00:04Z",
            doi_status="not_found",
            decision="create_paper",
            metadata_status="ok",
        ),
        Intake(
            id="01J00000000000000000000002",
            channel="by_link",
            actor="alice",
            input_value="https://example.org/b",
            at="2026-12-23T00:00:03Z",
            doi_status="not_found",
            decision="needs_review",
            metadata_status="ok",
        ),
        Intake(
            id="01J00000000000000000000003",
            channel="by_file",
            actor="alice",
            input_value="c.pdf",
            at="2026-12-23T00:00:02Z",
            doi_status="failed",
        ),
        Intake(
            id="01J00000000000000000000004",
            channel="by_doi",
            actor="alice",
            input_value="10.1000/d",
            at="2026-12-23T00:00:01Z",
            doi="10.1000/d",
            doi_status="pending",
        ),
    ]
    with session_factory() as session:
        session.add_all(rows)
        session.commit()

    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
        )
    ) as client:
        completed = client.get("/api/v1/intakes", params={"state": "completed"})
        assert completed.status_code == 200
        assert [item["id"] for item in completed.json()["items"]] == ["01J00000000000000000000001"]
        assert completed.json()["items"][0]["state"] == "completed"

        needs_review = client.get("/api/v1/intakes", params={"state": "needs_review"})
        assert [item["id"] for item in needs_review.json()["items"]] == [
            "01J00000000000000000000002"
        ]

        failed = client.get("/api/v1/intakes", params={"state": "failed"})
        assert [item["id"] for item in failed.json()["items"]] == ["01J00000000000000000000003"]

        processing = client.get("/api/v1/intakes", params={"state": "processing"})
        assert [item["id"] for item in processing.json()["items"]] == ["01J00000000000000000000004"]

        by_channel = client.get("/api/v1/intakes", params={"channel": "by_link"})
        assert [item["id"] for item in by_channel.json()["items"]] == ["01J00000000000000000000002"]

        by_doi_status = client.get("/api/v1/intakes", params={"doi_status": "failed"})
        assert [item["id"] for item in by_doi_status.json()["items"]] == [
            "01J00000000000000000000003"
        ]

        first_page = client.get("/api/v1/intakes", params={"limit": 2}).json()
        assert [item["id"] for item in first_page["items"]] == [
            "01J00000000000000000000001",
            "01J00000000000000000000002",
        ]
        assert first_page["next_cursor"] is not None

        second_page = client.get(
            "/api/v1/intakes",
            params={"limit": 2, "cursor": first_page["next_cursor"]},
        ).json()
        assert [item["id"] for item in second_page["items"]] == [
            "01J00000000000000000000003",
            "01J00000000000000000000004",
        ]
        assert second_page["next_cursor"] is None
