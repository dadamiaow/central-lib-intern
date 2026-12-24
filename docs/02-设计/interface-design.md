# CLB 接口设计文档

> 本文定义 CLB 的 HTTP 接口契约，供前端、后端和联调使用。业务规则见《[产品需求文档](../01-需求/product-requirements.md)》，字段定义见《[数据与记录设计](data-design.md)》。
>
> 接口形态：HTTP/JSON，文件使用 `multipart/form-data`。**不做登录、账号、角色和权限设计**；不提供认证接口。人工操作只在数据设计已有字段时记录 `actor`/`reviewer`。
>
> 本文的接口编号（`API-xxx`）是稳定标识，实现后作为 FastAPI/OpenAPI 的 `operationId` 前缀，便于文档互相跳转。

## 1. 总体约定

### 1.1 基本约定

- 基础路径：`/api/v1`。
- 请求和响应内容：UTF-8 JSON，`Content-Type: application/json`；文件上传用 `multipart/form-data`。
- 时间：UTC ISO-8601 文本，例如 `2026-12-16T05:00:00Z`。
- 标识：ULID 字符串；路径参数中的 `paper_id`、`card_id` 等均为 ULID。
- JSON 列（`metadata_json`、`body_json`、`assets`、`retrieval`、`authors`、`tags`）在接口中作为 JSON 对象/数组返回，不返回二次转义的字符串。
- 数据库中的 `0/1` 标志在接口中使用 JSON 布尔值：`active`、`ok`、`is_current`、`retracted` 等；`retracted` 过滤参数由 `retracted_at` 推导。
- 缺省值、可空字段和空串按数据设计；不存在对应值的列返回 `null`，不用空字符串占位。
- 响应字段默认沿用数据设计同名表的字段。接口补充字段（`state`、`is_current`、`indexable`、`review_status` 等）在本文定义。

### 1.2 列表与分页

除特别说明外，列表接口返回：

```json
{"items": [], "next_cursor": null}
```

- `limit`：默认 50，最大 200。
- `cursor`：上一页响应返回的不透明游标；无更多数据时 `next_cursor` 为 `null`。
- 列表默认按最新在前排序；具体排序由实现固定，确保同一游标翻页结果稳定。
- `GET` 过滤参数同名重复表示“多值”。`tag` 多值在组内为 OR；不同过滤字段之间为 AND。

### 1.3 错误结构

所有非成功响应使用：

```json
{
  "error": {
    "code": "INVALID_STATE",
    "message": "工单已结单，不能再次裁决",
    "details": null,
    "retryable": false
  }
}
```

| HTTP | code | 使用场景 |
|---|---|---|
| 400 | `INVALID_ARGUMENT` | 参数格式错误、缺少必填字段 |
| 404 | `NOT_FOUND` | 资源不存在 |
| 409 | `CONFLICT` | 唯一约束冲突、并发创建冲突 |
| 409 | `INVALID_STATE` | 资源当前状态不允许该操作 |
| 409 | `INDEX_NOT_AVAILABLE` | 没有当前可用索引，无法检索/问答 |
| 413 | `FILE_TOO_LARGE` | 上传超过限制 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 文件类型不允许 |
| 429 | `RATE_LIMITED` | 上游调用限流，`retryable=true` |
| 502 | `UPSTREAM_FAILED` | 同步调用外部服务失败，`retryable` 按具体错误 |
| 500 | `INTERNAL_ERROR` | 未分类内部错误 |

- 异步任务失败不直接作为本次 HTTP 的 5xx：提交接口已返回资源编号，后续通过资源状态、`failures` 查询。同步调用（如问答生成）失败才返回错误。
- `details` 可附 `request_id`、资源编号、上游错误摘要等，不返回堆栈或密钥。

### 1.4 不登录与操作者字段

- 不提供登录、注册、token、用户和权限接口；不要返回 401/403 认证语义。
- 入库三类提交必须带 `actor`（字符串），写入 `intake.actor`。
- 复核领取/裁决必须带 `reviewer`，写入 `reviews.reviewer`。
- 数据设计没有操作者字段的动作，不强制传操作者，也不额外记录；系统任务使用内部标识。
- 系统订阅写入 `intake.actor = "ai:<sub_id>"`。

### 1.5 幂等与并发

- 本版本不提供通用的 `Idempotency-Key` 存储。业务幂等依靠唯一约束、判重流程和状态检查：
  - 重复的 DOI/链接/文件投递仍会各自留下 `intake` 记录，但不会重复建文献或文件；
  - 同一文献内 SHA-256 相同的文件不重复登记；
  - 项目关联用 `PUT`，同一组合重复调用结果一致；
  - 项目关联、撤稿、指定当前索引等在目标状态已达成时按已生效处理；
  - 工单一旦结单，再次裁决返回 409 `INVALID_STATE`；
  - 同一 target 已有运行中的索引构建时，新触发返回 409 `CONFLICT`。
- 后台任务按产品需求文档的写入前复查规则执行；接口不提供覆盖已运行任务的能力。

### 1.6 异步任务

- 提交类接口返回 `202 Accepted` 和资源编号；客户端通过对应的 GET 接口查询状态。
- 当前索引不存在时，检索、问答接口返回 409 `INDEX_NOT_AVAILABLE`。
- 后台失败按模块写入 `failures`；可通过 `/failures` 查看，使用重试接口触发人工重试。
- 同步问答中的模型/校验失败只写 `chat_log`（`answer=null`）并返回错误，不进入 `failures`；用户重新提问。

### 1.7 文件

