"""检索领域服务：当前索引构建、候选过滤、向量近邻与命中组装。

检索顺序固定为“先在主库过滤出可索引且满足请求过滤条件的候选分块，再在该集合内
做向量近邻”，避免 top-k 取完再过滤导致结果不足或混入失效卡片。向量分数统一
输出为余弦相似度（越接近 1 越相似）。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.embeddings import Embedder
from clb.config import Settings
from clb.db.models import (
    Anchor,
    Card,
    CardChunk,
    CardVector,
    IndexBuild,
    Paper,
    Project,
    ProjectPaper,
)
from clb.db.vector import (
    IndexNotAvailableError,
    VectorStore,
    VectorStoreError,
    vector_db_path,
)
from clb.domain import indexing as indexing_domain
from clb.domain.cards import compute_indexable_many, compute_review_status

SessionFactory = sessionmaker[Session]


class QueryEmbeddingError(RuntimeError):
    """问题向量化失败或返回的查询向量不符合当前构建维度。"""


@dataclass(frozen=True)
class RetrievalFilters:
    """检索过滤条件；同字段内 OR，不同字段之间 AND。"""

    project_id: str | None = None
    tags: tuple[str, ...] = ()
    stage: str | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "tags": list(self.tags),
            "stage": self.stage,
        }


@dataclass(frozen=True)
class CurrentIndex:
    id: str
    collection: str
    embedding_dim: int
    embed_model: str
    embed_version: str


@dataclass(frozen=True)
class HitAnchor:
    anchor_id: str
    kind: str
    value: float | None
    unit: str | None
    source_file_id: str
    source_page: int
    source_rect: list[float] | None
    quote: str
    state: str


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    card_id: str
    paper_id: str
    lang: str
    block_id: str
    score: float
    text: str
    review_status: str
    anchors: tuple[HitAnchor, ...]


@dataclass(frozen=True)
class SearchResult:
    index_build_id: str
    hits: list[SearchHit]


@dataclass(frozen=True)
class _Candidate:
    rowid: int
    chunk_id: str
    card_id: str
    paper_id: str
    lang: str
    block_id: str
    text: str


def require_current_build(session_factory: SessionFactory, settings: Settings) -> CurrentIndex:
    """读取并校验当前索引构建；不可用时抛 ``IndexNotAvailableError``。"""
    with session_factory() as session:
        build = session.scalars(
            select(IndexBuild)
            .where(
                IndexBuild.target == indexing_domain.INDEX_TARGET,
                IndexBuild.is_current.is_(True),
            )
            .limit(1)
        ).first()
        if build is None or build.ok is not True or build.finished_at is None:
            raise IndexNotAvailableError("no current index build is available")
        if (
            build.embed_model != settings.models.embed.name
            or build.embed_version != settings.models.embed.version
            or build.embedding_dim != settings.models.embed.dim
        ):
            raise IndexNotAvailableError(
                "current index build does not match the configured embedding model"
            )
        if build.config_hash != indexing_domain.compute_config_hash(settings):
            raise IndexNotAvailableError(
                "current index build does not match the current chunking/normalization config; "
                "rebuild is required"
            )
        current = CurrentIndex(
            id=build.id,
            collection=build.collection,
            embedding_dim=build.embedding_dim,
            embed_model=build.embed_model,
            embed_version=build.embed_version,
        )

    path = vector_db_path(settings)
    if not path.is_file():
        raise IndexNotAvailableError("vector database is missing")
    try:
        with VectorStore(path) as store:
            if not store.collection_exists(current.collection):
                raise IndexNotAvailableError("current index collection is missing")
    except IndexNotAvailableError:
        raise
    except VectorStoreError as exc:
        raise IndexNotAvailableError(f"vector store is unavailable: {exc}") from exc
    return current


@dataclass(frozen=True)
class _FilterScope:
    stage: str | None
    tags: frozenset[str]
    project_paper_ids: frozenset[str] | None


def _active_project_paper_ids(session: Session, project_id: str) -> set[str]:
    rows = session.scalars(
        select(ProjectPaper.paper_id)
        .join(Project, Project.project_id == ProjectPaper.project_id)
        .where(
            ProjectPaper.project_id == project_id,
            ProjectPaper.active.is_(True),
            Project.active.is_(True),
        )
    ).all()
    return set(rows)


def _build_filter_scope(session: Session, filters: RetrievalFilters) -> _FilterScope | None:
    """解析过滤条件；项目过滤没有有效文献时返回 None，表示不可能有命中。"""
    project_paper_ids: frozenset[str] | None = None
    if filters.project_id is not None:
        ids = _active_project_paper_ids(session, filters.project_id)
        if not ids:
            return None
        project_paper_ids = frozenset(ids)
    return _FilterScope(
        stage=filters.stage,
        tags=frozenset(filters.tags),
        project_paper_ids=project_paper_ids,
    )


def _paper_matches_scope(paper: Paper, scope: _FilterScope) -> bool:
    """检查论文是否满足全部过滤条件：字段间 AND，tags 字段内 OR。"""
    if scope.stage is not None and paper.stage != scope.stage:
        return False
    if scope.tags:
        paper_tags = paper.tags if isinstance(paper.tags, list) else []
        if not any(tag in paper_tags for tag in scope.tags):
            return False
    if scope.project_paper_ids is not None:
        return paper.paper_id in scope.project_paper_ids
    return True


def _load_candidates(
    session: Session,
    build_id: str,
    filters: RetrievalFilters,
) -> list[_Candidate]:
    scope = _build_filter_scope(session, filters)
    if scope is None:
        return []

    rows = session.execute(
        select(CardVector, CardChunk, Card)
        .join(CardChunk, CardVector.chunk_id == CardChunk.chunk_id)
        .join(Card, CardChunk.card_id == Card.card_id)
        .where(CardVector.index_build_id == build_id)
        .order_by(CardChunk.card_id, CardChunk.seq, CardChunk.chunk_id)
    ).all()
    if not rows:
        return []

    rows_by_card: dict[str, list[tuple[CardVector, CardChunk, Card]]] = {}
    cards_by_id: dict[str, Card] = {}
    for vector, chunk, card in rows:
        cards_by_id[card.card_id] = card
        rows_by_card.setdefault(card.card_id, []).append((vector, chunk, card))

    eligible_card_ids = compute_indexable_many(session, list(cards_by_id.values()))
    papers_by_id: dict[str, Paper | None] = {}
    for card_id in list(eligible_card_ids):
        card = cards_by_id[card_id]
        if card.paper_id not in papers_by_id:
            papers_by_id[card.paper_id] = session.get(Paper, card.paper_id)
        paper = papers_by_id[card.paper_id]
        if paper is None or not _paper_matches_scope(paper, scope):
            eligible_card_ids.discard(card_id)

    candidates: list[_Candidate] = []
    for card_id, card_rows in rows_by_card.items():
        if card_id not in eligible_card_ids:
            continue
        for vector, chunk, card in card_rows:
            candidates.append(
                _Candidate(
                    rowid=vector.vec_ref,
                    chunk_id=chunk.chunk_id,
                    card_id=card.card_id,
                    paper_id=card.paper_id,
                    lang=card.lang,
                    block_id=chunk.block_id,
                    text=chunk.text,
                )
            )
    return candidates


def _normalize_query_vector(raw_vectors: object, dim: int) -> list[float]:
    if not isinstance(raw_vectors, (list, tuple)) or len(raw_vectors) != 1:
        raise QueryEmbeddingError("embedding response must contain exactly one query vector")
    raw_vector = raw_vectors[0]
    if not isinstance(raw_vector, (list, tuple)):
        raise QueryEmbeddingError("query embedding is not a float list")
    if len(raw_vector) != dim:
        raise QueryEmbeddingError(
            f"query embedding dimension mismatch: expected {dim}, got {len(raw_vector)}"
        )
    values: list[float] = []
    for value in raw_vector:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise QueryEmbeddingError("query embedding contains a non-numeric value")
        numeric = float(value)
        if not math.isfinite(numeric):
            raise QueryEmbeddingError("query embedding contains a non-finite value")
        values.append(numeric)
    norm = math.sqrt(sum(value * value for value in values))
    if norm <= 0 or not math.isfinite(norm):
        raise QueryEmbeddingError("query embedding has invalid norm")
    return [value / norm for value in values]


def _embed_query(embedder: Embedder, query: str, dim: int) -> list[float]:
    try:
        raw_vectors = embedder.embed([query])
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"[:300]
        raise QueryEmbeddingError(f"embedding request failed: {detail}") from exc
    return _normalize_query_vector(raw_vectors, dim)


def _cosine_from_l2(distance: float) -> float:
    """单位向量的 L2 距离换算余弦相似度：cos = 1 - d^2 / 2。"""
    cosine = 1.0 - (distance * distance) / 2.0
    return round(max(-1.0, min(1.0, cosine)), 6)


def _ordered_anchors(card: Card, anchors: Sequence[Anchor]) -> list[Anchor]:
    order: dict[str, int] = {}
    body_json = card.body_json
    if isinstance(body_json, dict):
        sections = body_json.get("sections")
        if isinstance(sections, list):
            position = 0
            for section in sections:
                if not isinstance(section, dict):
                    continue
                blocks = section.get("blocks")
                if not isinstance(blocks, list):
                    continue
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    refs = block.get("refs")
                    if not isinstance(refs, list):
                        continue
                    for ref in refs:
                        if isinstance(ref, str) and ref not in order:
                            order[ref] = position
                            position += 1
    return sorted(
        anchors,
        key=lambda item: (order.get(item.anchor_id, len(order)), item.anchor_id),
    )


def _hit_anchor(anchor: Anchor) -> HitAnchor:
    return HitAnchor(
        anchor_id=anchor.anchor_id,
        kind=anchor.kind,
        value=anchor.value,
        unit=anchor.unit,
        source_file_id=anchor.source_file_id,
        source_page=anchor.source_page,
        source_rect=list(anchor.source_rect) if anchor.source_rect is not None else None,
        quote=anchor.quote,
        state=anchor.state,
    )


def _enrich_hits(
    session_factory: SessionFactory,
    selected: Sequence[tuple[_Candidate, float]],
    filters: RetrievalFilters,
) -> list[SearchHit]:
    if not selected:
        return []
    card_ids = sorted({candidate.card_id for candidate, _score in selected})
    with session_factory() as session:
        # 命中后按设计再做一次资格与过滤条件复查，避免查询向量化期间状态变化导致失效卡片被返回。
        scope = _build_filter_scope(session, filters)
        if scope is None:
            return []
        cards = {
            card.card_id: card
            for card in session.scalars(select(Card).where(Card.card_id.in_(card_ids))).all()
        }
        raw_anchors = list(
            session.scalars(select(Anchor).where(Anchor.card_id.in_(card_ids))).all()
        )
        anchors_by_card: dict[str, list[Anchor]] = {}
        for card_id in card_ids:
            card = cards.get(card_id)
            if card is None:
                continue
            anchors_by_card[card_id] = _ordered_anchors(
                card, [anchor for anchor in raw_anchors if anchor.card_id == card_id]
            )

        eligible_ids = compute_indexable_many(session, list(cards.values()))
        papers_by_id: dict[str, Paper | None] = {}
        review_status_by_card: dict[str, str] = {}
        hits: list[SearchHit] = []
        for candidate, score in selected:
            card = cards.get(candidate.card_id)
            if card is None or card.card_id not in eligible_ids:
                continue
            if card.paper_id not in papers_by_id:
                papers_by_id[card.paper_id] = session.get(Paper, card.paper_id)
            paper = papers_by_id[card.paper_id]
            if paper is None or not _paper_matches_scope(paper, scope):
                continue
            if card.card_id not in review_status_by_card:
                review_status_by_card[card.card_id] = compute_review_status(session, card.card_id)
            block_anchors = [
                _hit_anchor(anchor)
                for anchor in anchors_by_card.get(card.card_id, [])
                if anchor.block_id == candidate.block_id
            ]
            hits.append(
                SearchHit(
                    chunk_id=candidate.chunk_id,
                    card_id=card.card_id,
                    paper_id=card.paper_id,
                    lang=card.lang,
                    block_id=candidate.block_id,
                    score=score,
                    text=candidate.text,
                    review_status=review_status_by_card[candidate.card_id],
                    anchors=tuple(block_anchors),
                )
            )
        return hits


def search_index(
    session_factory: SessionFactory,
    settings: Settings,
    embedder: Embedder,
    *,
    build: CurrentIndex,
    query: str,
    filters: RetrievalFilters,
    top_k: int,
) -> SearchResult:
    """在指定当前构建的候选中检索；无候选时直接返回空结果（不调用 Embedding）。"""
    with session_factory() as session:
        candidates = _load_candidates(session, build.id, filters)
    if not candidates:
        return SearchResult(index_build_id=build.id, hits=[])

    query_vector = _embed_query(embedder, query.strip(), build.embedding_dim)
    candidate_by_rowid = {candidate.rowid: candidate for candidate in candidates}
    try:
        with VectorStore(vector_db_path(settings)) as store:
            if not store.collection_exists(build.collection):
                raise IndexNotAvailableError("current index collection is missing")
            neighbors = store.knn(
                build.collection,
                query_vector,
                k=top_k,
                candidate_rowids=list(candidate_by_rowid),
            )
    except IndexNotAvailableError:
        raise
    except VectorStoreError as exc:
        raise IndexNotAvailableError(f"vector query failed: {exc}") from exc

    selected: list[tuple[_Candidate, float]] = []
    for rowid, distance in neighbors:
        candidate = candidate_by_rowid.get(rowid)
        if candidate is None:
            continue
        selected.append((candidate, _cosine_from_l2(distance)))
    return SearchResult(
        index_build_id=build.id,
        hits=_enrich_hits(session_factory, selected, filters),
    )
