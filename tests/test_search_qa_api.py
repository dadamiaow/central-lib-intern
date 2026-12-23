"""阶段 4b 检索、过滤与带引用问答测试。"""

from __future__ import annotations

import copy
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeExtractor, FakeLLM, make_card_output

from clb.adapters.embeddings import FakeEmbedder
from clb.adapters.extractors.base import ExtractResult
from clb.adapters.llm import LLMError, LLMResponseFormatError
from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.ids import new_id
from clb.db.models import (
    Anchor,
    CardChunk,
    ChatLog,
    Failure,
    IndexBuild,
    Paper,
    Project,
    ProjectPaper,
)
from clb.db.vector import VectorStore, vector_db_path
from clb.domain.qa import NO_HIT_ANSWER, select_context_hits
from clb.main import create_app

CHUNK_VECTORS: dict[str, list[float]] = {
    "TfR1 是转铁蛋白受体。": [1.0, 0.0, 0.0, 0.0],
    "研究发表于 2026 年。": [0.0, 1.0, 0.0, 0.0],
    "列表包含两个条目。": [0.0, 0.0, 1.0, 0.0],
    "第二页给出了段落内容。": [0.0, 0.0, 0.0, 1.0],
    "TfR1 是什么？": [1.0, 0.0, 0.0, 0.0],
}
SESSION_A = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
MISSING_SESSION = "01ARZ3NDEKTSV4RRFFQ69G5FAW"


class MappingEmbedder:
    """按文本映射返回固定向量，便于断言排序和余弦分数。"""

    def __init__(self, mapping: dict[str, list[float]]) -> None:
        self.mapping = mapping
        self.calls: list[list[str]] = []
        self.error: Exception | None = None

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.error is not None:
            raise self.error
        return [list(self.mapping.get(text, [0.0, 0.0, 0.0, 1.0])) for text in texts]


class MutatingEmbedder(FakeEmbedder):
    """在查询向量化期间执行回调，模拟检索窗口内论文状态发生变化。"""

    def __init__(self, callback: Callable[[], None]) -> None:
        super().__init__()
        self._callback = callback

    def embed(self, texts: list[str]) -> list[list[float]]:
        self._callback()
        return super().embed(texts)


class SequencedCardLLM(FakeLLM):
    """按上传顺序返回不同卡片，便于构造不同论文和不同分块向量。"""

    def __init__(self, responses: list[dict[str, object]]) -> None:
        super().__init__()
        self.responses = list(responses)

    def generate_card(self, *, system: str, user: str) -> dict[str, object]:
        self.calls.append((system, user))
        assert self.responses, "generate_card called more times than expected"
        return self.responses.pop(0)


def _prefixed_card_output(prefix: str, tags: list[str]) -> dict[str, object]:
    output = make_card_output(tags=tags)
    sections = output["sections"]
    assert isinstance(sections, dict)
    for section in sections.values():
        assert isinstance(section, dict)
        blocks = section["blocks"]
        assert isinstance(blocks, list)
        for block in blocks:
            assert isinstance(block, dict)
            block["text"] = f"{prefix}{block['text']}"
    return output


def _settings_dim4(settings: Settings) -> Settings:
    cloned = copy.deepcopy(settings)
    cloned.models.embed.dim = 4
    return cloned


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
    intake = client.get(f"/api/v1/intakes/{response.json()['intake_id']}").json()
    assert intake["decision"] == "create_paper"
    paper_id = intake["paper_id"]
    assert isinstance(paper_id, str)
    return paper_id


def _build(client: TestClient) -> str:
    response = client.post("/api/v1/index-builds", json={"scope": "full"})
    assert response.status_code == 202
    build_id = response.json()["index_build_id"]
    detail = client.get(f"/api/v1/index-builds/{build_id}").json()
    assert detail["state"] == "succeeded", detail
    assert detail["is_current"] is True
    return build_id


def _chunks_by_block(session_factory: sessionmaker[Session]) -> dict[str, CardChunk]:
    with session_factory() as session:
        rows = session.scalars(select(CardChunk).order_by(CardChunk.card_id, CardChunk.seq)).all()
    return {row.block_id: row for row in rows}


def _search(
    client: TestClient,
    *,
    query: str = "q",
    filters: dict[str, Any] | None = None,
    top_k: int | None = 50,
) -> Any:
    payload: dict[str, Any] = {"query": query}
    if filters is not None:
        payload["filters"] = filters
    if top_k is not None:
        payload["top_k"] = top_k
    return client.post("/api/v1/search", json=payload)


