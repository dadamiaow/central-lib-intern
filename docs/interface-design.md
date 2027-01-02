# CLB 接口设计

> 第 1 至 7 节说明 01 收件、归档和通用重试。第 8 至 10 节按阶段列出后续接口、后台交接与返回边界。
>
> 文档性质：拟议设计。第 4.1 节的外部题录查询已可独立调用，其余入口按目标设计说明，不代表后端已实现。
>
> [流程与分层](../流程梳理/00-目录与分层约定.md) · [数据与记录](data-design.md) · [项目提示词](card-generation-prompt.md)

## 1. 设计边界

本期只有一个 PDF 投递入口：`POST /api/v1/intakes`，并且**必须先拿到 PDF**。不设计 `/api/v1/intakes/prepare`；如果以后确实需要上传前预览，只作为可选的只读 `POST /api/v1/metadata/preview`，不创建 `intake`，也不参与主流程。

同步与异步的边界：

- **同步 HTTP**：接收 `multipart/form-data`、校验 `actor` / `project_id` / `role`、完成文件前置准备、创建 `intake` 并返回受理结果；另外承担查询、人工改判、撤稿和失败队列操作。
- **异步 worker**：`intake_worker.py` 先查原件哈希，未命中时串联 PDF 轻量解析、可选外部元数据补全、kind 映射、元数据门禁、判重、写入 `papers` / `files` 和归档 PDF。这些步骤没有独立 HTTP 接口。
- **后续获取能力**：DOI / 链接 / 订阅自动获取 PDF 属于独立 `acquisition`，不在本期主流程，见第 6 节。

调用链：

```text
POST /api/v1/intakes
  → intake_service.py → submit_upload()              同步：前置准备 + 创建 intake
  → 202 Accepted，state=processing
  → intake_worker.py
      → dedup_service.py → deduplicate_and_decide()  先查原件哈希，命中直接转 persist_and_archive()
      → pdf_service.py → read_evidence()
      → metadata_resolver.py → resolve_metadata()     可选，默认离线
      → metadata_service.py → build_and_gate()
      → dedup_service.py → deduplicate_and_decide()  元数据校验通过后判断版本归属
      → paper_service.py → persist_and_archive()
      → extraction_worker.py → enqueue_full_extraction()  仅符合交接条件时
```

## 2. 文件投递：`POST /api/v1/intakes`

### 2.1 请求

请求体为 `multipart/form-data`，请求头可带 `Idempotency-Key`。

| 字段 | 必填 | 说明 |
|---|---|---|
| `file` | 是 | PDF 文件。必须提供安全的原始文件名，不能含路径分隔符或控制字符；文件大小上限由部署配置决定 |
| `actor` | 是 | 提交者标识，写入 `intake.actor` |
| `role` | 否 | 文件角色，默认 `pdf`；本期只接受 `pdf` |
| `project_id` | 否 | 项目标识；提供时项目必须存在且 `active=1`。不提供也允许收件，后续不自动建立项目关联 |

### 2.2 同步前置准备（不写库）

前置准备阶段不执行任何数据库写入：

1. 校验请求字段、扩展名、声明的媒体类型和原始文件名。
2. 在独立的受控临时暂存区（不使用 `incoming_root/<intake_id>/`）以 `.upload.part` 流式写入，在读取文件头时核对 `%PDF-` 魔数并检查大小上限。原始文件名只准备写入 `intake.input_value`，不用于磁盘路径。
3. 写完后执行 `fsync` 并原子 rename 为服务端生成的安全文件名（如 `source.pdf`）；计算并核对 `sha256`。
4. 全部通过后预分配 `intake_id`，将已验证文件原子移入 `incoming_root/<intake_id>/source.pdf`，再在一个短数据库事务中写入 `intake`：`id`、`channel='by_file'`、`actor`、`project_id`、`input_value`、`file_sha256`、`at`、`doi_status='pending'`，`decision` 为空；若 `intake` 插入失败，删除刚移入的目录。
5. 事务提交后投递异步任务，返回 `202 Accepted`。若消息入队失败，接口仍不回滚已提交的 `intake`；巡检按 `intake_id` 重新入队。

