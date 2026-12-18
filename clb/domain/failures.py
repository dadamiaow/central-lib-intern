"""失败队列写入与解决（表 failures）。

同一 ``module + ref_id`` 只保留一条未解决记录；每次重跑开始或失败时
attempts 递增，并按配置计算 next_retry_at。MVP 只实现人工重试，
但字段按数据设计写全，后续自动扫描可直接复用。
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from clb.core.clock import now_utc, utc_after
from clb.core.ids import new_id
from clb.db.models import Failure

MAX_ERROR_LENGTH = 2048


def summarize_error(exc: BaseException) -> str:
    """错误类别 + 摘要，截断到 2KB；不写堆栈，也不包含密钥。"""
    text = f"{type(exc).__name__}: {exc}".strip()
    return text[:MAX_ERROR_LENGTH]


def _next_retry_at(
    attempts: int, max_auto_attempts: int, backoff_seconds: Sequence[int]
) -> str | None:
    if attempts >= max_auto_attempts or not backoff_seconds:
        return None
    delay = backoff_seconds[min(attempts - 1, len(backoff_seconds) - 1)]
    return utc_after(delay)


def record_failure(
    session: Session,
    *,
    module: str,
    ref_id: str,
    error: str,
    max_auto_attempts: int,
    backoff_seconds: Sequence[int],
) -> Failure:
    """写入或更新一条未解决失败记录；first_seen_at 不更新。"""
    existing = session.scalars(
        select(Failure)
        .where(
            Failure.module == module,
            Failure.ref_id == ref_id,
            Failure.resolved_at.is_(None),
        )
        .order_by(Failure.first_seen_at.desc())
        .limit(1)
    ).first()
    summary = error[:MAX_ERROR_LENGTH]
    if existing is None:
        now = now_utc()
        failure = Failure(
            id=new_id(),
            module=module,
            ref_id=ref_id,
            error=summary,
            first_seen_at=now,
            attempts=1,
            next_retry_at=_next_retry_at(1, max_auto_attempts, backoff_seconds),
            resolved_at=None,
        )
        session.add(failure)
        return failure

    existing.attempts += 1
    existing.error = summary
    existing.next_retry_at = _next_retry_at(existing.attempts, max_auto_attempts, backoff_seconds)
    return existing


def resolve_failures(session: Session, *, module: str, ref_id: str) -> int:
    """把属于该模块与主键的未解决失败记录标记为已解决，返回处理条数。"""
    rows = session.scalars(
        select(Failure).where(
            Failure.module == module,
            Failure.ref_id == ref_id,
            Failure.resolved_at.is_(None),
        )
    ).all()
    now = now_utc()
    for row in rows:
        row.resolved_at = now
    return len(rows)