def test_search_ranking_hit_shape_anchors_and_no_chat_log(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    # 把默认 top_k 调小，验证接口省略 top_k 时按配置取值，而不是写死常量。
    settings4.search.top_k_default = 2
    embedder = MappingEmbedder(CHUNK_VECTORS)
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=embedder,
    )
    with TestClient(app) as client:
        paper_id = _upload(client)
        build_id = _build(client)
        chunks = _chunks_by_block(session_factory)

        response = _search(client, query="TfR1 是什么？", top_k=2)
        assert response.status_code == 200
        body = response.json()
        assert body["index_build_id"] == build_id
        hits = body["hits"]
        assert len(hits) == 2
        assert [hit["block_id"] for hit in hits] == ["b1", hits[1]["block_id"]]
        assert hits[0]["text"] == "TfR1 是转铁蛋白受体。"
        assert hits[0]["score"] == 1.0
        assert hits[0]["score"] >= hits[1]["score"]
        assert all(-1.0 <= hit["score"] <= 1.0 for hit in hits)

        first = hits[0]
        assert set(first) == {
            "chunk_id",
            "card_id",
            "paper_id",
            "lang",
            "block_id",
            "score",
            "text",
            "review_status",
            "anchors",
        }
        assert first["card_id"] == chunks["b1"].card_id
        assert first["paper_id"] == paper_id
        assert first["lang"] == "zh"
        assert first["review_status"] == "none"
        assert len(first["anchors"]) == 1
        anchor = first["anchors"][0]
        assert set(anchor) == {
            "anchor_id",
            "card_id",
            "block_id",
            "kind",
            "value",
            "unit",
            "source_file_id",
            "source_page",
            "source_rect",
            "quote",
            "state",
        }
        assert anchor["card_id"] == first["card_id"]
        assert anchor["block_id"] == "b1"
        assert anchor["state"] == "verified"
        assert anchor["quote"] == "TfR1 antibody binding"
        assert anchor["source_page"] == 1

        assert first["chunk_id"] == chunks["b1"].chunk_id

        top1 = _search(client, query="TfR1 是什么？", top_k=1)
        assert top1.status_code == 200
        assert len(top1.json()["hits"]) == 1
        assert top1.json()["hits"][0]["block_id"] == "b1"

        default_top_k = _search(client, query="TfR1 是什么？", top_k=None)
        assert default_top_k.status_code == 200
        assert len(default_top_k.json()["hits"]) == 2

    with session_factory() as session:
        assert session.scalars(select(ChatLog)).all() == []
        assert session.scalars(select(Failure)).all() == []


def test_select_context_hits_takes_rank_prefix_and_always_keeps_first() -> None:
    hits = [
        SimpleNamespace(text="甲" * 10),
        SimpleNamespace(text="乙" * 5),
        SimpleNamespace(text="丙" * 10),
    ]

    selected = select_context_hits(hits, 16)

    assert [hit.text for hit in selected] == ["甲" * 10, "乙" * 5]

    # 单条命中本身超过预算时仍保留第 1 条，避免模型收到空上下文。
    assert [hit.text for hit in select_context_hits(hits, 3)] == ["甲" * 10]
    assert select_context_hits([], 100) == []


def test_qa_context_budget_limits_prompt_hits_but_keeps_retrieval_snapshot(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    # b1 文本 "TfR1 是转铁蛋白受体。" 估算 10 tokens；预算 10 只容纳排名第 1 的 b1。
    settings4.search.qa_context_max_tokens = 10
    llm = FakeLLM()
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=llm,
        embedder=MappingEmbedder(CHUNK_VECTORS),
    )
    with TestClient(app) as client:
        _upload(client)
        build_id = _build(client)
        chunks = _chunks_by_block(session_factory)
        llm.qa_response = {
            "answer": "TfR1 是转铁蛋白受体。",
            "citations": [chunks["b1"].chunk_id],
        }

        response = client.post("/api/v1/qa", json={"question": "TfR1 是什么？", "top_k": 4})

        assert response.status_code == 200
        body = response.json()
        assert body["index_build_id"] == build_id
        assert len(body["retrieval"]["hits"]) == 4
        assert len(llm.qa_calls) == 1
        _system, user = llm.qa_calls[0]
        assert "TfR1 是什么？" in user
        assert chunks["b1"].chunk_id in user
        for block_id in ("b2", "b3", "b4"):
            assert chunks[block_id].chunk_id not in user
        assert "TfR1 是转铁蛋白受体。" in user

    with session_factory() as session:
        log = session.get(ChatLog, body["chat_log_id"])
        assert log is not None
        assert len(log.retrieval["hits"]) == 4


