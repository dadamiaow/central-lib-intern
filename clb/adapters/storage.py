"""文件存储底层工具：哈希、原子写入、安全文件名、安全解压。

这里只做磁盘操作，不碰数据库，也不决定业务状态。
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from clb.core.errors import file_too_large, invalid_argument

CHUNK_SIZE = 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
MAX_ZIP_TOTAL_BYTES = 1024 * 1024 * 1024


@dataclass(frozen=True)
class StagedTemp:
    """上传流写入临时文件后的结果。"""

    path: Path
    sha256: str
    bytes: int


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """流式计算文件 SHA-256，避免把大文件整体读入内存。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_new_target(target: Path) -> None:
    if target.exists():
        raise FileExistsError(f"target already exists: {target}")


def write_new_file_atomic(target: Path, data: bytes) -> tuple[str, int]:
    """原子写入新文件，返回 ``(sha256, bytes)``；目标已存在时拒绝覆盖。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    _ensure_new_target(target)
    descriptor, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp-", suffix=".part")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        digest = sha256_bytes(data)
        os.replace(tmp_path, target)
        return digest, len(data)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def copy_file_atomic_new(
    source: Path,
    target: Path,
    *,
    expected_sha256: str | None = None,
) -> tuple[str, int]:
    """把源文件复制到新路径：临时文件写完并 fsync 后再 rename，不覆盖已有目标。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    _ensure_new_target(target)
    descriptor, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp-", suffix=".part")
    tmp_path = Path(tmp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        with source.open("rb") as src, os.fdopen(descriptor, "wb") as dst:
            while chunk := src.read(CHUNK_SIZE):
                dst.write(chunk)
                digest.update(chunk)
                total += len(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        value = digest.hexdigest()
        if expected_sha256 is not None and value != expected_sha256:
            raise ValueError("source file hash does not match expected sha256")
        os.replace(tmp_path, target)
        return value, total
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_stream_to_temp(
    stream: BinaryIO,
    directory: Path,
    *,
    max_bytes: int,
) -> StagedTemp:
    """把上传流写到目录内的临时文件并同时计算 sha256；超限或空文件直接报错。"""
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, tmp_name = tempfile.mkstemp(dir=directory, prefix=".upload-", suffix=".part")
    tmp_path = Path(tmp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        with os.fdopen(descriptor, "wb") as handle:
            while True:
                chunk = stream.read(CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise file_too_large(
                        f"file exceeds upload limit of {max_bytes} bytes",
                        details={"max_bytes": max_bytes},
                    )
                handle.write(chunk)
                digest.update(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if total == 0:
            raise invalid_argument("file is empty")
        return StagedTemp(path=tmp_path, sha256=digest.hexdigest(), bytes=total)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def finalize_temp_file(tmp_path: Path, target: Path) -> None:
    """把已写完的临时文件 rename 到最终路径，不覆盖已有目标。"""
    _ensure_new_target(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp_path, target)


def sanitize_upload_filename(filename: str | None) -> str:
    """校验客户端文件名并转成磁盘安全名（小写字母、数字、``-``、``.``）。

    拒绝路径分隔符、``..`` 与控制字符，符合工程规范“拒绝客户端传入路径”。
    """
    if filename is None:
        raise invalid_argument("file name is required")
    raw = filename.strip()
    if (
        not raw
        or raw in {".", ".."}
        or "/" in raw
        or "\\" in raw
        or ".." in raw
        or any(ord(char) < 32 for char in raw)
    ):
        raise invalid_argument("invalid file name")
    suffix = Path(raw).suffix.lower()
    stem = raw[: -len(suffix)] if suffix else raw
    safe_stem = re.sub(r"[^a-z0-9._-]+", "_", stem.lower()).strip("._-")[:80]
    if not safe_stem:
        safe_stem = "file"
    if suffix and not re.fullmatch(r"\.[a-z0-9]+", suffix):
        raise invalid_argument("invalid file name")
    return f"{safe_stem}{suffix}"


def extract_zip_safely(zip_bytes: bytes, destination: Path) -> None:
    """把 zip 解到指定目录，阻止路径穿越、超大条目与条目数量爆炸。"""
    destination.mkdir(parents=True, exist_ok=True)
    base = destination.resolve()
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("invalid zip archive") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError("zip archive has too many entries")
        total = 0
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if not parts or name.startswith("/") or ".." in parts or ":" in name:
                raise ValueError(f"unsafe zip entry: {info.filename!r}")
            target = (base / name).resolve()
            if not target.is_relative_to(base):
                raise ValueError(f"unsafe zip entry: {info.filename!r}")
            total += info.file_size
            if total > MAX_ZIP_TOTAL_BYTES:
                raise ValueError("zip archive exceeds uncompressed size limit")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK_SIZE)
