"""数据表模型：对应 docs/02-设计/data-design.md 的 17 张表。

字段名、可空性、唯一约束与索引沿用数据设计；状态枚举用 CHECK 约束兜底。
时间字段统一存 UTC ISO-8601 文本（通过 clb.core.clock.now_utc 生成）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from clb.core.clock import now_utc
from clb.db.base import Base


class Intake(Base):
    """收件流水：每次投递一行，未入库的投递也留档。"""

    __tablename__ = "intake"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    input_value: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    doi_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    doi_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    raw_metadata_crossref: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_metadata_pubmed: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    metadata_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    metadata_conflict: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    decision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    dedup_by: Mapped[str | None] = mapped_column(String(16), nullable=True)
    paper_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "channel IN ('by_doi', 'by_link', 'by_file', 'by_subscription')",
            name="ck_intake_channel",
        ),
        CheckConstraint(
            "doi_status IN ('pending', 'found', 'not_found', 'failed')",
            name="ck_intake_doi_status",
        ),
        CheckConstraint(
            "doi_source IS NULL OR doi_source IN "
            "('from_input', 'from_link', 'from_pdf_metadata', 'from_pdf_text', 'from_arxiv_id', 'from_crossref')",
            name="ck_intake_doi_source",
        ),
        CheckConstraint(
            "metadata_status IS NULL OR metadata_status IN ('ok', 'incomplete', 'conflict', 'failed')",
            name="ck_intake_metadata_status",
        ),
        CheckConstraint(
            "decision IS NULL OR decision IN "
            "('create_paper', 'create_version', 'attach_file', 'duplicate', 'needs_review', 'incomplete_metadata', 'failed')",
            name="ck_intake_decision",
        ),
        CheckConstraint(
            "dedup_by IS NULL OR dedup_by IN "
            "('by_file_hash', 'by_doi', 'by_pmid', 'by_arxiv_id', 'by_title')",
            name="ck_intake_dedup_by",
        ),
    )


class Paper(Base):
    """文献主表：一篇作品的一个版本一行，同作品多版本通过 parent_id 归族。"""

    __tablename__ = "papers"

    paper_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    title_key: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    pmid: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    journal: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    authors: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    stage: Mapped[str] = mapped_column(String(16), nullable=False, default="identified", index=True)
    parent_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    retracted_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    added_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc, onupdate=now_utc)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('paper', 'preprint', 'patent', 'dataset')", name="ck_papers_kind"
        ),
        CheckConstraint(
            "stage IN ('identified', 'archived', 'extracted', 'carded', 'checked', 'reviewed', 'indexed')",
            name="ck_papers_stage",
        ),
    )


class File(Base):
    """文件登记：原件（pdf/supplement/dataset/code）与派生文件（text/layout/figure/table）。"""

    __tablename__ = "files"

    file_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    paper_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    extraction_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("extractions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stored_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        CheckConstraint(
            "role IN ('pdf', 'supplement', 'dataset', 'code', 'text', 'layout', 'figure', 'table')",
            name="ck_files_role",
        ),
    )


class Extraction(Base):
    """提取结果：每次提取尝试一行。"""

    __tablename__ = "extractions"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    paper_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_file_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("files.file_id", ondelete="RESTRICT"),
        nullable=False,
    )
    engine: Mapped[str] = mapped_column(String(16), nullable=False)
    table_engine: Mapped[str | None] = mapped_column(String(32), nullable=True)
    engine_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text_file_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("files.file_id", ondelete="RESTRICT"),
        nullable=True,
    )
    layout_file_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("files.file_id", ondelete="RESTRICT"),
        nullable=True,
    )
    assets: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running", index=True)
    at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        CheckConstraint(
            "engine IN ('mineru', 'pymupdf', 'pdfplumber', 'grobid', 'ocr')",
            name="ck_extractions_engine",
        ),
        CheckConstraint("status IN ('running', 'ok', 'failed')", name="ck_extractions_status"),
    )


class Card(Base):
    """知识卡片：同一文献版本、同一语言每次生成一行。"""

    __tablename__ = "cards"

    card_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    paper_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_extraction_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("extractions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    lang: Mapped[str] = mapped_column(String(8), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    tldr: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="generating", index=True
    )
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        UniqueConstraint("paper_id", "lang", "version", name="uq_cards_paper_lang_version"),
        CheckConstraint("lang IN ('en', 'zh')", name="ck_cards_lang"),
        CheckConstraint(
            "status IN ('generating', 'ok', 'failed', 'superseded')", name="ck_cards_status"
        ),
    )


class Anchor(Base):
    """引用锚点：卡片段落与原文页码/坐标之间的引用。"""

    __tablename__ = "anchors"

    anchor_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    card_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("cards.card_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    block_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_file_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("files.file_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_page: Mapped[int] = mapped_column(Integer, nullable=False)
    source_rect: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="extracted")

    __table_args__ = (
        CheckConstraint("kind IN ('text', 'number')", name="ck_anchors_kind"),
        CheckConstraint("state IN ('extracted', 'verified', 'disputed')", name="ck_anchors_state"),
    )


class CardChunk(Base):
    """卡片分块：供向量化的卡片正文片段。"""

    __tablename__ = "card_chunks"

    chunk_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    card_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("cards.card_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    block_id: Mapped[str] = mapped_column(String(64), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (UniqueConstraint("card_id", "seq", name="uq_card_chunks_card_seq"),)


class CardVector(Base):
    """卡片向量映射：分块在某次索引构建下的向量引用。"""

    __tablename__ = "card_vectors"

    vector_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    chunk_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("card_chunks.chunk_id", ondelete="RESTRICT"),
        nullable=False,
    )
    index_build_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("index_builds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    vec_ref: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        UniqueConstraint("chunk_id", "index_build_id", name="uq_card_vectors_chunk_build"),
    )


class Check(Base):
    """校验结果：锚点与原文的自动/人工比对记录。"""

    __tablename__ = "checks"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    anchor_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("anchors.anchor_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    card_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        CheckConstraint("verdict IN ('pass', 'fail', 'uncertain')", name="ck_checks_verdict"),
        CheckConstraint("source IN ('llm', 'human')", name="ck_checks_source"),
    )


class Review(Base):
    """复核工单：卡片存疑复核与版本替换待决。"""

    __tablename__ = "reviews"

    review_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    paper_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        nullable=False,
    )
    card_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("cards.card_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    check_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("checks.id", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    reviewer: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)
    closed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("kind IN ('card', 'version')", name="ck_reviews_kind"),
        CheckConstraint(
            "status IN ('pending', 'in_review', 'approved', 'rejected')",
            name="ck_reviews_status",
        ),
    )


class Project(Base):
    """项目：只做文献关联与检索过滤。"""

    __tablename__ = "projects"

    project_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)


class ProjectPaper(Base):
    """项目与文献的多对多关联；取消关联只把 active 置 0。"""

    __tablename__ = "project_papers"

    project_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("projects.project_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    paper_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("papers.paper_id", ondelete="RESTRICT"),
        primary_key=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    added_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        UniqueConstraint("project_id", "paper_id", name="uq_project_papers_project_paper"),
        CheckConstraint("role IN ('core', 'reference', 'to_read')", name="ck_project_papers_role"),
    )


class IndexBuild(Base):
    """索引构建记录：每次构建的模型配置、集合与结果。"""

    __tablename__ = "index_builds"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    target: Mapped[str] = mapped_column(String(16), nullable=False, default="cards")
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    collection: Mapped[str] = mapped_column(String(64), nullable=False)
    embed_model: Mapped[str] = mapped_column(String(128), nullable=False)
    embed_version: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    docs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("scope IN ('full', 'incremental', 'paper')", name="ck_index_builds_scope"),
        Index("ix_index_builds_target_ok_finished", "target", "ok", "finished_at"),
        # 同一 target 至多一行 is_current=1：SQLite 部分唯一索引。
        Index(
            "uq_index_builds_current",
            "target",
            unique=True,
            sqlite_where=text("is_current = 1"),
        ),
    )


class ChatLog(Base):
    """问答记录：保存问题、回答、过滤条件、命中快照与所用索引构建。"""

    __tablename__ = "chat_log"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(26), nullable=False, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    retrieval: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    index_build_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("index_builds.id", ondelete="RESTRICT"),
        nullable=False,
    )
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc, index=True)


class Subscription(Base):
    """订阅源与同步游标。"""

    __tablename__ = "subscriptions"

    sub_id: Mapped[str] = mapped_column(String(26), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("projects.project_id", ondelete="RESTRICT"),
        nullable=False,
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_ok_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)

    __table_args__ = (
        CheckConstraint("kind IN ('author', 'topic', 'journal')", name="ck_subscriptions_kind"),
    )


class Failure(Base):
    """失败队列：统一的重试、巡检与转人工调度表。"""

    __tablename__ = "failures"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    module: Mapped[str] = mapped_column(String(64), nullable=False)
    ref_id: Mapped[str] = mapped_column(String(26), nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    next_retry_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_failures_resolved_next_retry", "resolved_at", "next_retry_at"),
        Index("ix_failures_module_ref", "module", "ref_id"),
    )


class Backup(Base):
    """备份记录：备份清单与恢复依据。"""

    __tablename__ = "backups"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    items: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    started_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_utc)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    __table_args__ = (
        CheckConstraint("kind IN ('db', 'files', 'config')", name="ck_backups_kind"),
        Index("ix_backups_kind_ok_finished", "kind", "ok", "finished_at"),
    )