- 上传使用 `multipart/form-data`，字段为 `file`；`role` 为可选字段，取值仅限原件角色：`pdf`、`supplement`、`dataset`、`code`。省略时按文件类型推断（PDF 为 `pdf`）。
- 文件类型白名单、单文件大小上限、存储根目录由部署配置确定；超限分别返回 415/413。
- 文件写完整后返回；服务端计算 `sha256` 和 `bytes`，不信任客户端提供的路径、哈希或大小。
- 下载/预览：`GET /files/{file_id}/content` 返回二进制流，Media-Type 按文件类型返回；PDF 支持 `Range` 以便阅读器翻页。卡片锚点中的 `source_file_id`、`source_page`、`source_rect` 由前端用于定位。
- 接口返回文件元数据时沿用数据设计字段（包括内部 `path`）；系统按内网受信任服务定位，不对公网暴露。

## 2. 公共数据结构

### 2.1 资源对象

以下对象字段与数据设计中同名表一致，接口只补充此处列明的计算字段：

| 对象 | 对应数据表 | 接口补充/说明 |
|---|---|---|
| Intake | `intake` | 默认不返回 `raw_metadata_crossref`、`raw_metadata_pubmed`；返回 `metadata_json` 等规范字段；补充派生 `state` |
| Paper | `papers` | 同表字段 |
| File | `files` | 同表字段；下载用 `file_id` |
| Extraction | `extractions` | 补充 `is_current`：是否为该篇最新成功提取 |
| Card | `cards` | 列表返回摘要，详情补充 `anchors` 与 `review_status` |
| Anchor | `anchors` | 同表字段 |
| Check | `checks` | 同表字段 |
| Review | `reviews` | 详情补充关联校验与版本工单组 |
| Project / ProjectPaper | `projects` / `project_papers` | 关联列表补充 `paper` 摘要 |
| IndexBuild | `index_builds` | 补充 `is_current`、`state` |
| Subscription | `subscriptions` | 同表字段 |
| Failure | `failures` | 同表字段 |
| Backup | `backups` | 补充 `state` |
| ChatLog | `chat_log` | 同表字段 |

补充字段：

- `state`（Intake）：`processing`、`completed`、`needs_review`、`failed`，按 `doi_status` 与 `decision` 推导，见 API-104。
- `state`（IndexBuild/Backup）：`running`、`succeeded`、`failed`。运行中的 `ok` 为 `null`、`finished_at` 为空；成功为 `ok=true` 且有 `finished_at`；失败为 `ok=false`。
- `is_current`（IndexBuild）：是否当前构建；同一 target 最多一个 `true`。
- `is_current`（Extraction）：该行是否为当前提取（最新 `status='ok'` 且 `text_file_id` 非空）。
- `review_status`（Card）：按该卡片全部工单计算：无工单 `none`；存在 `pending`/`in_review` 为 `open`；否则存在 `rejected` 为 `rejected`；否则为 `approved`。
- `indexable`（Card）：按 PRD 3.5 节六条谓词计算；无锚点视为通过。
- Paper 的 `retracted` 布尔字段由 `retracted_at` 推导；`papers` 其余字段同表。

卡片对象有两种视图：

- **CardSummary**：`card_id`、`paper_id`、`lang`、`version`、`status`、`title`、`tldr`、`source_extraction_id`、`created_at`、`review_status`、`indexable`。
- **CardDetail**：CardSummary 加 `body_json`、`anchors`。

### 2.2 知识卡片（产品层对象）

知识卡片是“当前版本一张、可中英切换”的阅读对象，不新增数据库表。

```json
{
  "paper_id": "01J...",
  "slug": "zhang2024",
  "title": "Card title",
  "kind": "paper",
  "year": 2024,
  "stage": "checked",
  "tags": ["tag-1", "antibody-design"],
  "languages": [
    {
      "lang": "en",
      "card_id": "01J...",
      "version": 1,
      "title": "Card title",
      "tldr": "One-sentence summary",
      "review_status": "none",
      "indexable": true
    }
  ]
}
```

- 列表每篇文献族只返回一条；只包含当前版本，且至少有一种语言卡片 `status='ok'`。
- 详情中每种语言对象补充 `body_json`、`anchors`、`source_extraction_id`、`source_hash`、`model`。
- 旧版本卡片不进入该对象；查询旧版本请用 `/papers/{paper_id}/cards`。
- 语言切换只展示实际可用的语言卡片；缺失的语言由前端显示“未生成/生成失败”，不伪造内容。
- `paper_id` 是当前版本的 `paper_id`。传入非当前版本时，详情接口返回 409 `INVALID_STATE`。

### 2.3 检索命中与问答结果

```json
{
  "chunk_id": "01J...",
  "card_id": "01J...",
  "paper_id": "01J...",
  "lang": "zh",
  "block_id": "b1",
  "score": 0.87,
  "text": "命中分块文本",
  "review_status": "none",
  "anchors": [
    {
      "anchor_id": "01J...",
      "kind": "number",
      "value": 2.3,
      "unit": "nM",
      "source_file_id": "01J...",
      "source_page": 3,
      "source_rect": [72, 100, 400, 112],
      "quote": "2.3 nM",
      "state": "verified"
    }
  ]
}
```

问答响应：

```json
{
  "chat_log_id": "01J...",
  "session_id": "01J...",
  "answer": "模型基于命中卡片生成的回答",
  "citations": [
    {
      "chunk_id": "01J...",
      "card_id": "01J...",
      "paper_id": "01J...",
      "block_id": "b1",
      "anchor_ids": ["01J..."]
    }
  ],
  "index_build_id": "01J...",
  "model": "model-name-and-version",
  "retrieval": {
    "filters": {"project_id": null, "tags": [], "stage": null},
    "hits": [{"chunk_id": "01J...", "card_id": "01J...", "score": 0.87}]
  }
}
```

