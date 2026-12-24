"""PDF 轻量 evidence 读取测试。"""

from __future__ import annotations

from pathlib import Path

from pypdf import PdfWriter

from clb.adapters.metadata.pdf import (
    PdfMetadataEvidence,
    PypdfEvidenceReader,
    parse_pdf_xmp_evidence,
    read_pdf_metadata_evidence,
)

_XMP = """<?xpacket begin=""?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description
      xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/"
      xmlns:jav="http://www.niso.org/schemas/jav/1.0/"
      prism:doi="10.1038/s41467-019-09098-w"
      prism:publicationName="Nature Communications"
      prism:aggregationType="journal"
      jav:journal_article_version="VoR">
      <dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">Cryo-EM structure</dc:title>
      <dc:creator xmlns:dc="http://purl.org/dc/elements/1.1/">
        <rdf:Bag><rdf:li>Montemiglio LC; Testi C</rdf:li></rdf:Bag>
      </dc:creator>
      <prism:coverDate>2019-03-08</prism:coverDate>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""


def _write_pdf(path: Path, metadata: dict[str, str] | None = None) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    if metadata:
        writer.add_metadata(metadata)
    with path.open("wb") as handle:
        writer.write(handle)


def test_parse_pdf_xmp_evidence() -> None:
    evidence = parse_pdf_xmp_evidence(_XMP)

    assert evidence.doi == "10.1038/s41467-019-09098-w"
    assert evidence.doi_source == "from_pdf_metadata"
    assert evidence.title == "Cryo-EM structure"
    assert evidence.authors == (
        {"name": "Montemiglio LC", "orcid": "", "order": 1},
        {"name": "Testi C", "orcid": "", "order": 2},
    )
    assert evidence.year == 2019
    assert evidence.publication_name == "Nature Communications"
    assert evidence.aggregation_type == "journal"
    assert evidence.journal_article_version == "VoR"


def test_read_pdf_metadata_evidence_from_info(tmp_path: Path) -> None:
    pdf = tmp_path / "info.pdf"
    _write_pdf(
        pdf,
        {
            "/Title": "TfR1 antibody binding",
            "/Author": "Alice Example, Bob Example",
            "/Subject": "Journal of Tests, doi:10.1000/xyz",
            "/CreationDate": "D:20260101000000Z",
        },
    )

    evidence = PypdfEvidenceReader().read(pdf)

    assert evidence.title == "TfR1 antibody binding"
    assert evidence.authors == (
        {"name": "Alice Example", "orcid": "", "order": 1},
        {"name": "Bob Example", "orcid": "", "order": 2},
    )
    assert evidence.year == 2026
    assert evidence.journal == "Journal of Tests"
    assert evidence.doi == "10.1000/xyz"
    assert evidence.doi_source == "from_pdf_metadata"


def test_read_pdf_metadata_evidence_without_metadata(tmp_path: Path) -> None:
    pdf = tmp_path / "plain.pdf"
    _write_pdf(pdf)

    evidence = read_pdf_metadata_evidence(pdf)

    assert evidence == PdfMetadataEvidence()
