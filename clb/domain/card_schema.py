"""卡片生成的模型输出契约（Pydantic）。

模型返回的 JSON 先经这里校验，再交给锚点定位；不规范的结构一律按失败处理。
落库的 ``body_json`` 结构与数据设计一致：sections 列表，每节含 heading 与 blocks。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SECTION_KEYS = ("background", "methods", "results", "conclusion")
SECTION_HEADINGS_ZH = {
    "background": "背景",
    "methods": "方法",
    "results": "结果",
    "conclusion": "结论",
}


class EvidenceOutput(BaseModel):
    kind: Literal["text", "number"]
    quote: str
    source_block_id: str
    value: float | None = None
    unit: str | None = None
    assay: str | None = None
    species: str | None = None

    @field_validator("quote", "source_block_id")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped

    @model_validator(mode="after")
    def _check_number_fields(self) -> EvidenceOutput:
        if self.kind == "number":
            if self.value is None:
                raise ValueError("number evidence requires value")
            if self.unit is None or not self.unit.strip():
                raise ValueError("number evidence requires unit")
            self.unit = self.unit.strip()
        return self


class CardBlockOutput(BaseModel):
    text: str
    evidence: list[EvidenceOutput]

    @field_validator("text")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("block text must not be empty")
        return stripped


class SectionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blocks: list[CardBlockOutput]


class SectionsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    background: SectionOutput
    methods: SectionOutput
    results: SectionOutput
    conclusion: SectionOutput


class CardOutput(BaseModel):
    """LLM 卡片输出契约：固定四节 + 证据候选 + 标签。"""

    model_config = ConfigDict(extra="ignore")

    title: str
    tldr: str
    sections: SectionsOutput
    tags: list[str]
    domain_tags: list[str] = Field(default_factory=list)

    @field_validator("title", "tldr")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if isinstance(item, str) and item.strip()]
        if len(cleaned) != len(value) or not (3 <= len(cleaned) <= 5):
            raise ValueError("tags must contain 3 to 5 non-empty items")
        return cleaned

    @field_validator("domain_tags")
    @classmethod
    def _validate_domain_tags(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("domain_tags items must be non-empty strings")
            cleaned.append(item.strip())
        return cleaned