- 检索命中 `hits` 按排名从高到低排列，`score` 为余弦相似度（越接近 1 越相似）；`index_build_id` 是产生本次命中的当前索引构建，检索与问答响应都必须返回。
- 答案只引用本次命中内容；`citations[].chunk_id` 必须来自本次 `hits`，`anchor_ids` 是该命中块上的锚点；服务端校验引用必须落在命中分块/卡片范围内。
- 问答上下文按命中排名顺序取 `hits` 送入模型，总 token 预算由 `search.qa_context_max_tokens` 配置（默认 12000，估算口径同切块的 `estimate_tokens`）；超出预算的命中仍写入 `retrieval.hits` 快照，但不送入模型；至少保留排名第 1 的命中。
- 命中为空的问答仍生成一条 `chat_log`：`retrieval.hits=[]`、`answer` 为固定的“未检索到可用卡片内容”提示、`citations=[]`、`model=null`，不调用模型、不编造。
- 模型调用失败时 HTTP 返回 502 `UPSTREAM_FAILED`；失败记录可写 `chat_log`（`answer` 为 `null`），不自动重跑，用户重新提问。

## 3. 接口清单

<a id="api-group-intake"></a>

### 3.1 入库与判重（API-1xx）

**相关需求**：[FR-101](../01-需求/product-requirements.md#fr-101)、[FR-102](../01-需求/product-requirements.md#fr-102)、[FR-103](../01-需求/product-requirements.md#fr-103)、[FR-104](../01-需求/product-requirements.md#fr-104)、[FR-106](../01-需求/product-requirements.md#fr-106)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-103](#api-103) | `POST /intake/file` | 兼容旧客户端（deprecated）；新客户端用 API-108 |
| [API-104](#api-104) | `GET /intakes/{intake_id}` | 查询一次投递 |
| [API-105](#api-105) | `GET /intakes` | 查询投递列表 |
| [API-106](#api-106) | `POST /intakes/{intake_id}/decision` | 人工改判 `needs_review` |
| [API-107](#api-107) | `POST /intakes/prepare` | 解析 DOI/URL 元数据并提示补传 PDF（不写 intake） |
| [API-108](#api-108) | `POST /intakes/file` | 文件上传投递（先校验并暂存原件，再写 intake） |

<a id="api-101"></a>
<a id="api-102"></a>

> **变更说明（2026-12-24）**：原 API-101 `POST /intake/doi` 与 API-102 `POST /intake/link` 合并为 API-107 `POST /intakes/prepare`；API-101/102 尚未实现，停用后编号不复用。所有入口必须先取得 PDF/本体文件并完成文件校验，才创建 `intake`；无原件的 DOI/URL/订阅请求不写 `intake`、不建 `papers`。原 API-103 的 `/intake/file` 保留为兼容别名，新客户端改用 API-108 `/intakes/file`；该路径调整属于兼容迁移，`/api/v1` 下旧入口暂不删除。

<a id="api-103"></a>

**API-103 上传文件（兼容旧客户端，已废弃）**

`multipart/form-data`：`file` 必填；`actor` 必填；`role` 可选（默认 `pdf`）。

- 返回 `202 {"intake_id":"01J...", "file_sha256":"..."}`；文件已经完整落盘后才返回。
- 角色只能是原件角色；文件类型与角色不匹配返回 400；超限返回 413。
- 仅用于兼容迁移；新客户端不要依赖该返回结构，改用 API-108。

<a id="api-104"></a>

**API-104 查询投递**

- 返回 Intake 对象；接口补充派生字段 `state`：

| `state` | 条件 |
|---|---|
| `processing` | 尚未得出正常结论/异常结论（`decision` 为空且 `doi_status <> failed`） |
| `completed` | `decision` 为 `create_paper` / `create_version` / `attach_file` / `duplicate` |
| `needs_review` | `decision='needs_review'`，等待人工改判 |
| `failed` | `decision` 为 `incomplete_metadata` / `failed`，或 `doi_status='failed'` |

- 响应示例：

```json
{
  "id": "01J...",
  "channel": "by_doi",
  "actor": "alice",
  "input_value": "10.1000/xyz",
  "at": "2026-12-16T05:00:00Z",
  "file_sha256": "abc123...",
  "doi": "10.1000/xyz",
  "doi_status": "found",
  "doi_source": "from_input",
  "metadata_json": {"title": "...", "kind": "paper", "doi": "10.1000/xyz", "year": 2024, "authors": [], "journal": null, "pmid": null, "arxiv_id": null},
  "metadata_status": "ok",
  "metadata_conflict": null,
  "decision": "create_paper",
  "dedup_by": null,
  "paper_id": "01J...",
  "state": "completed"
}
```

- `state` 是只读派生字段，底层仍以 `doi_status`、`metadata_status`、`decision` 为准。
- 本阶段新建的 `intake` 必须已取得原件并对齐 `file_sha256`；示例中的 `channel=by_doi` 表示最初入口是 DOI，但创建 `intake` 时 PDF 已经拿到。

<a id="api-105"></a>

**API-105 查询投递列表**

- 过滤：`channel`、`state`、`decision`、`doi_status`、`paper_id`；分页参数 `limit`（默认 50，最大 200）与 `cursor`。
- 返回 `{"items": [Intake, ...], "next_cursor": null}`；每项与 API-104 同结构，包含派生 `state`。
- `state` 过滤按 API-104 的条件映射到数据库字段，不新增 `intake.state` 列。

<a id="api-106"></a>

**API-106 人工改判**

> **实现状态（2026-12-24）**：MVP 后置，尚未实现（`needs_review` 判重层同后置）。

```json
{"decision": "duplicate", "target_paper_id": "01J..."}
```

- 仅当当前 `decision='needs_review'` 时可调用；允许 `create_paper`、`create_version`、`duplicate`。
- `duplicate` 必须给 `target_paper_id`；其余目标文献可由服务端判定。
- 该动作只改判并重跑；数据设计没有改判人字段，本版本不额外记录改判人。
- 接收后按该次投递重跑；返回 `200` 更新后的 Intake。只改判，不合并文献行；`needs_review` 不进失败队列。

<a id="api-107"></a>

**API-107 预解析 DOI 或 URL（不创建 intake）**

> **实现状态（2026-12-24）**：MVP 后置，尚未实现（`by_doi` / `by_link` / `by_subscription` 入口同后置）。

`Content-Type: application/json`。`actor` 必填；`doi` 与 `url` 二选一，不能同时提供。

```json
{"actor": "alice", "doi": "10.1000/xyz"}
```

```json
{"actor": "alice", "url": "https://example.org/paper"}
```

- 只解析标识与元数据，返回规范化 `metadata_json`、`metadata_status` 和 `requires_pdf=true`；**不创建 `intake`，不创建 `papers`**。
- 仅提供 `doi` 时按 DOI 解析；仅提供 `url` 时解析 URL 中的 DOI/arXiv 等标识；两者都缺失或同时提供返回 400 `INVALID_ARGUMENT`。
- 若系统能从配置的可信来源取得 PDF，可在取得 PDF 后走 API-108（或内部同一文件校验流程）创建 `intake`；不能从任意用户 URL 自动下载全文，避免 SSRF。
- 外部元数据类型映射为 `metadata_json.kind`；无法判断时返回 `incomplete`，不默认写 `paper`。

<a id="api-108"></a>

**API-108 上传文件（统一入口）**

`multipart/form-data`：`file` 必填；`actor` 必填；`role` 可选（默认按文件类型推断，PDF 为 `pdf`）。

- 必须先校验文件并完整暂存：actor、安全文件名、扩展名/角色、非空、大小上限、PDF 魔数等；校验失败直接返回 400/413/415，不写 `intake`，并清理临时文件。
- 文件完整落盘、校验通过并计算 `file_sha256` 后才写 `intake` 并返回；没有原件的请求不创建 `intake` 或 `papers`。
- 返回 `202 Accepted`、`Location: /api/v1/intakes/{intake_id}` 和与 API-104 同结构的 Intake 对象；`file_sha256` 非空，初始 `state=processing`。
- 后台先做 PDF 轻量解析（XMP / Info / 首页文本 evidence），补全 `metadata_json.kind`，过元数据门禁后判重；只有新建/新版本才触发完整 MinerU 提取。无法判断 `kind` 时不默认写 `paper`。客户端轮询 `GET /intakes/{intake_id}`，直到 `state` 不是 `processing`。
- 重命名的兼容关系见 API-103。

<a id="api-group-papers"></a>

### 3.2 文献与文件（API-2xx）

**相关需求**：[FR-105](../01-需求/product-requirements.md#fr-105)、[FR-201](../01-需求/product-requirements.md#fr-201)、[FR-202](../01-需求/product-requirements.md#fr-202)、[FR-203](../01-需求/product-requirements.md#fr-203)、[FR-205](../01-需求/product-requirements.md#fr-205)、[FR-506](../01-需求/product-requirements.md#fr-506)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-201](#api-201) | `GET /papers` | 文献列表 |
| [API-202](#api-202) | `GET /papers/{paper_id}` | 文献详情 |
| [API-203](#api-203) | `GET /papers/{paper_id}/versions` | 文献版本族 |
| [API-204](#api-204) | `GET /papers/{paper_id}/files` | 文献文件 |
| [API-205](#api-205) | `POST /papers/{paper_id}/files` | 给已有文献补传原件 |
| [API-206](#api-206) | `POST /papers/{paper_id}/retract` | 人工标记撤稿 |
| [API-207](#api-207) | `GET /files/{file_id}/content` | 下载/预览文件 |
| [API-208](#api-208) | `GET /papers/by-slug/{slug}` | 按 slug 查文献 |

<a id="api-201"></a>

**API-201 文献列表**

- 过滤：`project_id`、`tag`（可重复）、`stage`、`kind`、`year`、`retracted`、`latest_only`（布尔，默认 `false`）；分页。
- `project_id` 只返回该项目启用且关联有效（`project_papers.active=1`）的文献；项目已停用时不返回结果。
- 返回 Paper 对象列表。

<a id="api-202"></a>

**API-202 文献详情**：返回 Paper 对象（含 `tags`、`stage`、`parent_id`、`retracted_at` 等全部字段）。

<a id="api-203"></a>

**API-203 版本族**：返回根行和全部版本的 Paper 列表，每项补充 `is_current` 布尔值（当前判定规则见 PRD 3.4）。

<a id="api-204"></a>

**API-204 文件列表**：返回 File 对象列表（分页）；含原件与派生文件，`role`、`sha256`、`bytes`、`stored_at`、`extraction_id` 等字段。

<a id="api-205"></a>

**API-205 给已有文献补传原件**

`multipart/form-data`：`file` 必填、`role` 可选（取值原件角色；缺省按文件类型推断，PDF 为 `pdf`）。

- 新文件归档后返回 `201` File 对象。
- 同一文献已有相同 `sha256` 的原件：返回 `200` 和已有 File，不新增行。
- PDF 补传属于同一版本换文件；后续提取/卡片过期按 PRD 第 5 章和 FR-203 处理。
- 请求本身不创建 `intake` 记录；补传的文件直接挂到该文献。

<a id="api-206"></a>

**API-206 撤稿**

```json
{"retracted_at": "2026-12-16T05:00:00Z"}
```

- `retracted_at` 可选，缺省取当前 UTC 时间。
- 返回 `200` Paper；重复撤稿返回当前值，不重复改时间。已撤稿记录不提供撤销接口。

<a id="api-207"></a>

**API-207 文件内容**

- 返回文件二进制流；`Content-Disposition: inline`（附加 `?download=1` 时作为附件）。
- PDF 支持 HTTP `Range`；文件类型按存储路径/登记角色确定。

<a id="api-208"></a>

**API-208 按 slug 查文献**：返回 Paper；不存在返回 404。

<a id="api-group-cards"></a>

### 3.3 提取与卡片（API-3xx）

**相关需求**：[FR-301](../01-需求/product-requirements.md#fr-301)、[FR-302](../01-需求/product-requirements.md#fr-302)、[FR-303](../01-需求/product-requirements.md#fr-303)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-301](#api-301) | `GET /papers/{paper_id}/extractions` | 某篇的提取尝试记录 |
| [API-302](#api-302) | `GET /extractions/{extraction_id}` | 提取详情 |
| [API-303](#api-303) | `GET /papers/{paper_id}/cards` | 某版本的语言卡片列表 |
| [API-304](#api-304) | `GET /cards/{card_id}` | 语言卡片详情与锚点 |

提取、卡片生成、校验由后台流水线自动触发；本版本不提供手工新建提取或手工生成卡片的 HTTP 接口。人工重试通过 `/failures/{id}/retry` 发起。

<a id="api-301"></a>

**API-301**：返回 Extraction 列表，按 `at` 最新在前；每项补充 `is_current` 布尔值。`assets` 随记录返回。

<a id="api-302"></a>

**API-302**：返回一条 Extraction。

<a id="api-303"></a>

**API-303**：返回该 `paper_id` 对应版本的所有语言卡片 CardSummary 列表，包括 `generating`、`failed`、`ok`、`superseded`，按语言和版本倒序；用于内部审核和版本历史查看，不强制只返回当前 ok 卡片。

<a id="api-304"></a>

**API-304**：返回 CardDetail（含 `body_json`、`anchors` 与 `review_status`）。锚点对象字段按数据设计的 `anchors` 表；锚点坐标缺失时为 `null`。

<a id="api-group-review"></a>

### 3.4 校验与复核（API-4xx）

**相关需求**：[FR-401](../01-需求/product-requirements.md#fr-401)、[FR-402](../01-需求/product-requirements.md#fr-402)、[FR-403](../01-需求/product-requirements.md#fr-403)、[FR-404](../01-需求/product-requirements.md#fr-404)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-401](#api-401) | `GET /checks` | 校验记录 |
| [API-402](#api-402) | `GET /checks/{check_id}` | 单条校验 |
| [API-403](#api-403) | `GET /reviews` | 复核工单列表 |
| [API-404](#api-404) | `GET /reviews/{review_id}` | 工单详情 |
| [API-405](#api-405) | `POST /reviews/{review_id}/start` | 领取/开始处理 |
| [API-406](#api-406) | `POST /reviews/{review_id}/decision` | 提交复核决定 |

<a id="api-401"></a>

**API-401**：过滤 `paper_id`、`card_id`、`anchor_id`、`verdict`、`source`；分页。返回完整历史，按 `at` 倒序。每条 Check 字段按数据设计。

<a id="api-402"></a>

**API-402**：返回一条 Check。

<a id="api-403"></a>

**API-403**：过滤 `kind`、`status`、`paper_id`、`card_id`、`reviewer`；分页。

<a id="api-404"></a>

**API-404**：Review 对象；当 `check_id` 非空时补充 `check`（含两侧快照）；`kind=version` 时补充同组未结工单列表 `group`。

<a id="api-405"></a>

**API-405**：

```json
{"reviewer": "bob"}
```

- `pending → in_review`；返回 200 更新后的工单。
- `kind=version` 时，同组未结工单（同一新版本 `paper_id`）一起进入 `in_review` 并记录 `reviewer`；`kind=card` 只影响本条。
- 已结单工单返回 409 `INVALID_STATE`。

<a id="api-406"></a>

**API-406**：

```json
{"decision": "approve", "comment": "数字与原文一致", "reviewer": "bob"}
```

- `decision` 为 `approve` 或 `reject`；仅允许 `pending`/`in_review` 的工单。
- `kind=card`：写入 `source=human` 的 `checks` 记录，更新锚点状态（通过 `verified`、驳回 `disputed`）；驳回触发同语言卡片重写；关闭工单。
- `kind=version`：同组未结工单一起关闭；通过时旧版本当前 `ok` 语言卡片全部置 `superseded` 并放行新版本后续处理；驳回时保留旧卡，新版本保持 `archived`。
- 返回 `200`，含更新后的工单及受影响的锚点/卡片编号。
- 重复裁决已结单工单返回 409 `INVALID_STATE`。

<a id="api-group-projects"></a>

### 3.5 项目（API-5xx）

**相关需求**：[FR-501](../01-需求/product-requirements.md#fr-501)、[FR-502](../01-需求/product-requirements.md#fr-502)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-501](#api-501) | `GET /projects` | 项目列表 |
| [API-502](#api-502) | `POST /projects` | 新建项目 |
| [API-503](#api-503) | `GET /projects/{project_id}` | 项目详情 |
| [API-504](#api-504) | `PATCH /projects/{project_id}` | 修改项目/启停 |
| [API-505](#api-505) | `GET /projects/{project_id}/papers` | 项目文献关联 |
| [API-506](#api-506) | `PUT /projects/{project_id}/papers/{paper_id}` | 添加或恢复关联 |
| [API-507](#api-507) | `DELETE /projects/{project_id}/papers/{paper_id}` | 取消关联（软取消） |

<a id="api-501"></a>

**API-501**：过滤 `active`；分页。
<a id="api-502"></a>

**API-502**：`{"name":"...", "note":"..."}`；返回 `201` Project。名称唯一冲突返回 409 `CONFLICT`。
<a id="api-503"></a>

**API-503**：返回 Project。
<a id="api-504"></a>

**API-504**：可改 `name`、`note`、`active`；返回 `200`。停用项目不参与检索过滤，不物理删除。
<a id="api-505"></a>

**API-505**：过滤 `active`、`role`；分页。每项为 ProjectPaper 字段，额外带 `paper` 摘要（`paper_id`、`slug`、`title`、`kind`、`year`、`stage`、`retracted_at`）。
<a id="api-506"></a>

**API-506**：

```json
{"role": "core"}
```

- `role` 取 `core`、`reference`、`to_read`。
- 不存在则创建关联（`active=1`）；已存在但 `active=0` 则恢复同一行并更新角色。返回 `200`。
- 同一项目+文献不产生第二行。
<a id="api-507"></a>

**API-507**：把关联 `active` 置 0 并返回 `200`；不删行；不存在的关联返回 404。

<a id="api-group-index"></a>

### 3.6 索引（API-6xx）

**相关需求**：[FR-503](../01-需求/product-requirements.md#fr-503)、[FR-504](../01-需求/product-requirements.md#fr-504)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-601](#api-601) | `GET /index-builds` | 构建列表 |
| [API-602](#api-602) | `GET /index-builds/current` | 当前构建 |
| [API-603](#api-603) | `POST /index-builds` | 发起构建 |
| [API-604](#api-604) | `GET /index-builds/{build_id}` | 构建详情 |
| [API-605](#api-605) | `POST /index-builds/{build_id}/set-current` | 指定当前构建/回退 |

<a id="api-601"></a>

**API-601**：过滤 `scope`、`ok`、`is_current`；分页，按 `started_at` 倒序。返回 IndexBuild（含补充字段）。
<a id="api-602"></a>

**API-602**：返回当前 IndexBuild；没有当前构建返回 404 `NOT_FOUND`。
<a id="api-603"></a>

**API-603**：

```json
{"scope": "full", "paper_id": null}
```

- `scope` 取 `full`、`incremental`、`paper`；`paper` 时必须提供 `paper_id`。
- 返回 `202 {"index_build_id":"01J..."}`。同一 target 已有运行中构建返回 409 `CONFLICT`。
- `incremental` 要求已有当前构建且模型/配置未变化；`paper` 只处理指定当前版本的卡片变更，结果仍是完整快照。
- 模型或配置哈希变化必须使用 `full`；否则返回 409 `INVALID_STATE`。
- 成功完成后自动成为当前构建；失败不改变当前构建。
<a id="api-604"></a>

**API-604**：返回 IndexBuild。
<a id="api-605"></a>

**API-605**：仅允许成功完成的构建；返回更新后的 IndexBuild（被指定的构建和原当前构建信息）。对已失败/未完成构建返回 409 `INVALID_STATE`。调用不会重建向量。

<a id="api-group-qa"></a>

### 3.7 阅读、检索与问答（API-7xx）

**相关需求**：[FR-505](../01-需求/product-requirements.md#fr-505)、[FR-506](../01-需求/product-requirements.md#fr-506)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-701](#api-701) | `GET /knowledge-cards` | 知识卡片列表（每篇一张） |
| [API-702](#api-702) | `GET /knowledge-cards/{paper_id}` | 知识卡片详情 |
| [API-703](#api-703) | `POST /search` | 向量检索（不生成答案） |
| [API-704](#api-704) | `POST /qa` | 检索 + 生成带出处答案 |
| [API-705](#api-705) | `GET /chat-logs` | 问答记录/会话历史 |

<a id="api-701"></a>

**API-701**：过滤 `project_id`、`tag`（可重复）、`stage`；分页。仅返回当前版本且至少有一种语言 `ok` 的文献族；不要求卡片当前可索引，但响应带 `indexable`。撤稿文献不返回。
<a id="api-702"></a>

**API-702**：返回单篇知识卡片详情；`paper_id` 必须是当前版本。至少一种语言卡片为 `ok`；否则 404。返回结构见 2.2 节；补充 `authors`、`journal`、`parent_id`、`retracted_at` 等 Paper 字段。
<a id="api-703"></a>

**API-703**：

```json
{
  "query": "抗体亲和力的关键结果是什么？",
  "filters": {"project_id": null, "tags": ["antibody-design"], "stage": null},
  "top_k": 20
}
```

- `top_k` 默认 20（`search.top_k_default`），最大 50（`search.top_k_max`）。过滤语义同 API-201；`tags` 组内 OR，不同字段 AND。
- 使用当前索引构建，只返回满足 PRD 3.5 节索引谓词的卡片；返回 `hits`（结构见 2.3）和 `index_build_id`。
- 纯检索不写 `chat_log`。

<a id="api-704"></a>

**API-704**：

```json
{
  "question": "抗体亲和力的关键结果是什么？",
  "session_id": "01J...",
  "filters": {"project_id": null, "tags": [], "stage": null},
  "top_k": 20
}
```

- `session_id` 可选；没有则新建 ULID 并返回；有则沿用。`chat_log` 会记录问题、回答、过滤条件、命中和索引构建。
- `top_k` 默认值与上限同 API-703（默认 20，最大 50）。
- 返回 2.3 节的问答响应；送入模型的命中片段受 `search.qa_context_max_tokens` 上下文预算约束（规则见 2.3 节）。
- 无命中时：200、`answer` 为固定无命中提示、`citations=[]`、`retrieval.hits=[]`、`model=null`；仍写 `chat_log`。
- 模型调用失败：502 `UPSTREAM_FAILED`，可写 `chat_log` 记录 `answer=null`；不自动重试，用户重新提问生成新记录。

<a id="api-705"></a>

**API-705**：过滤 `session_id`（可重复）、`index_build_id`；分页，按 `at` 倒序。返回 ChatLog 对象，用于会话回放和质检。

<a id="api-group-subscriptions"></a>

### 3.8 订阅（API-8xx）

**相关需求**：[FR-601](../01-需求/product-requirements.md#fr-601)、[FR-602](../01-需求/product-requirements.md#fr-602)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-801](#api-801) | `GET /subscriptions` | 订阅列表 |
| [API-802](#api-802) | `POST /subscriptions` | 新建订阅 |
| [API-803](#api-803) | `GET /subscriptions/{sub_id}` | 订阅详情 |
| [API-804](#api-804) | `PATCH /subscriptions/{sub_id}` | 修改订阅/启停 |
| [API-805](#api-805) | `POST /subscriptions/{sub_id}/sync` | 人工触发一次同步 |

<a id="api-801"></a>

**API-801**：过滤 `active`；分页。
<a id="api-802"></a>

**API-802**：

```json
{"kind": "author", "value": "Some Author", "project_id": "01J...", "active": true}
```

- `kind` 取 `author`、`topic`、`journal`；`value`、`project_id` 必填（项目须存在）；返回 `201` Subscription。
<a id="api-803"></a>

**API-803**：返回 Subscription。
<a id="api-804"></a>

**API-804**：可改 `value`、`project_id`、`active`；不能直接改 `cursor`、`last_ok_at`、`last_error`（只读，由轮询改写）。返回 200。
<a id="api-805"></a>

**API-805**：触发一次与定时轮询同语义的同步；返回 202。成功/失败结果通过订阅状态和失败队列查看；不传游标（从当前 `cursor` 开始）。
同一订阅已有同步任务在运行时返回 409 `CONFLICT`。

<a id="api-group-ops"></a>

### 3.9 运维（API-9xx）

**相关需求**：[FR-701](../01-需求/product-requirements.md#fr-701)、[FR-702](../01-需求/product-requirements.md#fr-702)、[FR-703](../01-需求/product-requirements.md#fr-703)

| 编号 | 方法与路径 | 用途 |
|---|---|---|
| [API-901](#api-901) | `GET /failures` | 失败队列 |
| [API-902](#api-902) | `GET /failures/{failure_id}` | 失败详情 |
| [API-903](#api-903) | `POST /failures/{failure_id}/retry` | 人工重试 |
| [API-904](#api-904) | `GET /stats/overview` | 只读统计 |
| [API-905](#api-905) | `GET /backups` | 备份记录 |
| [API-906](#api-906) | `GET /backups/{backup_id}` | 备份详情 |
| [API-907](#api-907) | `POST /backups` | 触发备份 |

<a id="api-901"></a>

**API-901**：过滤 `module`、`resolved`（布尔）、`pending_manual`（布尔，即 `attempts>=3` 且未解决）；分页，按 `first_seen_at` 倒序。返回 Failure 列表。
<a id="api-902"></a>

**API-902**：返回 Failure。
<a id="api-903"></a>

**API-903**：
- 未解决项可调用（包括 `attempts>=3`）；已解决返回 409 `INVALID_STATE`；正在重跑时返回 409 `CONFLICT`。
- 返回 `202` 及更新后的 Failure；接口把该项排入重试调度，`attempts` 在重跑开始时继续累计，成功后写 `resolved_at`。模块重跑单元由 PRD FR-701 决定。
<a id="api-904"></a>

**API-904**：
- 查询参数 `from`、`to`（UTC 时间，可选）；返回 PRD 7.3 节制定的指标：DOI 提取率、按来源统计、新增/版本、元数据合格率、待人工失败数、问答命中率。待人工失败数按当前快照，其他按时间窗口内记录计算。
- 只读，不写业务表。
<a id="api-905"></a>

**API-905**：过滤 `kind`、`ok`；分页。返回 Backup 列表。
<a id="api-906"></a>

**API-906**：返回 Backup。
<a id="api-907"></a>

**API-907**：

```json
{"kind": "db"}
```

- `kind` 取 `db`、`files`、`config`；返回 `202 {"backup_id":"01J..."}`；异步完成，通过 API-906 查看。
- 备份失败保留记录，不覆盖上次成功；`files` 只备份原件。

**恢复操作**：不在线 HTTP 接口中提供。恢复会替换数据库/文件/配置，必须按工程规范中的受控运维流程停机执行；恢复选项为最近一条 `ok` 的对应类型备份，校验规则见 PRD FR-703 与工程规范。

**健康检查**：`GET /healthz`（不带版本号）返回 `200 {"status":"ok"}`，仅用于部署探活。

## 4. 外部依赖接口

外部提供方由配置决定；下列契约固定，具体 SDK/HTTP 实现放到适配器层。外部调用失败如果是异步流程中的失败，写 `failures` 并按首次失败重试规则处理；同步接口调用失败映射为本文错误结构。

### 4.1 元数据来源

- **CrossRef**：按 DOI 获取元数据；返回的 `message` 原文写入 `raw_metadata_crossref`（删除 `reference` 数组后保留）。无记录时回退 PubMed。
- **PubMed**：CrossRef 无记录时按 DOI/标识获取元数据，原文写入 `raw_metadata_pubmed`。
- **arXiv**：按可用的 arXiv URL/编号解析标识和元数据；解析出的 DOI 再走 CrossRef。具体实现可配置；解析失败不等于 DOI 查询失败，按 `doi_status` 规则处理。
- 适配器需要区分：无记录（不重试或回退）、暂时失败（重试）、限流（退避）、响应格式不合法（按失败处理）。

### 4.2 大模型

统一模型适配器接口：

| 调用 | 输入 | 输出（需通过结构校验） | 用途 |
|---|---|---|---|
| 卡片生成 | 目标语言、提取正文、版式/页码信息、`domains` 词表、已有卡片（重写时） | `title`、`tldr`、四节 `blocks`、`tags`、`domain_tags` | FR-301、FR-302 |
| 自动校验 | 卡片段落文本、原文快照 | `verdict`（`pass`/`fail`/`uncertain`）、`reason` | FR-401 |
| 问答 | 问题、检索命中的卡片/分块 | `answer`、引用命中的 `chunk_id`/`block_id`（不得引用未命中内容） | FR-505 |

- 卡片生成输出中的每个有出处的段落附带证据候选（`kind=number` 时含 `quote`、`value`、`unit`；`kind=text` 时含 `quote`）。服务端用提取的 `layout` 将证据解析成锚点（页码/坐标/原文）；解析不到证据的候选不得写入 `body_json` 的 `refs`；无法建立必需锚点的生成结果按失败处理并重试/转人工（失败不应静默丢证据）。
- `tags` 为 3–5 个自由标签；`domain_tags` 只能取配置 `domains` 中实际存在的词条，服务端二次校验后合并、规范化、去重。`domains` 不是自由标签白名单。
- 模型名/版本写入 `cards.model` 或 `checks.model`；问答模型写入 `chat_log.model`。模型调用超时、限流、结构不合法按失败处理；校验失败不写假结论。
- 提示词和模型供应商、密钥由部署配置决定；不通过 HTTP 接口暴露。

### 4.3 嵌入模型

- 输入文本数组，返回同顺序的向量数组；维度必须与当前 `index_builds.embedding_dim` 一致。
- 索引构建使用 `index_builds.embed_model`/`embed_version`/`config_hash`；更换模型或配置必须全量构建。检索时使用当前构建的同一嵌入模型生成查询向量。

### 4.4 订阅源

订阅源适配器按 `kind`/`value` 提供：

- `poll(cursor) → {items, next_cursor}`：返回本次发现条目；每项至少含可解析的条目标识。
- `resolve(item_id) → {doi?, url?, metadata?}`：将发现项解析为可入库的投递信息。
- 只有在本次轮询完成后才把 `cursor` 推进到 `next_cursor`；失败保持原值。
- 具体来源（作者/主题/期刊对应的数据服务）由配置决定；适配器必须能在重试时重新解析同一区间，不能因进程重启丢区间。

### 4.5 提取与存储

- PDF/正文/版式/图表提取器是内部适配器；输出映射到 `extractions.text_file_id`、`layout_file_id`、`assets` 及 `files`，不单独暴露 HTTP 接口。
- 存储根目录、备份目标由部署配置决定；文件写入、哈希和失败清理按工程规范执行。

<a id="data-sync"></a>

## 5. 数据设计同步事项

以下同步项已回写到数据设计；后续接口或数据字段变更须保持本节、PRD 第 8 章和数据设计一致：

1. `index_builds` 增加当前构建标识（例如 `is_current`，同一 target 唯一），当前索引不再按“最新 `ok`”推断。
2. `index_builds.ok`、`backups.ok` 在运行中允许为 `NULL`；失败为 `false`，成功为 `true`。接口的 `state` 由 `ok`/`finished_at` 计算。
3. `chat_log.answer`、`chat_log.model` 在无命中或模型调用失败时允许为 `NULL`；无命中时 `answer` 使用固定提示、`model=null`。
4. `reviews` 的版本工单组按同一新版本 `paper_id` 识别；无需新增字段，但需在数据设计中明确“同组一次决定”的规则。
5. `files.role` 的上传选择：`POST /intakes/file` 与补传接口可带原件 `role`，服务端按文件类型校验；缺省按 PDF/文件类型推断。旧兼容入口见 API-103。
6. PRD 8.3 列出的数据同步项（标签、可索引谓词、撤稿、失败重试等）也已在数据设计落地。

## 6. 实现与文档联动

- FastAPI/Pydantic 的模型字段应与本文及数据设计保持一致；实现后由应用自动导出 OpenAPI 3.1，接口编号作为稳定 `operationId` 前缀。本文是当前阶段的契约源，避免手工维护第二份字段表。
- 修改接口时同步修改本文、PRD 的验收项和数据设计（如涉及字段/状态）。
- 文件上传、错误码、孤儿任务恢复、幂等/失败重试等工程实现细节见《CLB 工程规范》。
