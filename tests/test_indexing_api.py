"""阶段 4a 索引构建、索引接口、向量集合与失败恢复测试。"""

from __future__ import annotations

import hashlib
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM

from clb.adapters.embeddings import FakeEmbedder
from clb.adapters.extractors.base import ExtractResult
from clb.config import Settings
from clb.core.clock import now_utc
from clb.db.models import Card, CardChunk, CardVector, Failure, IndexBuild, Paper
from clb.db.vector import VectorStore, vector_db_path
from clb.domain.chunking import estimate_tokens
from clb.domain.indexing import compute_config_hash
from clb.main import create_app


def _upload(
    client: TestClient,
    *,
    pdf_bytes: bytes = SAMPLE_PDF_BYTES,
    filename: str = "paper.pdf",
) -> str:
    response = client.post(
        "/api/v1/intake/file",
        files={"file": (filename, pdf_bytes, "application/pdf")},
        data={"actor": "alice"},
    )
    assert response.status_code == 202
    intake_id = response.json()["intake_id"]
    intake = client.get(f"/api/v1/intakes/{intake_id}").json()
    assert intake["decision"] == "create_paper"
    paper_id = intake["paper_id"]
    assert isinstance(paper_id, str)
    return paper_id


def _create_build(client: TestClient, payload: dict[str, Any] | None = None) -> str:
    response = client.post("/api/v1/index-builds", json=payload or {"scope": "full"})
    assert response.status_code == 202
    build_id = response.json()["index_build_id"]
    assert isinstance(build_id, str)
    return build_id


