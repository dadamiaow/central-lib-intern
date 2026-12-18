"""统一业务异常层：携带 HTTP 状态码与接口错误结构所需字段。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """可映射到接口错误响应的业务异常。

    错误响应结构见 docs/02-设计/interface-design.md §1.3。
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: Any = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.retryable = retryable


def invalid_argument(message: str, *, details: Any = None) -> AppError:
    return AppError(400, "INVALID_ARGUMENT", message, details=details)


def not_found(message: str, *, details: Any = None) -> AppError:
    return AppError(404, "NOT_FOUND", message, details=details)


def file_too_large(message: str, *, details: Any = None) -> AppError:
    return AppError(413, "FILE_TOO_LARGE", message, details=details)


def unsupported_file_type(message: str, *, details: Any = None) -> AppError:
    return AppError(415, "UNSUPPORTED_FILE_TYPE", message, details=details)