前置校验失败返回 4xx，不写 `intake`，并清理暂存文件。暂存 I/O 等基础设施失败返回 5xx，同样不写 `intake`。若文件移入 `incoming_root/<intake_id>/` 后、数据库提交前崩溃，会留下无对应 `intake` 的孤儿目录，由巡检删除；若数据库已提交但响应丢失，重试可凭接入层的 `Idempotency-Key` 短期映射找回同一个 `intake`（映射丢失时由 `file_sha256` 判重兜底）。

### 2.3 成功响应

```http
HTTP/1.1 202 Accepted
Location: /api/v1/intakes/int_01J...
```

```json
{
  "intake_id": "int_01J...",
  "file_sha256": "b6f1...",
  "state": "processing",
  "location": "/api/v1/intakes/int_01J..."
}
```

响应只表示受理成功，不返回轻量解析结果；解析和落库由 `intake_worker.py` 异步完成。

### 2.4 错误响应

错误统一使用以下结构：

```json
{
  "error": {
    "code": "FILE_MAGIC_MISMATCH",
    "message": "文件内容不是 PDF"
  }
}
```

| HTTP | `code` | 场景 |
|---|---|---|
| 400 | `INVALID_REQUEST` | 缺少必填字段、multipart 格式错误 |
| 400 | `EMPTY_FILE` / `INVALID_FILENAME` | 文件为空，或文件名非法 |
| 409 | `IDEMPOTENCY_CONFLICT` | 同一个 `Idempotency-Key` 被用于不同请求 |
| 413 | `FILE_TOO_LARGE` | 超过文件大小上限 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 扩展名或声明的媒体类型不是 PDF |
| 415 | `FILE_MAGIC_MISMATCH` | 内容头不是 `%PDF-` |
| 422 | `PROJECT_UNAVAILABLE` | `project_id` 不存在或项目已停用 |
| 422 | `UNSUPPORTED_FILE_ROLE` | `role` 不是本期支持的 `pdf` |
| 500 | `STAGING_FAILED` | 服务端暂存、落盘或计算哈希失败 |

上述失败均不写 `intake`。

### 2.5 幂等

- 带 `Idempotency-Key` 时，同一个 `actor`、同一个 key、相同请求摘要（`file_sha256`、`role`、`project_id` 等）返回同一个 `intake_id`：仍在处理返回 `202`，已有结果返回 `200`。
- 同一个 key 但请求摘要不同，返回 `409 IDEMPOTENCY_CONFLICT`。
- 未带 key 时，每次上传都会创建新的 `intake`；同一文件后续由 `file_sha256` 判重为 `duplicate`。
- 幂等 key 由接入层的短期幂等存储按保留期保存“actor、key、请求摘要、intake_id”，不进入 15 张业务表；映射过期或未启用时，重复提交仍由 `file_sha256` 判重兜底。

## 3. 查询、人工改判与撤稿

### 3.1 `GET /api/v1/intakes/{id}`

返回一次投递的推导状态和业务字段，不新增数据库 `state` 列。

```json
{
  "intake_id": "int_01J...",
  "channel": "by_file",
  "actor": "alice",
  "project_id": null,
  "input_value": "attention.pdf",
  "file_sha256": "b6f1...",
  "doi": "10.1000/example",
  "doi_source": "from_pdf_text",
  "doi_status": "found",
  "metadata_json": {
    "title": "Example paper",
    "kind": "paper",
    "doi": "10.1000/example",
    "year": 2025,
    "authors": ["Alice Example"],
    "journal": "Example Journal",
    "pmid": null,
    "arxiv_id": null
  },
  "metadata_status": "ok",
  "metadata_conflict": null,
  "decision": "create_paper",
  "dedup_by": null,
  "paper_id": "pap_01J...",
  "state": "completed",
  "failure": null
}
```

`state` 按以下优先级推导：

