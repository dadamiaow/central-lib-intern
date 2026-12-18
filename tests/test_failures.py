"""失败队列写入、退避与解决测试。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from clb.db.models import Failure
from clb.domain.failures import record_failure, resolve_failures, summarize_error


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def test_record_failure_tracks_attempts_and_backoff(session_factory: sessionmaker) -> None:
    with session_factory() as session:
        first = record_failure(
            session,
            module="intake",
            ref_id="I1",
            error="RuntimeError: boom",
            max_auto_attempts=3,
            backoff_seconds=[30, 120, 600],
        )
        session.commit()
        first_seen = first.first_seen_at
        first_retry = first.next_retry_at
        assert first.attempts == 1
        assert first_retry is not None
        delay = (_parse(first_retry) - datetime.now(UTC)).total_seconds()
        assert 25 <= delay <= 35

        second = record_failure(
            session,
            module="intake",
            ref_id="I1",
            error="x" * 5000,
            max_auto_attempts=3,
            backoff_seconds=[30, 120, 600],
        )
        session.commit()
        assert second.id == first.id
        assert second.attempts == 2
        assert second.first_seen_at == first_seen
        assert len(second.error) == 2048
        assert second.next_retry_at is not None
        delay = (_parse(second.next_retry_at) - datetime.now(UTC)).total_seconds()
        assert 115 <= delay <= 125

        third = record_failure(
            session,
            module="intake",
            ref_id="I1",
            error="still broken",
            max_auto_attempts=3,
            backoff_seconds=[30, 120, 600],
        )
        session.commit()
        assert third.attempts == 3
        assert third.next_retry_at is None
        assert third.resolved_at is None

        assert resolve_failures(session, module="intake", ref_id="I1") == 1
        session.commit()
        assert third.resolved_at is not None

        rows = session.scalars(select(Failure).where(Failure.module == "intake")).all()
        assert len(rows) == 1

        fourth = record_failure(
            session,
            module="intake",
            ref_id="I1",
            error="new failure after resolve",
            max_auto_attempts=3,
            backoff_seconds=[30, 120, 600],
        )
        session.commit()
        assert fourth.id != first.id
        assert fourth.attempts == 1


def test_summarize_error_truncates() -> None:
    summary = summarize_error(RuntimeError("y" * 5000))
    assert summary.startswith("RuntimeError: ")
    assert len(summary) == 2048
