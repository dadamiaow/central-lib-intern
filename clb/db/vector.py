"""sqlite-vec 向量库访问层。

向量库是独立 SQLite 文件 ``<vector_root>/vectors.sqlite``；每次索引构建创建
独立的 ``vec0`` 虚拟表（集合名如 ``cards_<build_id>``），集合的 rowid 与主库
``card_vectors.vec_ref`` 一一对应。本模块只做连接、扩展加载与集合读写，
不决定业务状态。
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Self

import sqlite_vec  # type: ignore[import-untyped]

from clb.config import Settings

VECTOR_DB_FILENAME = "vectors.sqlite"
_COLLECTION_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


class VectorStoreError(RuntimeError):
    """向量库不可用、集合名非法或集合操作失败。"""


class IndexNotAvailableError(VectorStoreError):
    """没有可用的当前向量集合（检索侧使用）。"""


def vector_db_path(settings: Settings) -> Path:
    return settings.storage.vector_root / VECTOR_DB_FILENAME


def validate_collection_name(collection: str) -> str:
    if not _COLLECTION_NAME_RE.fullmatch(collection):
        raise VectorStoreError(f"invalid vector collection name: {collection!r}")
    return collection


def _load_sqlite_vec(connection: sqlite3.Connection) -> None:
    try:
        connection.enable_load_extension(True)
        try:
            sqlite_vec.load(connection)
        finally:
            connection.enable_load_extension(False)
        row = connection.execute("SELECT vec_version()").fetchone()
    except (sqlite3.Error, OSError, AttributeError) as exc:
        raise VectorStoreError(f"failed to load sqlite-vec extension: {exc}") from exc
    if row is None or not row[0]:
        raise VectorStoreError("sqlite-vec extension did not report a version")


def verify_vector_store(settings: Settings) -> None:
    """启动自检：创建/打开向量库并验证 sqlite-vec 扩展可用。"""
    path = vector_db_path(settings)
    with VectorStore(path):
        pass


class VectorStore:
    """一个向量库连接的上下文管理器。"""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._connection: sqlite3.Connection | None = None

    @property
    def path(self) -> Path:
        return self._path

    @property
    def connection(self) -> sqlite3.Connection:
        if self._connection is None:
            raise VectorStoreError("vector store is not open")
        return self._connection

    def open(self) -> Self:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(str(self._path), timeout=5.0)
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA journal_mode=WAL")
            _load_sqlite_vec(connection)
        except VectorStoreError:
            if connection is not None:
                connection.close()
            raise
        except (sqlite3.Error, OSError) as exc:
            if connection is not None:
                connection.close()
            raise VectorStoreError(f"failed to open vector store: {exc}") from exc
        self._connection = connection
        return self

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.close()

    def collection_exists(self, collection: str) -> bool:
        name = validate_collection_name(collection)
        row = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
            (name,),
        ).fetchone()
        return row is not None

    def list_collections(self) -> list[str]:
        rows = self.connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name LIKE 'cards_%' "
            "AND UPPER(COALESCE(sql, '')) LIKE 'CREATE VIRTUAL TABLE%' "
            "ORDER BY name"
        ).fetchall()
        return [str(row[0]) for row in rows]

    def create_collection(self, collection: str, dim: int) -> None:
        name = validate_collection_name(collection)
        if dim <= 0:
            raise VectorStoreError("embedding dimension must be positive")
        if self.collection_exists(name):
            raise VectorStoreError(f"vector collection already exists: {name}")
        try:
            with self.connection:
                self.connection.execute(
                    f'CREATE VIRTUAL TABLE "{name}" USING vec0(embedding float[{dim}])'
                )
        except sqlite3.Error as exc:
            raise VectorStoreError(f"failed to create vector collection {name}: {exc}") from exc

    def drop_collection(self, collection: str) -> None:
        name = validate_collection_name(collection)
        try:
            with self.connection:
                self.connection.execute(f'DROP TABLE IF EXISTS "{name}"')
        except sqlite3.Error as exc:
            raise VectorStoreError(f"failed to drop vector collection {name}: {exc}") from exc

    def count_vectors(self, collection: str) -> int:
        name = validate_collection_name(collection)
        if not self.collection_exists(name):
            raise VectorStoreError(f"vector collection not found: {name}")
        try:
            row = self.connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()
        except sqlite3.Error as exc:
            raise VectorStoreError(f"failed to count vectors in {name}: {exc}") from exc
        return int(row[0]) if row is not None else 0

    def insert_vectors(
        self,
        collection: str,
        vectors: Sequence[Sequence[float]],
    ) -> list[int]:
        """向新建集合写入向量，返回与输入顺序一致的 rowid 列表。"""
        name = validate_collection_name(collection)
        if not self.collection_exists(name):
            raise VectorStoreError(f"vector collection not found: {name}")
        if not vectors:
            return []
        if self.count_vectors(name) != 0:
            raise VectorStoreError(f"vector collection is not empty: {name}")
        rowids = list(range(1, len(vectors) + 1))
        try:
            with self.connection:
                for rowid, vector in zip(rowids, vectors, strict=True):
                    self.connection.execute(
                        f'INSERT INTO "{name}"(rowid, embedding) VALUES (?, ?)',
                        (rowid, sqlite_vec.serialize_float32(list(vector))),
                    )
        except sqlite3.Error as exc:
            raise VectorStoreError(f"failed to insert vectors into {name}: {exc}") from exc
        return rowids

    def knn(
        self,
        collection: str,
        query_vector: Sequence[float],
        *,
        k: int,
        candidate_rowids: Sequence[int] | None = None,
    ) -> list[tuple[int, float]]:
        """在当前构建的集合中做 KNN，返回 ``(rowid, L2 distance)`` 按距离升序。

        ``candidate_rowids`` 非空时只在这些 rowid 内近邻（先过滤再排序）；
        传入空集合时直接返回空列表，不访问向量表。
        """
        name = validate_collection_name(collection)
        if k <= 0:
            return []
        if candidate_rowids is not None and len(candidate_rowids) == 0:
            return []
        if not self.collection_exists(name):
            raise VectorStoreError(f"vector collection not found: {name}")
        try:
            query_blob = sqlite_vec.serialize_float32([float(value) for value in query_vector])
        except (TypeError, ValueError, OverflowError) as exc:
            raise VectorStoreError(f"invalid query vector: {exc}") from exc

        connection = self.connection
        try:
            if candidate_rowids is None:
                rows = connection.execute(
                    f'SELECT rowid, distance FROM "{name}" '
                    "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                    (query_blob, k),
                ).fetchall()
            else:
                connection.execute(
                    "CREATE TEMP TABLE IF NOT EXISTS clb_candidate_rowids "
                    "(rowid INTEGER PRIMARY KEY)"
                )
                connection.execute("DELETE FROM temp.clb_candidate_rowids")
                connection.executemany(
                    "INSERT OR IGNORE INTO temp.clb_candidate_rowids(rowid) VALUES (?)",
                    [(int(rowid),) for rowid in candidate_rowids],
                )
                rows = connection.execute(
                    f'SELECT rowid, distance FROM "{name}" '
                    "WHERE embedding MATCH ? AND k = ? "
                    "AND rowid IN (SELECT rowid FROM temp.clb_candidate_rowids) "
                    "ORDER BY distance",
                    (query_blob, k),
                ).fetchall()
        except sqlite3.Error as exc:
            raise VectorStoreError(f"vector query failed on {name}: {exc}") from exc
        finally:
            if candidate_rowids is not None:
                try:
                    connection.execute("DROP TABLE IF EXISTS temp.clb_candidate_rowids")
                except sqlite3.Error:
                    pass
        return [(int(row[0]), float(row[1])) for row in rows]
