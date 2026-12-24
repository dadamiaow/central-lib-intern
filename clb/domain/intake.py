"""入库领域服务：文件投递落库、收件查询与 advance_intake 状态推进。

状态推进函数 ``advance_intake`` 既可由 API 的后台任务触发，也可在测试
或以后由调度器/人工重试直接调用；状态全部落在数据库里，重跑时先复用
已有产物（intake.paper_id、files.sha256、extractions.text_file_id）。
"""

from __future__ import annotations

import contextlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.extractors.base import Extractor, ExtractResult
from clb.adapters.llm import LLMClient
from clb.adapters.metadata.pdf import PdfEvidenceReader, PypdfEvidenceReader
from clb.adapters.storage import (
    StagedTemp,
    copy_file_atomic_new,
    extract_zip_safely,
    finalize_temp_file,
    sanitize_upload_filename,
    sha256_file,
    write_new_file_atomic,
    write_stream_to_temp,
)
from clb.config import Settings
from clb.core.clock import now_utc
from clb.core.errors import invalid_argument, not_found, unsupported_file_type
from clb.core.ids import new_id
from clb.db.models import Extraction, File, Intake, Paper
from clb.domain import assets as assets_domain
from clb.domain import cards as cards_domain
from clb.domain import extractions as extractions_domain
from clb.domain import failures as failures_domain
from clb.domain import files as files_domain
from clb.domain import papers as papers_domain
from clb.domain.metadata import (
    ExternalMetadataResolver,
    MinimalMetadata,
    resolve_document_metadata,
)

SessionFactory = sessionmaker[Session]

# 文件扩展名与原件角色的对应关系（白名单）；角色与类型不匹配返回 400。
_ROLE_EXTENSIONS: dict[str, frozenset[str]] = {
    "pdf": frozenset({".pdf"}),
    "supplement": frozenset(
        {
            ".pdf",
            ".docx",
            ".doc",
            ".xlsx",
            ".xls",
            ".csv",
            ".txt",
            ".zip",
            ".png",
            ".jpg",
            ".jpeg",
            ".tif",
            ".tiff",
        }
    ),
    "dataset": frozenset(
        {".csv", ".tsv", ".xlsx", ".xls", ".json", ".txt", ".zip", ".tar", ".gz", ".tgz"}
    ),
    "code": frozenset(
        {".zip", ".tar", ".gz", ".tgz", ".py", ".r", ".sh", ".ipynb", ".txt", ".c", ".cpp", ".h"}
    ),
}
_ALL_EXTENSIONS: frozenset[str] = frozenset().union(*_ROLE_EXTENSIONS.values())
PDF_MAGIC = b"%PDF-"


def _validate_upload(settings: Settings, filename: str | None, role: str | None) -> str:
    """校验文件名、角色与扩展名，返回磁盘安全文件名。"""
    safe_name = sanitize_upload_filename(filename)
    suffix = Path(safe_name).suffix.lower()
    if suffix not in _ALL_EXTENSIONS:
        raise unsupported_file_type(f"unsupported file type: {suffix or '(none)'}")

    allowed_roles = [item for item in files_domain.ORIGINAL_ROLES if item in settings.uploads.roles]
    if role is not None and role.strip():
        normalized = role.strip().lower()
        if normalized not in allowed_roles:
            raise invalid_argument("role must be one of: " + ", ".join(allowed_roles))
        if suffix not in _ROLE_EXTENSIONS[normalized]:
            raise invalid_argument(f"file type {suffix} does not match role {normalized}")
        return safe_name

    if suffix == ".pdf":
        if "pdf" not in allowed_roles:
            raise invalid_argument("role pdf is not enabled in uploads.roles")
        return safe_name
    for candidate in ("supplement", "dataset", "code"):
        if candidate in allowed_roles and suffix in _ROLE_EXTENSIONS[candidate]:
            return safe_name
    raise invalid_argument("file type does not match any enabled upload role")


def _remove_empty_dir(directory: Path) -> None:
    with contextlib.suppress(OSError):
        directory.rmdir()


