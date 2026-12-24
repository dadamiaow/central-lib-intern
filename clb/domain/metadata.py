"""文档元数据解析与门禁：PDF evidence → 8 键元数据 + kind + 门禁结果。

``kind`` 按证据优先级解析：外部元数据类型 → 来源标记 → PDF XMP/Info 与首页线索；
没有可靠线索时保留 ``None``，由调用方把 ``metadata_status`` 置为 ``incomplete``，
不默认写 ``paper``。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from clb.adapters.metadata.pdf import PdfMetadataEvidence

_KIND_SEARCH_CHARS = 4000
_ALLOWED_KINDS = frozenset({"paper", "preprint", "patent", "dataset"})
_EXTERNAL_PAPER_TYPES = frozenset(
    {
        "journalarticle",
        "proceedingsarticle",
        "bookchapter",
        "conferencepaper",
        "conferenceproceeding",
    }
)
_EXTERNAL_PREPRINT_TYPES = frozenset({"postedcontent", "preprint"})
_EXTERNAL_DATASET_TYPES = frozenset({"dataset"})
_EXTERNAL_PATENT_TYPES = frozenset({"patent"})
_PREPRINT_DOI_PREFIXES = frozenset({"10.1101", "10.48550"})
_PREPRINT_SOURCE_MARKERS = ("arxiv.org", "biorxiv.org", "medrxiv.org")
_PREPRINT_PUBLICATION_MARKERS = ("biorxiv", "medrxiv", "arxiv", "preprint")
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s<>\"')]+", re.IGNORECASE)


@dataclass(frozen=True)
class MinimalMetadata:
    """元数据解析结果；``status`` 为门禁结果，不直接决定文献是否创建。"""

    metadata_json: dict[str, Any]
    status: str
    missing: tuple[str, ...]
    doi_status: str = "not_found"
    doi_source: str | None = None


@dataclass(frozen=True)
class ExternalMetadata:
    """可选外部元数据（CrossRef / DataCite / PubMed）的统一结果。"""

    doi: str | None = None
    external_type: str | None = None
    subtype: str | None = None
    title: str | None = None
    year: int | None = None
    authors: tuple[dict[str, Any], ...] = ()
    journal: str | None = None
    pmid: str | None = None
    arxiv_id: str | None = None


class ExternalMetadataResolver(Protocol):
    """可选外部元数据 adapter 的 seam；未配置时调用方传 ``None``。"""

    def resolve(self, doi: str) -> ExternalMetadata | None: ...


def normalize_doi(value: str | None) -> str | None:
    """归一化 DOI：去前缀、提取 10.x/...、去尾部标点并转小写。"""
    text = (value or "").strip()
    if not text:
        return None
    text = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text, flags=re.IGNORECASE)
    match = _DOI_RE.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,;:").lower() or None


def _compact_token(value: str | None) -> str:
    """转小写并去掉分隔符，兼容 ``journal-article`` / ``JournalArticle``。"""
    return re.sub(r"[^a-z0-9]+", "", (value or "").strip().lower())


def _source_is_preprint(source: str | None) -> bool:
    lower = (source or "").lower()
    return any(marker in lower for marker in _PREPRINT_SOURCE_MARKERS)


def _source_is_patent(source: str | None) -> bool:
    lower = (source or "").lower()
    return any(marker in lower for marker in ("patent", "uspto", "espacenet", "wipo"))


def _kind_from_pdf_metadata(evidence: PdfMetadataEvidence) -> str | None:
    publication = (evidence.publication_name or evidence.journal or "").lower()
    if any(marker in publication for marker in _PREPRINT_PUBLICATION_MARKERS):
        return "preprint"
    if evidence.doi:
        prefix = normalize_doi(evidence.doi)
        if prefix and prefix.split("/", 1)[0] in _PREPRINT_DOI_PREFIXES:
            return "preprint"
    aggregation = _compact_token(evidence.aggregation_type)
    if (
        evidence.journal_article_version
        or evidence.publication_name
        or evidence.journal
        or aggregation in {"journal", "conferenceproceedings", "proceedings"}
    ):
        return "paper"
    return None


def _kind_from_text(text: str) -> str | None:
    sample = text[:_KIND_SEARCH_CHARS].lower()
    if any(marker in sample for marker in ("biorxiv", "medrxiv", "arxiv", "preprint")):
        return "preprint"
    if any(
        marker in sample
        for marker in (
            "united states patent",
            "european patent",
            "patent application",
            "patent no.",
        )
    ):
        return "patent"
    if any(
        marker in sample
        for marker in (
            "research article",
            "original article",
            "review article",
            "journal article",
            "journal header",
            "published online",
            "published by",
            "journal of",
        )
    ):
        return "paper"
    if re.search(r"(?im)^\s*(?:article|report)\s*$", text[:1200]):
        return "paper"
    if re.search(r"(?im)^\s*(?:received|accepted)\s*:", text[:2000]):
        return "paper"
    return None


def resolve_kind(
    *,
    external_type: str | None = None,
    subtype: str | None = None,
    source: str | None = None,
    pdf_metadata: PdfMetadataEvidence | None = None,
    text: str = "",
) -> str | None:
    """按证据优先级解析 ``kind``，无法判断时返回 ``None``。"""
    if external_type is not None and external_type.strip():
        token = _compact_token(external_type)
        if token in _ALLOWED_KINDS:
            return token
        if token in _EXTERNAL_PAPER_TYPES:
            return "paper"
        if token in _EXTERNAL_PREPRINT_TYPES:
            subtype_token = _compact_token(subtype)
            if token == "preprint" or "preprint" in subtype_token or _source_is_preprint(source):
                return "preprint"
            return None
        if token in _EXTERNAL_DATASET_TYPES:
            return "dataset"
        if token in _EXTERNAL_PATENT_TYPES:
            return "patent"
        return None

    if _source_is_preprint(source):
        return "preprint"
    if _source_is_patent(source):
        return "patent"
    if pdf_metadata is not None:
        kind = _kind_from_pdf_metadata(pdf_metadata)
        if kind is not None:
            return kind
    return _kind_from_text(text)


def _normalize_title(text: str | None) -> str | None:
    if not text:
        return None
    value = " ".join(text.replace("#", " ").split()).strip()
    return value or None


def resolve_document_metadata(
    evidence: PdfMetadataEvidence,
    *,
    external: ExternalMetadata | None = None,
) -> MinimalMetadata:
    """合并轻量 PDF evidence 与可选外部元数据，产出固定 8 键和门禁结果。"""
    evidence_doi = normalize_doi(evidence.doi)
    external_doi = normalize_doi(external.doi) if external is not None and external.doi else None
    doi = external_doi or evidence_doi
    if doi is None:
        doi_source = None
    elif doi == evidence_doi:
        doi_source = evidence.doi_source
    else:
        doi_source = "from_crossref"

    title = _normalize_title(external.title if external and external.title else evidence.title)
    year = external.year if external and external.year is not None else evidence.year
    authors = external.authors if external and external.authors else evidence.authors
    journal = external.journal if external and external.journal else evidence.journal
    pmid = external.pmid if external and external.pmid else evidence.pmid
    arxiv_id = external.arxiv_id if external and external.arxiv_id else evidence.arxiv_id
    kind = resolve_kind(
        external_type=external.external_type if external is not None else None,
        subtype=external.subtype if external is not None else None,
        pdf_metadata=evidence,
        text=evidence.first_page_text,
    )
    metadata: dict[str, Any] = {
        "title": title,
        "kind": kind,
        "doi": doi,
        "year": year,
        "authors": [dict(item) for item in authors],
        "journal": journal,
        "pmid": pmid,
        "arxiv_id": arxiv_id,
    }
    missing = tuple(field for field in ("title", "kind", "year") if metadata[field] in (None, ""))
    status = "ok" if not missing else "incomplete"
    doi_status = "found" if doi else "not_found"
    return MinimalMetadata(
        metadata_json=metadata,
        status=status,
        missing=missing,
        doi_status=doi_status,
        doi_source=doi_source,
    )
