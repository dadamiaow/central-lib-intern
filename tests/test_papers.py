"""标题归一化、slug 规则与 stage 推进测试。"""

from __future__ import annotations

from sqlalchemy.orm import sessionmaker

from clb.db.models import Paper
from clb.domain.papers import (
    advance_stage,
    build_slug_base,
    create_paper_record,
    generate_unique_slug,
    normalize_title_key,
)


def test_normalize_title_key() -> None:
    assert (
        normalize_title_key("  TfR1‐Mediated   Dimer—Ferroptosis! ")
        == "tfr1 mediated dimer ferroptosis"
    )
    assert normalize_title_key("ＡＢＣ，Test") == "abc test"


def test_build_slug_base_follows_kind_and_author_rules() -> None:
    assert (
        build_slug_base({"authors": [{"name": "Zhang Y"}], "year": 2024, "kind": "paper"}, "x")
        == "zhang2024"
    )
    assert (
        build_slug_base({"authors": [{"name": "Zhang, Yi"}], "year": 2024, "kind": "preprint"}, "x")
        == "zhang2024-preprint"
    )
    assert (
        build_slug_base(
            {"authors": [], "doi": "10.1000/foo-bar", "year": 2024, "kind": "paper"}, "x"
        )
        == "foo-bar2024"
    )
    assert (
        build_slug_base(
            {"authors": [], "year": 2024, "kind": "paper"}, "01jabcdefghijklmnopqrstuvw"
        )
        == "paper-01jabcde"
    )


def test_generate_unique_slug_adds_sequence(
    session_factory: sessionmaker,
) -> None:
    metadata = {"title": "A study", "year": 2024, "kind": "paper", "authors": [{"name": "Zhang Y"}]}
    with session_factory() as session:
        first = create_paper_record(session, metadata=metadata)
        session.flush()
        second = create_paper_record(session, metadata=metadata)
        session.commit()
        assert first.slug == "zhang2024"
        assert second.slug == "zhang2024-2"

        third_slug = generate_unique_slug(session, metadata, "01j00000000000000000000000")
        assert third_slug == "zhang2024-3"


def test_advance_stage_is_monotonic() -> None:
    paper = Paper(
        paper_id="01j00000000000000000000001",
        slug="x",
        title="t",
        title_key="t",
        kind="paper",
        year=2024,
        stage="archived",
        added_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )
    advance_stage(None, paper, "extracted")  # type: ignore[arg-type]
    assert paper.stage == "extracted"
    advance_stage(None, paper, "archived")  # type: ignore[arg-type]
    assert paper.stage == "extracted"