def create_file_intake(
    session_factory: SessionFactory,
    settings: Settings,
    *,
    stream: BinaryIO,
    filename: str | None,
    actor: str,
    role: str | None,
) -> tuple[str, str]:
    """接收上传文件：安全落盘 → 计算哈希 → 写 intake 行，返回 (intake_id, file_sha256)。

    文件完整落盘后才写库；任何一步失败都会清理半成品。
    """
    actor_value = (actor or "").strip()
    if not actor_value:
        raise invalid_argument("actor is required")
    safe_name = _validate_upload(settings, filename, role)

    intake_id = new_id()
    incoming_dir = settings.storage.incoming_root / intake_id
    target = incoming_dir / safe_name
    staged: StagedTemp | None = None
    try:
        if hasattr(stream, "seek"):
            stream.seek(0)
        staged = write_stream_to_temp(stream, incoming_dir, max_bytes=settings.uploads.max_bytes)
        if safe_name.endswith(".pdf"):
            with staged.path.open("rb") as handle:
                head = handle.read(1024)
            if PDF_MAGIC not in head:
                raise invalid_argument("file content is not a PDF")
        finalize_temp_file(staged.path, target)
    except BaseException:
        if staged is not None:
            staged.path.unlink(missing_ok=True)
        _remove_empty_dir(incoming_dir)
        raise

    try:
        with session_factory() as session:
            row = Intake(
                id=intake_id,
                channel="by_file",
                actor=actor_value,
                input_value=str(target.resolve()),
                at=now_utc(),
                file_sha256=staged.sha256,
                doi_status="pending",
            )
            session.add(row)
            session.commit()
    except BaseException:
        target.unlink(missing_ok=True)
        _remove_empty_dir(incoming_dir)
        raise
    return intake_id, staged.sha256


def get_intake(session: Session, intake_id: str) -> Intake:
    """按主键取一次投递，不存在抛 404 NOT_FOUND。"""
    row = session.get(Intake, intake_id)
    if row is None:
        raise not_found("intake not found", details={"intake_id": intake_id})
    return row


COMPLETED_INTAKE_DECISIONS = (
    "create_paper",
    "create_version",
    "attach_file",
    "duplicate",
)
FAILED_INTAKE_DECISIONS = ("incomplete_metadata", "failed")


def derive_intake_state(row: Intake) -> str:
    """由 intake 当前字段推导对外轮询状态；数据库不额外存 state 列。

    - ``completed``：已有正常业务结论；
    - ``needs_review``：等待人工改判；
    - ``failed``：元数据/执行失败，或 DOI 解析失败；
    - ``processing``：其余未终结状态。
    """
    if row.decision in COMPLETED_INTAKE_DECISIONS:
        return "completed"
    if row.decision == "needs_review":
        return "needs_review"
    if row.decision in FAILED_INTAKE_DECISIONS or row.doi_status == "failed":
        return "failed"
    return "processing"


@dataclass(frozen=True)
class _IntakeSnapshot:
    intake_id: str
    decision: str | None
    paper_id: str | None
    metadata_status: str | None
    input_value: str
    file_sha256: str | None


@dataclass(frozen=True)
class _PaperInfo:
    paper_id: str
    slug: str
    stage: str


@dataclass(frozen=True)
class _FileInfo:
    file_id: str
    paper_id: str
    path: Path
    sha256: str
    size: int


def _load_snapshot(session_factory: SessionFactory, intake_id: str) -> _IntakeSnapshot | None:
    with session_factory() as session:
        row = session.get(Intake, intake_id)
        if row is None:
            return None
        return _IntakeSnapshot(
            intake_id=row.id,
            decision=row.decision,
            paper_id=row.paper_id,
            metadata_status=row.metadata_status,
            input_value=row.input_value,
            file_sha256=row.file_sha256,
        )


