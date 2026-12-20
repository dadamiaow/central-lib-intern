"""卡片切块与 token 估算测试。"""

from __future__ import annotations

import hashlib

import pytest

from clb.config import SearchSettings, Settings
from clb.db.models import Card
from clb.domain.chunking import (
    CHUNKING_VERSION,
    ChunkingError,
    build_card_chunk_specs,
    estimate_tokens,
    split_text_by_tokens,
)


def _card(body_json: object) -> Card:
    return Card(
        card_id="01JCARD0000000000000000000",
        paper_id="01JPAPER000000000000000000",
        source_extraction_id="01JEXTRACT0000000000000000",
        lang="zh",
        version=1,
        body_json=body_json,
        status="ok",
    )


def _settings(*, max_tokens: int = 512, overlap: int = 64) -> Settings:
    return Settings(
        database={"path": "data/clb.db"},
        storage={
            "incoming_root": "data/incoming",
            "raw_root": "data/raw",
            "extracted_root": "data/extracted",
            "vector_root": "data/vector",
            "distilled_root": "data/distilled",
        },
        search=SearchSettings(
            chunk_max_tokens=max_tokens,
            chunk_overlap_tokens=overlap,
            top_k_default=8,
            top_k_max=50,
        ),
    )


def test_chunk_specs_follow_body_blocks_and_compute_hash() -> None:
    body_json = {
        "schema": 1,
        "sections": [
            {
                "key": "background",
                "heading": "背景",
                "blocks": [
                    {"id": "b1", "text": "第一段背景。", "refs": []},
                    {"id": "b2", "text": "   ", "refs": []},
                ],
            },
            {
                "key": "results",
                "heading": "结果",
                "blocks": [
                    {"id": "b3", "text": "结果段落一。", "refs": []},
                    {"id": "b4", "text": "Results paragraph.", "refs": []},
                ],
            },
        ],
    }

    specs = build_card_chunk_specs(_card(body_json), _settings())

    assert CHUNKING_VERSION == "paragraph-v1"
    assert [spec.seq for spec in specs] == [1, 2, 3]
    assert [spec.block_id for spec in specs] == ["b1", "b3", "b4"]
    assert [spec.text for spec in specs] == ["第一段背景。", "结果段落一。", "Results paragraph."]
    for spec in specs:
        assert spec.tokens == estimate_tokens(spec.text)
        assert spec.content_hash == hashlib.sha256(spec.text.encode("utf-8")).hexdigest()


def test_chunk_specs_reject_missing_body_json() -> None:
    with pytest.raises(ChunkingError, match="no body_json"):
        build_card_chunk_specs(_card(None), _settings())

    with pytest.raises(ChunkingError, match="no sections"):
        build_card_chunk_specs(_card({"schema": 1}), _settings())


def test_estimate_tokens_is_deterministic_for_chinese_and_ascii() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("中文") == 2
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert estimate_tokens("TfR1 抗体") == 4


def test_long_paragraph_splits_under_limit_with_overlap() -> None:
    sentences = "甲乙丙丁。" * 8
    chunks = split_text_by_tokens(sentences, max_tokens=20, overlap_tokens=6)

    assert len(chunks) > 1
    assert all(0 < estimate_tokens(chunk) <= 20 for chunk in chunks)
    assert chunks[0].startswith("甲乙丙丁。")
    # 20 token 可以放 4 句；下一块带上一块最后一句做重叠。
    assert chunks[1].startswith("甲乙丙丁。")
    assert chunks[0].endswith("甲乙丙丁。")
    assert chunks[-1].endswith("甲乙丙丁。")


def test_unpunctuated_long_text_is_hard_split_without_loss() -> None:
    text = "a" * 100
    chunks = split_text_by_tokens(text, max_tokens=10, overlap_tokens=0)

    assert len(chunks) > 1
    assert all(0 < estimate_tokens(chunk) <= 10 for chunk in chunks)
    assert "".join(chunks) == text


def test_long_paragraph_in_card_preserves_block_id() -> None:
    paragraph = "".join(f"第{i}句内容。" for i in range(10))
    body_json = {
        "sections": [
            {
                "key": "results",
                "blocks": [{"id": "b9", "text": paragraph, "refs": []}],
            }
        ]
    }
    specs = build_card_chunk_specs(_card(body_json), _settings(max_tokens=20, overlap=5))

    assert len(specs) > 1
    assert {spec.block_id for spec in specs} == {"b9"}
    assert [spec.seq for spec in specs] == list(range(1, len(specs) + 1))
    assert all(spec.tokens <= 20 for spec in specs)
    assert len({spec.content_hash for spec in specs}) > 1
