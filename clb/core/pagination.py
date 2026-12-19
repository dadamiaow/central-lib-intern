"""列表接口的不透明游标：base64url(JSON {"offset": n})。"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from clb.core.errors import invalid_argument


def decode_cursor(cursor: str | None) -> int:
    if cursor is None or cursor == "":
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data: Any = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("offset"), int)
            or isinstance(data.get("offset"), bool)
            or data["offset"] < 0
        ):
            raise ValueError("invalid cursor payload")
        return int(data["offset"])
    except (ValueError, TypeError, UnicodeError, binascii.Error) as exc:
        raise invalid_argument("invalid cursor") from exc


def encode_cursor(offset: int) -> str:
    payload = json.dumps({"offset": offset}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