def _load_paper_info(session_factory: SessionFactory, paper_id: str) -> _PaperInfo | None:
    with session_factory() as session:
        row = session.get(Paper, paper_id)
        if row is None:
            return None
        return _PaperInfo(paper_id=row.paper_id, slug=row.slug, stage=row.stage)


def _record_failure_and_mark_failed(
    session_factory: SessionFactory,
    settings: Settings,
    intake_id: str,
    error: str,
) -> None:
    with session_factory() as session:
        intake = session.get(Intake, intake_id)
        if intake is None:
            return
        if intake.decision != "duplicate":
            intake.decision = "failed"
        failures_domain.record_failure(
            session,
            module="intake",
            ref_id=intake_id,
            error=error,
            max_auto_attempts=settings.failure.max_auto_attempts,
            backoff_seconds=settings.failure.backoff_seconds,
        )
        session.commit()


def _delete_incoming_file(settings: Settings, source_path: Path) -> None:
    """归档或判重成功后清理暂存副本；只允许删除 incoming_root 下的文件。"""
    incoming_root = settings.storage.incoming_root.resolve()
    with contextlib.suppress(OSError):
        resolved = source_path.resolve()
        if not resolved.is_relative_to(incoming_root):
            return
        resolved.unlink(missing_ok=True)
        if resolved.parent.parent == incoming_root:
            _remove_empty_dir(resolved.parent)


def _verify_staged_file(settings: Settings, snapshot: _IntakeSnapshot) -> Path:
    incoming_root = settings.storage.incoming_root.resolve()
    path = Path(snapshot.input_value)
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"staged file not found: {path}") from exc
    if not resolved.is_relative_to(incoming_root):
        raise ValueError("staged file is outside incoming_root")
    if not resolved.is_file():
        raise ValueError("staged path is not a file")
    if snapshot.file_sha256 is None:
        raise ValueError("intake has no file_sha256")
    actual = sha256_file(resolved)
    if actual != snapshot.file_sha256:
        raise ValueError("staged file sha256 does not match intake.file_sha256")
    return resolved


def _ensure_pdf_content(path: Path) -> None:
    with path.open("rb") as handle:
        head = handle.read(1024)
    if PDF_MAGIC not in head:
        raise ValueError("only PDF files can be extracted in MVP")


def _write_metadata_fields(intake: Intake, minimal: MinimalMetadata) -> None:
    """把元数据解析结果回填到 intake，保留 DOI 来源状态。"""
    intake.metadata_json = minimal.metadata_json
    intake.metadata_status = "ok" if minimal.status == "ok" else "incomplete"
    intake.doi = minimal.metadata_json.get("doi")
    intake.doi_status = minimal.doi_status
    intake.doi_source = minimal.doi_source


def _mark_incomplete_metadata(
    session_factory: SessionFactory,
    settings: Settings,
    snapshot: _IntakeSnapshot,
    minimal: MinimalMetadata,
) -> None:
    missing = ", ".join(minimal.missing) or "required fields"
    with session_factory() as session:
        intake = session.get(Intake, snapshot.intake_id)
        if intake is None:
            return
        _write_metadata_fields(intake, minimal)
        intake.decision = "incomplete_metadata"
        failures_domain.record_failure(
            session,
            module="intake",
            ref_id=snapshot.intake_id,
            error=f"incomplete metadata: missing {missing}",
            max_auto_attempts=settings.failure.max_auto_attempts,
            backoff_seconds=settings.failure.backoff_seconds,
        )
        session.commit()


def _find_duplicate(
    session_factory: SessionFactory,
    file_sha256: str,
    doi: str | None,
) -> tuple[str, str] | None:
    """按 file_sha256、doi 顺序找已有 paper；命中即停，返回 (paper_id, dedup_by)。"""
    with session_factory() as session:
        row = session.scalars(
            select(File)
            .where(
                File.sha256 == file_sha256,
                File.role.in_(files_domain.ORIGINAL_ROLES),
            )
            .order_by(File.stored_at.asc(), File.file_id.asc())
            .limit(1)
        ).first()
        if row is not None:
            return row.paper_id, "by_file_hash"
        if doi:
            paper_id = session.scalar(select(Paper.paper_id).where(Paper.doi == doi).limit(1))
            if paper_id is not None:
                return str(paper_id), "by_doi"
    return None