1. `completed`：最终 `decision` 为 `duplicate`、`create_version` 或 `create_paper`，且 `paper_id` 非空。
2. `needs_review`：`decision='needs_review'`。
3. `failed`：存在未解决的 `intake` 失败记录（`module='intake'`、`ref_id=intake.id`），或 `metadata_status='failed'` / `doi_status='failed'`。
4. `processing`：其他情况，包括已受理但尚未处理完、元数据尚未就绪，或改判后等待归档。

原件哈希命中时，`dedup_by=by_file_hash`，未解析的 `metadata_json`、`metadata_status` 为 `null`，`doi_status` 保留 `pending`。是否完成按上面的 `decision` 和 `paper_id` 判断。

元数据校验失败时 `decision` 为空；已得到最终结论后归档失败则保留结论，按第 5.1 节重试。`needs_review` 不是失败，不进入 `failures`。查询不存在的 `intake` 返回 `404 INTAKE_NOT_FOUND`。

### 3.2 `POST /api/v1/intakes/{id}/decision`

只对 `state=needs_review` 的 `intake` 做人工改判，且必须已经通过元数据门禁（`metadata_status='ok'`、`doi_status` 为 `found` 或 `not_found`）。未通过门禁或不是 `needs_review` 时返回 `409`，不能绕过门禁创建 `papers`。

请求体：

```json
{
  "decision": "duplicate",
  "target_paper_id": "pap_01J...",
  "actor": "reviewer"
}
```

- `decision` 可选值：`create_paper`、`create_version`、`duplicate`。
- `target_paper_id`：`duplicate` 必填，指向要复用的具体版本；`create_version` 也必填，可指定同族任一已有版本，由后台解析到族根。`create_paper` 不需要目标。
- `create_version`：人工核对原件后可确认同族不同版本，不强制已有外部声明。只确认归属，不指定当前版，不合并已有文献族。目标已撤稿时不允许新建版本。任何改判与已有标识、版本唯一性约束冲突时均返回 `409`。
- `actor`：人工操作标识，不覆盖 `intake.actor`。
- 不提供 `attach_file` 作为 `decision`；`duplicate` 后仅在未撤稿的当前版本缺 PDF 时补挂。
- 改判成功后返回 `202 Accepted` 和 `Location: /api/v1/intakes/{id}`，后台按人工 `decision` 调用 `paper_service.persist_and_archive()` 落库归档，不再自动判重。
- 无效取值返回 `422 INVALID_DECISION`；`duplicate` 或 `create_version` 缺少 `target_paper_id` 返回 `422 TARGET_PAPER_REQUIRED`；目标不存在返回 `404 TARGET_PAPER_NOT_FOUND`。

### 3.3 `POST /api/v1/papers/{paper_id}/retract`

管理员核实撤稿后，传入该论文任一版本的 `paper_id`，无需重新上传 PDF。MVP 不做账号鉴权，部署时仅向受控管理端开放此路由。

- **处理**：调用 `paper_service.apply_paper_lifecycle_change()`，按 FR-205 屏蔽该论文所有版本。事务提交后立即生效，不等 04 清理索引。
- **返回**：成功返回 `204`；重复撤稿仍返回 `204`，保留首次撤稿时间。文献不存在返回 `404`。

## 4. 异步 worker 与脚本职责

以下是后台调用分工，不按单个函数拆成 HTTP 接口。`metadata_resolver.py` 已实现，表中与 worker 的交接仍为规划。

| 脚本 / 函数 | 触发 | 单句职责 |
|---|---|---|
| `intake_service.py → submit_upload()` | HTTP 入口同步调用；后续获取能力内部复用 | 完成前置校验、临时暂存、sha256、原子移入 `incoming_root`、写入 `intake` 并入队 |
| `pdf_service.py → read_evidence()` | `intake_worker.py` 异步调用 | 读取 XMP / Info / 首页文本，提取 DOI、标题、作者、年份、期刊、arXiv/PMID 和 kind 线索 |
| `metadata_resolver.py → resolve_metadata()` | `intake_worker.py` 可选调用 | 按需查询 arXiv、Crossref、OpenAlex，返回题录与关联依据，不决定文献归属 |
| `metadata_service.py → build_and_gate()` | `intake_worker.py` 异步调用 | 规范化元数据、映射 `kind`、写 `metadata_json` / `metadata_status` / `doi_status` / `doi_source`，并检查 `title`、`kind`、`year` 门禁 |
| `dedup_service.py → deduplicate_and_decide()` | `intake_worker.py` 异步调用 | 提取前按原件哈希查重；未命中时待校验通过后综合判断同版、同族或待确认 |
| `paper_service.py → persist_and_archive()` | `intake_worker.py` 异步调用 | 按 `decision` 写入或复用 `papers`、按需写 `files`、归档 PDF，并清理暂存区；复查并发写入，按文献族更新当前版本 |
| `extraction_worker.py → enqueue_full_extraction(paper_id)` | 01 归档提交后调用 | 当前版本未撤稿、原件登记完整且可读时交给 02。重复投递复用已有成果，不用 `stage` 判断是否还要提取 |

