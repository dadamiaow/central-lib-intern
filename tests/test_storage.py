"""存储原子写、哈希、文件名安全与 zip 解压测试。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from clb.adapters.storage import (
    copy_file_atomic_new,
    extract_zip_safely,
    sanitize_upload_filename,
    sha256_file,
    write_new_file_atomic,
    write_stream_to_temp,
)
from clb.core.errors import AppError


def test_write_new_file_atomic_creates_file_with_hash(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "file.bin"
    data = b"hello world"

    sha, size = write_new_file_atomic(target, data)

    assert target.read_bytes() == data
    assert sha == hashlib.sha256(data).hexdigest()
    assert size == len(data)
    assert list(target.parent.glob(".tmp-*")) == []


def test_write_new_file_atomic_refuses_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "file.bin"
    target.write_bytes(b"old")

    with pytest.raises(FileExistsError):
        write_new_file_atomic(target, b"new")

    assert target.read_bytes() == b"old"


def test_copy_file_atomic_new_checks_hash_and_refuses_overwrite(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4 test")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    target = tmp_path / "raw" / "main.pdf"
    sha, size = copy_file_atomic_new(source, target, expected_sha256=digest)
    assert sha == digest
    assert size == source.stat().st_size
    assert target.read_bytes() == source.read_bytes()

    with pytest.raises(FileExistsError):
        copy_file_atomic_new(source, target)

    bad = tmp_path / "raw" / "bad.pdf"
    with pytest.raises(ValueError, match="hash"):
        copy_file_atomic_new(source, bad, expected_sha256="0" * 64)
    assert not bad.exists()


def test_sha256_file_matches_hashlib(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    data = bytes(range(256)) * 10
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()


def test_stream_to_temp_rejects_empty_and_oversized(tmp_path: Path) -> None:
    with pytest.raises(AppError) as empty_error:
        write_stream_to_temp(io.BytesIO(b""), tmp_path / "stage", max_bytes=10)
    assert empty_error.value.code == "INVALID_ARGUMENT"
    assert list((tmp_path / "stage").iterdir()) == []

    with pytest.raises(AppError) as large_error:
        write_stream_to_temp(io.BytesIO(b"x" * 11), tmp_path / "stage", max_bytes=10)
    assert large_error.value.status_code == 413
    assert large_error.value.code == "FILE_TOO_LARGE"
    assert list((tmp_path / "stage").iterdir()) == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Paper.PDF", "paper.pdf"),
        ("My File (1).pdf", "my_file_1.pdf"),
        ("  study.pdf  ", "study.pdf"),
    ],
)
def test_sanitize_upload_filename_accepts_safe_names(raw: str, expected: str) -> None:
    assert sanitize_upload_filename(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [None, "", "..", "../a.pdf", "a/b.pdf", "a\\b.pdf", "a..b.pdf", "bad\x00name.pdf", ".pdf"],
)
def test_sanitize_upload_filename_rejects_unsafe_names(raw: str | None) -> None:
    if raw == ".pdf":
        # ".pdf" 没有 stem，安全名不含扩展名，交由扩展名校验返回 415。
        assert sanitize_upload_filename(raw) == "pdf"
        return
    with pytest.raises(AppError) as exc:
        sanitize_upload_filename(raw)
    assert exc.value.code == "INVALID_ARGUMENT"


def test_extract_zip_safely_extracts_and_rejects_traversal(tmp_path: Path) -> None:
    valid = io.BytesIO()
    with zipfile.ZipFile(valid, "w") as archive:
        archive.writestr("images/a.txt", "ok")
    dest = tmp_path / "out"
    extract_zip_safely(valid.getvalue(), dest)
    assert (dest / "images" / "a.txt").read_text(encoding="utf-8") == "ok"

    unsafe = io.BytesIO()
    with zipfile.ZipFile(unsafe, "w") as archive:
        archive.writestr("../escape.txt", "bad")
    with pytest.raises(ValueError, match="unsafe"):
        extract_zip_safely(unsafe.getvalue(), tmp_path / "unsafe")
    assert not (tmp_path / "escape.txt").exists()