def test_full_index_build_persists_chunks_vectors_and_api(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    embedder = FakeEmbedder()
    app = create_app(
        settings,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=embedder,
    )
    with TestClient(app) as client:
        paper_id = _upload(client)
        missing_current = client.get("/api/v1/index-builds/current")
        assert missing_current.status_code == 404
        assert missing_current.json()["error"]["code"] == "NOT_FOUND"

        build_id = _create_build(client)
        detail = client.get(f"/api/v1/index-builds/{build_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert set(body) == {
            "id",
            "target",
            "is_current",
            "scope",
            "collection",
            "embed_model",
            "embed_version",
            "embedding_dim",
            "config_hash",
            "started_at",
            "finished_at",
            "docs",
            "ok",
            "note",
            "state",
        }
        assert body["id"] == build_id
        assert body["target"] == "cards"
        assert body["is_current"] is True
        assert body["scope"] == "full"
        assert body["collection"] == f"cards_{build_id}"
        assert body["embed_model"] == "Qwen3-Embedding-0.6B"
        assert body["embed_version"] == "0.6B"
        assert body["embedding_dim"] == 1024
        assert body["config_hash"] == compute_config_hash(settings)
        assert body["started_at"].endswith("Z")
        assert body["finished_at"] is not None
        assert body["finished_at"].endswith("Z")
        assert body["docs"] == 4
        assert body["ok"] is True
        assert body["note"] is None
        assert body["state"] == "succeeded"

        current = client.get("/api/v1/index-builds/current")
        assert current.status_code == 200
        assert current.json()["id"] == build_id

        listing = client.get("/api/v1/index-builds").json()
        assert listing["next_cursor"] is None
        assert [item["id"] for item in listing["items"]] == [build_id]
        assert (
            client.get("/api/v1/index-builds", params={"scope": "full"}).json()["items"][0]["id"]
            == build_id
        )
        assert (
            client.get("/api/v1/index-builds", params={"ok": "true"}).json()["items"][0]["id"]
            == build_id
        )
        assert (
            client.get("/api/v1/index-builds", params={"is_current": "true"}).json()["items"][0][
                "id"
            ]
            == build_id
        )
        assert client.get("/api/v1/index-builds", params={"ok": "false"}).json()["items"] == []
        assert client.get("/api/v1/index-builds", params={"scope": "paper"}).json()["items"] == []

        missing_build = client.get("/api/v1/index-builds/01JUNKNOWN00000000000000001")
        assert missing_build.status_code == 404
        assert missing_build.json()["error"]["code"] == "NOT_FOUND"

    with session_factory() as session:
        card = session.scalars(select(Card)).one()
        assert card.status == "ok"
        body_json = card.body_json
        assert isinstance(body_json, dict)
        blocks = [block for section in body_json["sections"] for block in section["blocks"]]
        chunks = session.scalars(select(CardChunk).order_by(CardChunk.seq)).all()
        assert len(chunks) == len(blocks) == 4
        assert [row.seq for row in chunks] == [1, 2, 3, 4]
        assert [row.block_id for row in chunks] == [block["id"] for block in blocks]
        for chunk, block in zip(chunks, blocks, strict=True):
            assert chunk.card_id == card.card_id
            assert chunk.text == block["text"]
            assert chunk.tokens == estimate_tokens(block["text"])
            assert chunk.content_hash == hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()
            assert chunk.created_at.endswith("Z")

        vectors = session.scalars(select(CardVector).order_by(CardVector.vec_ref)).all()
        assert len(vectors) == 4
        assert [row.vec_ref for row in vectors] == [1, 2, 3, 4]
        assert all(row.index_build_id == build_id for row in vectors)
        assert [row.chunk_id for row in vectors] == [chunk.chunk_id for chunk in chunks]
        assert [row.content_hash for row in vectors] == [chunk.content_hash for chunk in chunks]
        assert all(row.created_at.endswith("Z") for row in vectors)

        paper = session.get(Paper, paper_id)
        assert paper is not None
        assert paper.stage == "indexed"
        assert session.scalars(select(Failure)).all() == []

    with VectorStore(vector_db_path(settings)) as store:
        assert store.collection_exists(f"cards_{build_id}") is True
        assert store.list_collections() == [f"cards_{build_id}"]
        assert store.count_vectors(f"cards_{build_id}") == 4

    assert len(embedder.calls) == 1
    assert embedder.calls[0] == [chunk.text for chunk in chunks]


def test_index_build_only_includes_indexable_cards(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(sample_result),
            llm=FakeLLM(),
            embedder=FakeEmbedder(),
        )
    ) as client:
        eligible_paper_id = _upload(client)

    failed_llm = FakeLLM(check_response={"verdict": "fail", "reason": "与原文不一致"})
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(sample_result),
            llm=failed_llm,
            embedder=FakeEmbedder(),
        )
    ) as client:
        excluded_paper_id = _upload(
            client,
            pdf_bytes=SAMPLE_PDF_BYTES + b"\n% second paper\n",
            filename="second.pdf",
        )
        cards = client.get(f"/api/v1/papers/{excluded_paper_id}/cards").json()["items"]
        assert len(cards) == 1
        assert cards[0]["indexable"] is False

    embedder = FakeEmbedder()
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
            embedder=embedder,
        )
    ) as client:
        build_id = _create_build(client)
        detail = client.get(f"/api/v1/index-builds/{build_id}").json()
        assert detail["state"] == "succeeded"
        assert detail["docs"] == 4
        assert detail["is_current"] is True

    with session_factory() as session:
        cards_by_paper = {card.paper_id: card for card in session.scalars(select(Card)).all()}
        eligible_card = cards_by_paper[eligible_paper_id]
        excluded_card = cards_by_paper[excluded_paper_id]
        assert excluded_card.status == "ok"

        chunks = session.scalars(select(CardChunk)).all()
        assert len(chunks) == 4
        assert {row.card_id for row in chunks} == {eligible_card.card_id}
        vectors = session.scalars(select(CardVector)).all()
        assert len(vectors) == 4
        assert {row.chunk_id for row in vectors} == {row.chunk_id for row in chunks}

        eligible_paper = session.get(Paper, eligible_paper_id)
        excluded_paper = session.get(Paper, excluded_paper_id)
        assert eligible_paper is not None and eligible_paper.stage == "indexed"
        assert excluded_paper is not None and excluded_paper.stage == "carded"

    with VectorStore(vector_db_path(settings)) as store:
        assert store.count_vectors(f"cards_{build_id}") == 4


