"""文档元数据解析与 kind 映射测试。"""

from __future__ import annotations

import pytest

from clb.adapters.metadata.pdf import PdfMetadataEvidence
from clb.domain.metadata import (
    ExternalMetadata,
    normalize_doi,
    resolve_document_metadata,
    resolve_kind,
)


def test_resolve_document_metadata_from_pdf_evidence() -> None:
    evidence = PdfMetadataEvidence(
        doi="https://doi.org/10.1038/S41467-019-09098-W",
        doi_source="from_pdf_metadata",
        title="Cryo-EM structure",
        authors=({"name": "Montemiglio LC", "orcid": "", "order": 1},),
        year=2019,
        journal="Nature Communications",
        publication_name="Nature Communications",
        aggregation_type="journal",
    )

    minimal = resolve_document_metadata(evidence)

    assert minimal.status == "ok"
    assert minimal.missing == ()
    assert minimal.doi_status == "found"
    assert minimal.doi_source == "from_pdf_metadata"
    assert minimal.metadata_json == {
        "title": "Cryo-EM structure",
        "kind": "paper",
        "doi": "10.1038/s41467-019-09098-w",
        "year": 2019,
        "authors": [{"name": "Montemiglio LC", "orcid": "", "order": 1}],
        "journal": "Nature Communications",
        "pmid": None,
        "arxiv_id": None,
    }


def test_missing_year_marks_incomplete() -> None:
    minimal = resolve_document_metadata(
        PdfMetadataEvidence(
            title="Title only",
            journal="Journal of Tests",
            publication_name="Journal of Tests",
        )
    )

    assert minimal.status == "incomplete"
    assert minimal.missing == ("year",)
    assert minimal.metadata_json["title"] == "Title only"
    assert minimal.metadata_json["year"] is None


def test_missing_kind_marks_incomplete_without_defaulting_to_paper() -> None:
    minimal = resolve_document_metadata(PdfMetadataEvidence(title="Title only", year=2025))

    assert minimal.status == "incomplete"
    assert minimal.missing == ("kind",)
    assert minimal.metadata_json["kind"] is None


def test_external_metadata_fills_and_overrides_fields() -> None:
    evidence = PdfMetadataEvidence(
        doi="10.1000/from-pdf",
        doi_source="from_pdf_metadata",
        title="PDF title",
        year=2024,
    )
    external = ExternalMetadata(
        doi="10.1000/from-crossref",
        external_type="journal-article",
        title="Canonical title",
        year=2025,
        authors=({"name": "Zhang Wei", "orcid": "", "order": 1},),
        journal="Nature",
        pmid="12345678",
        arxiv_id="2401.12345",
    )

    minimal = resolve_document_metadata(evidence, external=external)

    assert minimal.status == "ok"
    assert minimal.metadata_json["title"] == "Canonical title"
    assert minimal.metadata_json["year"] == 2025
    assert minimal.metadata_json["kind"] == "paper"
    assert minimal.metadata_json["journal"] == "Nature"
    assert minimal.metadata_json["pmid"] == "12345678"
    assert minimal.metadata_json["arxiv_id"] == "2401.12345"
    assert minimal.metadata_json["doi"] == "10.1000/from-crossref"
    assert minimal.doi_source == "from_crossref"


@pytest.mark.parametrize(
    ("external_type", "subtype", "expected"),
    [
        ("journal-article", None, "paper"),
        ("proceedings-article", None, "paper"),
        ("book-chapter", None, "paper"),
        ("JournalArticle", None, "paper"),
        ("posted-content", "preprint", "preprint"),
        ("posted-content", None, None),
        ("Dataset", None, "dataset"),
        ("patent", None, "patent"),
        ("unknown-type", None, None),
    ],
)
def test_resolve_kind_from_external_metadata(
    external_type: str,
    subtype: str | None,
    expected: str | None,
) -> None:
    assert resolve_kind(external_type=external_type, subtype=subtype) == expected


def test_resolve_kind_from_pdf_metadata_and_text() -> None:
    assert (
        resolve_kind(pdf_metadata=PdfMetadataEvidence(publication_name="Nature Communications"))
        == "paper"
    )
    assert resolve_kind(pdf_metadata=PdfMetadataEvidence(publication_name="bioRxiv")) == "preprint"
    assert resolve_kind(pdf_metadata=PdfMetadataEvidence(doi="10.1101/060012")) == "preprint"
    assert resolve_kind(text="RESEARCH ARTICLE\nA title\nPublished online") == "paper"
    assert resolve_kind(text="bioRxiv preprint first posted online") == "preprint"
    assert resolve_kind(text="No usable type clues") is None


def test_normalize_doi() -> None:
    assert normalize_doi("https://doi.org/10.1000/ABC") == "10.1000/abc"
    assert normalize_doi("doi: 10.1000/XYZ") == "10.1000/xyz"
    assert normalize_doi("not-a-doi") is None
