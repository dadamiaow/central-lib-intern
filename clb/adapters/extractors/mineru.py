"""MinerU 精准解析 API v4 适配器与结果归一化。

调用流程（本地文件）：申请上传链接 → PUT 上传 → 轮询结果 → 下载并解压 zip。
适配器只做一次尝试并抛异常，超时/重试/失败记录交给上层领域流程。
归一化规则见 docs/04-计划/mvp.md §4.1 与 docs/02-设计/data-design.md。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import time
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

from clb.adapters.extractors.base import ExtractedAsset, ExtractResult
from clb.config import ExtractionSettings, Settings

MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_JSON_BYTES = 512 * 1024 * 1024
MAX_ASSET_BYTES = 128 * 1024 * 1024


class MineruError(RuntimeError):
    """MinerU 调用或结果解析失败。"""


class MineruParseError(MineruError):
    """MinerU 结果 zip 缺少必要文件或结构非法。"""


def _entry_name(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).name


def _read_entry(archive: zipfile.ZipFile, name: str, *, max_bytes: int = MAX_JSON_BYTES) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > max_bytes:
        raise MineruParseError(f"zip entry is too large: {name}")
    with archive.open(info) as handle:
        return handle.read(max_bytes + 1)


def _pick_entry(names: list[str]) -> str:
    """优先取层级最浅、名字最短的条目。"""
    return min(names, key=lambda value: (value.count("/"), len(value), value))


def _find_markdown_entry(names: list[str]) -> str:
    candidates = [name for name in names if not name.startswith("__MACOSX/")]
    full = [name for name in candidates if _entry_name(name) == "full.md"]
    if full:
        return _pick_entry(full)
    others = [name for name in candidates if _entry_name(name).endswith(".md")]
    if others:
        return _pick_entry(others)
    raise MineruParseError("MinerU result zip does not contain full.md")


def _find_content_list_entry(names: list[str]) -> str:
    matches = [
        name
        for name in names
        if not name.startswith("__MACOSX/")
        and (
            _entry_name(name) == "content_list.json"
            or (
                _entry_name(name).endswith("_content_list.json")
                and not _entry_name(name).endswith("_content_list_v2.json")
            )
        )
    ]
    if not matches:
        raise MineruParseError("MinerU result zip does not contain *_content_list.json")
    return _pick_entry(matches)


def _find_original_layout_entry(names: list[str]) -> str:
    matches = [
        name
        for name in names
        if not name.startswith("__MACOSX/") and _entry_name(name) == "layout.json"
    ]
    if not matches:
        raise MineruParseError("MinerU result zip does not contain original layout.json")
    return _pick_entry(matches)


def _read_page_sizes(archive: zipfile.ZipFile, layout_name: str) -> dict[str, list[float]]:
    try:
        raw_layout = json.loads(_read_entry(archive, layout_name).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise MineruParseError(f"invalid original layout.json: {exc}") from exc
    if not isinstance(raw_layout, dict) or not isinstance(raw_layout.get("pdf_info"), list):
        raise MineruParseError("original layout.json missing pdf_info")

    page_sizes: dict[str, list[float]] = {}
    for index, page in enumerate(raw_layout["pdf_info"]):
        if not isinstance(page, dict):
            raise MineruParseError("invalid pdf_info entry in original layout.json")
        page_idx = page.get("page_idx", index)
        size = page.get("page_size")
        if (
            not isinstance(page_idx, int)
            or not isinstance(size, list)
            or len(size) != 2
            or not all(isinstance(value, (int, float)) and value > 0 for value in size)
        ):
            raise MineruParseError("invalid page_size in original layout.json")
        page_sizes[str(page_idx)] = [float(size[0]), float(size[1])]
    if not page_sizes:
        raise MineruParseError("original layout.json has no pages")
    return page_sizes


TITLE_MAX_CHARS = 160
_TITLE_BAD_ENDINGS = (".", "。", ";", "；", "!", "！", "?", "？", "…")
_TITLE_TRAILING_CLOSERS = "\"'”’)]}）】」』"
_SUP_TAG_RE = re.compile(r"<sup\b[^>]*>.*?</sup>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ASSET_KINDS = {"image": "figure", "chart": "figure", "table": "table"}
_ASSET_CAPTION_FIELDS = {
    "image": "image_caption",
    "chart": "chart_caption",
    "table": "table_caption",
}
_SAFE_SUFFIX_RE = re.compile(r"\.[a-z0-9]+")


def _looks_like_heading(text: str) -> bool:
    """保守判断 MinerU 标记了 text_level 的块是否真的像标题。

    text_level 只是解析器启发式，正文段落也可能被误标；过长或以句末标点
    结尾的块附加 type_warning 诊断，但保留原始 type，避免影响 metadata
    的标题提取。原始 content_list 仍保存在结果 zip 中可回溯。
    """
    stripped = " ".join(text.split())
    if not stripped or len(stripped) > TITLE_MAX_CHARS:
        return False
    visible = _HTML_TAG_RE.sub("", _SUP_TAG_RE.sub("", stripped)).strip()
    while visible and visible[-1] in _TITLE_TRAILING_CLOSERS:
        visible = visible[:-1].rstrip()
    if not visible:
        return False
    return not visible.endswith(_TITLE_BAD_ENDINGS)


def normalize_content_list(
    content_list: list[Any],
    page_sizes: dict[str, list[float]],
    content_list_name: str,
) -> list[dict[str, Any]]:
    """把 MinerU content_list 归一化为 layout.json 块列表。

    MVP 只保留 text/title 与 list；text 带 text_level 时保留 title 类型，
    但若文本过长或以句末标点结尾，附加 ``type_warning`` 作为解析器误标
    诊断（不直接失败，不改变类型）。跳过页眉页脚、页码、脚注、图片、图表
    与参考文献列表。bbox 从 0–1000 归一化坐标按页尺寸换算成 PDF 点。
    """
    blocks: list[dict[str, Any]] = []
    counters: dict[int, int] = {}

    for index, item in enumerate(content_list):
        if not isinstance(item, dict):
            continue
        raw_type = item.get("type")
        if raw_type == "text":
            text = item.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            block_type = "title" if item.get("text_level") else "text"
        elif raw_type == "list":
            sub_type = str(item.get("sub_type") or "")
            if sub_type.startswith("ref"):
                continue
            raw_items = item.get("list_items")
            if not isinstance(raw_items, list):
                continue
            lines = [value for value in raw_items if isinstance(value, str) and value.strip()]
            if not lines:
                continue
            text = "\n".join(lines)
            block_type = "list"
        else:
            continue

        page_idx = item.get("page_idx")
        bbox = item.get("bbox")
        if not isinstance(page_idx, int) or page_idx < 0:
            raise MineruParseError(f"content_list item {index} has invalid page_idx")
        page_size = page_sizes.get(str(page_idx))
        if page_size is None:
            raise MineruParseError(f"content_list item {index} page has no page_size")
        if (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(isinstance(value, (int, float)) for value in bbox)
        ):
            raise MineruParseError(f"content_list item {index} has invalid bbox")

        page = page_idx + 1
        counters[page] = counters.get(page, 0) + 1
        width, height = page_size
        bbox_pdf = [
            round(bbox[0] * width / 1000.0, 2),
            round(bbox[1] * height / 1000.0, 2),
            round(bbox[2] * width / 1000.0, 2),
            round(bbox[3] * height / 1000.0, 2),
        ]
        block: dict[str, Any] = {
            "block_id": f"p{page}-b{counters[page]}",
            "page": page,
            "type": block_type,
            "text": text,
            "bbox": bbox_pdf,
            "caption": None,
            "asset_ref": None,
            "source_ref": f"{content_list_name}#{index}",
        }
        if block_type == "title" and not _looks_like_heading(text):
            block["type_warning"] = "title_looks_like_body"
        blocks.append(block)
    return blocks


def _normalize_caption(value: Any) -> str:
    """合并 MinerU 图注/表注：字符串原样清理，列表按项拼接，缺失为空字符串。"""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                text = " ".join(item.split())
                if text:
                    parts.append(text)
        return " ".join(parts)
    return ""


def _asset_suffix(name: str) -> str:
    """从原始图片路径取安全的小写扩展名；异常扩展名退回 .bin。"""
    suffix = PurePosixPath(name).suffix.lower()
    if _SAFE_SUFFIX_RE.fullmatch(suffix):
        return suffix
    return ".bin"


def _extract_assets(
    archive: zipfile.ZipFile,
    content_list: list[Any],
    page_sizes: dict[str, list[float]],
) -> tuple[ExtractedAsset, ...]:
    """从 content_list 的 image/chart/table 项提取图表资产（保持阅读顺序）。

    image/chart 归为 figure，table 归为 table；缺 img_path 的条目跳过，
    img_path 不安全或 zip 中缺图片时按解析失败处理，避免登记悬空记录。
    """
    assets: list[ExtractedAsset] = []
    for index, item in enumerate(content_list):
        if not isinstance(item, dict):
            continue
        raw_type = item.get("type")
        if not isinstance(raw_type, str) or raw_type not in _ASSET_KINDS:
            continue
        img_path = item.get("img_path")
        if not isinstance(img_path, str) or not img_path.strip():
            continue
        name = img_path.strip().replace("\\", "/")
        parts = PurePosixPath(name).parts
        if not parts or name.startswith("/") or ".." in parts or ":" in name:
            raise MineruParseError(f"content_list item {index} has unsafe img_path")
        page_idx = item.get("page_idx")
        if not isinstance(page_idx, int) or page_idx < 0:
            raise MineruParseError(f"content_list item {index} has invalid page_idx")
        if str(page_idx) not in page_sizes:
            raise MineruParseError(f"content_list item {index} page has no page_size")
        try:
            data = _read_entry(archive, name, max_bytes=MAX_ASSET_BYTES)
        except KeyError as exc:
            raise MineruParseError(
                f"content_list item {index} asset image missing from zip: {name}"
            ) from exc
        assets.append(
            ExtractedAsset(
                kind=_ASSET_KINDS[raw_type],
                page=page_idx + 1,
                caption=_normalize_caption(item.get(_ASSET_CAPTION_FIELDS[raw_type])),
                suffix=_asset_suffix(name),
                data=data,
            )
        )
    return tuple(assets)


def _collect_metadata_text(content_list: list[Any]) -> str:
    """收集 content_list 的全部文本（含页眉页脚），仅供最小元数据提取参考。"""
    pieces: list[str] = []
    for item in content_list:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            pieces.append(text)
        list_items = item.get("list_items")
        if isinstance(list_items, list):
            pieces.extend(value for value in list_items if isinstance(value, str) and value.strip())
    return "\n".join(pieces)


def parse_mineru_zip(zip_bytes: bytes) -> ExtractResult:
    """解析 MinerU 结果 zip：full.md → main.md 文本，content_list → layout.json。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise MineruParseError("MinerU result is not a valid zip archive") from exc

    with archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        if not names:
            raise MineruParseError("MinerU result zip is empty")
        markdown_name = _find_markdown_entry(names)
        content_list_name = _find_content_list_entry(names)
        layout_name = _find_original_layout_entry(names)

        try:
            markdown = _read_entry(archive, markdown_name).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise MineruParseError("full.md is not valid UTF-8") from exc
        if not markdown.strip():
            raise MineruParseError("full.md is empty")

        try:
            content_list = json.loads(_read_entry(archive, content_list_name).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise MineruParseError(f"invalid content_list.json: {exc}") from exc
        if not isinstance(content_list, list):
            raise MineruParseError("content_list.json is not a JSON array")

        page_sizes = _read_page_sizes(archive, layout_name)
        blocks = normalize_content_list(content_list, page_sizes, content_list_name)
        if not blocks:
            raise MineruParseError("content_list.json has no usable text blocks")
        assets = _extract_assets(archive, content_list, page_sizes)

    layout: dict[str, Any] = {
        "source": "mineru",
        "coord": "pdf_points",
        "page_size": page_sizes,
        "blocks": blocks,
    }
    return ExtractResult(
        markdown=markdown,
        layout=layout,
        pages=len(page_sizes),
        raw_zip=zip_bytes,
        engine="mineru",
        metadata_text=_collect_metadata_text(content_list),
        assets=assets,
    )


class MineruClient:
    """MinerU API v4 客户端：申请上传链接、PUT、轮询、下载 zip。"""

    def __init__(
        self,
        settings: ExtractionSettings,
        *,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._sleep = sleep
        self._monotonic = monotonic
        self._base_url = settings.base_url.rstrip("/")

    def _api_key(self) -> str:
        name = self._settings.api_key_env
        value = os.environ.get(name, "").strip()
        if not value:
            raise MineruError(f"missing MinerU API key: environment variable {name} is not set")
        return value

    @staticmethod
    def _auth_headers(key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}", "Accept": "application/json"}

    @staticmethod
    def _json_data(response: httpx.Response, action: str) -> dict[str, Any]:
        if not 200 <= response.status_code < 300:
            raise MineruError(f"MinerU {action} failed: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise MineruError(f"MinerU {action} returned non-JSON response") from exc
        if not isinstance(payload, dict):
            raise MineruError(f"MinerU {action} returned unexpected JSON")
        if payload.get("code") != 0:
            message = str(payload.get("msg") or "")[:300]
            raise MineruError(f"MinerU {action} failed: code={payload.get('code')} msg={message}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise MineruError(f"MinerU {action} response missing data")
        return data

    def _payload(self, pdf_path: Path, pdf_bytes: bytes) -> dict[str, Any]:
        digest = hashlib.sha256(pdf_bytes).hexdigest()
        return {
            "files": [
                {
                    "name": pdf_path.name,
                    "data_id": f"clb-{digest[:16]}",
                    "is_ocr": self._settings.is_ocr,
                }
            ],
            "model_version": self._settings.model_version,
            "language": self._settings.language,
            "enable_table": self._settings.enable_table,
            "enable_formula": self._settings.enable_formula,
        }

    def fetch_archive(self, pdf_path: Path) -> bytes:
        """完整执行一次 MinerU 调用流程并返回结果 zip 字节。"""
        key = self._api_key()
        pdf_bytes = pdf_path.read_bytes()
        if not pdf_bytes:
            raise MineruError("pdf file is empty")

        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(self._settings.http_timeout_seconds),
            "follow_redirects": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        with httpx.Client(**client_kwargs) as client:
            batch_response = client.post(
                f"{self._base_url}/api/v4/file-urls/batch",
                headers=self._auth_headers(key),
                json=self._payload(pdf_path, pdf_bytes),
            )
            batch_data = self._json_data(batch_response, "upload-url request")
            batch_id = batch_data.get("batch_id")
            urls = batch_data.get("file_urls")
            if not isinstance(batch_id, str) or not batch_id:
                raise MineruError("MinerU upload-url response missing batch_id")
            if not isinstance(urls, list) or len(urls) != 1 or not isinstance(urls[0], str):
                raise MineruError("MinerU upload-url response expected exactly one URL")

            # 对象存储预签名 URL 必须显式带空 Content-Type，否则会 403 SignatureDoesNotMatch。
            upload_response = client.put(
                urls[0],
                content=pdf_bytes,
                headers={"Content-Type": ""},
            )
            if not 200 <= upload_response.status_code < 300:
                raise MineruError(f"MinerU upload failed: HTTP {upload_response.status_code}")

            zip_url = self._poll_until_done(client, key, batch_id, pdf_path.name)
            return self._download(client, zip_url)

    def _poll_until_done(
        self,
        client: httpx.Client,
        key: str,
        batch_id: str,
        file_name: str,
    ) -> str:
        deadline = self._monotonic() + self._timeout_seconds
        while True:
            response = client.get(
                f"{self._base_url}/api/v4/extract-results/batch/{batch_id}",
                headers=self._auth_headers(key),
            )
            data = self._json_data(response, "poll")
            results = data.get("extract_result")
            if not isinstance(results, list) or not results:
                raise MineruError("MinerU poll returned no extract_result")
            items = [item for item in results if isinstance(item, dict)]
            if not items:
                raise MineruError("MinerU poll returned invalid extract_result")
            item = next((entry for entry in items if entry.get("file_name") == file_name), None)
            if item is None:
                if len(items) != 1:
                    raise MineruError("MinerU poll returned results for multiple files")
                item = items[0]
            state = item.get("state")
            if state == "done":
                zip_url = item.get("full_zip_url")
                if not isinstance(zip_url, str) or not zip_url:
                    raise MineruError("MinerU done result missing full_zip_url")
                return zip_url
            if state == "failed":
                message = str(item.get("err_msg") or "unknown error")[:512]
                raise MineruError(f"MinerU extraction failed: {message}")
            if self._monotonic() >= deadline:
                raise MineruError("MinerU extraction timed out while polling")
            self._sleep(self._settings.poll_interval_seconds)

    @staticmethod
    def _download(client: httpx.Client, url: str) -> bytes:
        chunks = bytearray()
        with client.stream("GET", url) as response:
            if not 200 <= response.status_code < 300:
                raise MineruError(f"MinerU result download failed: HTTP {response.status_code}")
            for chunk in response.iter_bytes():
                chunks.extend(chunk)
                if len(chunks) > MAX_ARCHIVE_BYTES:
                    raise MineruError("MinerU result archive exceeds size limit")
        return bytes(chunks)


class MineruExtractor:
    """把 MinerU 客户端与结果解析组合成领域层使用的 Extractor。"""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._sleep = sleep
        self._monotonic = monotonic

    def extract(self, pdf_path: Path) -> ExtractResult:
        client = MineruClient(
            self._settings.extraction,
            timeout_seconds=self._settings.timeouts.extraction_seconds,
            transport=self._transport,
            sleep=self._sleep,
            monotonic=self._monotonic,
        )
        zip_bytes = client.fetch_archive(pdf_path)
        result = parse_mineru_zip(zip_bytes)
        return replace(result, engine_version=self._settings.extraction.model_version)