哈希未命中时才需要元数据门禁。必填的 `title`、`kind`、`year` 缺失或非法时写 `metadata_status='incomplete'`，本份 PDF 的必填信息冲突写 `conflict`，读取或必要补全失败且无可用元数据写 `failed`。三种情况都写 `failures(module='intake', ref_id=intake_id)`，不写 `decision`。门禁通过后归属或版本有疑问才用 `needs_review`。

### 4.1 Resolver seam（可选外部元数据补全）

`src/integrations/metadata_resolver.py` 是独立的 Python 模块，只接收标识和查询参数，不依赖 PDF、`intake_id` 或数据库。脚本和测试暂仅在本地验证，未随文档提交。以下示例需要本地脚本和 Python 3.10 及以上版本，无需安装第三方库：

```python
from src.integrations.metadata_resolver import resolve_metadata

cache = {}  # 同批共用，批次结束后丢弃
paper = resolve_metadata(doi="10.1101/425587", sources=("crossref", "openalex"), cache=cache)
v2 = resolve_metadata(arxiv_id="1807.06209v2", sources=("arxiv",), cache=cache)
# 需要补查发表关联时才查主编号，不用最新记录覆盖 v2。
latest = resolve_metadata(arxiv_id="1807.06209", sources=("arxiv",), cache=cache)
```

