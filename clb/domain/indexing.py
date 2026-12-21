"""全量索引构建服务（表 index_builds / card_chunks / card_vectors + sqlite-vec）。

核心不变量：卡片与锚点是权威，向量是可重建的投影。每次构建使用独立向量集合；
构建失败只写本行 ``ok=0`` 与失败阶段，不改变当前构建；全部写完后在同一短事务
里写 ``card_vectors``、置 ``ok=1`` 并原子切换 ``is_current``。
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.embeddings import Embedder
from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.errors import AppError, invalid_argument
from clb.core.ids import new_id
from clb.db.models import Card, CardVector, Failure, IndexBuild, Paper
from clb.db.vector import VectorStore, vector_db_path
from clb.domain import cards as cards_domain
from clb.domain import chunking
from clb.domain import failures as failures_domain
from clb.domain import papers as papers_domain

SessionFactory = sessionmaker[Session]
INDEX_TARGET = "cards"
STAGE_CHUNKING = "chunking"
STAGE_EMBEDDING = "embedding"
STAGE_WRITING = "writing"
STAGE_INTERRUPTED = "interrupted"

_CLAIM_LOCK = threading.Lock()


class IndexingError(RuntimeError):
    """索引构建过程中的数据或响应校验错误。"""


@dataclass(frozen=True)
class _ChunkSnapshot:
    chunk_id: str
    card_id: str
    block_id: str
    text: str
    content_hash: str
    tokens: int


def compute_config_hash(settings: Settings) -> str:
    """切块/文本处理配置哈希；参数变化时必须全量重建。"""
    payload = {
        "chunking_version": chunking.CHUNKING_VERSION,
        "chunk_max_tokens": settings.search.chunk_max_tokens,
        "chunk_overlap_tokens": settings.search.chunk_overlap_tokens,
        "embedding_normalization": "l2",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def create_index_build(
    session_factory: SessionFactory,
    settings: Settings,
    *,
    scope: str = "full",
    paper_id: str | None = None,
) -> str:
    """创建一条运行中的全量构建记录并返回 build_id；MVP 只支持 scope=full。"""
    if scope == "paper" and not paper_id:
        raise invalid_argument("paper_id is required when scope='paper'")
    if scope != "full":
        raise invalid_argument("MVP only supports scope='full'")

    with _CLAIM_LOCK, session_factory() as session:
        running = session.scalars(
            select(IndexBuild)
            .where(
                IndexBuild.target == INDEX_TARGET,
                IndexBuild.ok.is_(None),
                IndexBuild.finished_at.is_(None),
            )
            .order_by(IndexBuild.started_at.desc(), IndexBuild.id.desc())
            .limit(1)
        ).first()
        if running is not None:
            raise AppError(
                409,
                "CONFLICT",
                "index build is already running",
                details={"index_build_id": running.id},
            )
        build_id = new_id()
        row = IndexBuild(
            id=build_id,
            target=INDEX_TARGET,
            is_current=False,
            scope="full",
            collection=f"cards_{build_id}",
            embed_model=settings.models.embed.name,
            embed_version=settings.models.embed.version,
            embedding_dim=settings.models.embed.dim,
            config_hash=compute_config_hash(settings),
            started_at=now_utc(),
            finished_at=None,
            docs=None,
            ok=None,
            note=None,
        )
        session.add(row)
        session.commit()
        return build_id


def _eligible_cards(session: Session) -> list[Card]:
    cards = list(
        session.scalars(select(Card).where(Card.status == "ok").order_by(Card.card_id)).all()
    )
    eligible_ids = cards_domain.compute_indexable_many(session, cards)
    return [card for card in cards if card.card_id in eligible_ids]


def _prepare_chunks(
    session_factory: SessionFactory,
    settings: Settings,
) -> list[_ChunkSnapshot]:
    """选出可索引卡片并生成/复用 card_chunks，返回切块快照。"""
    with session_factory() as session:
        cards = _eligible_cards(session)
        snapshots: list[_ChunkSnapshot] = []
        for card in cards:
            rows = chunking.ensure_card_chunks(session, card, settings)
            snapshots.extend(
                _ChunkSnapshot(
                    chunk_id=row.chunk_id,
                    card_id=row.card_id,
                    block_id=row.block_id,
                    text=row.text,
                    content_hash=row.content_hash,
                    tokens=row.tokens,
                )
                for row in rows
            )
        session.commit()
        return snapshots


def _embed_chunks(
    chunks: list[_ChunkSnapshot],
    settings: Settings,
    embedder: Embedder,
) -> dict[str, list[float]]:
    """按 batch_size 调用 Embedding 并校验返回数量/维度；返回 chunk_id -> 向量。"""
    if not chunks:
        return {}
    vectors_by_chunk: dict[str, list[float]] = {}
    batch_size = settings.models.embed.batch_size
    dim = settings.models.embed.dim
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        vectors = embedder.embed([chunk.text for chunk in batch])
        if not isinstance(vectors, list) or len(vectors) != len(batch):
            got = len(vectors) if isinstance(vectors, list) else type(vectors).__name__
            raise IndexingError(f"embedding count mismatch: expected {len(batch)}, got {got}")
        for chunk, raw_vector in zip(batch, vectors, strict=True):
            if not isinstance(raw_vector, list) or len(raw_vector) != dim:
                got_dim = (
                    len(raw_vector) if isinstance(raw_vector, list) else type(raw_vector).__name__
                )
                raise IndexingError(f"embedding dimension mismatch: expected {dim}, got {got_dim}")
            vector: list[float] = []
            for value in raw_vector:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise IndexingError("embedding contains a non-numeric value")
                numeric = float(value)
                if not math.isfinite(numeric):
                    raise IndexingError("embedding contains a non-finite value")
                vector.append(numeric)
            norm = math.sqrt(sum(value * value for value in vector))
            if norm <= 0 or not math.isfinite(norm):
                raise IndexingError("embedding has zero or invalid norm")
            vectors_by_chunk[chunk.chunk_id] = [value / norm for value in vector]
    return vectors_by_chunk


def _filter_still_eligible(
    session: Session,
    chunks: list[_ChunkSnapshot],
) -> list[_ChunkSnapshot]:
    """写入前按可索引谓词复查，过滤构建期间失去资格的卡片。"""
    card_ids = sorted({chunk.card_id for chunk in chunks})
    if not card_ids:
        return []
    cards = {
        card.card_id: card
        for card in session.scalars(select(Card).where(Card.card_id.in_(card_ids))).all()
    }
    eligible_ids = cards_domain.compute_indexable_many(session, list(cards.values()))
    return [chunk for chunk in chunks if chunk.card_id in eligible_ids]


def _drop_collection_best_effort(settings: Settings, collection: str) -> None:
    try:
        with VectorStore(vector_db_path(settings)) as store:
            if store.collection_exists(collection):
                store.drop_collection(collection)
    except Exception:  # noqa: BLE001 清理失败不能覆盖主线失败状态
        return


def _mark_build_failed(
    session_factory: SessionFactory,
    settings: Settings,
    build_id: str,
    stage: str,
    exc: BaseException,
) -> None:
    with session_factory() as session:
        build = session.get(IndexBuild, build_id)
        if build is None or build.ok is not None or build.finished_at is not None:
            return
        build.ok = False
        build.note = stage
        failures_domain.record_failure(
            session,
            module="index_builds",
            ref_id=build_id,
            error=f"{stage}: {failures_domain.summarize_error(exc)}",
            max_auto_attempts=settings.failure.max_auto_attempts,
            backoff_seconds=settings.failure.backoff_seconds,
        )
        session.commit()


def _finalize_build(
    session_factory: SessionFactory,
    settings: Settings,
    build_id: str,
    final_chunks: list[_ChunkSnapshot],
    rowids: list[int],
) -> bool:
    """短事务写入 card_vectors、完成构建并切换当前构建；返回是否成功发布。"""
    with session_factory() as session:
        build = session.get(IndexBuild, build_id)
        if build is None or build.ok is not None or build.finished_at is not None:
            return False
        # 落地前最后复查资格，避免把构建期间失效的卡片写入投影。
        eligible_final = _filter_still_eligible(session, final_chunks)
        if len(eligible_final) != len(final_chunks):
            raise IndexingError("card eligibility changed during index build")

        now = now_utc()
        for chunk, rowid in zip(final_chunks, rowids, strict=True):
            session.add(
                CardVector(
                    vector_id=new_id(),
                    chunk_id=chunk.chunk_id,
                    index_build_id=build_id,
                    content_hash=chunk.content_hash,
                    vec_ref=rowid,
                    created_at=now,
                )
            )

        build.finished_at = now
        build.docs = len(final_chunks)
        build.ok = True
        build.note = None

        # 先清旧 current，再置新 current，满足同一 target 的部分唯一索引。
        session.execute(
            update(IndexBuild)
            .where(
                IndexBuild.target == INDEX_TARGET,
                IndexBuild.is_current.is_(True),
                IndexBuild.id != build_id,
            )
            .values(is_current=False)
            .execution_options(synchronize_session=False)
        )
        build.is_current = True

        card_ids = sorted({chunk.card_id for chunk in final_chunks})
        if card_ids:
            paper_ids = set(
                session.scalars(select(Card.paper_id).where(Card.card_id.in_(card_ids))).all()
            )
            for paper_id in sorted(paper_ids):
                paper = session.get(Paper, paper_id)
                if paper is not None:
                    papers_domain.advance_stage(session, paper, "indexed")

        failures_domain.resolve_failures(session, module="index_builds", ref_id=build_id)
        session.commit()
        return True


def run_index_build(
    session_factory: SessionFactory,
    settings: Settings,
    build_id: str,
    embedder: Embedder,
) -> None:
    """后台执行一次全量索引构建；任何失败写 index_builds 与 failures，不抛给线程。"""
    collection: str | None = None
    collection_created = False
    stage = STAGE_CHUNKING
    try:
        with session_factory() as session:
            build = session.get(IndexBuild, build_id)
            if build is None or build.ok is not None or build.finished_at is not None:
                return
            collection = build.collection

        chunks = _prepare_chunks(session_factory, settings)

        stage = STAGE_EMBEDDING
        vectors_by_chunk = _embed_chunks(chunks, settings, embedder)

        stage = STAGE_WRITING
        with session_factory() as session:
            final_chunks = _filter_still_eligible(session, chunks)

        assert collection is not None
        with VectorStore(vector_db_path(settings)) as store:
            store.create_collection(collection, settings.models.embed.dim)
            collection_created = True
            rowids = store.insert_vectors(
                collection, [vectors_by_chunk[chunk.chunk_id] for chunk in final_chunks]
            )

        published = _finalize_build(session_factory, settings, build_id, final_chunks, rowids)
        if not published:
            _drop_collection_best_effort(settings, collection)
    except Exception as exc:  # noqa: BLE001 任务边界：写失败记录，不影响当前构建
        if collection_created and collection is not None:
            _drop_collection_best_effort(settings, collection)
        _mark_build_failed(session_factory, settings, build_id, stage, exc)


def retry_failed_index_build(
    session_factory: SessionFactory,
    settings: Settings,
    failed_build_id: str,
    embedder: Embedder,
) -> str | None:
    """人工重试失败的索引构建：数据设计约定重跑使用新构建，旧记录保留。"""
    try:
        new_build_id = create_index_build(session_factory, settings, scope="full")
    except AppError:
        return None
    run_index_build(session_factory, settings, new_build_id, embedder)

    with session_factory() as session:
        new_build = session.get(IndexBuild, new_build_id)
        if new_build is not None and new_build.ok is True:
            failures_domain.resolve_failures(session, module="index_builds", ref_id=failed_build_id)
            session.commit()
            return new_build_id

    # 新构建失败时，把原失败记录累计一次并停止自动排期。
    with session_factory() as session:
        failed = session.scalars(
            select(Failure)
            .where(
                Failure.module == "index_builds",
                Failure.ref_id == failed_build_id,
                Failure.resolved_at.is_(None),
            )
            .order_by(Failure.first_seen_at.desc())
            .limit(1)
        ).first()
        if failed is not None:
            failed.attempts += 1
            failed.error = f"retry failed as new build {new_build_id}"[:2048]
            failed.next_retry_at = None
        session.commit()
    return new_build_id


def recover_interrupted_builds(
    session_factory: SessionFactory,
    settings: Settings,
) -> None:
    """启动恢复：把上次进程遗留的运行中构建判失败并清理未完成集合。"""
    interrupted: list[tuple[str, str]] = []
    with session_factory() as session:
        rows = session.scalars(
            select(IndexBuild).where(
                IndexBuild.target == INDEX_TARGET,
                IndexBuild.ok.is_(None),
            )
        ).all()
        for row in rows:
            row.ok = False
            row.note = STAGE_INTERRUPTED
            interrupted.append((row.id, row.collection))
            failures_domain.record_failure(
                session,
                module="index_builds",
                ref_id=row.id,
                error="interrupted: index build did not finish before process restart",
                max_auto_attempts=settings.failure.max_auto_attempts,
                backoff_seconds=settings.failure.backoff_seconds,
            )
        if rows:
            session.commit()

    for _build_id, collection in interrupted:
        _drop_collection_best_effort(settings, collection)
