"""uncertain 局部修复的模型输出契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class NewSentenceOutput(BaseModel):
    """修复后的一句卡片正文及其逐字原文证据。"""

    model_config = ConfigDict(extra="ignore")

    text: str
    quote: str
    source_block_id: str

    @field_validator("text", "quote", "source_block_id")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped


class UncertainRepairItemOutput(BaseModel):
    """单条局部修复：用 new_sentences 替换卡片段落中的 old_sentence。"""

    model_config = ConfigDict(extra="ignore")

    id: str
    block_id: str
    old_sentence: str
    new_sentences: list[NewSentenceOutput] = Field(min_length=1)

    @field_validator("id", "block_id", "old_sentence")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped


class UncertainRepairOutput(BaseModel):
    """uncertain 局部修复输出：允许省略无法修复的项，id 不能重复。"""

    model_config = ConfigDict(extra="ignore")

    repairs: list[UncertainRepairItemOutput] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self) -> UncertainRepairOutput:
        seen: set[str] = set()
        for item in self.repairs:
            if item.id in seen:
                raise ValueError(f"duplicate uncertain repair id: {item.id}")
            seen.add(item.id)
        return self
