"""带引用问答的模型输出契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, field_validator


class QaOutput(BaseModel):
    """问答模型输出：中文答案 + 本次命中 chunk_id 引用列表。"""

    model_config = ConfigDict(extra="ignore")

    answer: str
    citations: list[str]

    @field_validator("answer", mode="before")
    @classmethod
    def _normalize_answer(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("answer")
    @classmethod
    def _non_empty_answer(cls, value: str) -> str:
        if not value:
            raise ValueError("answer must not be empty")
        return value

    @field_validator("citations", mode="before")
    @classmethod
    def _normalize_citations(cls, value: object) -> object:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @field_validator("citations")
    @classmethod
    def _valid_citations(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("citations must contain at least one chunk_id")
        if any(not item for item in value):
            raise ValueError("citation chunk_id must not be empty")
        return list(dict.fromkeys(value))
