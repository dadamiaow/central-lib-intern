"""轻量 PDF 元数据读取：XMP、Info 和首页文本线索。

这里只提供 intake 后、完整提取前的文件级 evidence；不解析正文版式，也不替代
MinerU。读取失败时抛出 ``PdfEvidenceError``，由领域层进入失败/重试链路。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pypdf import PdfReader

_XMP_BLOCK_RE = re.compile(rb"<x:xmpmeta\b.*?</x:xmpmeta>", re.IGNORECASE | re.DOTALL)
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s<>\"')]+", re.IGNORECASE)
_ARXIV_RE = re.compile(r"(?:arXiv[:\s]+|arxiv\.org/abs/)(\d{4}\.\d{4,5}(?:v\d+)?)", re.IGNORECASE)
_PMID_RE = re.compile(r"PMID:?\s*(\d{5,9})", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?<![\d.:/])(19\d{2}|20\d{2})(?!\d)")
_PUBLISHED_YEAR_RE = re.compile(
    r"(?:published(?:\s+online)?|accepted|copyright|©)[^\d\n]{0,80}((?:19|20)\d{2})",
    re.IGNORECASE,
)
_DATE_YEAR_RE = re.compile(r"((?:19|20)\d{2})")
_JUNK_TITLE_FRAGMENTS = (
    "untitled",
    "main text",
    "adobe illustrator",
    "art & illustration",
    "print",
    "microsoft word",
    "microsoft powerpoint",
)
_FIRST_PAGE_LIMIT = 12000
_TITLE_LINE_LIMIT = 20


class PdfEvidenceError(RuntimeError):
    """PDF 轻量元数据读取失败。"""


@dataclass(frozen=True)
class PdfMetadataEvidence:
    """文件级 PDF 元数据证据，供元数据门禁和 kind 解析使用。"""

    doi: str | None = None
    doi_source: str | None = None
    title: str | None = None
    authors: tuple[dict[str, Any], ...] = ()
    year: int | None = None
    journal: str | None = None
    publication_name: str | None = None
    aggregation_type: str | None = None
    journal_article_version: str | None = None
    arxiv_id: str | None = None
    pmid: str | None = None
    first_page_text: str = ""


class PdfEvidenceReader(Protocol):
    """领域层依赖的 PDF evidence 读取 seam。"""

    def read(self, pdf_path: Path) -> PdfMetadataEvidence: ...


class PypdfEvidenceReader:
    """使用 pypdf 读取 Info 与首页文本，并结合 XMP 的默认 adapter。"""

    def read(self, pdf_path: Path) -> PdfMetadataEvidence:
        return read_pdf_metadata_evidence(pdf_path)


def _clean_value(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value)).replace("\x00", " ")
    return " ".join(text.split()).strip()


def _values_for_key(text: str, key: str) -> list[str]:
    """读取 XMP 属性或元素形式的字段值，保留出现顺序并去重。"""
    escaped = re.escape(key)
    attr_re = re.compile(
        rf"\b{escaped}\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
        re.IGNORECASE,
    )
    elem_re = re.compile(
        rf"<\s*{escaped}\b[^>]*>(.*?)<\s*/\s*{escaped}\s*>",
        re.IGNORECASE | re.DOTALL,
    )
    values: list[str] = []
    for match in attr_re.finditer(text):
        values.append(_clean_value(match.group(1) or match.group(2) or ""))
    for match in elem_re.finditer(text):
        inner = re.sub(r"<[^>]+>", " ", match.group(1))
        values.append(_clean_value(inner))
    return list(dict.fromkeys(value for value in values if value))


def _first_value(text: str, key: str) -> str | None:
    values = _values_for_key(text, key)
    return values[0] if values else None


def _extract_xmp_text(raw: bytes) -> str | None:
    blocks = [match.group(0) for match in _XMP_BLOCK_RE.finditer(raw)]
    if not blocks:
        return None
    decoded: list[str] = []
    for block in blocks:
        try:
            decoded.append(block.decode("utf-8"))
        except UnicodeDecodeError:
            decoded.append(block.decode("latin-1", errors="ignore"))
    return "\n".join(decoded)


def _plausible_title(value: str | None) -> str | None:
    title = _clean_value(value)
    if len(title) < 4:
        return None
    lower = title.lower()
    if any(fragment in lower for fragment in _JUNK_TITLE_FRAGMENTS):
        return None
    if lower.endswith((".doc", ".docx", ".pdf", ".indd")):
        return None
    return title


def _extract_doi(text: str) -> str | None:
    for key in ("prism:doi", "pdfx:doi", "crossmark:DOI", "dc:identifier"):
        for value in _values_for_key(text, key):
            value = re.sub(r"^doi:\s*", "", value, flags=re.IGNORECASE)
            match = _DOI_RE.search(value)
            if match:
                return match.group(0).rstrip(".,;:")
    return None


def _parse_authors(raw: str | None) -> tuple[dict[str, Any], ...]:
    value = _clean_value(raw)
    if not value:
        return ()
    if re.search(r"[,;]", value):
        parts = re.split(r"\s*[,;]\s*", value)
    elif " and " in value.lower():
        parts = re.split(r"\s+and\s+", value, flags=re.IGNORECASE)
    else:
        parts = [value]
    names = [part.strip(" .") for part in parts if part.strip(" .")]
    return tuple({"name": name, "orcid": "", "order": index} for index, name in enumerate(names, 1))


def _year_from_date(value: str | None) -> int | None:
    if not value:
        return None
    match = _DATE_YEAR_RE.search(value)
    return int(match.group(1)) if match else None


def _extract_year(first_page_text: str) -> int | None:
    published = _PUBLISHED_YEAR_RE.search(first_page_text[:5000])
    if published:
        return int(published.group(1))
    match = _YEAR_RE.search(first_page_text[:5000])
    return int(match.group(1)) if match else None


def _journal_from_subject(subject: str | None) -> str | None:
    value = _clean_value(subject)
    if not value:
        return None
    match = re.match(r"\s*(.+?)(?:,\s*doi:|\s+doi:)", value, flags=re.IGNORECASE)
    if match:
        return _clean_value(match.group(1)) or None
    if len(value) <= 120 and any(
        word in value.lower() for word in ("journal", "proceedings", "nature", "science", "cell")
    ):
        return value
    return None


def _title_from_first_page(text: str) -> str | None:
    lines = [_clean_value(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    candidates: list[str] = []
    skip_prefixes = (
        "article",
        "report",
        "research article",
        "original article",
        "review article",
        "doi:",
        "https://",
        "http://",
        "received:",
        "accepted:",
        "published",
        "volume",
    )
    for line in lines[:_TITLE_LINE_LIMIT]:
        lower = line.lower()
        if lower in {"article", "report", "abstract", "introduction"} or lower.startswith(
            skip_prefixes
        ):
            if candidates:
                break
            continue
        if "," in line and len(re.findall(r"[A-Z]", line)) >= 4 and len(line) > 80:
            break
        if len(line) < 8:
            continue
        candidates.append(line)
        if len(candidates) >= 3 or len(" ".join(candidates)) >= 160:
            break
    title = _plausible_title(" ".join(candidates))
    return title


def _parse_xmp_fields(xmp_text: str) -> dict[str, Any]:
    publication_name = _first_value(xmp_text, "prism:publicationName")
    aggregation_type = _first_value(xmp_text, "prism:aggregationType")
    journal_version = _first_value(xmp_text, "jav:journal_article_version")
    dc_title = next(
        (value for value in _values_for_key(xmp_text, "dc:title") if _plausible_title(value)),
        None,
    )
    creators = _values_for_key(xmp_text, "dc:creator")
    date_values = [
        _first_value(xmp_text, key)
        for key in ("prism:coverDate", "prism:publicationDate", "prism:issueDate")
    ]
    doi = _extract_doi(xmp_text)
    return {
        "doi": doi,
        "doi_source": "from_pdf_metadata" if doi else None,
        "title": dc_title,
        "authors": _parse_authors(creators[0] if creators else None),
        "year": next((year for value in date_values if (year := _year_from_date(value))), None),
        "publication_name": publication_name,
        "aggregation_type": aggregation_type,
        "journal_article_version": journal_version,
        "journal": publication_name,
    }


def parse_pdf_xmp_evidence(xmp_text: str) -> PdfMetadataEvidence:
    """解析 XMP 文本为 PDF evidence（不读取页面文本）。"""
    fields = _parse_xmp_fields(xmp_text)
    return PdfMetadataEvidence(**fields)


def _read_pypdf(pdf_path: Path) -> tuple[dict[str, Any], str]:
    try:
        reader = PdfReader(str(pdf_path))
        if reader.is_encrypted:
            raise PdfEvidenceError("encrypted PDF is not supported")
        metadata: Any = reader.metadata or {}
        info = {
            "title": _clean_value(metadata.get("/Title")),
            "author": _clean_value(metadata.get("/Author")),
            "subject": _clean_value(metadata.get("/Subject")),
            "creation_date": _clean_value(metadata.get("/CreationDate")),
        }
        first_page_text = ""
        if reader.pages:
            first_page_text = (reader.pages[0].extract_text() or "")[:_FIRST_PAGE_LIMIT]
    except PdfEvidenceError:
        raise
    except Exception as exc:
        raise PdfEvidenceError(f"failed to read PDF metadata: {exc}") from exc
    return info, first_page_text


def read_pdf_metadata_evidence(pdf_path: Path) -> PdfMetadataEvidence:
    """读取 PDF 的 XMP、Info 和首页文本 evidence。"""
    try:
        raw = pdf_path.read_bytes()
    except OSError as exc:
        raise PdfEvidenceError(f"failed to read PDF bytes: {exc}") from exc
    xmp_text = _extract_xmp_text(raw)
    xmp_fields = _parse_xmp_fields(xmp_text) if xmp_text else {}
    info, first_page_text = _read_pypdf(pdf_path)

    xmp_doi = xmp_fields.get("doi")
    subject = info.get("subject") or ""
    info_doi_match = _DOI_RE.search(subject)
    info_doi = info_doi_match.group(0).rstrip(".,;:") if info_doi_match else None
    page_doi_match = _DOI_RE.search(first_page_text[:5000])
    page_doi = page_doi_match.group(0).rstrip(".,;:") if page_doi_match else None
    doi = xmp_doi or info_doi or page_doi
    doi_source = (
        "from_pdf_metadata" if (xmp_doi or info_doi) else ("from_pdf_text" if page_doi else None)
    )

    title = _plausible_title(info.get("title")) or xmp_fields.get("title")
    if title is None:
        title = _title_from_first_page(first_page_text)

    journal = xmp_fields.get("journal") or _journal_from_subject(info.get("subject"))
    authors = xmp_fields.get("authors") or _parse_authors(info.get("author"))
    published_match = _PUBLISHED_YEAR_RE.search(first_page_text[:5000])
    published_year = int(published_match.group(1)) if published_match else None
    year = (
        xmp_fields.get("year")
        or published_year
        or _year_from_date(info.get("creation_date"))
        or _extract_year(first_page_text)
    )
    arxiv_match = _ARXIV_RE.search(first_page_text[:5000]) or _ARXIV_RE.search(xmp_text or "")
    arxiv_id = arxiv_match.group(1) if arxiv_match else None
    pmid_match = _PMID_RE.search(first_page_text[:5000]) or _PMID_RE.search(xmp_text or "")
    pmid = pmid_match.group(1) if pmid_match else None

    return PdfMetadataEvidence(
        doi=doi,
        doi_source=doi_source,
        title=title,
        authors=authors,
        year=year,
        journal=journal,
        publication_name=xmp_fields.get("publication_name") or journal,
        aggregation_type=xmp_fields.get("aggregation_type"),
        journal_article_version=xmp_fields.get("journal_article_version"),
        arxiv_id=arxiv_id,
        pmid=pmid,
        first_page_text=first_page_text,
    )


def read_pdf_metadata_hints(pdf_path: Path) -> PdfMetadataEvidence:
    """兼容旧名称；等价于 ``read_pdf_metadata_evidence``。"""
    return read_pdf_metadata_evidence(pdf_path)