def _mark_duplicate(
    session_factory: SessionFactory,
    settings: Settings,
    snapshot: _IntakeSnapshot,
    target_paper_id: str,
    dedup_by: str,
    minimal: MinimalMetadata,
) -> None:
    with session_factory() as session:
        intake = session.get(Intake, snapshot.intake_id)
        if intake is None:
            return
        _write_metadata_fields(intake, minimal)
        intake.decision = "duplicate"
        intake.dedup_by = dedup_by
        intake.paper_id = target_paper_id
        failures_domain.resolve_failures(session, module="intake", ref_id=snapshot.intake_id)
        session.commit()


def _create_paper_and_link_intake(
    session_factory: SessionFactory,
    snapshot: _IntakeSnapshot,
    minimal: MinimalMetadata,
) -> str:
    with session_factory() as session:
        paper = papers_domain.create_paper_record(session, metadata=minimal.metadata_json)
        # session 关闭了 autoflush；先落 papers 行，intake.paper_id 的外键才成立。
        session.flush()
        intake = session.get(Intake, snapshot.intake_id)
        if intake is None:
            raise ValueError("intake disappeared during processing")
        _write_metadata_fields(intake, minimal)
        intake.decision = "create_paper"
        intake.dedup_by = None
        intake.paper_id = paper.paper_id
        session.commit()
        return paper.paper_id


def _archive_original(
    session_factory: SessionFactory,
    settings: Settings,
    paper: _PaperInfo,
    snapshot: _IntakeSnapshot,
    source_path: Path,
) -> _FileInfo:
    if snapshot.file_sha256 is None:
        raise ValueError("intake has no file_sha256")
    with session_factory() as session:
        taken = set(session.scalars(select(File.path).where(File.paper_id == paper.paper_id)).all())
    target = files_domain.next_original_target(
        settings,
        paper.slug,
        "pdf",
        source_path.suffix or ".pdf",
        taken,
    )
    sha, size = copy_file_atomic_new(source_path, target, expected_sha256=snapshot.file_sha256)
    try:
        with session_factory() as session:
            record = files_domain.create_file_record(
                session,
                paper_id=paper.paper_id,
                role="pdf",
                path=target,
                sha256=sha,
                size=size,
                extraction_id=None,
            )
            paper_row = session.get(Paper, paper.paper_id)
            if paper_row is None:
                raise ValueError("paper disappeared during archive")
            papers_domain.advance_stage(session, paper_row, "archived")
            session.commit()
            file_id = record.file_id
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    _delete_incoming_file(settings, source_path)
    return _FileInfo(
        file_id=file_id,
        paper_id=paper.paper_id,
        path=target,
        sha256=sha,
        size=size,
    )


def _find_archived_pdf(
    session_factory: SessionFactory,
    paper_id: str,
    file_sha256: str,
) -> _FileInfo | None:
    with session_factory() as session:
        row = session.scalars(
            select(File)
            .where(
                File.paper_id == paper_id,
                File.role == "pdf",
                File.sha256 == file_sha256,
            )
            .order_by(File.stored_at.asc(), File.file_id.asc())
            .limit(1)
        ).first()
        if row is None:
            return None
        return _FileInfo(
            file_id=row.file_id,
            paper_id=row.paper_id,
            path=Path(row.path),
            sha256=row.sha256 or "",
            size=row.bytes or 0,
        )


def _find_latest_archived_pdf(
    session_factory: SessionFactory,
    paper_id: str,
) -> _FileInfo | None:
    with session_factory() as session:
        row = session.scalars(
            select(File)
            .where(File.paper_id == paper_id, File.role == "pdf")
            .order_by(File.stored_at.desc(), File.file_id.desc())
            .limit(1)
        ).first()
        if row is None:
            return None
        return _FileInfo(
            file_id=row.file_id,
            paper_id=row.paper_id,
            path=Path(row.path),
            sha256=row.sha256 or "",
            size=row.bytes or 0,
        )


