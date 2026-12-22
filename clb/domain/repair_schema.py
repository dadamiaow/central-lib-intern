"""定向证据修复的模型输出契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RepairItemOutput(BaseModel):
    """单条修复结果：只能替换 quote 与 source_block_id。"""

    model_config = ConfigDict(extra="ignore")

    id: str
    quote: str
    source_block_id: str

    @field_validator("id", "quote", "source_block_id")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped


class RepairOutput(BaseModel):
    """修复模型输出：允许省略无法修复的项，同一 id 不能重复。"""

    model_config = ConfigDict(extra="ignore")

    repairs: list[RepairItemOutput] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self) -> RepairOutput:
        seen: set[str] = set()
        for item in self.repairs:
            if item.id in seen:
                raise ValueError(f"duplicate repair id: {item.id}")
            seen.add(item.id)
        return self
