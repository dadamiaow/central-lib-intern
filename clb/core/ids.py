"""ID 辅助函数。业务主键统一使用 ULID（见数据设计）。"""

from __future__ import annotations

from ulid import ULID


def new_id() -> str:
    """返回一个新的 26 位 ULID 字符串。"""
    return str(ULID())