def _finalize_intake_success(
    session_factory: SessionFactory,
    snapshot: _IntakeSnapshot,
    paper_id: str,
) -> None:
    with session_factory() as session:
        intake = session.get(Intake, snapshot.intake_id)
        if intake is not None and intake.decision != "duplicate":
            intake.decision = "create_paper"
        paper_row = session.get(Paper, paper_id)
        if paper_row is not None:
            papers_domain.advance_stage(session, paper_row, "extracted")
        failures_domain.resolve_failures(session, module="intake", ref_id=snapshot.intake_id)
        failures_domain.resolve_failures(session, module="extractions", ref_id=paper_id)
        session.commit()


def _create_extraction_attempt(
    session_factory: SessionFactory,
    settings: Settings,
    paper: _PaperInfo,
    pdf_file: _FileInfo,
) -> str:
    """在调用完整提取前先建 running 尝试，便于失败按 extraction 模块记录。"""
    with session_factory() as session:
        row = extractions_domain.create_extraction(
            session,
            paper_id=paper.paper_id,
            source_file_id=pdf_file.file_id,
            engine=settings.extraction.provider,
            engine_version=settings.extraction.model_version,
            pages=None,
        )
        extraction_id = row.id
        session.commit()
    return extraction_id


def _persist_extraction(
    session_factory: SessionFactory,
    settings: Settings,
    snapshot: _IntakeSnapshot | None,
    paper: _PaperInfo,
    pdf_file: _FileInfo,
    extraction_id: str,
    result: ExtractResult,
) -> None:
    """落盘正文、版式、图表资产与原始 zip，并更新已有 extraction 行和 files 登记。"""
    extracted_dir: Path | None = None
    try:
        extracted_dir = settings.storage.extracted_root / paper.slug / extraction_id
        extracted_dir.mkdir(parents=True, exist_ok=True)
        markdown_bytes = result.markdown.encode("utf-8")
        layout_bytes = json.dumps(result.layout, ensure_ascii=False, indent=2).encode("utf-8")
        main_path = extracted_dir / "main.md"
        layout_path = extracted_dir / "layout.json"
        main_sha, main_size = write_new_file_atomic(main_path, markdown_bytes)
        layout_sha, layout_size = write_new_file_atomic(layout_path, layout_bytes)
        if result.raw_zip:
            raw_dir = extracted_dir / "mineru"
            write_new_file_atomic(raw_dir / "result.zip", result.raw_zip)
            extract_zip_safely(result.raw_zip, raw_dir / "extracted")
        stored_assets = assets_domain.store_assets(extracted_dir, result.assets)

        with session_factory() as session:
            text_file = files_domain.create_file_record(
                session,
                paper_id=paper.paper_id,
                role="text",
                path=main_path,
                sha256=main_sha,
                size=main_size,
                extraction_id=extraction_id,
            )
            layout_file = files_domain.create_file_record(
                session,
                paper_id=paper.paper_id,
                role="layout",
                path=layout_path,
                sha256=layout_sha,
                size=layout_size,
                extraction_id=extraction_id,
            )
            asset_entries = assets_domain.register_assets(
                session,
                paper_id=paper.paper_id,
                extraction_id=extraction_id,
                assets=stored_assets,
            )
            # autoflush=False；先落 files 行，extractions 的文件外键才成立。
            session.flush()
            extraction_row = session.get(Extraction, extraction_id)
            if extraction_row is None:
                raise ValueError("extraction row disappeared")
            extraction_row.engine = result.engine
            extraction_row.engine_version = (
                result.engine_version or settings.extraction.model_version
            )
            extraction_row.pages = result.pages
            extraction_row.text_file_id = text_file.file_id
            extraction_row.layout_file_id = layout_file.file_id
            extraction_row.assets = asset_entries
            extraction_row.status = "ok"
            paper_row = session.get(Paper, paper.paper_id)
            if paper_row is None:
                raise ValueError("paper disappeared")
            papers_domain.advance_stage(session, paper_row, "extracted")
            if snapshot is not None:
                intake = session.get(Intake, snapshot.intake_id)
                if intake is not None and intake.decision != "duplicate":
                    intake.decision = "create_paper"
                failures_domain.resolve_failures(
                    session, module="intake", ref_id=snapshot.intake_id
                )
            failures_domain.resolve_failures(session, module="extractions", ref_id=paper.paper_id)
            session.commit()
    except BaseException:
        with contextlib.suppress(Exception), session_factory() as session:
            extractions_domain.mark_failed(session, extraction_id)
            session.commit()
        if extracted_dir is not None:
            shutil.rmtree(extracted_dir, ignore_errors=True)
        raise


