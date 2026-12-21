"""sqlite-vec 向量库封装测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from clb.config import Settings
from clb.db.vector import (
    VectorStore,
    VectorStoreError,
    vector_db_path,
    verify_vector_store,
)


def test_vector_store_creates_collections_and_maps_rowids(tmp_path: Path) -> None:
    db_path = tmp_path / "vector" / "vectors.sqlite"
    with VectorStore(db_path) as store:
        assert store.collection_exists("cards_01JBUILD000000000000000001") is False
        store.create_collection("cards_01JBUILD000000000000000001", 3)
        store.create_collection("cards_01JBUILD000000000000000002", 3)
        assert store.collection_exists("cards_01JBUILD000000000000000001") is True
        assert sorted(store.list_collections()) == [
            "cards_01JBUILD000000000000000001",
            "cards_01JBUILD000000000000000002",
        ]

        rowids = store.insert_vectors(
            "cards_01JBUILD000000000000000001",
            [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        )
        assert rowids == [1, 2]
        assert store.count_vectors("cards_01JBUILD000000000000000001") == 2
        assert store.count_vectors("cards_01JBUILD000000000000000002") == 0

        rows = store.connection.execute(
            'SELECT rowid FROM "cards_01JBUILD000000000000000001" ORDER BY rowid'
        ).fetchall()
        assert [row[0] for row in rows] == [1, 2]

    with VectorStore(db_path) as reopened:
        assert reopened.count_vectors("cards_01JBUILD000000000000000001") == 2
        reopened.drop_collection("cards_01JBUILD000000000000000001")
        assert reopened.collection_exists("cards_01JBUILD000000000000000001") is False
        assert reopened.collection_exists("cards_01JBUILD000000000000000002") is True


def test_vector_store_rejects_invalid_collection_operations(tmp_path: Path) -> None:
    with VectorStore(tmp_path / "vectors.sqlite") as store:
        with pytest.raises(VectorStoreError, match="invalid vector collection name"):
            store.create_collection("cards_bad-name; DROP TABLE x", 3)
        with pytest.raises(VectorStoreError, match="invalid vector collection name"):
            store.collection_exists("bad name")
        with pytest.raises(VectorStoreError, match="dimension must be positive"):
            store.create_collection("cards_ok", 0)

        store.create_collection("cards_ok", 3)
        with pytest.raises(VectorStoreError, match="already exists"):
            store.create_collection("cards_ok", 3)
        with pytest.raises(VectorStoreError, match="not found"):
            store.insert_vectors("cards_missing", [[1.0, 0.0, 0.0]])
        store.insert_vectors("cards_ok", [[0.1, 0.2, 0.3]])
        with pytest.raises(VectorStoreError, match="not empty"):
            store.insert_vectors("cards_ok", [[0.1, 0.2, 0.3]])


def test_vector_store_rejects_bad_dimension_on_insert(tmp_path: Path) -> None:
    with VectorStore(tmp_path / "vectors.sqlite") as store:
        store.create_collection("cards_ok", 3)
        with pytest.raises(VectorStoreError):
            store.insert_vectors("cards_ok", [[0.1, 0.2]])


def test_verify_vector_store_creates_database_and_extension(settings: Settings) -> None:
    path = vector_db_path(settings)
    assert path.exists() is False

    verify_vector_store(settings)

    assert path.is_file()
    with VectorStore(path) as store:
        version = store.connection.execute("SELECT vec_version()").fetchone()
    assert version is not None and str(version[0]).startswith("v")


def test_vector_store_knn_orders_and_filters_candidates(tmp_path: Path) -> None:
    with VectorStore(tmp_path / "vectors.sqlite") as store:
        store.create_collection("cards_knn", 3)
        store.insert_vectors(
            "cards_knn",
            [
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.5, 0.5, 0.7071],
                [0.8, 0.6, 0.0],
            ],
        )

        neighbors = store.knn("cards_knn", [1.0, 0.0, 0.0], k=3)
        assert [rowid for rowid, _distance in neighbors] == [1, 4, 3]
        assert neighbors[0][1] == pytest.approx(0.0, abs=1e-6)
        assert neighbors[1][1] == pytest.approx(0.6324555, abs=1e-4)

        filtered = store.knn(
            "cards_knn",
            [1.0, 0.0, 0.0],
            k=3,
            candidate_rowids=[2, 3],
        )
        assert {rowid for rowid, _distance in filtered} == {2, 3}
        assert len(filtered) == 2
        assert store.knn("cards_knn", [1.0, 0.0, 0.0], k=3, candidate_rowids=[]) == []
        with pytest.raises(VectorStoreError, match="not found"):
            store.knn("cards_missing", [1.0, 0.0, 0.0], k=1)


def test_vector_store_reports_corrupt_database(tmp_path: Path) -> None:
    path = tmp_path / "vectors.sqlite"
    path.write_bytes(b"not a sqlite database")
    with pytest.raises(VectorStoreError, match="failed to open vector store|failed to load"):
        VectorStore(path).open()
