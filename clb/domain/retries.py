"""人工重试调度：按 failures.module 分派到对应领域任务。

只负责一次重跑尝试与结果收尾；失败记录本身由领域任务沿用 failures 服务写入，
重跑成功由领域任务写 resolved_at，本模块在成功重跑后补记一次 attempts。
"""

from __future__ import annotations

import threading

from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.embeddings import Embedder
from clb.adapters.extractors.base import Extractor
from clb.adapters.llm import LLMClient
from clb.adapters.metadata.pdf import PdfEvidenceReader
from clb.config import Settings
from clb.core.clock import now_utc
from clb.db.models import Failure
from clb.domain import indexing as indexing_domain
from clb.domain import intake as intake_domain
from clb.domain import pipeline as pipeline_domain
from clb.domain.metadata import ExternalMetadataResolver

SessionFactory = sessionmaker[Session]

_LOCK = threading.Lock()
_IN_FLIGHT: set[str] = set()


def try_claim_retry(failure_id: str) -> bool:
    """进程内 in-flight 认领，防止同一失败记录被并发重跑。"""
    with _LOCK:
        if failure_id in _IN_FLIGHT:
            return False
        _IN_FLIGHT.add(failure_id)
        return True


def release_retry(failure_id: str) -> None:
    with _LOCK:
        _IN_FLIGHT.discard(failure_id)


def mark_manual_retry(session: Session, failure: Failure) -> Failure:
    """接口层把 next_retry_at 设为当前时间排入重试；attempts 在重跑开始时累计。"""
    failure.next_retry_at = now_utc()
    return failure


def execute_retry(
    session_factory: SessionFactory,
    settings: Settings,
    failure_id: str,
    extractor: Extractor,
    llm: LLMClient,
    embedder: Embedder | None = None,
    metadata_reader: PdfEvidenceReader | None = None,
    external_metadata_resolver: ExternalMetadataResolver | None = None,
) -> None:
    """后台执行一次人工重试；结束后清理 in-flight 标记并收尾失败记录。"""
    try:
        with session_factory() as session:
            failure = session.get(Failure, failure_id)
            if failure is None:
                return
            module = failure.module
            ref_id = failure.ref_id
            attempts_before = failure.attempts

        if module == "index_builds":
            if embedder is not None:
                indexing_domain.retry_failed_index_build(
                    session_factory, settings, ref_id, embedder
                )
        elif module == "intake":
            intake_domain.run_intake_processing(
                session_factory,
                settings,
                ref_id,
                extractor,
                llm,
                metadata_reader,
                external_metadata_resolver,
            )
        elif module == "extractions":
            if intake_domain.retry_extraction(session_factory, settings, ref_id, extractor):
                pipeline_domain.advance_paper(session_factory, settings, ref_id, llm)
        else:
            pipeline_domain.advance_failure(
                session_factory, settings, module=module, ref_id=ref_id, llm=llm
            )

        with session_factory() as session:
            row = session.get(Failure, failure_id)
            if row is None:
                return
            if row.resolved_at is None:
                # 人工重试失败后不再自动排期，等下一次人工操作。
                row.next_retry_at = None
            elif row.attempts == attempts_before:
                # 重跑成功也累计一次尝试（失败时已由 record_failure 累计）。
                row.attempts += 1
                row.next_retry_at = None
            session.commit()
    finally:
        release_retry(failure_id)