- **输入**：关键字参数 `doi`、`arxiv_id` 可单独提供。`sources` 默认空，按指定顺序访问 `arxiv`、`crossref`、`openalex` 中有对应标识的来源，不自动追查返回的链接或其他标识。OpenAlex 优先使用传入的 DOI，否则用 arXiv 主编号对应的 DOI；可传 `openalex_api_key`。不接受用户 URL，标识格式错误或来源名无效时抛出 `ValueError`。
- **输出**：返回字典，含 `outcome`、`records[]`、`attempts[]`。任一来源命中即为 `found`；无命中且有错误为 `error`；其余为 `none`。默认离线或没有适用标识时不发请求，两个列表均为空。
- **题录**：`records` 中的每条记录保留 `source`、查询标识 `identifier`、UTC 时间 `queried_at`、`metadata` 和 `relations[]`。`metadata` 沿用[数据设计](data-design.md)的 8 个键，描述来源返回的记录，不直接写入 `intake`。Crossref 另附 `raw_metadata_crossref`，OpenAlex 另附 `work_id`。
- **关联**：`type`、`from_id`、`to_id` 表示关系及方向。arXiv 的 `journal-reference` 保留期刊信息，期刊 DOI 不写入预印本的 `metadata.doi`。Crossref 保留 `is-preprint-of` / `has-preprint` 及声明方。OpenAlex 的 `candidate` 只作候选，Work 的主 DOI 可能与查询 DOI 不同。本版字段如何取舍、如何判重见 [01 结构梳理](../流程梳理/01-收件与入库-结构梳理.md#3-一次投递的过程)。
- **调用与失败**：`timeout=5`、`total_timeout=15`，单位为秒。单个来源超时、限流或响应无法解析时，保留其他来源结果。`attempts` 逐项返回来源、标识、结果及可选的 `error`、`retry_after` 或 `cached`。同一轮不重试，调用方按 `retry_after` 退避。同一进程内 arXiv 请求串行，间隔至少 3 秒；跨进程限流由调度方协调。可选 `cache` 只复用同来源、同查询标识的成功结果。
- **离线验证**：本地有脚本和测试文件时，在仓库根目录使用 Python 3.11 及以上版本运行 `python -m unittest discover -s tests -v`。测试在请求层模拟响应，不需要网络或 API Key。

## 5. 幂等、失败重试与迟到保护

### 5.1 后台幂等与最小重跑起点

- 后台处理以 `intake_id` 为幂等键；同一步骤的结果重复写入不得产生第二条 `papers`、`files` 或项目关联。
- PDF 预解析、必要补全或元数据门禁失败时，从最早未完成步骤重跑：先复用已校验的暂存文件和 `file_sha256`，重新执行 `pdf_service.py → read_evidence()` / 可选 resolver / `build_and_gate()`，不需要重新上传。
- 判重或落库失败时，若已有最终 `decision`，跳过自动判重，从 `paper_service.py → persist_and_archive()` 重跑；若 `decision` 为空，从 `dedup_service.py → deduplicate_and_decide()` 未完成的判断重跑（前置哈希未命中仍须解析和校验）。
- 人工改判已写入的 `decision` 不得被自动判重覆盖；`needs_review` 不写入 `failures`。

### 5.2 失败队列接口

修复是 03 到 02 的后台交接，不新增 HTTP 接口。`checks` 的 `ref_id=card_id:block_id` 只重试该段核验；`cards` 的 `repair:card_id:block_id` 只重试该段修复，`commit:card_id` 只重试整批提交。完整标识见[数据设计 §10](data-design.md#10)。人工复核不进入失败队列。

`GET /api/v1/failures` 查询失败队列，支持 `intake`、`extractions`、`cards`、`checks`、`indexing`。可选参数：`module`、`resolved`、`cursor`、`limit`。

```json
{
  "items": [
    {
      "id": "fail_01J...",
      "module": "intake",
      "ref_id": "int_01J...",
      "error": "PDF_TEXT_TIMEOUT: ...",
      "first_seen_at": "2026-12-24T08:00:00Z",
      "attempts": 1,
      "next_retry_at": "2026-12-24T08:00:30Z",
      "resolved_at": null
    }
  ],
  "next_cursor": null
}
```

`POST /api/v1/failures/{id}/retry` 手动触发一次重试，可选请求体 `{"actor":"ops"}`。成功返回 `202 Accepted`；重试从该失败所属的最早未完成步骤开始，并在重跑开始时累计 `attempts`。已解决返回 `409 FAILURE_ALREADY_RESOLVED`，不存在返回 `404 FAILURE_NOT_FOUND`。

自动重试上限为 3 次总尝试（含首次失败）：第 1 次失败后 30 秒重试，第 2 次失败后 2 分钟重试，第 3 次后转人工，不再自动调度。人工可随时重试未解决项，达到 3 次后只有人工继续重试；成功写入 `resolved_at`，失败继续累计 `attempts`。同一 `intake` 已有未解决失败时不重复建第二条失败记录。

### 5.3 迟到结果保护

`intake_worker.py` 领取任务时由调度层提供本次尝试的租约或等价防重入标识（可保存在队列/调度层，不要求写入 `intake` 表）；写解析结果、判重结果、`papers` / `files` 和 `intake.paper_id` 前，必须复查当前行状态与本次尝试是否仍有效。任务已被判失败、已终结或被新尝试替代时，旧 worker 的结果直接丢弃，不覆盖新结果。超时未完成任务由巡检写 `failures(module='intake')` 并重试。

### 5.4 文件与数据库的恢复边界

需要归档原件时先写 `raw_root` 临时文件。在短写事务里复查原件哈希与版本归属，仍需落盘时才原子 rename，不覆盖已有原件。按需写 `papers`、`files` 并回填 `intake.paper_id`；提交成功后才删除 `incoming_root/<intake_id>/`。若在文件 rename 与数据库提交之间崩溃，重试通过 `files.path` / `sha256` 识别并复用半成品；若提交成功但清理暂存失败，清理任务删除暂存区，不重复写 `files`。`project_id` 非空时，取得 `paper_id` 后按既有项目关联规则建立或恢复关联，重复执行不产生第二行。

## 6. 后续版本：获取能力（不在本期主流程）

本节全部为后续版本的逻辑命名，不改变本期 `POST /api/v1/intakes` 的文件投递边界。核心原则：**获取（acquisition）只负责找 PDF、下载和校验；拿到合格 PDF 后仍交回统一收件管线，由 `submit_upload()` 创建 `intake`。**

### 6.1 预留接口

| 接口（后续逻辑命名） | 作用 |
|---|---|
| `POST /api/v1/acquisitions` | 提交 DOI 或链接获取请求；请求体含 `input_type`（`doi` / `url`）、`input_value`、`actor`，可选 `project_id`；可带 `Idempotency-Key`。只写 `acquisition`，不创建 `intake`，返回 `202 Accepted`、`acquisition_id`、`state=queued` 和 `Location` |
| `GET /api/v1/acquisitions/{id}` | 查询获取状态、尝试次数、最近错误和最终关联的 `intake_id` |
| `POST /api/v1/subscriptions` | 创建订阅，字段含 `kind`、`value`，可选 `project_id`、`active` |
| `PATCH /api/v1/subscriptions/{id}` | 修改订阅值、项目、启用状态等 |
| `POST /api/v1/subscriptions/{id}/sync` | 手动触发一次同步，返回 `202 Accepted`，不等待 PDF 下载完成 |

定时轮询由 `subscription_worker.py → poll_due_subscriptions()` 触发；下载与校验由 `acquisition_worker.py → run_acquisition()` 触发，二者都没有独立 HTTP 接口。

### 6.2 获取、校验与交回

```text
DOI / 链接 / 订阅发现条目
  → 写 acquisition（不创建 intake）
  → 取得标识后可复用第 4.1 节查询题录
  → pdf_resolver 找开放获取候选
  → 受限下载 + 校验（域名、大小、魔数、sha256、目标匹配）
  → intake_service.py → submit_upload()
  → 创建/复用 intake → 继续第 1 节异步流程
```

- 获取请求的状态为 `queued → resolving → fetching → validating → submitted`；`needs_pdf` 表示来源正常但没有可用或匹配的开放获取 PDF，不进入 `failures`，不创建只有元数据的 `paper`，等待人工补传或重新触发获取。
- 本轮所有已启用来源都超时、网络错误或 5xx 时为 `failed`，写入 `failures(module='acquisition', ref_id=acquisition_id)`，按统一重试规则处理；只要至少一个来源正常且没有可用 PDF，就记 `needs_pdf`。重试成功后若仍无可用 PDF，转为 `needs_pdf`。
- 候选查找由 `pdf_resolver.py → find_candidates()` 承担，下载与文件校验由 `acquisition_service.py → acquire_pdf()` 统一完成（均为后续逻辑命名）。`pdf_resolver` 输入为归一化 DOI / arXiv / PMID 或从链接抽出的标识、可选原始 URL、允许来源与超时配置；输出 `candidates[]`（`url`、`source`、`is_direct_pdf`、`version_hint`、`license`）、`attempts[]` 和 `outcome`（`found` / `none` / `error`）。候选只描述来源；下载、文件检查和目标文献匹配由获取服务统一完成。
- 单来源查询 5 秒、本轮总查询 15 秒、下载 30 秒，均可配置。默认离线；测试使用本地临时目录的 fake resolver 覆盖命中、无候选、超时、来源报错和重试。只允许配置过的 https 来源，禁止内网/回环地址，每次重定向重新校验，检查大小上限与 `%PDF-` 魔数，不绕过付费墙、登录或访问控制。
- 获取来源与尝试结果记录在 `acquisition.resolver_result_json`；本期 `files` 不新增来源字段，归档仍只登记路径、哈希和字节数，后续若要落来源快照再单独设计。

### 6.3 幂等、订阅与迟到保护

- 获取请求使用 `Idempotency-Key`；同一 key、同一规范标识和同一 `project_id` 的并发请求合并为一个 `acquisition_id`，不同请求返回 `409 IDEMPOTENCY_CONFLICT`。
- 订阅发现以 `(sub_id, entry_id)` 为幂等键；先写 `acquisition`，整页条目持久化成功后才推进 `subscriptions.cursor`，再异步获取 PDF，不因某篇 `needs_pdf` 阻塞游标。订阅记录带 `project_id` 时继承，不带时不关联。
- `acquisition` 交回 intake 时以 `acquisition_id` 作为内部幂等键，重试不会创建第二个 `intake`；`intake.channel` 保留 `by_doi` / `by_link` / `by_subscription`，`input_value` 保留 DOI / URL / 订阅条目 ID。
- 获取 worker 领取任务时递增 `attempt_no` 并写 `lease_token`；保存状态和交回 intake 前按 `id + lease_token + 当前状态` 条件更新，迟到结果丢弃。
- 启用 acquisition 时需同步接入订阅入口，并新增 `acquisition` 表与 `failures(module='acquisition')`；第一版不实现，本文只保留后续边界。

## 7. 验收示例

1. **正常 PDF 投递**：`POST /api/v1/intakes` 返回 `202`、`intake_id`、`file_sha256`、`state=processing` 和 `Location`；请求返回前不出现 `papers`。后台完成后 `GET /api/v1/intakes/{id}` 返回 `state=completed`、`decision=create_paper` 和非空 `paper_id`，归档 PDF 已登记到 `files`，`incoming_root/<intake_id>/` 已清理。
2. **非法文件**：魔数不是 `%PDF-` 时返回 `415 FILE_MAGIC_MISMATCH`，没有 `intake` 行，暂存目录已清理；文件过大返回 `413 FILE_TOO_LARGE`。
3. **元数据门禁失败**：PDF 可读但缺少 `year` 时，`metadata_status='incomplete'`、`decision` 为空，写入 `failures(module='intake')`，`GET` 推导为 `state=failed`；重试从轻量解析/门禁步骤开始，不创建 `papers`。
4. **待人工确认与改判**：门禁通过但仅凭标题和第一作者或 OpenAlex 找到库内候选时 `decision='needs_review'`，不进入 `failures`；调用 `POST /api/v1/intakes/{id}/decision` 指定 `duplicate` 和 `target_paper_id` 后返回 `202`，不再自动判重，最终 `paper_id` 指向目标文献，不出现 `attach_file` 决策。
5. **获取能力（后续版本）**：DOI 请求找不到开放获取 PDF 时为 `needs_pdf`，不创建 `intake` 或 `paper`，也不写 `failures`；来源超时则为 `failed` 并写 `failures(module='acquisition')`。重试使用同一幂等键，成功后只交回一个 `intake`。
6. **人工撤稿**：管理员提交任一版本的 `paper_id` 后返回 `204`，该论文所有版本立即退出列表、检索、阅读和新问答。重复请求不更改首次撤稿时间，历史问答仍可回看。
7. **重复请求与迟到任务**：同一 `Idempotency-Key` 重试返回同一 `intake_id`；旧 worker 的尝试租约已失效时，其迟到结果不会覆盖新尝试写入的状态或 `paper_id`。

## 8. 提炼与成卡

归档提交后按 `paper_id` 调用 `enqueue_full_extraction`，提取成功后调用 `ensure_en_card`。只有当前未撤稿版本、可读且已登记的 PDF 才可处理。英文卡、原文快照和锚点一起保存后调用 `checks.reconcile_card(card_id)`。处理状态接口返回版本记录，阅读正文使用第 10 节的单数路径。

03 收齐判定和裁决后一次调用 `repair_card(card_id, check_ids)`。逐段修复，全部成功后只提交一个新版，重建全卡锚点。技术失败只重试未完成操作。模型返回 `null` 表示不能安全单段修复，交回 03 处理。

| 接口 | 用途 | 输入 | 输出 |
|---|---|---|---|
| `GET /api/v1/papers/{paper_id}/extractions` | 查看某篇的提取记录和当前状态 | `paper_id` | 当前提取：`extraction_id`、`status`、`source_file_id`、`text_file_id`、`layout_file_id`、`assets`、`keywords`、`at` |
| `GET /api/v1/papers/{paper_id}/cards` | 查看英文卡处理状态 | `paper_id` | `items[]`：`card_id`、`version`、`status`、`source_extraction_id` |

详见 [02 结构梳理](../流程梳理/02-提炼与成卡-结构梳理.md)。失败查询和人工重试沿用第 5.2 节。

## 9. 校验与复核

按完整段落和全部证据一次判定，段内锚点在同一事务更新。未变且已通过的输入可复用原结论。存疑时按段开单，收齐人工裁决后再汇总。每条修复链最多自动修两轮。无法继续时，自动判错转人工，人工已驳回则停止。全卡合格后才通知 04。技术异常不写结论，仅按 `card_id:block_id` 重试。

| 接口 | 用途 | 输入 | 输出 |
|---|---|---|---|
| `GET /api/v1/reviews` | 按卡片查看段落工单 | 可选 `status`、`card_id`、`cursor` | `items[]`（含 `card_id` 和 `reviews[]`）、`next_cursor`。工单含 `review_id`、`card_id`、`block_id`、`check_id`、状态及裁决信息、`card_block_text`、`section_key`、`citations[]`、`evidence[]` 和 `checks[]` |
| `POST /api/v1/reviews/{id}/decision` | 提交通过或驳回，并记录本次选择的 `reviewer` | `reviewer`、`decision`（`approved` / `rejected`）、可选 `comment` | `200 OK`；`review.status` 变为 `approved` / `rejected`，记录 `reviewer`、`closed_at`、`comment`，返回更新后的 `review` 和 `checks[]`（含触发工单的 AI 校验与新增的人工校验） |

详见 [03 结构梳理](../流程梳理/03-校验与复核-结构梳理.md)。失败查询和人工重试沿用第 5.2 节。

## 10. 索引与使用

更新按卡片版本处理，复用未变分块的向量，全部准备好后一次提交映射。换版、撤稿或失效立即过滤。确认当前英文卡可检索后，后台按版本登记翻译。翻译与索引在 `indexing` 下独立去重和重试，无需新增翻译 HTTP 接口。

- 空查询只筛选有效文献。非空查询检索有效英文片段。无可用证据时问答跳过回答模型，仍写入问答快照。证据不足或冲突时说明原因并返回空引用。
- 中文阅读只读本版译文。译文未就绪且英文仍可用时，返回实际 `lang=en` 和 `note`。旧卡无效时不返回正文，错误码待确认。中英文均沿英文锚点定位 PDF。
- 补扫只补缺失任务，不绕过未解决失败或重置三次尝试上限。翻译失败不触发重建索引。

| 接口 | 用途 | 输入 | 输出 |
|---|---|---|---|
| `POST /api/v1/search` | 筛选、检索或问答 | `query`、`filters`、`mode`（默认 `search`）、`top_k`（默认 8）；仅问答用 `session_id`、`answer_lang`（`zh` 默认 / `en`）；列表分页拟增 `cursor`、`limit` | 列表 `items[]`；检索 `hits[]`、`note?`；问答另含 `session_id`、`answer_lang`、`answer`、`citations[]` |
| `GET /api/v1/papers/{paper_id}/card` | 阅读当前已发布卡片 | `paper_id`、`lang`（`en` 默认 / `zh`） | `paper`、`card_id`、实际 `lang`、`version`、`tldr`、`body_json`、`anchors[]`、`note?` |
| `GET /api/v1/files/{file_id}/content` | 只读流式读取原件 PDF | `file_id`；HTTP `Range` 请求头 | `application/pdf` 字节流（`200` / `206`） |
| `GET /api/v1/chat-logs` | 按会话回放历史问答不可变快照 | `session_id`（可选）、`cursor`、`limit` | `items[]`（含 `id`、`session_id`、`question`、`answer_lang`、`answer`、`citations[]`、`retrieval`、`model`、`at`）、`next_cursor` |

详见 [04 结构梳理](../流程梳理/04-索引与使用-结构梳理.md)。失败查询和人工重试沿用第 5.2 节。