def test_search_cosine_score_stays_accurate_for_unnormalized_model_output(
    settings: Settings,
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    scaled_embedder = FakeEmbedder(
        vectors=[
            [2.0, 0.0, 0.0, 0.0],
            [0.0, 2.0, 0.0, 0.0],
            [0.0, 0.0, 2.0, 0.0],
            [0.0, 0.0, 0.0, 2.0],
        ]
    )
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=scaled_embedder,
    )
    with TestClient(app) as client:
        _upload(client)
        _build(client)
        # 查询向量也未归一化且不与坐标轴重合：[3, 4] 与 [0, 1] 的夹角余弦应为 0.8。
        app.state.embedder = MappingEmbedder({"q": [3.0, 4.0, 0.0, 0.0]})
        response = _search(client, query="q", top_k=2)
        assert response.status_code == 200
        hits = response.json()["hits"]
        assert [hit["block_id"] for hit in hits] == ["b2", "b1"]
        assert hits[0]["score"] == pytest.approx(0.8, abs=1e-5)
        assert hits[1]["score"] == pytest.approx(0.6, abs=1e-5)


def test_search_filters_support_project_tags_stage_and_or(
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
        paper1 = _upload(client)
        paper2 = _upload(
            client,
            pdf_bytes=SAMPLE_PDF_BYTES + b"\n% second paper\n",
            filename="second.pdf",
        )
        assert paper1 != paper2
        build_id = _build(client)
        assert client.get(f"/api/v1/index-builds/{build_id}").json()["docs"] == 8

        project_active = new_id()
        project_inactive = new_id()
        with session_factory() as session:
            p1 = session.get(Paper, paper1)
            p2 = session.get(Paper, paper2)
            assert p1 is not None and p2 is not None
            p1.tags = ["alpha", "shared"]
            p2.tags = ["beta", "shared"]
            p1.stage = "indexed"
            p2.stage = "checked"
            session.add_all(
                [
                    Project(project_id=project_active, name="active-project", active=True),
                    Project(project_id=project_inactive, name="inactive-project", active=False),
                    ProjectPaper(
                        project_id=project_active,
                        paper_id=paper1,
                        role="core",
                        active=True,
                    ),
                    ProjectPaper(
                        project_id=project_active,
                        paper_id=paper2,
                        role="core",
                        active=False,
                    ),
                    ProjectPaper(
                        project_id=project_inactive,
                        paper_id=paper1,
                        role="core",
                        active=True,
                    ),
                ]
            )
            session.commit()

        def search_papers(filters: dict[str, Any]) -> list[str]:
            response = _search(client, query="q", filters=filters, top_k=50)
            assert response.status_code == 200, response.text
            return [hit["paper_id"] for hit in response.json()["hits"]]

        assert len(search_papers({})) == 8
        assert search_papers({"tags": ["alpha"]}) == [paper1] * 4
        assert sorted(set(search_papers({"tags": ["alpha", "beta"]}))) == sorted([paper1, paper2])
        assert len(search_papers({"tags": ["alpha", "beta"]})) == 8
        assert search_papers({"tags": ["beta"]}) == [paper2] * 4
        assert search_papers({"stage": "checked"}) == [paper2] * 4
        assert search_papers({"stage": "indexed"}) == [paper1] * 4
        assert search_papers({"stage": "extracted"}) == []
        assert search_papers({"project_id": project_active}) == [paper1] * 4
        assert search_papers({"project_id": project_inactive}) == []
        assert search_papers({"project_id": new_id()}) == []
        assert search_papers({"tags": ["unknown"]}) == []
        assert (
            search_papers(
                {
                    "tags": ["beta"],
                    "stage": "checked",
                    "project_id": project_active,
                }
            )
            == []
        )
        assert (
            search_papers(
                {
                    "tags": ["alpha"],
                    "stage": "indexed",
                    "project_id": project_active,
                }
            )
            == [paper1] * 4
        )

    with session_factory() as session:
        assert session.scalars(select(ChatLog)).all() == []


def test_search_filters_candidates_before_top_k_cutoff(
    settings: Settings,
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    llm = SequencedCardLLM(
        [
            _prefixed_card_output("A：", ["alpha", "shared", "paper-a"]),
            _prefixed_card_output("B：", ["beta", "shared", "paper-b"]),
        ]
    )
    vectors = {
        "A：TfR1 是转铁蛋白受体。": [1.0, 0.0, 0.0, 0.0],
        "A：研究发表于 2026 年。": [0.0, 1.0, 0.0, 0.0],
        "A：列表包含两个条目。": [0.0, 0.0, 1.0, 0.0],
        "A：第二页给出了段落内容。": [0.0, 0.0, 0.0, 1.0],
        "B：TfR1 是转铁蛋白受体。": [0.6, 0.8, 0.0, 0.0],
        "B：研究发表于 2026 年。": [0.0, 0.6, 0.8, 0.0],
        "B：列表包含两个条目。": [0.0, 0.0, 0.6, 0.8],
        "B：第二页给出了段落内容。": [0.0, 0.6, 0.0, 0.8],
        "q": [1.0, 0.0, 0.0, 0.0],
    }
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=llm,
        embedder=MappingEmbedder(vectors),
    )
    with TestClient(app) as client:
        paper_a = _upload(client)
        paper_b = _upload(
            client,
            pdf_bytes=SAMPLE_PDF_BYTES + b"\n% paper b\n",
            filename="paper-b.pdf",
        )
        assert paper_a != paper_b
        _build(client)

        # 全局最相似的 A 卡分块分数为 1.0；过滤掉 A 后，top_k=1 必须返回 B 卡里最相似的 b1。
        unfiltered = _search(client, query="q", top_k=1)
        assert unfiltered.status_code == 200
        assert unfiltered.json()["hits"][0]["paper_id"] == paper_a
        assert unfiltered.json()["hits"][0]["score"] == 1.0

        filtered = _search(client, query="q", filters={"tags": ["beta"]}, top_k=1)
        assert filtered.status_code == 200
        hits = filtered.json()["hits"]
        assert len(hits) == 1
        assert hits[0]["paper_id"] == paper_b
        assert hits[0]["block_id"] == "b1"
        assert hits[0]["text"] == "B：TfR1 是转铁蛋白受体。"
        assert hits[0]["score"] == pytest.approx(0.6, abs=1e-5)


def test_search_rechecks_filters_after_query_embedding(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    app = create_app(
        settings,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=FakeEmbedder(),
    )
    with TestClient(app) as client:
        paper_id = _upload(client)
        _build(client)
        with session_factory() as session:
            paper = session.get(Paper, paper_id)
            assert paper is not None
            paper.tags = ["alpha"]
            session.commit()

        def switch_tags() -> None:
            with session_factory() as session:
                paper = session.get(Paper, paper_id)
                assert paper is not None
                paper.tags = ["beta"]
                session.commit()

        # 候选已按 alpha 选出；查询向量化期间标签被改掉，命中后复查必须剔除。
        app.state.embedder = MutatingEmbedder(switch_tags)
        response = _search(client, query="q", filters={"tags": ["alpha"]}, top_k=4)
        assert response.status_code == 200
        assert response.json()["hits"] == []


def test_search_and_qa_reject_stale_config_and_model_mismatch(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=MappingEmbedder(CHUNK_VECTORS),
    )
    with TestClient(app) as client:
        _upload(client)
        _build(client)

        original_name = settings4.models.embed.name
        original_dim = settings4.models.embed.dim
        original_max_tokens = settings4.search.chunk_max_tokens

        settings4.search.chunk_max_tokens = 256
        stale_search = _search(client, query="TfR1 是什么？")
        assert stale_search.status_code == 409
        assert stale_search.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"
        stale_qa = client.post("/api/v1/qa", json={"question": "TfR1 是什么？"})
        assert stale_qa.status_code == 409
        assert stale_qa.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"

        settings4.search.chunk_max_tokens = original_max_tokens
        assert _search(client, query="TfR1 是什么？").status_code == 200

        settings4.models.embed.name = "other-embedding-model"
        name_mismatch = _search(client, query="TfR1 是什么？")
        assert name_mismatch.status_code == 409
        assert name_mismatch.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"
        settings4.models.embed.name = original_name

        settings4.models.embed.dim = original_dim * 2
        dim_mismatch = _search(client, query="TfR1 是什么？")
        assert dim_mismatch.status_code == 409
        assert dim_mismatch.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"
        settings4.models.embed.dim = original_dim

    with session_factory() as session:
        assert session.scalars(select(ChatLog)).all() == []


def test_query_embedding_invalid_vectors_return_502(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=MappingEmbedder(CHUNK_VECTORS),
    )
    with TestClient(app) as client:
        _upload(client)
        build_id = _build(client)
        for raw in ([0.0, 0.0, 0.0, 0.0], [float("nan"), 0.0, 0.0, 0.0]):
            app.state.embedder = FakeEmbedder(vectors=[raw])
            search = _search(client, query="TfR1 是什么？")
            assert search.status_code == 502
            assert search.json()["error"]["code"] == "UPSTREAM_FAILED"
            qa = client.post(
                "/api/v1/qa",
                json={"question": "TfR1 是什么？", "session_id": SESSION_A},
            )
            assert qa.status_code == 502
            assert qa.json()["error"]["code"] == "UPSTREAM_FAILED"

    with session_factory() as session:
        logs = session.scalars(select(ChatLog)).all()
        assert len(logs) == 2
        for log in logs:
            assert log.answer is None
            assert log.model is None
            assert log.index_build_id == build_id
            assert log.retrieval == {
                "filters": {"project_id": None, "tags": [], "stage": None},
                "hits": [],
            }
        assert session.scalars(select(Failure)).all() == []


def test_search_and_qa_require_current_index_and_missing_collection(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    app = create_app(
        settings,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=FakeEmbedder(),
    )
    with TestClient(app) as client:
        response = _search(client, query="q")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"
        qa_response = client.post("/api/v1/qa", json={"question": "q"})
        assert qa_response.status_code == 409
        assert qa_response.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"

        _upload(client)
        build_id = _build(client)
        detail = client.get(f"/api/v1/index-builds/{build_id}").json()
        with VectorStore(vector_db_path(settings)) as store:
            store.drop_collection(detail["collection"])

        missing_search = _search(client, query="q")
        assert missing_search.status_code == 409
        assert missing_search.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"
        missing_qa = client.post("/api/v1/qa", json={"question": "q"})
        assert missing_qa.status_code == 409
        assert missing_qa.json()["error"]["code"] == "INDEX_NOT_AVAILABLE"

    with session_factory() as session:
        assert session.scalars(select(ChatLog)).all() == []


def test_search_and_qa_apply_eligibility_filter_after_build(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    app = create_app(
        settings,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=FakeEmbedder(),
    )
    with TestClient(app) as client:
        paper_id = _upload(client)
        _build(client)
        assert len(_search(client, query="q").json()["hits"]) == 4

        with session_factory() as session:
            paper = session.get(Paper, paper_id)
            assert paper is not None
            paper.retracted_at = now_utc()
            session.commit()
        assert _search(client, query="q").json()["hits"] == []

        with session_factory() as session:
            paper = session.get(Paper, paper_id)
            assert paper is not None
            paper.retracted_at = None
            anchor = session.scalars(select(Anchor)).first()
            assert anchor is not None
            anchor.state = "disputed"
            session.commit()
        assert _search(client, query="q").json()["hits"] == []


def test_qa_success_citations_chat_log_sessions_and_history(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    embedder = MappingEmbedder(CHUNK_VECTORS)
    llm = FakeLLM()
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=llm,
        embedder=embedder,
    )
    with TestClient(app) as client:
        paper_id = _upload(client)
        build_id = _build(client)
        chunks = _chunks_by_block(session_factory)
        b1, b4 = chunks["b1"], chunks["b4"]
        llm.qa_response = {
            "answer": "TfR1 是转铁蛋白受体；第二页给出了段落内容。",
            # 故意带空白和重复引用，服务端应去空白并去重。
            "citations": [f" {b1.chunk_id} ", b4.chunk_id, b1.chunk_id],
        }
        with session_factory() as session:
            b1_anchor = session.scalars(
                select(Anchor).where(
                    Anchor.card_id == b1.card_id,
                    Anchor.block_id == "b1",
                )
            ).one()
            b4_anchor = session.scalars(
                select(Anchor).where(
                    Anchor.card_id == b4.card_id,
                    Anchor.block_id == "b4",
                )
            ).one()

        response = client.post(
            "/api/v1/qa",
            json={
                "question": "TfR1 是什么？",
                "session_id": SESSION_A,
                "filters": {"project_id": None, "tags": [], "stage": None},
                "top_k": 4,
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {
            "chat_log_id",
            "session_id",
            "answer",
            "citations",
            "index_build_id",
            "model",
            "retrieval",
        }
        assert body["session_id"] == SESSION_A
        assert body["answer"] == "TfR1 是转铁蛋白受体；第二页给出了段落内容。"
        assert body["index_build_id"] == build_id
        assert body["model"] == settings4.models.card.name
        assert body["retrieval"]["filters"] == {
            "project_id": None,
            "tags": [],
            "stage": None,
        }
        assert len(body["retrieval"]["hits"]) == 4
        assert all(
            set(hit) == {"chunk_id", "card_id", "score"} for hit in body["retrieval"]["hits"]
        )
        assert body["retrieval"]["hits"][0]["chunk_id"] == b1.chunk_id
        assert body["retrieval"]["hits"][0]["score"] == 1.0

        citations = body["citations"]
        assert [item["chunk_id"] for item in citations] == [b1.chunk_id, b4.chunk_id]
        assert citations[0]["card_id"] == b1.card_id
        assert citations[0]["paper_id"] == paper_id
        assert citations[0]["block_id"] == "b1"
        assert citations[0]["anchor_ids"] == [b1_anchor.anchor_id]
        assert citations[1]["block_id"] == "b4"
        assert citations[1]["anchor_ids"] == [b4_anchor.anchor_id]

        assert len(llm.qa_calls) == 1
        system, user = llm.qa_calls[0]
        assert "JSON" in system and "citations" in system
        assert "TfR1 是什么？" in user
        assert b1.chunk_id in user and b4.chunk_id in user
        assert "TfR1 是转铁蛋白受体。" in user

        with session_factory() as session:
            log = session.get(ChatLog, body["chat_log_id"])
            assert log is not None
            assert log.session_id == SESSION_A
            assert log.question == "TfR1 是什么？"
            assert log.answer == body["answer"]
            assert log.retrieval == body["retrieval"]
            assert log.index_build_id == build_id
            assert log.model == settings4.models.card.name
            assert log.at.endswith("Z")
            assert session.scalars(select(Failure)).all() == []

        # 不带 session_id 时自动生成 ULID；传入已有 ULID（大小写不敏感）时规范化后沿用。
        auto = client.post("/api/v1/qa", json={"question": "TfR1 是什么？", "top_k": 4})
        assert auto.status_code == 200
        auto_session = auto.json()["session_id"]
        assert len(auto_session) == 26
        assert auto_session != SESSION_A

        follow_up = client.post(
            "/api/v1/qa",
            json={
                "question": "TfR1 是什么？",
                "session_id": SESSION_A.lower(),
                "top_k": 4,
            },
        )
        assert follow_up.status_code == 200
        assert follow_up.json()["session_id"] == SESSION_A

        body_log_id = body["chat_log_id"]
        auto_log_id = auto.json()["chat_log_id"]
        follow_up_log_id = follow_up.json()["chat_log_id"]
        # 直接改 at 为不同秒，避免同一秒内 ULID 随机部分影响倒序断言。
        with session_factory() as session:
            for log_id, at in (
                (body_log_id, "2026-01-01T00:00:01Z"),
                (auto_log_id, "2026-01-01T00:00:02Z"),
                (follow_up_log_id, "2026-01-01T00:00:03Z"),
            ):
                log = session.get(ChatLog, log_id)
                assert log is not None
                log.at = at
            session.commit()

        logs = client.get("/api/v1/chat-logs").json()
        assert logs["next_cursor"] is None
        assert [item["id"] for item in logs["items"]] == [
            follow_up_log_id,
            auto_log_id,
            body_log_id,
        ]
        session_logs = client.get("/api/v1/chat-logs", params={"session_id": SESSION_A}).json()
        assert len(session_logs["items"]) == 2
        assert [item["id"] for item in session_logs["items"]] == [
            follow_up_log_id,
            body_log_id,
        ]
        build_logs = client.get("/api/v1/chat-logs", params={"index_build_id": build_id}).json()
        assert len(build_logs["items"]) == 3
        assert (
            client.get("/api/v1/chat-logs", params={"session_id": MISSING_SESSION}).json()["items"]
            == []
        )
        multi_session = client.get(
            "/api/v1/chat-logs",
            params=[("session_id", SESSION_A), ("session_id", auto_session)],
        ).json()
        assert [item["id"] for item in multi_session["items"]] == [
            follow_up_log_id,
            auto_log_id,
            body_log_id,
        ]

        page1 = client.get("/api/v1/chat-logs", params={"limit": 1}).json()
        assert [item["id"] for item in page1["items"]] == [follow_up_log_id]
        assert page1["next_cursor"] is not None
        page2 = client.get(
            "/api/v1/chat-logs",
            params={"limit": 2, "cursor": page1["next_cursor"]},
        ).json()
        assert [item["id"] for item in page2["items"]] == [auto_log_id, body_log_id]
        assert page2["next_cursor"] is None
        assert client.get("/api/v1/chat-logs", params={"cursor": "bad"}).status_code == 400


def test_qa_no_hit_writes_fixed_answer_without_calling_llm_or_embedder(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    embedder = FakeEmbedder()
    llm = FakeLLM()
    app = create_app(
        settings,
        extractor=FakeExtractor(sample_result),
        llm=llm,
        embedder=embedder,
    )
    with TestClient(app) as client:
        _upload(client)
        build_id = _build(client)
        embedder.calls.clear()

        search = _search(
            client,
            query="q",
            filters={"tags": ["no-such-tag"]},
            top_k=8,
        )
        assert search.status_code == 200
        assert search.json() == {"index_build_id": build_id, "hits": []}
        assert embedder.calls == []

        response = client.post(
            "/api/v1/qa",
            json={
                "question": "没有命中的问题",
                "filters": {"tags": ["no-such-tag"]},
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["answer"] == NO_HIT_ANSWER
        assert body["citations"] == []
        assert body["model"] is None
        assert body["retrieval"] == {
            "filters": {"project_id": None, "tags": ["no-such-tag"], "stage": None},
            "hits": [],
        }
        assert body["index_build_id"] == build_id
        assert len(body["session_id"]) == 26
        assert llm.qa_calls == []
        assert embedder.calls == []

        with session_factory() as session:
            log = session.get(ChatLog, body["chat_log_id"])
            assert log is not None
            assert log.answer == NO_HIT_ANSWER
            assert log.model is None
            assert log.retrieval == body["retrieval"]
            assert log.index_build_id == build_id
            assert session.scalars(select(Failure)).all() == []


def test_qa_embedding_failure_writes_chat_log_and_returns_502(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    embedder = FakeEmbedder()
    llm = FakeLLM()
    app = create_app(
        settings,
        extractor=FakeExtractor(sample_result),
        llm=llm,
        embedder=embedder,
    )
    with TestClient(app) as client:
        _upload(client)
        build_id = _build(client)
        embedder.error = RuntimeError("embedding service offline")

        response = client.post(
            "/api/v1/qa",
            json={
                "question": "TfR1 是什么？",
                "filters": {"tags": ["tfr1"]},
            },
        )
        assert response.status_code == 502
        error = response.json()["error"]
        assert error["code"] == "UPSTREAM_FAILED"
        assert error["retryable"] is True
        assert "embedding" in error["message"]
        assert llm.qa_calls == []

        with session_factory() as session:
            logs = session.scalars(select(ChatLog)).all()
            assert len(logs) == 1
            log = logs[0]
            assert log.answer is None
            assert log.model is None
            assert log.index_build_id == build_id
            assert log.retrieval == {
                "filters": {"project_id": None, "tags": ["tfr1"], "stage": None},
                "hits": [],
            }
            assert session.scalars(select(Failure)).all() == []

        search = _search(client, query="TfR1 是什么？")
        assert search.status_code == 502
        assert search.json()["error"]["code"] == "UPSTREAM_FAILED"
        with session_factory() as session:
            assert len(session.scalars(select(ChatLog)).all()) == 1


def test_query_embedding_dimension_mismatch_returns_502_and_logs_qa_failure(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=FakeLLM(),
        embedder=MappingEmbedder(CHUNK_VECTORS),
    )
    with TestClient(app) as client:
        _upload(client)
        build_id = _build(client)
        app.state.embedder = FakeEmbedder(dim=8)

        search = _search(client, query="q")
        assert search.status_code == 502
        assert search.json()["error"]["code"] == "UPSTREAM_FAILED"

        qa = client.post("/api/v1/qa", json={"question": "q"})
        assert qa.status_code == 502
        assert qa.json()["error"]["code"] == "UPSTREAM_FAILED"

        with session_factory() as session:
            logs = session.scalars(select(ChatLog)).all()
            assert len(logs) == 1
            log = logs[0]
            assert log.answer is None
            assert log.model is None
            assert log.index_build_id == build_id
            assert log.retrieval == {
                "filters": {"project_id": None, "tags": [], "stage": None},
                "hits": [],
            }
            assert session.scalars(select(Failure)).all() == []


def test_qa_llm_failure_bad_schema_and_foreign_citation_write_chat_log(
    settings: Settings,
    session_factory: sessionmaker[Session],
    sample_result: ExtractResult,
) -> None:
    settings4 = _settings_dim4(settings)
    embedder = MappingEmbedder(CHUNK_VECTORS)
    llm = FakeLLM()
    app = create_app(
        settings4,
        extractor=FakeExtractor(sample_result),
        llm=llm,
        embedder=embedder,
    )
    with TestClient(app) as client:
        _upload(client)
        build_id = _build(client)
        chunk = _chunks_by_block(session_factory)["b1"]

        llm.qa_error = LLMError("LLM request failed: HTTP 503")
        failed = client.post("/api/v1/qa", json={"question": "TfR1 是什么？", "top_k": 2})
        assert failed.status_code == 502
        failed_error = failed.json()["error"]
        assert failed_error["code"] == "UPSTREAM_FAILED"
        assert failed_error["retryable"] is True

        llm.qa_error = LLMResponseFormatError("LLM content is not valid JSON")
        invalid_json = client.post("/api/v1/qa", json={"question": "TfR1 是什么？", "top_k": 2})
        assert invalid_json.status_code == 502
        invalid_json_error = invalid_json.json()["error"]
        assert invalid_json_error["code"] == "UPSTREAM_FAILED"
        assert invalid_json_error["retryable"] is False

        llm.qa_error = None
        llm.qa_response = {"answer": "答案", "citations": []}
        bad_schema = client.post("/api/v1/qa", json={"question": "TfR1 是什么？", "top_k": 2})
        assert bad_schema.status_code == 502
        bad_schema_error = bad_schema.json()["error"]
        assert bad_schema_error["code"] == "UPSTREAM_FAILED"
        assert bad_schema_error["retryable"] is False

        llm.qa_response = {
            "answer": "编造引用",
            "citations": [chunk.chunk_id, "01J-UNKNOWN-CHUNK"],
        }
        foreign = client.post("/api/v1/qa", json={"question": "TfR1 是什么？", "top_k": 2})
        assert foreign.status_code == 502
        error = foreign.json()["error"]
        assert error["code"] == "UPSTREAM_FAILED"
        assert error["retryable"] is False
        assert error["details"] == {"unknown_chunk_ids": ["01J-UNKNOWN-CHUNK"]}

        assert len(llm.qa_calls) == 4
        with session_factory() as session:
            logs = session.scalars(select(ChatLog).order_by(ChatLog.at)).all()
            assert len(logs) == 4
            for log in logs:
                assert log.answer is None
                assert log.model == settings4.models.card.name
                assert log.index_build_id == build_id
                assert len(log.retrieval["hits"]) == 2
                assert log.retrieval["filters"] == {
                    "project_id": None,
                    "tags": [],
                    "stage": None,
                }
            assert session.scalars(select(Failure)).all() == []


def test_search_and_qa_request_validation_does_not_write_chat_log(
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
        cases = [
            ("/api/v1/search", {"query": "   "}),
            ("/api/v1/search", {"query": "q", "top_k": 0}),
            ("/api/v1/search", {"query": "q", "top_k": 51}),
            ("/api/v1/search", {"query": "q", "filters": {"unknown": 1}}),
            ("/api/v1/qa", {"question": "   "}),
            ("/api/v1/qa", {"question": "q", "session_id": "   "}),
            ("/api/v1/qa", {"question": "q", "session_id": "session-A"}),
            ("/api/v1/qa", {"question": "q", "session_id": "01ARZ3NDEKTSV4RRFFQ69G5FA"}),
            ("/api/v1/qa", {"question": "q", "top_k": 0}),
            ("/api/v1/qa", {"question": "q", "top_k": 51}),
            ("/api/v1/qa", {"question": "q", "filters": {"unknown": 1}}),
        ]
        for path, payload in cases:
            response = client.post(path, json=payload)
            assert response.status_code == 400, (path, payload, response.text)
            assert response.json()["error"]["code"] == "INVALID_ARGUMENT"

    with session_factory() as session:
        assert session.scalars(select(ChatLog)).all() == []
        assert session.scalars(select(IndexBuild)).all() == []
        assert session.scalars(select(Failure)).all() == []
