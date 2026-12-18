"""应用内唯一的时钟来源。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def now_utc() -> str:
    """返回当前 UTC 时间的 ISO-8601 文本，例如 ``2026-12-16T05:00:00Z``。

    业务代码统一调用本函数，不要直接使用 ``datetime.now()``，
    这样时间始终是 UTC 文本，测试时也能在一个地方替换时钟。
    """
    # timezone.utc 让结果是"aware"时间；utcnow() 返回 naive 时间且已废弃。
    # strftime 模板精确到秒（自动丢弃微秒），末尾 Z 是字面字符。
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_after(seconds: int) -> str:
    """返回当前 UTC 时间之后 ``seconds`` 秒的 ISO-8601 文本（用于失败重试排期）。"""
    moment = datetime.now(UTC) + timedelta(seconds=seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