def _ensure_extraction(
    session_factory: SessionFactory,
    settings: Settings,
    snapshot: _IntakeSnapshot | None,
    paper: _PaperInfo,
    pdf_file: _FileInfo,
    result: ExtractResult | None,
    extractor: Extractor,
) -> bool:
    """确保已有成功 extraction；没有则调用完整提取并把失败归属 extractions 模块。"""
    with session_factory() as session:
        existing = extractions_domain.find_current_ok_extraction(
            session,
            paper_id=paper.paper_id,
            source_file_id=pdf_file.file_id,
        )
    if existing is not None:
        if snapshot is not None:
            _finalize_intake_success(session_factory, snapshot, paper.paper_id)
        else:
            with session_factory() as session:
                paper_row = session.get(Paper, paper.paper_id)
                if paper_row is not None:
                    papers_domain.advance_stage(session, paper_row, "extracted")
                failures_domain.resolve_failures(
                    session, module="extractions", ref_id=paper.paper_id
                )
                session.commit()
        return True

    extraction_id = _create_extraction_attempt(session_factory, settings, paper, pdf_file)
    try:
        if result is None:
            result = extractor.extract(pdf_file.path)
        _persist_extraction(
            session_factory,
            settings,
            snapshot,
            paper,
            pdf_file,
            extraction_id,
            result,
        )
    except Exception as exc:  # noqa: BLE001 任务边界：完整提取失败归属 extraction 模块
        with session_factory() as session:
            extractions_domain.mark_failed(session, extraction_id)
            failures_domain.record_failure(
                session,
                module="extractions",
                ref_id=paper.paper_id,
                error=failures_domain.summarize_error(exc),
                max_auto_attempts=settings.failure.max_auto_attempts,
                backoff_seconds=settings.failure.backoff_seconds,
            )
            session.commit()
        return False
    return True


def _process_new_intake(
    session_factory: SessionFactory,
    settings: Settings,
    snapshot: _IntakeSnapshot,
    extractor: Extractor,
    metadata_reader: PdfEvidenceReader,
    external_metadata_resolver: ExternalMetadataResolver | None,
) -> None:
    if snapshot.file_sha256 is None:
        raise ValueError("intake has no file_sha256")
    staged_path = _verify_staged_file(settings, snapshot)
    _ensure_pdf_content(staged_path)
    evidence = metadata_reader.read(staged_path)
    external = None
    if external_metadata_resolver is not None and evidence.doi:
        external = external_metadata_resolver.resolve(evidence.doi)
    minimal = resolve_document_metadata(evidence, external=external)
    if minimal.status != "ok":
        _mark_incomplete_metadata(session_factory, settings, snapshot, minimal)
        return

    doi = minimal.metadata_json.get("doi")
    duplicate = _find_duplicate(session_factory, snapshot.file_sha256, doi)
    if duplicate is not None:
        target_paper_id, dedup_by = duplicate
        _mark_duplicate(session_factory, settings, snapshot, target_paper_id, dedup_by, minimal)
        _delete_incoming_file(settings, staged_path)
        return

    paper_id = _create_paper_and_link_intake(session_factory, snapshot, minimal)
    paper = _load_paper_info(session_factory, paper_id)
    if paper is None:
        raise ValueError("paper not found after creation")
    pdf_file = _archive_original(session_factory, settings, paper, snapshot, staged_path)
    _ensure_extraction(session_factory, settings, snapshot, paper, pdf_file, None, extractor)


