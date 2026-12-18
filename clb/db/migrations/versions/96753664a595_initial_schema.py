"""初始表结构：按数据设计创建 17 张表及索引。

修订编号：96753664a595
上一修订：无（初始迁移）
创建时间：2026-12-18 17:27:09.745388
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Alembic 修订标识（不要手动修改，后续迁移依赖它们）。
revision: str = "96753664a595"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级：创建全部表和索引。"""
    # 以下由 Alembic 自动生成，已对照数据设计核对。
    op.create_table(
        "backups",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("items", sa.Integer(), nullable=True),
        sa.Column("bytes", sa.BigInteger(), nullable=True),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=True),
        sa.CheckConstraint("kind IN ('db', 'files', 'config')", name="ck_backups_kind"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("backups", schema=None) as batch_op:
        batch_op.create_index(
            "ix_backups_kind_ok_finished", ["kind", "ok", "finished_at"], unique=False
        )

    op.create_table(
        "extractions",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("paper_id", sa.String(length=26), nullable=False),
        sa.Column("source_file_id", sa.String(length=26), nullable=False),
        sa.Column("engine", sa.String(length=16), nullable=False),
        sa.Column("table_engine", sa.String(length=32), nullable=True),
        sa.Column("engine_version", sa.String(length=64), nullable=True),
        sa.Column("pages", sa.Integer(), nullable=True),
        sa.Column("text_file_id", sa.String(length=26), nullable=True),
        sa.Column("layout_file_id", sa.String(length=26), nullable=True),
        sa.Column("assets", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "engine IN ('mineru', 'pymupdf', 'pdfplumber', 'grobid', 'ocr')",
            name="ck_extractions_engine",
        ),
        sa.CheckConstraint("status IN ('running', 'ok', 'failed')", name="ck_extractions_status"),
        sa.ForeignKeyConstraint(["layout_file_id"], ["files.file_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_file_id"], ["files.file_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["text_file_id"], ["files.file_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("extractions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_extractions_paper_id"), ["paper_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_extractions_status"), ["status"], unique=False)

    op.create_table(
        "failures",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("module", sa.String(length=64), nullable=False),
        sa.Column("ref_id", sa.String(length=26), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("failures", schema=None) as batch_op:
        batch_op.create_index("ix_failures_module_ref", ["module", "ref_id"], unique=False)
        batch_op.create_index(
            "ix_failures_resolved_next_retry", ["resolved_at", "next_retry_at"], unique=False
        )

    op.create_table(
        "files",
        sa.Column("file_id", sa.String(length=26), nullable=False),
        sa.Column("paper_id", sa.String(length=26), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("extraction_id", sa.String(length=26), nullable=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("bytes", sa.BigInteger(), nullable=True),
        sa.Column("stored_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "role IN ('pdf', 'supplement', 'dataset', 'code', 'text', 'layout', 'figure', 'table')",
            name="ck_files_role",
        ),
        sa.ForeignKeyConstraint(["extraction_id"], ["extractions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("file_id"),
        sa.UniqueConstraint("path"),
    )
    with op.batch_alter_table("files", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_files_extraction_id"), ["extraction_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_files_paper_id"), ["paper_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_files_sha256"), ["sha256"], unique=False)

    op.create_table(
        "index_builds",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("target", sa.String(length=16), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("collection", sa.String(length=64), nullable=False),
        sa.Column("embed_model", sa.String(length=128), nullable=False),
        sa.Column("embed_version", sa.String(length=64), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.Column("docs", sa.Integer(), nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "scope IN ('full', 'incremental', 'paper')", name="ck_index_builds_scope"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("index_builds", schema=None) as batch_op:
        batch_op.create_index(
            "ix_index_builds_target_ok_finished", ["target", "ok", "finished_at"], unique=False
        )
        batch_op.create_index(
            "uq_index_builds_current",
            ["target"],
            unique=True,
            sqlite_where=sa.text("is_current = 1"),
        )

    op.create_table(
        "papers",
        sa.Column("paper_id", sa.String(length=26), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("pmid", sa.String(length=64), nullable=True),
        sa.Column("arxiv_id", sa.String(length=64), nullable=True),
        sa.Column("journal", sa.Text(), nullable=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=True),
        sa.Column("stage", sa.String(length=16), nullable=False),
        sa.Column("parent_id", sa.String(length=26), nullable=True),
        sa.Column("retracted_at", sa.Text(), nullable=True),
        sa.Column("added_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('paper', 'preprint', 'patent', 'dataset')", name="ck_papers_kind"
        ),
        sa.CheckConstraint(
            "stage IN ('identified', 'archived', 'extracted', 'carded', 'checked', 'reviewed', 'indexed')",
            name="ck_papers_stage",
        ),
        sa.ForeignKeyConstraint(["parent_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("paper_id"),
        sa.UniqueConstraint("arxiv_id"),
        sa.UniqueConstraint("doi"),
        sa.UniqueConstraint("pmid"),
        sa.UniqueConstraint("slug"),
    )
    with op.batch_alter_table("papers", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_papers_parent_id"), ["parent_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_papers_stage"), ["stage"], unique=False)
        batch_op.create_index(batch_op.f("ix_papers_title_key"), ["title_key"], unique=False)
        batch_op.create_index(batch_op.f("ix_papers_year"), ["year"], unique=False)

    op.create_table(
        "projects",
        sa.Column("project_id", sa.String(length=26), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("project_id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "cards",
        sa.Column("card_id", sa.String(length=26), nullable=False),
        sa.Column("paper_id", sa.String(length=26), nullable=False),
        sa.Column("source_extraction_id", sa.String(length=26), nullable=False),
        sa.Column("lang", sa.String(length=8), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("tldr", sa.Text(), nullable=True),
        sa.Column("body_json", sa.JSON(), nullable=True),
        sa.Column("source_hash", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("lang IN ('en', 'zh')", name="ck_cards_lang"),
        sa.CheckConstraint(
            "status IN ('generating', 'ok', 'failed', 'superseded')", name="ck_cards_status"
        ),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_extraction_id"], ["extractions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("card_id"),
        sa.UniqueConstraint("paper_id", "lang", "version", name="uq_cards_paper_lang_version"),
    )
    with op.batch_alter_table("cards", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_cards_paper_id"), ["paper_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_cards_status"), ["status"], unique=False)

    op.create_table(
        "chat_log",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("session_id", sa.String(length=26), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("retrieval", sa.JSON(), nullable=True),
        sa.Column("index_build_id", sa.String(length=26), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["index_build_id"], ["index_builds.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("chat_log", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_chat_log_at"), ["at"], unique=False)
        batch_op.create_index(batch_op.f("ix_chat_log_session_id"), ["session_id"], unique=False)

    op.create_table(
        "intake",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("input_value", sa.Text(), nullable=False),
        sa.Column("at", sa.Text(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=True),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("doi_status", sa.String(length=16), nullable=False),
        sa.Column("doi_source", sa.String(length=32), nullable=True),
        sa.Column("raw_metadata_crossref", sa.Text(), nullable=True),
        sa.Column("raw_metadata_pubmed", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("metadata_status", sa.String(length=16), nullable=True),
        sa.Column("metadata_conflict", sa.JSON(), nullable=True),
        sa.Column("decision", sa.String(length=24), nullable=True),
        sa.Column("dedup_by", sa.String(length=16), nullable=True),
        sa.Column("paper_id", sa.String(length=26), nullable=True),
        sa.CheckConstraint(
            "channel IN ('by_doi', 'by_link', 'by_file', 'by_subscription')",
            name="ck_intake_channel",
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('create_paper', 'create_version', 'attach_file', 'duplicate', 'needs_review', 'incomplete_metadata', 'failed')",
            name="ck_intake_decision",
        ),
        sa.CheckConstraint(
            "dedup_by IS NULL OR dedup_by IN ('by_file_hash', 'by_doi', 'by_pmid', 'by_arxiv_id', 'by_title')",
            name="ck_intake_dedup_by",
        ),
        sa.CheckConstraint(
            "doi_source IS NULL OR doi_source IN ('from_input', 'from_link', 'from_pdf_metadata', 'from_pdf_text', 'from_arxiv_id', 'from_crossref')",
            name="ck_intake_doi_source",
        ),
        sa.CheckConstraint(
            "doi_status IN ('pending', 'found', 'not_found', 'failed')", name="ck_intake_doi_status"
        ),
        sa.CheckConstraint(
            "metadata_status IS NULL OR metadata_status IN ('ok', 'incomplete', 'conflict', 'failed')",
            name="ck_intake_metadata_status",
        ),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("intake", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_intake_doi"), ["doi"], unique=False)
        batch_op.create_index(batch_op.f("ix_intake_file_sha256"), ["file_sha256"], unique=False)

    op.create_table(
        "project_papers",
        sa.Column("project_id", sa.String(length=26), nullable=False),
        sa.Column("paper_id", sa.String(length=26), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("added_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "role IN ('core', 'reference', 'to_read')", name="ck_project_papers_role"
        ),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("project_id", "paper_id"),
        sa.UniqueConstraint("project_id", "paper_id", name="uq_project_papers_project_paper"),
    )
    with op.batch_alter_table("project_papers", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_project_papers_paper_id"), ["paper_id"], unique=False)

    op.create_table(
        "subscriptions",
        sa.Column("sub_id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("project_id", sa.String(length=26), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("cursor", sa.Text(), nullable=True),
        sa.Column("last_ok_at", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("kind IN ('author', 'topic', 'journal')", name="ck_subscriptions_kind"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("sub_id"),
    )
    with op.batch_alter_table("subscriptions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_subscriptions_active"), ["active"], unique=False)

    op.create_table(
        "anchors",
        sa.Column("anchor_id", sa.String(length=26), nullable=False),
        sa.Column("card_id", sa.String(length=26), nullable=False),
        sa.Column("block_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(length=64), nullable=True),
        sa.Column("source_file_id", sa.String(length=26), nullable=False),
        sa.Column("source_page", sa.Integer(), nullable=False),
        sa.Column("source_rect", sa.JSON(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.CheckConstraint("kind IN ('text', 'number')", name="ck_anchors_kind"),
        sa.CheckConstraint(
            "state IN ('extracted', 'verified', 'disputed')", name="ck_anchors_state"
        ),
        sa.ForeignKeyConstraint(["card_id"], ["cards.card_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_file_id"], ["files.file_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("anchor_id"),
    )
    with op.batch_alter_table("anchors", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_anchors_block_id"), ["block_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_anchors_card_id"), ["card_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_anchors_kind"), ["kind"], unique=False)

    op.create_table(
        "card_chunks",
        sa.Column("chunk_id", sa.String(length=26), nullable=False),
        sa.Column("card_id", sa.String(length=26), nullable=False),
        sa.Column("block_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["card_id"], ["cards.card_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("chunk_id"),
        sa.UniqueConstraint("card_id", "seq", name="uq_card_chunks_card_seq"),
    )
    with op.batch_alter_table("card_chunks", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_card_chunks_card_id"), ["card_id"], unique=False)

    op.create_table(
        "card_vectors",
        sa.Column("vector_id", sa.String(length=26), nullable=False),
        sa.Column("chunk_id", sa.String(length=26), nullable=False),
        sa.Column("index_build_id", sa.String(length=26), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("vec_ref", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["chunk_id"], ["card_chunks.chunk_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["index_build_id"], ["index_builds.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("vector_id"),
        sa.UniqueConstraint("chunk_id", "index_build_id", name="uq_card_vectors_chunk_build"),
    )
    with op.batch_alter_table("card_vectors", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_card_vectors_index_build_id"), ["index_build_id"], unique=False
        )

    op.create_table(
        "checks",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("anchor_id", sa.String(length=26), nullable=False),
        sa.Column("card_text", sa.Text(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("at", sa.Text(), nullable=False),
        sa.CheckConstraint("source IN ('llm', 'human')", name="ck_checks_source"),
        sa.CheckConstraint("verdict IN ('pass', 'fail', 'uncertain')", name="ck_checks_verdict"),
        sa.ForeignKeyConstraint(["anchor_id"], ["anchors.anchor_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("checks", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_checks_anchor_id"), ["anchor_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_checks_verdict"), ["verdict"], unique=False)

    op.create_table(
        "reviews",
        sa.Column("review_id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("paper_id", sa.String(length=26), nullable=False),
        sa.Column("card_id", sa.String(length=26), nullable=False),
        sa.Column("check_id", sa.String(length=26), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reviewer", sa.Text(), nullable=True),
        sa.Column("opened_at", sa.Text(), nullable=False),
        sa.Column("closed_at", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.CheckConstraint("kind IN ('card', 'version')", name="ck_reviews_kind"),
        sa.CheckConstraint(
            "status IN ('pending', 'in_review', 'approved', 'rejected')", name="ck_reviews_status"
        ),
        sa.ForeignKeyConstraint(["card_id"], ["cards.card_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["check_id"], ["checks.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.paper_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("review_id"),
    )
    with op.batch_alter_table("reviews", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_reviews_card_id"), ["card_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_reviews_status"), ["status"], unique=False)

    # 自动生成部分结束。


def downgrade() -> None:
    """回滚：按依赖逆序删除全部表和索引。"""
    # 以下由 Alembic 自动生成，已对照数据设计核对。
    with op.batch_alter_table("reviews", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_reviews_status"))
        batch_op.drop_index(batch_op.f("ix_reviews_card_id"))

    op.drop_table("reviews")
    with op.batch_alter_table("checks", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_checks_verdict"))
        batch_op.drop_index(batch_op.f("ix_checks_anchor_id"))

    op.drop_table("checks")
    with op.batch_alter_table("card_vectors", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_card_vectors_index_build_id"))

    op.drop_table("card_vectors")
    with op.batch_alter_table("card_chunks", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_card_chunks_card_id"))

    op.drop_table("card_chunks")
    with op.batch_alter_table("anchors", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_anchors_kind"))
        batch_op.drop_index(batch_op.f("ix_anchors_card_id"))
        batch_op.drop_index(batch_op.f("ix_anchors_block_id"))

    op.drop_table("anchors")
    with op.batch_alter_table("subscriptions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_subscriptions_active"))

    op.drop_table("subscriptions")
    with op.batch_alter_table("project_papers", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_project_papers_paper_id"))

    op.drop_table("project_papers")
    with op.batch_alter_table("intake", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_intake_file_sha256"))
        batch_op.drop_index(batch_op.f("ix_intake_doi"))

    op.drop_table("intake")
    with op.batch_alter_table("chat_log", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_chat_log_session_id"))
        batch_op.drop_index(batch_op.f("ix_chat_log_at"))

    op.drop_table("chat_log")
    with op.batch_alter_table("cards", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_cards_status"))
        batch_op.drop_index(batch_op.f("ix_cards_paper_id"))

    op.drop_table("cards")
    op.drop_table("projects")
    with op.batch_alter_table("papers", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_papers_year"))
        batch_op.drop_index(batch_op.f("ix_papers_title_key"))
        batch_op.drop_index(batch_op.f("ix_papers_stage"))
        batch_op.drop_index(batch_op.f("ix_papers_parent_id"))

    op.drop_table("papers")
    with op.batch_alter_table("index_builds", schema=None) as batch_op:
        batch_op.drop_index("uq_index_builds_current", sqlite_where=sa.text("is_current = 1"))
        batch_op.drop_index("ix_index_builds_target_ok_finished")

    op.drop_table("index_builds")
    with op.batch_alter_table("files", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_files_sha256"))
        batch_op.drop_index(batch_op.f("ix_files_paper_id"))
        batch_op.drop_index(batch_op.f("ix_files_extraction_id"))

    op.drop_table("files")
    with op.batch_alter_table("failures", schema=None) as batch_op:
        batch_op.drop_index("ix_failures_resolved_next_retry")
        batch_op.drop_index("ix_failures_module_ref")

    op.drop_table("failures")
    with op.batch_alter_table("extractions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_extractions_status"))
        batch_op.drop_index(batch_op.f("ix_extractions_paper_id"))

    op.drop_table("extractions")
    with op.batch_alter_table("backups", schema=None) as batch_op:
        batch_op.drop_index("ix_backups_kind_ok_finished")

    op.drop_table("backups")
    # ### end Alembic commands ###
