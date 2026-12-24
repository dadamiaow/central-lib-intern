"""元数据适配器：PDF 轻量 evidence 与后续外部元数据 adapter。"""

from clb.adapters.metadata.pdf import (
    PdfEvidenceError,
    PdfEvidenceReader,
    PdfMetadataEvidence,
    PypdfEvidenceReader,
    parse_pdf_xmp_evidence,
    read_pdf_metadata_evidence,
    read_pdf_metadata_hints,
)

__all__ = [
    "PdfEvidenceError",
    "PdfEvidenceReader",
    "PdfMetadataEvidence",
    "PypdfEvidenceReader",
    "parse_pdf_xmp_evidence",
    "read_pdf_metadata_evidence",
    "read_pdf_metadata_hints",
]