def test_failed_build_keeps_current_and_manual_retry_uses_new_build(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    working_embedder = FakeEmbedder()
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(sample_result),
            llm=FakeLLM(),
            embedder=working_embedder,
        )
    ) as client:
        _upload(client)
        build1 = _create_build(client)
        detail1 = client.get(f"/api/v1/index-builds/{build1}").json()
        assert detail1["state"] == "succeeded"
        assert detail1["is_current"] is True

    failing_embedder = FakeEmbedder(error=RuntimeError("embedding offline"))
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
            embedder=failing_embedder,
        )
    ) as client:
        build2 = _create_build(client)
        detail2 = client.get(f"/api/v1/index-builds/{build2}").json()
        assert detail2["state"] == "failed"
        assert detail2["ok"] is False
        assert detail2["note"] == "embedding"
        assert detail2["finished_at"] is None
        assert detail2["docs"] is None
        assert detail2["is_current"] is False

        current = client.get("/api/v1/index-builds/current").json()
        assert current["id"] == build1
        assert current["is_current"] is True

        failures = client.get("/api/v1/failures", params={"module": "index_builds"}).json()
        assert failures["next_cursor"] is None
        assert len(failures["items"]) == 1
        failure = failures["items"][0]
        failure_id = failure["id"]
        assert failure["ref_id"] == build2
        assert failure["attempts"] == 1
        assert failure["resolved_at"] is None
        assert failure["next_retry_at"] is not None
        assert "embedding" in failure["error"]
        assert "RuntimeError: embedding offline" in failure["error"]

    with session_factory() as session:
        assert {row.index_build_id for row in session.scalars(select(CardVector)).all()} == {build1}
    with VectorStore(vector_db_path(settings)) as store:
        assert store.list_collections() == [f"cards_{build1}"]
        assert store.count_vectors(f"cards_{build1}") == 4

    retry_embedder = FakeEmbedder()
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
            embedder=retry_embedder,
        )
    ) as client:
        retry_response = client.post(f"/api/v1/failures/{failure_id}/retry")
        assert retry_response.status_code == 202
        after = client.get(f"/api/v1/failures/{failure_id}").json()
        assert after["resolved_at"] is not None
        assert after["attempts"] == 2
        assert after["next_retry_at"] is None

        current = client.get("/api/v1/index-builds/current").json()
        build3 = current["id"]
        assert build3 not in {build1, build2}
        assert current["state"] == "succeeded"
        assert current["docs"] == 4
        assert current["is_current"] is True

        build2_detail = client.get(f"/api/v1/index-builds/{build2}").json()
        assert build2_detail["state"] == "failed"
        build1_detail = client.get(f"/api/v1/index-builds/{build1}").json()
        assert build1_detail["state"] == "succeeded"
        assert build1_detail["is_current"] is False

        listing = client.get("/api/v1/index-builds").json()["items"]
        assert {item["id"] for item in listing} == {build1, build2, build3}

    with session_factory() as session:
        chunks = session.scalars(select(CardChunk)).all()
        assert len(chunks) == 4
        vectors = session.scalars(select(CardVector)).all()
        assert len(vectors) == 8
        assert {row.index_build_id for row in vectors} == {build1, build3}
        assert {row.chunk_id for row in vectors} == {row.chunk_id for row in chunks}
        failure_row = session.get(Failure, failure_id)
        assert failure_row is not None
        assert failure_row.resolved_at is not None
        assert failure_row.attempts == 2

    with VectorStore(vector_db_path(settings)) as store:
        assert sorted(store.list_collections()) == sorted([f"cards_{build1}", f"cards_{build3}"])
        assert store.count_vectors(f"cards_{build1}") == 4
        assert store.count_vectors(f"cards_{build3}") == 4

    assert len(working_embedder.calls) == 1
    assert len(failing_embedder.calls) == 1
    assert len(retry_embedder.calls) == 1


def test_embedding_dimension_mismatch_fails_build_without_switching_current(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    bad_embedder = FakeEmbedder(dim=8)
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(sample_result),
            llm=FakeLLM(),
            embedder=bad_embedder,
        )
    ) as client:
        _upload(client)
        build_id = _create_build(client)
        detail = client.get(f"/api/v1/index-builds/{build_id}").json()
        assert detail["state"] == "failed"
        assert detail["note"] == "embedding"
        assert detail["is_current"] is False
        assert client.get("/api/v1/index-builds/current").status_code == 404
        failures = client.get("/api/v1/failures", params={"module": "index_builds"}).json()
        assert len(failures["items"]) == 1
        assert "dimension mismatch" in failures["items"][0]["error"]

    with VectorStore(vector_db_path(settings)) as store:
        assert store.list_collections() == []
    with session_factory() as session:
        assert session.scalars(select(CardVector)).all() == []