def _resume_existing_paper(
    session_factory: SessionFactory,
    settings: Settings,
    snapshot: _IntakeSnapshot,
    extractor: Extractor,
) -> None:
    if snapshot.paper_id is None or snapshot.file_sha256 is None:
        raise ValueError("intake has no linked paper or file hash")
    paper = _load_paper_info(session_factory, snapshot.paper_id)
    if paper is None:
        raise ValueError("linked paper not found")

    pdf_file = _find_archived_pdf(session_factory, paper.paper_id, snapshot.file_sha256)
    if pdf_file is None:
        staged_path = _verify_staged_file(settings, snapshot)
        _ensure_pdf_content(staged_path)
        pdf_file = _archive_original(session_factory, settings, paper, snapshot, staged_path)
    elif not pdf_file.path.is_file():
        raise FileNotFoundError(f"archived pdf is missing: {pdf_file.path}")

    _ensure_extraction(session_factory, settings, snapshot, paper, pdf_file, None, extractor)


def retry_extraction(
    session_factory: SessionFactory,
    settings: Settings,
    paper_id: str,
    extractor: Extractor,
) -> bool:
    """供 failures(module=extractions) 重试：为一篇已归档文献重新尝试完整提取。"""
    paper = _load_paper_info(session_factory, paper_id)
    if paper is None:
        return False
    pdf_file = _find_latest_archived_pdf(session_factory, paper_id)
    if pdf_file is None or not pdf_file.path.is_file():
        return False
    return _ensure_extraction(session_factory, settings, None, paper, pdf_file, None, extractor)


def advance_intake(
    session_factory: SessionFactory,
    settings: Settings,
    intake_id: str,
    extractor: Extractor,
    metadata_reader: PdfEvidenceReader | None = None,
    external_metadata_resolver: ExternalMetadataResolver | None = None,
) -> None:
    """推进入口状态；业务失败写 failures，完整提取失败单独归属 extractions。"""
    snapshot = _load_snapshot(session_factory, intake_id)
    if snapshot is None:
        return
    if snapshot.decision == "duplicate":
        return
    if snapshot.paper_id is not None and snapshot.metadata_status == "ok":
        try:
            _resume_existing_paper(session_factory, settings, snapshot, extractor)
        except Exception as exc:  # noqa: BLE001 任务边界：统一写 failures 而不向外抛
            _record_failure_and_mark_failed(
                session_factory,
                settings,
                intake_id,
                failures_domain.summarize_error(exc),
            )
        return

    reader = metadata_reader or PypdfEvidenceReader()
    try:
        _process_new_intake(
            session_factory,
            settings,
            snapshot,
            extractor,
            reader,
            external_metadata_resolver,
        )
    except Exception as exc:  # noqa: BLE001 任务边界：统一写 failures 而不向外抛
        _record_failure_and_mark_failed(
            session_factory,
            settings,
            intake_id,
            failures_domain.summarize_error(exc),
        )


def run_intake_processing(
    session_factory: SessionFactory,
    settings: Settings,
    intake_id: str,
    extractor: Extractor,
    llm: LLMClient,
    metadata_reader: PdfEvidenceReader | None = None,
    external_metadata_resolver: ExternalMetadataResolver | None = None,
) -> None:
    """后台任务入口：先推进收件/元数据/判重/提取；提取成功后继续推进卡片生成。"""
    advance_intake(
        session_factory,
        settings,
        intake_id,
        extractor,
        metadata_reader,
        external_metadata_resolver,
    )
    with session_factory() as session:
        intake = session.get(Intake, intake_id)
        if intake is None or intake.decision != "create_paper" or intake.paper_id is None:
            return
        paper_id = intake.paper_id
    cards_domain.advance_paper(session_factory, settings, paper_id, llm)
