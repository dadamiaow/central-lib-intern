"""自动校验的模型输出契约。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator


class CheckOutput(BaseModel):
    """锚点校验模型输出：严格限定三态 verdict 与简短 reason。"""

    model_config = ConfigDict(extra="ignore")

    verdict: Literal["pass", "fail", "uncertain"]
    reason: str = ""

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("reason", mode="before")
    @classmethod
    def _normalize_reason(cls, value: object) -> object:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        return value