def test_index_build_api_validates_scope_conflict_and_pagination(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    app = create_app(
        settings,
        extractor=FakeExtractor(error=RuntimeError("unused")),
        llm=FakeLLM(),
        embedder=FakeEmbedder(),
    )
    with TestClient(app) as client:
        assert client.get("/api/v1/index-builds/current").status_code == 404
        for payload in (
            {"scope": "incremental"},
            {"scope": "paper"},
            {"scope": "paper", "paper_id": "01JUNKNOWN00000000000000001"},
            {"scope": "bogus"},
        ):
            response = client.post("/api/v1/index-builds", json=payload)
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "INVALID_ARGUMENT"

        running_id = "01JBUILD0000000000000000001"
        running_collection = f"cards_{running_id}"
        with session_factory() as session:
            session.add(
                IndexBuild(
                    id=running_id,
                    target="cards",
                    is_current=False,
                    scope="full",
                    collection=running_collection,
                    embed_model=settings.models.embed.name,
                    embed_version=settings.models.embed.version,
                    embedding_dim=settings.models.embed.dim,
                    config_hash=compute_config_hash(settings),
                    started_at=now_utc(),
                    ok=None,
                )
            )
            session.commit()

        conflict = client.post("/api/v1/index-builds", json={"scope": "full"})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "CONFLICT"
        assert conflict.json()["error"]["details"] == {"index_build_id": running_id}

        with session_factory() as session:
            row = session.get(IndexBuild, running_id)
            assert row is not None
            row.ok = False
            row.note = "test"
            session.commit()

        build1 = _create_build(client)
        build2 = _create_build(client)
        assert build1 != build2

        all_items = client.get("/api/v1/index-builds").json()["items"]
        assert {item["id"] for item in all_items} == {running_id, build1, build2}
        assert (
            client.get("/api/v1/index-builds", params={"is_current": "true"}).json()["items"][0][
                "id"
            ]
            == build2
        )
        assert (
            client.get("/api/v1/index-builds", params={"ok": "false"}).json()["items"][0]["id"]
            == running_id
        )

        seen: list[str] = []
        cursor: str | None = None
        for _ in range(5):
            params: dict[str, Any] = {"limit": 1}
            if cursor is not None:
                params["cursor"] = cursor
            page = client.get("/api/v1/index-builds", params=params).json()
            assert len(page["items"]) <= 1
            seen.extend(item["id"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert len(seen) == 3
        assert set(seen) == {running_id, build1, build2}

        invalid_cursor = client.get("/api/v1/index-builds", params={"cursor": "bad"})
        assert invalid_cursor.status_code == 400
        assert invalid_cursor.json()["error"]["code"] == "INVALID_ARGUMENT"


def test_startup_recovers_interrupted_builds_and_cleans_collection(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    interrupted_id = "01JBUILD0000000000000000002"
    collection = f"cards_{interrupted_id}"
    with session_factory() as session:
        session.add(
            IndexBuild(
                id=interrupted_id,
                target="cards",
                is_current=False,
                scope="full",
                collection=collection,
                embed_model=settings.models.embed.name,
                embed_version=settings.models.embed.version,
                embedding_dim=settings.models.embed.dim,
                config_hash=compute_config_hash(settings),
                started_at=now_utc(),
                ok=None,
            )
        )
        session.commit()
    with VectorStore(vector_db_path(settings)) as store:
        store.create_collection(collection, settings.models.embed.dim)
        store.insert_vectors(collection, [[0.0] * settings.models.embed.dim])

    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
            embedder=FakeEmbedder(),
        )
    ) as client:
        recovered = client.get(f"/api/v1/index-builds/{interrupted_id}").json()
        assert recovered["state"] == "failed"
        assert recovered["ok"] is False
        assert recovered["note"] == "interrupted"
        assert recovered["finished_at"] is None
        assert recovered["is_current"] is False
        assert client.get("/api/v1/index-builds/current").status_code == 404

        failures = client.get("/api/v1/failures", params={"module": "index_builds"}).json()
        assert len(failures["items"]) == 1
        assert failures["items"][0]["ref_id"] == interrupted_id
        assert "interrupted" in failures["items"][0]["error"]

        new_build = _create_build(client)
        detail = client.get(f"/api/v1/index-builds/{new_build}").json()
        assert detail["state"] == "succeeded"
        assert detail["docs"] == 0

    with VectorStore(vector_db_path(settings)) as store:
        assert store.collection_exists(collection) is False
        assert store.list_collections() == [f"cards_{new_build}"]


def test_empty_library_full_build_succeeds_with_zero_docs(settings: Settings) -> None:
    embedder = FakeEmbedder()
    with TestClient(
        create_app(
            settings,
            extractor=FakeExtractor(error=RuntimeError("unused")),
            llm=FakeLLM(),
            embedder=embedder,
        )
    ) as client:
        build_id = _create_build(client)
        detail = client.get(f"/api/v1/index-builds/{build_id}").json()
        assert detail["state"] == "succeeded"
        assert detail["ok"] is True
        assert detail["docs"] == 0
        assert detail["is_current"] is True
        current = client.get("/api/v1/index-builds/current").json()
        assert current["id"] == build_id

    assert embedder.calls == []
    with VectorStore(vector_db_path(settings)) as store:
        assert store.count_vectors(f"cards_{build_id}") == 0
