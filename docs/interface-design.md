# CLB 接口设计文档

> 本文定义 CLB 的 HTTP 接口契约，是前端、后端、联调和测试共同使用的协议来源。
>
> 业务规则以[产品需求文档](product-requirements.md)为准，字段和约束以[数据与记录设计](data-design.md)为准，实现约定以[工程规范](engineering-standards.md)为准。本文只定义 HTTP 协议、接口视图和管理映射，不重复上述文档中的规则。
>
> 编写和维护方式见[接口文档规范](api-documentation-standard.md)。当前契约载体为 Markdown；实现后由 FastAPI 导出 OpenAPI 3.1 作为机器契约，Postman 集合从契约导入，不单独作为字段定义的来源。

## 关系拓扑 {: #interface-topology }

```mermaid
flowchart LR
  classDef user fill:#e8f5e9,stroke:#2e7d32,color:#1b5e20
  classDef chain fill:#e8eaf6,stroke:#3949ab,color:#1a237e
  classDef support fill:#e0f7fa,stroke:#00838f,color:#006064
  classDef ops fill:#fff3e0,stroke:#ef6c00,color:#e65100

  U["用户 / 管理端"]:::user
  subgraph content[内容主链路]
    direction LR
    I["收件 Intake<br/>API-1xx"]:::chain
    P["文献 Papers / 文件 Files<br/>API-2xx"]:::chain
    C["提取 Extractions / 卡片 Cards / 锚点 Anchors<br/>API-3xx"]:::chain
    V["校验 Checks / 复核 Reviews<br/>API-4xx"]:::chain
    X["索引构建 IndexBuilds<br/>API-6xx"]:::chain
    R["知识卡片 / 检索 / 问答<br/>API-7xx"]:::chain
  end
  subgraph supporting[支撑域]
    direction TB
    S["订阅 Subscriptions<br/>API-8xx"]:::support
    J["项目 Projects<br/>API-5xx"]:::support
    O["失败 / 备份<br/>API-9xx"]:::ops
  end

  U -->|投递| I
  U -->|浏览 / 检索 / 提问| R
  U -->|复核| V
  S -->|发现条目| I
  I -->|判重、建档| P
  P -->|原件归档| C
  C -->|卡片与锚点| V
  V -->|可索引卡片| X
  X -->|当前索引| R
  J -.->|项目关联与过滤| P
  J -.->|项目上下文| R
  O -.->|失败重试| I
  O -.->|备份| X
```

*图中实线为内容主流程，虚线为支撑关系；颜色用于区分用户、内容主链路、支撑域和运维。完整业务对象与流程图见 [PRD 3.1](product-requirements.md#31)。*

## 1 文档信息

| 项 | 内容 |
|---|---|
| API 版本 | v1，基础路径 `/api/v1` |
| 文档状态 | 草案 |
| 契约载体 | Markdown；实现后由 OpenAPI 3.1 接管 |
| 最近更新 | 2026-12-22 |
| 关联文档 | 产品需求、数据与记录设计、工程规范、接口文档规范 |
| 接口规模 | 本期业务接口 53 个；后续版本业务接口 1 个；基础设施端点 1 个 |

## 2 通用约定

### 2.1 路径、格式与公共类型

- 业务接口基础路径为 `/api/v1`；`GET /healthz` 是不带版本号的部署探活端点。
- JSON 请求和响应使用 UTF-8；普通接口使用 `application/json`，文件上传使用 `multipart/form-data`。
- 时间使用 UTC ISO-8601 文本，例如 `2026-12-16T05:00:00Z`；标识使用 ULID。
- JSON 列以 JSON 对象或数组返回，不返回二次转义的字符串；数据库 `0/1` 标志在接口中暴露为布尔值；无值返回 `null`，不用空串占位。
- 除通用 HTTP 头外，只接受请求表中列出的业务参数；未列出 `body` 或 `formData` 的接口不接收请求体。查询参数中的布尔值使用 `true`、`false`。
- 字段名用 `snake_case`；枚举值区分大小写。业务字段的名称、含义和约束沿用数据设计，API 补充字段在[第 3 节](#3)定义。
- 创建或提交接口返回的 `<resource>_id` 与对象主键对应关系：`intake_id` ↔ `Intake.id`、`index_build_id` ↔ `IndexBuild.id`、`backup_id` ↔ `Backup.id`、`sub_id` ↔ `Subscription.sub_id`。
- 路径参数的类型按下表解析；接口详情的请求表列出本接口实际使用的路径参数，类型与下表一致：

| 参数 | 类型 | 说明 |
|---|---|---|
| `intake_id`、`paper_id`、`file_id`、`extraction_id`、`card_id`、`check_id`、`review_id`、`project_id`、`build_id`、`failure_id`、`backup_id`、`sub_id` | string(ulid) | 数据设计中的系统生成主键；`build_id` 对应 `index_builds.id` |
| `slug` | string | 文献短名，唯一 |

### 2.2 列表、分页与过滤

- 本版本所有列表接口都返回 `CursorPage<T>`：`{"items": [...], "next_cursor": string|null}`。不返回裸数组。
- 列表接口统一接受 `limit`（integer，默认 50，最大 200）和 `cursor`（不透明 string）；省略 `cursor` 取第一页，没有更多数据时 `next_cursor` 为 `null`；接口详情在请求表中逐项列出这两个参数。
- `GET` 查询参数中的多值过滤使用同名参数重复表达，例如 `?keyword=a&keyword=b`，不使用逗号拼接。同一字段多值为 OR；不同字段之间为 AND。
- 各列表接口列出的过滤参数之外，不再接受未声明的过滤语义。过滤参数的枚举值沿用数据设计中对应字段的取值。
- 每个列表接口在说明中给出排序；未明确说明时按最新记录在前排序。分页必须使用稳定排序；非法 `limit` 或 `cursor` 返回 `400 INVALID_ARGUMENT`。
- 过滤参数只影响查询结果，不改变资源状态；写接口不使用列表过滤参数。

### 2.3 错误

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
| 400 | `INVALID_ARGUMENT` | 参数缺失、格式错误、枚举值非法或请求体不合法 |
| 404 | `NOT_FOUND` | 资源或路由不存在 |
| 405 | `METHOD_NOT_ALLOWED` | 路径存在但不支持该 HTTP 方法 |
| 409 | `CONFLICT` | 唯一约束冲突、并发创建冲突、同一目标已有运行中任务 |
| 409 | `INVALID_STATE` | 资源当前状态不允许该操作 |
| 409 | `INDEX_NOT_AVAILABLE` | 没有当前可用索引，无法检索或问答 |
| 413 | `FILE_TOO_LARGE` | 上传文件超过大小限制 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 上传文件类型不允许 |
| 416 | `RANGE_NOT_SATISFIABLE` | 文件下载的 `Range` 范围无效 |
| 429 | `RATE_LIMITED` | 上游调用限流，`retryable=true` |
| 502 | `UPSTREAM_FAILED` | 同步调用外部服务失败，`retryable` 按具体错误 |
| 500 | `INTERNAL_ERROR` | 未分类内部错误 |

- `error.code` 是稳定判断依据，`message` 只供人阅读；客户端不按 `message` 分支。
- `details` 为对象或 `null`，可附 `request_id`、资源编号、上游错误摘要等，不返回堆栈、密钥或服务器内部路径。
- 所有非 2xx 响应（包括框架生成的 404、405、参数校验错误）都必须使用上述结构。实现必须把 FastAPI/Pydantic 默认的 422 校验错误转换为 `400 INVALID_ARGUMENT`，不得在契约中保留 422。
- 本版本不做认证，不定义 401/403 错误。

### 2.4 异步、幂等与并发

- 提交类异步接口返回 `202 Accepted` 和资源编号；`202` 仅表示已受理，完成状态通过对应的 GET 接口查询。后台失败写入 `failures`，提交接口不因后台失败改写本次 HTTP 响应。
- 同步问答的模型调用或引用校验失败返回 `502 UPSTREAM_FAILED`，可写一条 `answer=null` 的 `chat_log`；用户重新提问，不自动重跑、不进入失败队列。
- 本版本不提供通用 `Idempotency-Key`。重复投递会各自留下 `intake` 记录，但业务唯一约束和判重流程保证不重复建立文献或文件；同一文献内 `sha256` 相同的文件不重复登记。
- 项目关联使用 `PUT`，重复调用按目标状态幂等；撤稿、指定当前构建在目标状态已达成时按已生效处理；取消项目关联对已取消的关联也按目标状态处理。调用不存在的资源仍返回 `404`。
- 同一索引 target 已有运行中的构建、同一订阅已有运行中的同步、同一失败项正在重跑时返回 `409 CONFLICT`；已结单工单再次领取或裁决返回 `409 INVALID_STATE`。

### 2.5 文件

- 上传字段名固定为 `file`；`role` 可选，只接受原件角色 `pdf`、`supplement`、`dataset`、`code`。省略 `role` 时按文件类型推断（PDF 为 `pdf`）。
- 类型白名单、单文件大小上限、存储根目录由部署配置决定。类型不允许返回 `415 UNSUPPORTED_FILE_TYPE`；超过大小返回 `413 FILE_TOO_LARGE`；`role` 与文件类型不匹配返回 `400 INVALID_ARGUMENT`。
- 文件完整写入后才返回；`sha256` 和 `bytes` 由服务端计算，不信任客户端提供的路径、哈希、大小或文件名。
- `GET /api/v1/files/{file_id}/content` 返回二进制流，媒体类型按登记角色/文件确定。`?download=true` 使用 `Content-Disposition: attachment`，否则为 `inline`。PDF 支持 HTTP `Range`：成功分片返回 `206`，无效范围返回 `416`，并返回 `Accept-Ranges: bytes`、`Content-Range`。
- 文件元数据使用 `File` 模型；该模型包含内部 `path`。本系统运行在内网受信任网络，不直接暴露公网；对外使用时不返回该字段。

### 2.6 认证与操作者字段

- 本期是单机、内网、受信任服务：不提供登录、注册、token、用户或权限接口，不返回 401/403 认证语义，不得直接暴露公网。
- 用户投递接口必须传 `actor`（string）；可选 `project_id` 必须是存在且 `active=true` 的项目。提交时项目不存在返回 `404`，已停用返回 `409 INVALID_STATE`，校验失败时不写 `intake`。
- 复核领取和裁决必须传 `reviewer`（string），写入 `reviews.reviewer`。`actor`/`reviewer` 只是调用方传入的名称，不作为身份认证。
- 数据设计没有操作者字段的动作不强制传操作者，也不额外记录；系统订阅以 `ai:<sub_id>` 作为 `intake.actor`。

### 2.7 版本、编号与文档维护

- `API-xxx` 是稳定编号，不重排、不复用；OpenAPI 的 `operationId` 以 `API-xxx` 开头，当前直接使用 `API-xxx`。本文接口标题的锚点与编号一致。
- 生命周期使用 `本期`、`后续版本`、`待确认`、`已废弃`；本文档状态使用 `草案`、`已冻结`。
- 接口按业务资源分组。一个接口可以关联多个需求，一个需求可以出现在多个接口行；需求映射以[第 4 节](#4)总览为维护入口，接口详情同步列出同一组需求，不按需求拆接口。
- 当前阶段以本文为契约源；实现后 OpenAPI 3.1 接管机器契约。行为或协议变更时，同一次变更同步 PRD、数据设计、本文、工程规范和测试。
- 路径主版本为 v1；响应字段的新增保持兼容，删除、改名、改类型等破坏性变更必须升主版本。

## 3 共享模型

业务字段的名称、含义和约束以[数据与记录设计](data-design.md)为准。本节只定义接口视图、API 补充字段、包裹对象和 API 专属枚举。

### 3.1 表行视图

| 模型 | 定义 |
|---|---|
| `Intake` | [`intake`](data-design.md#intake) 表全部字段，排除 `raw_metadata_crossref`、`raw_metadata_pubmed` |
| `Paper` | [`papers`](data-design.md#papers) 表全部字段 + `retracted`；后续启用全文获取后增加 `fulltext_state` |
| `PaperVersion` | `Paper` + `is_current` |
| `File` | [`files`](data-design.md#files) 表全部字段 |
| `Extraction` | [`extractions`](data-design.md#extractions) 表全部字段 + `is_current` |
| `Anchor` | [`anchors`](data-design.md#anchors) 表全部字段 |
| `Check` | [`checks`](data-design.md#checks) 表全部字段 |
| `Review` | [`reviews`](data-design.md#reviews) 表全部字段 |
| `ReviewDetail` | `Review` + `check` + `group` |
| `Project` | [`projects`](data-design.md#projects) 表全部字段 |
| `PaperSummary` | `paper_id`、`slug`、`title`、`kind`、`year`、`stage`、`retracted_at` |
| `ProjectPaper` | [`project_papers`](data-design.md#project_papers) 表全部字段 + `paper`（`PaperSummary`） |
| `IndexBuild` | [`index_builds`](data-design.md#index_builds) 表全部字段 + `state` |
| `Subscription` | [`subscriptions`](data-design.md#subscriptions) 表全部字段 |
| `Failure` | [`failures`](data-design.md#failures) 表全部字段 |
| `Backup` | [`backups`](data-design.md#backups) 表全部字段 + `state` |
| `ChatLog` | [`chat_log`](data-design.md#chat_log) 表全部字段 |

API 补充字段：

| 字段 | 所在模型 | 类型 | 说明 |
|---|---|---|---|
| `retracted` | `Paper` | boolean | `retracted_at` 非空时为 `true` |
| `fulltext_state` | `Paper` | string(enum) | 后续启用全文获取后才有；值见 PRD 6.3 |
| `is_current` | `PaperVersion` | boolean | 当前版本，判定见 PRD 3.4 |
| `is_current` | `Extraction` | boolean | 同篇最新 `status=ok` 且 `text_file_id` 非空的提取 |
| `state` | `IndexBuild`、`Backup` | string(enum) | `running`、`succeeded`、`failed`；运行中 `ok=null`、`finished_at=null`，成功 `ok=true`，失败 `ok=false` |
| `review_status` | `CardSummary`、`CardDetail` | string(enum) | `none`、`open`、`rejected`、`approved`，计算规则见 3.2 |
| `indexable` | `CardSummary`、`CardDetail` | boolean | 按 PRD 3.5 计算；中文译本还要求自身及来源英文主卡片满足条件 |
| `check` | `ReviewDetail` | `Check` 或 `null` | `check_id` 非空时返回对应校验（含两侧快照），否则为 `null` |
| `group` | `ReviewDetail` | `array<Review>` | `kind=version` 时为同组未结版本工单；否则为空数组 |
| `paper` | `ProjectPaper` | `PaperSummary` | 关联文献的摘要 |

### 3.2 卡片与知识卡片

字段展示、元数据和卡片内容要求见[卡片内容规范](card-content-standard.md)。

`CardSummary`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `card_id` | string(ulid) | 否 | 卡片编号 |
| `paper_id` | string(ulid) | 否 | 所属文献 |
| `lang` | string(enum) | 否 | `en`、`zh` |
| `source_card_id` | string(ulid) | 是 | 中文译本指向的英文主卡片；英文主卡片为 `null` |
| `version` | integer | 否 | 同语言重写时递增 |
| `status` | string(enum) | 否 | `generating`、`ok`、`failed`、`superseded` |
| `tldr` | string | 否 | 一句话摘要 |
| `source_extraction_id` | string(ulid) | 否 | 来源提取 |
| `created_at` | string(date-time) | 否 | 生成时间 |
| `review_status` | string(enum) | 否 | `none`、`open`、`rejected`、`approved` |
| `indexable` | boolean | 否 | 当前可索引性 |

`CardDetail` = `CardSummary` + `body_json`（object） + `anchors`（`array<Anchor>`）。`body_json` 结构见数据设计；中文译本的 `anchors` 来自来源英文主卡片。

`review_status` 计算：无工单为 `none`；存在 `pending`/`in_review` 工单为 `open`；否则存在 `rejected` 工单为 `rejected`；否则为 `approved`。

知识卡片是产品层视图：

| 模型 | 定义 |
|---|---|
| `KnowledgeCardLanguage` | `lang`、`card_id`、`source_card_id`、`version`、`tldr`、`review_status`、`indexable` |
| `KnowledgeCard` | `paper_id`、`slug`、`title`、`kind`、`year`、`stage`、`keywords`（`array<string>`）、`domains`（`array<string>`）、`authors`、`journal`、`doi`、`primary_lang`（固定 `en`）、`languages`（`array<KnowledgeCardLanguage>`） |
| `KnowledgeCardLanguageDetail` | `KnowledgeCardLanguage` + `source_extraction_id`、`source_hash`、`model`、`body_json`、`anchors` |
| `KnowledgeCardDetail` | `KnowledgeCard` + `parent_id`、`retracted_at`；`languages` 改为 `array<KnowledgeCardLanguageDetail>` |

`KnowledgeCard.title` 是文献题名（`papers.title`），所有语言视图共用。`keywords` 是文章作者关键词，保留原文语言和写法、不由模型生成；`domains` 只含配置命中的领域词条；两者分别返回、各自去重。`authors` 使用 `papers.authors` 结构，`journal`、`doi` 可为 `null`。

- 列表每篇文献族只返回当前版本且英文主卡片 `status=ok` 的一条；中文译本可用时一并返回，不单独决定列表是否存在。
- 详情中 `languages` 只包含 `status=ok` 的可用语言；中文不可用时只用英文，不伪造中文。翻译过程状态通过 API-303 查询。
- 旧版本卡片不进入知识卡片对象；查询旧版本使用 API-303。
- 中文译本的 `body_json` 保持英文主卡片的节 key、`block_id`、`citations` 数量与顺序、`refs`、数字和单位，`after` 为中文正文中的唯一对应文本；`source_card_id` 指向同篇、同提取的英文主卡片。

### 3.3 检索与问答

`SearchFilters`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `project_id` | string(ulid) | 是 | 项目过滤；省略或为 `null` 不过滤 |
| `keywords` | array<string> | 是 | 关键词/研究领域过滤，同时匹配 `papers.keywords` 与 `papers.domains`；同字段多值为 OR |
| `stage` | string(enum) | 是 | 文献进度过滤 |

`SearchHit`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `chunk_id` | string(ulid) | 否 | 命中分块 |
| `card_id` | string(ulid) | 否 | 命中语言卡片 |
| `paper_id` | string(ulid) | 否 | 命中文献 |
| `lang` | string(enum) | 否 | 实际命中语言 |
| `block_id` | string | 否 | 命中段落 |
| `score` | number | 否 | 相似度分数 |
| `text` | string | 否 | 命中文本 |
| `review_status` | string(enum) | 否 | 卡片复核状态 |
| `anchors` | array<Anchor> | 否 | 卡片锚点，可为空数组 |

`SearchResult` = `hits`（`array<SearchHit>`） + `index_build_id`（string(ulid)）。

`QAResponse`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `chat_log_id` | string(ulid) | 否 | 问答记录编号 |
| `session_id` | string(ulid) | 否 | 会话编号 |
| `answer` | string | 是 | 无命中时为固定提示；模型失败时可写 `null` |
| `citations` | array<Citation> | 否 | 引用，只能指向本次命中内容 |
| `index_build_id` | string(ulid) | 否 | 实际使用的当前构建 |
| `model` | string | 是 | 回答模型；无命中时不调用模型，为 `null` |
| `retrieval` | object | 否 | `{filters: SearchFilters, hits: array<RetrievalHit>}` |

`Citation`：`chunk_id`、`card_id`、`paper_id`、`block_id`、`anchor_ids`（`array<string(ulid)>`）。

`RetrievalHit`：`chunk_id`、`card_id`、`score`。

问答规则：

- 答案只引用本次命中内容；引用校验不通过按失败处理。
- 命中为空时返回 `200`、固定无命中提示、`citations=[]`、`retrieval.hits=[]`、`model=null`，仍写 `chat_log`，不调用模型。
- 检索接口返回 `hits` 和 `index_build_id`，不写 `chat_log`。

### 3.4 结果和统计对象

`ReviewDecisionResult`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `review` | `ReviewDetail` | 否 | 本次裁决后的工单 |
| `affected_anchor_ids` | array<string(ulid)> | 否 | 本次同步更新或受影响的锚点 |
| `affected_card_ids` | array<string(ulid)> | 否 | 本次同步更新、替代或触发重写的卡片；异步生成的新卡片不在此列 |

`IndexSwitchResult`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `current` | `IndexBuild` | 否 | 调用后的当前构建 |
| `previous_current` | `IndexBuild` | 是 | 调用前的当前构建；调用前没有时为 `null` |

`StatsOverview`：

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `doi.terminal_total` | integer | 否 | 时间窗口内已到终态的投递数 |
| `doi.found` | integer | 否 | `doi_status=found` 的投递数 |
| `doi.found_rate` | number | 是 | `found / terminal_total`，0–1；分母为 0 时为 `null` |
| `doi.by_source` | array<object> | 否 | `{source: string(enum), found: integer}`，按 `doi_source` 统计 |
| `intake.create_paper` | integer | 否 | 新增文献数 |
| `intake.create_version` | integer | 否 | 新版本数 |
| `intake.new_ratio` | number | 是 | `create_paper / (create_paper + create_version)`；分母为 0 时为 `null` |
| `metadata.checked` | integer | 否 | 元数据已校验的投递数 |
| `metadata.ok` | integer | 否 | `metadata_status=ok` 的投递数 |
| `metadata.ok_rate` | number | 是 | `ok / checked`，0–1；分母为 0 时为 `null` |
| `pending_manual_failures` | integer | 否 | `attempts>=3` 且未解决，按当前快照 |
| `qa.total` | integer | 否 | 问答记录数 |
| `qa.with_hits` | integer | 否 | `retrieval.hits` 非空的问答数 |
| `qa.hit_rate` | number | 是 | `with_hits / total`，0–1；分母为 0 时为 `null` |

除 `pending_manual_failures` 外，统计都按查询时间窗口内记录计算；口径见 [PRD 4.9.3](product-requirements.md#493)。

### 3.5 示例

**知识卡片示例**

```json
{
  "paper_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4",
  "slug": "zhang2024",
  "title": "Example paper title",
  "kind": "paper",
  "year": 2024,
  "stage": "checked",
  "keywords": ["affinity maturation", "influenza"],
  "domains": ["antibody-design", "protein-design"],
  "authors": [{"name": "Zhang San", "orcid": "", "order": 1}],
  "journal": "Example Journal",
  "doi": "10.1000/xyz",
  "primary_lang": "en",
  "languages": [
    {
      "lang": "en",
      "card_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5",
      "source_card_id": null,
      "version": 1,
      "tldr": "One-sentence summary",
      "review_status": "none",
      "indexable": true
    },
    {
      "lang": "zh",
      "card_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z6",
      "source_card_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5",
      "version": 1,
      "tldr": "一句话摘要",
      "review_status": "none",
      "indexable": true
    }
  ]
}
```

**问答响应示例**

```json
{
  "chat_log_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z7",
  "session_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z8",
  "answer": "模型基于命中卡片生成的回答",
  "citations": [
    {
      "chunk_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z9",
      "card_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5",
      "paper_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4",
      "block_id": "b1",
      "anchor_ids": []
    }
  ],
  "index_build_id": "01J9Z6K3M8Q2R5T7V0W1X2Y4Z1",
  "model": "model-name-and-version",
  "retrieval": {
    "filters": {"project_id": null, "keywords": [], "stage": null},
    "hits": [
      {
        "chunk_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z9",
        "card_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5",
        "score": 0.87
      }
    ]
  }
}
```

## 4 接口总览

本表是接口与需求映射的唯一维护入口：一个接口可列出多个需求，一个需求也可出现在多个接口行；编号、路径和需求发生变化时先改本表，再同步各接口详情中的关联需求。`API-1xx` 入库、`API-2xx` 文献与文件、`API-3xx` 提取与卡片、`API-4xx` 校验与复核、`API-5xx` 项目、`API-6xx` 索引、`API-7xx` 阅读/检索/问答、`API-8xx` 订阅、`API-9xx` 运维。关联需求为主要承载或直接触发该接口的功能需求；没有对应 FR 的接口可引用相关 PRD 条目或 NFR，不替代 PRD 的完整规则；后台处理需求可以没有直接 HTTP 接口。

| 编号 | 方法与路径 | 用途 | 关联需求 | 状态 |
|---|---|---|---|---|
| API-101 | `POST /api/v1/intake/doi` | 以 DOI 投递 | [FR-101](product-requirements.md#fr-101)、[FR-102](product-requirements.md#fr-102-doi)、[FR-103](product-requirements.md#fr-103)、[FR-104](product-requirements.md#fr-104) | 本期 |
| API-102 | `POST /api/v1/intake/link` | 以链接投递 | [FR-101](product-requirements.md#fr-101)、[FR-102](product-requirements.md#fr-102-doi)、[FR-103](product-requirements.md#fr-103)、[FR-104](product-requirements.md#fr-104) | 本期 |
| API-103 | `POST /api/v1/intake/file` | 上传文件投递 | [FR-101](product-requirements.md#fr-101)、[FR-102](product-requirements.md#fr-102-doi)、[FR-103](product-requirements.md#fr-103)、[FR-104](product-requirements.md#fr-104)、[FR-202](product-requirements.md#fr-202) | 本期 |
| API-104 | `GET /api/v1/intakes/{intake_id}` | 查询投递 | [FR-101](product-requirements.md#fr-101)、[FR-102](product-requirements.md#fr-102-doi)、[FR-103](product-requirements.md#fr-103)、[FR-104](product-requirements.md#fr-104)、[FR-106](product-requirements.md#fr-106) | 本期 |
| API-105 | `GET /api/v1/intakes` | 投递列表 | [FR-101](product-requirements.md#fr-101)、[FR-103](product-requirements.md#fr-103)、[FR-106](product-requirements.md#fr-106) | 本期 |
| API-106 | `POST /api/v1/intakes/{intake_id}/decision` | 人工改判 | [FR-104](product-requirements.md#fr-104)、[FR-106](product-requirements.md#fr-106) | 本期 |
| API-201 | `GET /api/v1/papers` | 文献列表/元数据精确检索 | [FR-201](product-requirements.md#fr-201)、[FR-502](product-requirements.md#fr-502)、[FR-507](product-requirements.md#fr-507) | 本期 |
| API-202 | `GET /api/v1/papers/{paper_id}` | 文献详情 | [FR-201](product-requirements.md#fr-201) | 本期 |
| API-203 | `GET /api/v1/papers/{paper_id}/versions` | 文献版本族 | [FR-105](product-requirements.md#fr-105)、[FR-201](product-requirements.md#fr-201) | 本期 |
| API-204 | `GET /api/v1/papers/{paper_id}/files` | 文献文件 | [FR-202](product-requirements.md#fr-202) | 本期 |
| API-205 | `POST /api/v1/papers/{paper_id}/files` | 给已有文献补传原件 | [FR-202](product-requirements.md#fr-202) | 本期 |
| API-206 | `POST /api/v1/papers/{paper_id}/retract` | 人工标记撤稿 | [FR-205](product-requirements.md#fr-205) | 本期 |
| API-207 | `GET /api/v1/files/{file_id}/content` | 下载/预览文件 | [FR-202](product-requirements.md#fr-202)、[FR-506](product-requirements.md#fr-506) | 本期 |
| API-208 | `GET /api/v1/papers/by-slug/{slug}` | 按 slug 查文献 | [FR-201](product-requirements.md#fr-201) | 本期 |
| API-209 | `POST /api/v1/papers/{paper_id}/fulltext/acquire` | 人工触发全文获取 | [PRD 6.3](product-requirements.md#63) | 后续版本 |
| API-301 | `GET /api/v1/papers/{paper_id}/extractions` | 某篇的提取尝试记录 | [FR-203](product-requirements.md#fr-203)、[FR-204](product-requirements.md#fr-204) | 本期 |
| API-302 | `GET /api/v1/extractions/{extraction_id}` | 提取详情 | [FR-203](product-requirements.md#fr-203) | 本期 |
| API-303 | `GET /api/v1/papers/{paper_id}/cards` | 某版本的语言卡片列表 | [FR-301](product-requirements.md#fr-301)、[FR-302](product-requirements.md#fr-302) | 本期 |
| API-304 | `GET /api/v1/cards/{card_id}` | 语言卡片详情与锚点 | [FR-301](product-requirements.md#fr-301)、[FR-303](product-requirements.md#fr-303) | 本期 |
| API-401 | `GET /api/v1/checks` | 校验记录 | [FR-401](product-requirements.md#fr-401)、[FR-402](product-requirements.md#fr-402) | 本期 |
| API-402 | `GET /api/v1/checks/{check_id}` | 单条校验 | [FR-401](product-requirements.md#fr-401)、[FR-402](product-requirements.md#fr-402) | 本期 |
| API-403 | `GET /api/v1/reviews` | 复核工单列表 | [FR-403](product-requirements.md#fr-403)、[FR-404](product-requirements.md#fr-404) | 本期 |
| API-404 | `GET /api/v1/reviews/{review_id}` | 复核工单详情 | [FR-403](product-requirements.md#fr-403)、[FR-404](product-requirements.md#fr-404) | 本期 |
| API-405 | `POST /api/v1/reviews/{review_id}/start` | 领取/开始处理 | [FR-403](product-requirements.md#fr-403)、[FR-404](product-requirements.md#fr-404) | 本期 |
| API-406 | `POST /api/v1/reviews/{review_id}/decision` | 提交复核决定 | [FR-402](product-requirements.md#fr-402)、[FR-403](product-requirements.md#fr-403)、[FR-404](product-requirements.md#fr-404) | 本期 |
| API-501 | `GET /api/v1/projects` | 项目列表 | [FR-501](product-requirements.md#fr-501) | 本期 |
| API-502 | `POST /api/v1/projects` | 新建项目 | [FR-501](product-requirements.md#fr-501) | 本期 |
| API-503 | `GET /api/v1/projects/{project_id}` | 项目详情 | [FR-501](product-requirements.md#fr-501) | 本期 |
| API-504 | `PATCH /api/v1/projects/{project_id}` | 修改项目/启停 | [FR-501](product-requirements.md#fr-501) | 本期 |
| API-505 | `GET /api/v1/projects/{project_id}/papers` | 项目文献关联 | [FR-502](product-requirements.md#fr-502) | 本期 |
| API-506 | `PUT /api/v1/projects/{project_id}/papers/{paper_id}` | 添加或恢复关联 | [FR-502](product-requirements.md#fr-502) | 本期 |
| API-507 | `DELETE /api/v1/projects/{project_id}/papers/{paper_id}` | 取消关联（软取消） | [FR-502](product-requirements.md#fr-502) | 本期 |
| API-601 | `GET /api/v1/index-builds` | 索引构建列表 | [FR-503](product-requirements.md#fr-503) | 本期 |
| API-602 | `GET /api/v1/index-builds/current` | 当前索引构建 | [FR-503](product-requirements.md#fr-503)、[FR-504](product-requirements.md#fr-504) | 本期 |
| API-603 | `POST /api/v1/index-builds` | 发起构建 | [FR-503](product-requirements.md#fr-503)、[FR-504](product-requirements.md#fr-504) | 本期 |
| API-604 | `GET /api/v1/index-builds/{build_id}` | 构建详情 | [FR-503](product-requirements.md#fr-503) | 本期 |
| API-605 | `POST /api/v1/index-builds/{build_id}/set-current` | 指定当前构建/回退 | [FR-503](product-requirements.md#fr-503) | 本期 |
| API-701 | `GET /api/v1/knowledge-cards` | 知识卡片列表（每篇一张） | [FR-506](product-requirements.md#fr-506) | 本期 |
| API-702 | `GET /api/v1/knowledge-cards/{paper_id}` | 知识卡片详情 | [FR-303](product-requirements.md#fr-303)、[FR-506](product-requirements.md#fr-506) | 本期 |
| API-703 | `POST /api/v1/search` | 向量检索（不生成答案） | [FR-504](product-requirements.md#fr-504)、[FR-505](product-requirements.md#fr-505) | 本期 |
| API-704 | `POST /api/v1/qa` | 检索 + 生成带出处答案 | [FR-303](product-requirements.md#fr-303)、[FR-504](product-requirements.md#fr-504)、[FR-505](product-requirements.md#fr-505) | 本期 |
| API-705 | `GET /api/v1/chat-logs` | 问答记录/会话历史 | [FR-505](product-requirements.md#fr-505) | 本期 |
| API-801 | `GET /api/v1/subscriptions` | 订阅列表 | [FR-601](product-requirements.md#fr-601) | 本期 |
| API-802 | `POST /api/v1/subscriptions` | 新建订阅 | [FR-601](product-requirements.md#fr-601) | 本期 |
| API-803 | `GET /api/v1/subscriptions/{sub_id}` | 订阅详情 | [FR-601](product-requirements.md#fr-601) | 本期 |
| API-804 | `PATCH /api/v1/subscriptions/{sub_id}` | 修改订阅/启停 | [FR-601](product-requirements.md#fr-601) | 本期 |
| API-805 | `POST /api/v1/subscriptions/{sub_id}/sync` | 人工触发一次同步 | [FR-602](product-requirements.md#fr-602) | 本期 |
| API-901 | `GET /api/v1/failures` | 失败队列 | [FR-701](product-requirements.md#fr-701)、[FR-702](product-requirements.md#fr-702) | 本期 |
| API-902 | `GET /api/v1/failures/{failure_id}` | 失败详情 | [FR-701](product-requirements.md#fr-701) | 本期 |
| API-903 | `POST /api/v1/failures/{failure_id}/retry` | 人工重试 | [FR-701](product-requirements.md#fr-701)、[FR-702](product-requirements.md#fr-702) | 本期 |
| API-904 | `GET /api/v1/stats/overview` | 只读统计 | [PRD 4.9.3](product-requirements.md#493)、[NFR-08 可运维性](product-requirements.md#5) | 本期 |
| API-905 | `GET /api/v1/backups` | 备份记录 | [FR-703](product-requirements.md#fr-703) | 本期 |
| API-906 | `GET /api/v1/backups/{backup_id}` | 备份详情 | [FR-703](product-requirements.md#fr-703) | 本期 |
| API-907 | `POST /api/v1/backups` | 触发备份 | [FR-703](product-requirements.md#fr-703) | 本期 |

基础设施端点：

| 标识 | 方法与路径 | 用途 | 状态 |
|---|---|---|---|
| healthz | `GET /healthz` | 部署探活，返回 `{"status":"ok"}` | 基础设施、未版本化 |

## 5 接口详情

本节请求表列出本接口的全部请求参数，包括路径参数、query、header、body、formData；列表接口的 `limit`、`cursor` 也逐项列出，统一规则见 [§2.2](#22)。响应中的 `CursorPage<T>` 和各共享模型分别见 [§2.2](#22) 与 [§3](#3)，不在每个接口重复字段定义。

每个接口在方法路径下同步列出关联需求，包含需求名称和 PRD 链接；关联需求与总览的映射保持一致。

每个接口均给出“请求示例”；示例中的编号、文本和查询值为演示数据，调用时替换为实际值；不同接口的示例相互独立，不表示同一条记录。

### 5.1 入库与判重（API-1xx）

三个用户投递入口都创建 `intake` 并异步解析、判重；`needs_review` 留档后通过 API-106 人工改判。`project_id` 在投递接口中均可选，省略或为 `null` 时不关联项目；提供时必须存在且 `active=true`。

#### API-101 提交 DOI {: #api-101 }

`POST /api/v1/intake/doi` · 本期

**关联需求**：[FR-101 投递入口](product-requirements.md#fr-101)、[FR-102 DOI 解析](product-requirements.md#fr-102-doi)、[FR-103 元数据获取与校验](product-requirements.md#fr-103)、[FR-104 判重](product-requirements.md#fr-104)。

提交 DOI 投递，后台执行 DOI 解析、元数据补全和判重；`202` 只表示投递已受理，不代表文献已创建。重复调用会各自创建 `intake`，不提供 `Idempotency-Key`。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `doi` | string | 是 | 否 | 非空 DOI |
| body | `actor` | string | 是 | 否 | 提交者，写入 `intake.actor` |
| body | `project_id` | string(ulid) | 否 | 是 | 省略或 `null` 表示不关联；提供时须存在且启用 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"intake_id": string(ulid)}` | 已受理，异步处理 |
| 404 | `NOT_FOUND` | 提供的项目不存在 |
| 409 | `INVALID_STATE` | 提供的项目已停用 |

**请求示例**

```http
POST /api/v1/intake/doi
Content-Type: application/json

{
  "doi": "10.1000/xyz",
  "actor": "alice",
  "project_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4"
}
```

**响应示例**

`202`：

```json
{
  "intake_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z7"
}
```

#### API-102 提交链接 {: #api-102 }

`POST /api/v1/intake/link` · 本期

**关联需求**：[FR-101 投递入口](product-requirements.md#fr-101)、[FR-102 DOI 解析](product-requirements.md#fr-102-doi)、[FR-103 元数据获取与校验](product-requirements.md#fr-103)、[FR-104 判重](product-requirements.md#fr-104)。

提交链接投递；后台从链接解析 DOI 后进入统一流程。请求和响应除 `url` 字段外与 API-101 相同。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `url` | string(uri) | 是 | 否 | 待解析链接 |
| body | `actor` | string | 是 | 否 | 提交者，写入 `intake.actor` |
| body | `project_id` | string(ulid) | 否 | 是 | 省略或 `null` 表示不关联；提供时须存在且启用 |

**响应**

同 [API-101](#api-101)（`202` 返回 `intake_id`；项目不存在 `404`；项目停用 `409`）。

**请求示例**

```http
POST /api/v1/intake/link
Content-Type: application/json

{
  "url": "https://doi.org/10.1000/xyz",
  "actor": "alice",
  "project_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4"
}
```

#### API-103 上传文件投递 {: #api-103 }

`POST /api/v1/intake/file` · 本期

**关联需求**：[FR-101 投递入口](product-requirements.md#fr-101)、[FR-102 DOI 解析](product-requirements.md#fr-102-doi)、[FR-103 元数据获取与校验](product-requirements.md#fr-103)、[FR-104 判重](product-requirements.md#fr-104)、[FR-202 原件与派生文件归档](product-requirements.md#fr-202)。

上传文件并创建投递；后台解析文件内容、判重。文件完整落盘后才返回。

**请求**

`multipart/form-data`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| formData | `file` | binary | 是 | 否 | 原件文件 |
| formData | `actor` | string | 是 | 否 | 提交者，写入 `intake.actor` |
| formData | `project_id` | string(ulid) | 否 | 是 | 省略或 `null` 表示不关联；提供时须存在且启用 |
| formData | `role` | string(enum) | 否 | 否 | 原件角色：`pdf`、`supplement`、`dataset`、`code`；省略时按文件类型推断 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"intake_id": string(ulid), "file_sha256": string}` | 已受理，异步处理 |
| 400 | `INVALID_ARGUMENT` | 请求字段非法，或 `role` 与文件类型不匹配 |
| 404 | `NOT_FOUND` | 提供的项目不存在 |
| 409 | `INVALID_STATE` | 提供的项目已停用 |
| 413 | `FILE_TOO_LARGE` | 文件超过大小限制 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 文件类型不允许 |

**请求示例**

```text
POST /api/v1/intake/file
Content-Type: multipart/form-data

file = paper.pdf (binary)
actor = alice
project_id = 01J9Z6K3M8Q2R5T7V0W1X2Y3Z4
role = pdf
```

#### API-104 查询投递 {: #api-104 }

`GET /api/v1/intakes/{intake_id}` · 本期

**关联需求**：[FR-101 投递入口](product-requirements.md#fr-101)、[FR-102 DOI 解析](product-requirements.md#fr-102-doi)、[FR-103 元数据获取与校验](product-requirements.md#fr-103)、[FR-104 判重](product-requirements.md#fr-104)、[FR-106 人工改判与收件失败分支](product-requirements.md#fr-106)。

按 `intake_id` 返回一条投递记录的当前快照，用于查询异步解析、判重和后续人工改判的状态；API-101/102/103 返回的 `intake_id` 对应本对象主键 `id`。

**请求**

只有路径参数，无 query、body 参数。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `intake_id` | string(ulid) | 是 | 否 | 投递记录主键，即 API-101/102/103 返回的 `intake_id` |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `Intake` | 投递记录；字段为 `intake` 表全部字段，排除 `raw_metadata_crossref`、`raw_metadata_pubmed`。模型定义见 [3.1 表行视图](#31) |
| 404 | `NOT_FOUND` | 投递记录不存在 |

**请求示例**

```http
GET /api/v1/intakes/01J9Z6K3M8Q2R5T7V0W1X2Y3Z7
```

**响应示例**

`200`：

```json
{
  "id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z7",
  "project_id": null,
  "channel": "by_doi",
  "actor": "alice",
  "input_value": "10.1000/xyz",
  "at": "2026-12-16T05:00:00Z",
  "file_sha256": null,
  "doi": "10.1000/xyz",
  "doi_status": "found",
  "doi_source": "from_input",
  "metadata_json": {
    "title": "Example paper title",
    "kind": "paper",
    "doi": "10.1000/xyz",
    "year": 2024,
    "authors": [{"name": "Zhang San", "orcid": "", "order": 1}],
    "journal": "Example Journal",
    "pmid": null,
    "arxiv_id": null
  },
  "metadata_status": "ok",
  "metadata_conflict": null,
  "decision": "create_paper",
  "dedup_by": null,
  "paper_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5"
}
```

#### API-105 查询投递列表 {: #api-105 }

`GET /api/v1/intakes` · 本期

**关联需求**：[FR-101 投递入口](product-requirements.md#fr-101)、[FR-103 元数据获取与校验](product-requirements.md#fr-103)、[FR-106 人工改判与收件失败分支](product-requirements.md#fr-106)。

按 `at` 倒序返回投递记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `project_id` | string(ulid) | 否 | 否 | 按项目过滤 |
| query | `channel` | string(enum) | 否 | 否 | `by_doi`、`by_link`、`by_file`、`by_subscription` |
| query | `decision` | string(enum) | 否 | 否 | `create_paper`、`create_version`、`attach_file`、`duplicate`、`needs_review`、`incomplete_metadata`、`failed` |
| query | `doi_status` | string(enum) | 否 | 否 | `pending`、`found`、`not_found`、`failed` |
| query | `paper_id` | string(ulid) | 否 | 否 | 按已关联文献过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Intake>`。

**请求示例**

```http
GET /api/v1/intakes?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&decision=needs_review&limit=50
```

#### API-106 人工改判 {: #api-106 }

`POST /api/v1/intakes/{intake_id}/decision` · 本期

**关联需求**：[FR-104 判重](product-requirements.md#fr-104)、[FR-106 人工改判与收件失败分支](product-requirements.md#fr-106)。

仅当当前 `decision=needs_review` 时调用；只改判并触发该次投递重跑，不合并文献行，不额外记录改判人，沿用 `intake.project_id`。规则见 [FR-106](product-requirements.md#fr-106)。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `intake_id` | string(ulid) | 是 | 否 | 投递记录主键 |
| body | `decision` | string(enum) | 是 | 否 | `create_paper`、`create_version`、`duplicate` |
| body | `target_paper_id` | string(ulid) | 否 | 否 | `duplicate` 时必填；其他结论由服务端判定目标文献 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `Intake` | 更新后的投递记录 |
| 404 | `NOT_FOUND` | 投递或 `target_paper_id` 不存在 |
| 409 | `INVALID_STATE` | 当前 `decision` 不是 `needs_review` |

**请求示例**

```http
POST /api/v1/intakes/01J9Z6K3M8Q2R5T7V0W1X2Y3Z7/decision
Content-Type: application/json

{
  "decision": "duplicate",
  "target_paper_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5"
}
```

### 5.2 文献与文件（API-2xx）

#### API-201 文献列表/元数据精确检索 {: #api-201 }

`GET /api/v1/papers` · 本期

**关联需求**：[FR-201 文献主档与标识](product-requirements.md#fr-201)、[FR-502 项目与文献关联](product-requirements.md#fr-502)、[FR-507 文献元数据精确检索](product-requirements.md#fr-507)。

按 `added_at` 倒序返回文献；这是结构化检索，不依赖当前索引、不调用嵌入模型，没有卡片或文件的文献也可返回。`project_id` 只返回启用项目及其有效关联；项目已停用时不返回结果。作者、期刊按去首尾空白、大小写不敏感匹配。同字段多值 OR，不同字段 AND。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `project_id` | string(ulid) | 否 | 否 | 项目过滤 |
| query | `keyword` | array<string> | 否 | 否 | 可重复；关键词/研究领域过滤，同时匹配 `keywords` 与 `domains` |
| query | `author` | array<string> | 否 | 否 | 可重复；作者姓名精确匹配 |
| query | `journal` | array<string> | 否 | 否 | 可重复；刊名精确匹配 |
| query | `year` | integer | 否 | 否 | 年份精确匹配 |
| query | `stage` | string(enum) | 否 | 否 | `identified`、`archived`、`extracted`、`carded`、`checked`、`reviewed`、`indexed` |
| query | `kind` | string(enum) | 否 | 否 | `paper`、`preprint`、`patent`、`dataset` |
| query | `retracted` | boolean | 否 | 否 | 是否撤稿；由 `retracted_at` 推导 |
| query | `latest_only` | boolean | 否 | 否 | 默认 `false`；只返回每族当前版本 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Paper>`。

**请求示例**

```http
GET /api/v1/papers?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&keyword=antibody-design&keyword=protein-design&stage=checked&limit=50
```

#### API-202 文献详情 {: #api-202 }

`GET /api/v1/papers/{paper_id}` · 本期

**关联需求**：[FR-201 文献主档与标识](product-requirements.md#fr-201)。

返回 `Paper`；包含版本、`keywords`、`domains`、阶段、撤稿状态等字段。后续启用全文获取时额外返回 `fulltext_state`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |

**响应**：`200` `Paper`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
```

#### API-203 版本族 {: #api-203 }

`GET /api/v1/papers/{paper_id}/versions` · 本期

**关联需求**：[FR-105 版本归族](product-requirements.md#fr-105)、[FR-201 文献主档与标识](product-requirements.md#fr-201)。

分页返回文献版本族的根行和全部版本，按 `year`、`added_at` 倒序；每项补充 `is_current`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<PaperVersion>`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/versions?limit=50
```

#### API-204 文献文件 {: #api-204 }

`GET /api/v1/papers/{paper_id}/files` · 本期

**关联需求**：[FR-202 原件与派生文件归档](product-requirements.md#fr-202)。

分页返回该文献的原件与派生文件，按 `stored_at` 倒序；`extraction_id` 非空的为派生文件。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<File>`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/files?limit=50
```

#### API-205 给已有文献补传原件 {: #api-205 }

`POST /api/v1/papers/{paper_id}/files` · 本期

**关联需求**：[FR-202 原件与派生文件归档](product-requirements.md#fr-202)。

上传并直接登记到已有文献，不创建 `intake`。同一文献已有相同 `sha256` 的原件时返回已有 `File`（`200`），不新增行；新文件归档后返回 `201`。PDF 补传属于同一版本换文件，后续提取和卡片失效按 [FR-202](product-requirements.md#fr-202)、[FR-203](product-requirements.md#fr-203)、[FR-302](product-requirements.md#fr-302) 处理。

**请求**

`multipart/form-data`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| formData | `file` | binary | 是 | 否 | 原件文件 |
| formData | `role` | string(enum) | 否 | 否 | 原件角色：`pdf`、`supplement`、`dataset`、`code`；省略时按文件类型推断 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 201 | `File` | 新文件已归档 |
| 200 | `File` | 相同 `sha256` 的原件已存在 |
| 404 | `NOT_FOUND` | 文献不存在 |
| 413 | `FILE_TOO_LARGE` | 文件超过大小限制 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 文件类型不允许 |

**请求示例**

```text
POST /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/files
Content-Type: multipart/form-data

file = paper-v2.pdf (binary)
role = pdf
```

#### API-206 撤稿 {: #api-206 }

`POST /api/v1/papers/{paper_id}/retract` · 本期

**关联需求**：[FR-205 撤稿](product-requirements.md#fr-205)。

人工标记撤稿，不删除文献、文件、卡片或失败记录；重复撤稿返回当前值，不重复改时间，不提供撤销接口。规则见 [FR-205](product-requirements.md#fr-205)。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| body | `retracted_at` | string(date-time) | 否 | 否 | 缺省取当前 UTC 时间 |

**响应**：`200` `Paper`；`404` `NOT_FOUND`。

**请求示例**

```http
POST /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/retract
Content-Type: application/json

{
  "retracted_at": "2026-12-16T05:00:00Z"
}
```

#### API-207 下载/预览文件 {: #api-207 }

`GET /api/v1/files/{file_id}/content` · 本期

**关联需求**：[FR-202 原件与派生文件归档](product-requirements.md#fr-202)、[FR-506 阅读与出处定位](product-requirements.md#fr-506)。

返回文件二进制流。默认 `inline` 展示；`?download=true` 时作为附件。PDF 支持 `Range`，类型由登记的 `role` 决定。文件元数据中的内部 `path` 只在内网使用。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `file_id` | string(ulid) | 是 | 否 | 文件主键 |
| query | `download` | boolean | 否 | 否 | 默认 `false`；为 `true` 时作为附件下载 |
| header | `Range` | string | 否 | 否 | 例如 `bytes=0-1023`；仅 PDF 支持 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | binary | 完整文件 |
| 206 | binary | `Range` 分片 |
| 404 | `NOT_FOUND` | 文件不存在 |
| 416 | `RANGE_NOT_SATISFIABLE` | 无效范围 |

响应头按文件加载需要返回 `Content-Type`、`Content-Disposition`、`Accept-Ranges`，分片时返回 `Content-Range`。

**请求示例**

```http
GET /api/v1/files/01J9Z6K3M8Q2R5T7V0W1X2Y3Z6/content?download=true
Range: bytes=0-1023
```

#### API-208 按 slug 查文献 {: #api-208 }

`GET /api/v1/papers/by-slug/{slug}` · 本期

**关联需求**：[FR-201 文献主档与标识](product-requirements.md#fr-201)。

按唯一短名查询文献。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `slug` | string | 是 | 否 | 文献短名，唯一 |

**响应**：`200` `Paper`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/papers/by-slug/zhang2024
```

#### API-209 人工触发全文获取（后续版本） {: #api-209 }

`POST /api/v1/papers/{paper_id}/fulltext/acquire` · 后续版本

**关联需求**：[PRD 6.3 后续版本设计：全文获取（本期不实现）](product-requirements.md#63)。

后续版本设计，见 [PRD 6.3](product-requirements.md#63)；本期不实现、不开放调用。功能启用后，仅当前版本、没有完整 PDF、`fulltext_state` 为 `unchecked` 或 `unavailable` 时受理；与自动获取共用同一任务和状态机。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |

无请求体。

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"paper_id": string(ulid), "fulltext_state": "searching"}` | 已受理；通过 API-202 轮询 |
| 404 | `NOT_FOUND` | 文献不存在 |
| 409 | `INVALID_STATE` | 目标不是当前版本、已有完整 PDF、状态不允许，或功能未启用 |
| 409 | `CONFLICT` | 获取任务运行中，或存在未解决的 `fulltext` 失败记录（后者使用 API-903 重试） |

**请求示例**

```http
POST /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/fulltext/acquire
```

### 5.3 提取与卡片（API-3xx）

提取、卡片生成和翻译由后台流水线自动触发，本组只提供查询；失败重试使用 API-903。

#### API-301 提取记录 {: #api-301 }

`GET /api/v1/papers/{paper_id}/extractions` · 本期

**关联需求**：[FR-203 提取全文与图表](product-requirements.md#fr-203)、[FR-204 提取资格与版本阻塞](product-requirements.md#fr-204)。

分页返回该文献的全部提取尝试，按 `at` 倒序；每项补充 `is_current`，`assets` 随记录返回。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Extraction>`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/extractions?limit=50
```

#### API-302 提取详情 {: #api-302 }

`GET /api/v1/extractions/{extraction_id}` · 本期

**关联需求**：[FR-203 提取全文与图表](product-requirements.md#fr-203)。

返回一条提取记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `extraction_id` | string(ulid) | 是 | 否 | 提取记录主键 |

**响应**：`200` `Extraction`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/extractions/01J9Z6K3M8Q2R5T7V0W1X2Y3Z8
```

#### API-303 语言卡片列表 {: #api-303 }

`GET /api/v1/papers/{paper_id}/cards` · 本期

**关联需求**：[FR-301 英文主卡片生成与中文翻译](product-requirements.md#fr-301)、[FR-302 卡片版本、过期与关键词](product-requirements.md#fr-302)。

按语言分组、版本倒序返回该版本全部语言卡片，包括 `generating`、`failed`、`ok`、`superseded`；用于内部审核和版本历史，不只返回当前 `ok` 卡片。中文译本的 `source_card_id` 指向同篇英文主卡片，不存在中文译本表示尚未翻译。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<CardSummary>`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/cards?limit=50
```

#### API-304 语言卡片详情与锚点 {: #api-304 }

`GET /api/v1/cards/{card_id}` · 本期

**关联需求**：[FR-301 英文主卡片生成与中文翻译](product-requirements.md#fr-301)、[FR-303 引用锚点](product-requirements.md#fr-303)。

返回 `CardDetail`。中文卡片返回其来源英文主卡片的锚点，锚点对象的 `card_id` 为英文主卡片 ID。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `card_id` | string(ulid) | 是 | 否 | 语言卡片主键 |

**响应**：`200` `CardDetail`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/cards/01J9Z6K3M8Q2R5T7V0W1X2Y3Z9
```

### 5.4 校验与复核（API-4xx）

#### API-401 校验记录 {: #api-401 }

`GET /api/v1/checks` · 本期

**关联需求**：[FR-401 自动校验](product-requirements.md#fr-401)、[FR-402 校验结论处理](product-requirements.md#fr-402)。

分页返回完整校验历史，按 `at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `paper_id` | string(ulid) | 否 | 否 | 按文献过滤 |
| query | `card_id` | string(ulid) | 否 | 否 | 按卡片过滤 |
| query | `anchor_id` | string(ulid) | 否 | 否 | 按锚点过滤 |
| query | `verdict` | string(enum) | 否 | 否 | `pass`、`fail`、`uncertain` |
| query | `source` | string(enum) | 否 | 否 | `llm`、`human` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Check>`。

**请求示例**

```http
GET /api/v1/checks?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5&verdict=uncertain&source=llm&limit=50
```

#### API-402 单条校验 {: #api-402 }

`GET /api/v1/checks/{check_id}` · 本期

**关联需求**：[FR-401 自动校验](product-requirements.md#fr-401)、[FR-402 校验结论处理](product-requirements.md#fr-402)。

返回一条校验记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `check_id` | string(ulid) | 是 | 否 | 校验记录主键 |

**响应**：`200` `Check`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/checks/01J9Z6K3M8Q2R5T7V0W1X2Y3A1
```

#### API-403 复核工单列表 {: #api-403 }

`GET /api/v1/reviews` · 本期

**关联需求**：[FR-403 人工复核工单](product-requirements.md#fr-403)、[FR-404 版本替换复核](product-requirements.md#fr-404)。

分页返回复核工单，按 `opened_at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `kind` | string(enum) | 否 | 否 | `card`、`version` |
| query | `status` | string(enum) | 否 | 否 | `pending`、`in_review`、`approved`、`rejected` |
| query | `paper_id` | string(ulid) | 否 | 否 | 按文献过滤 |
| query | `card_id` | string(ulid) | 否 | 否 | 按卡片过滤 |
| query | `reviewer` | string | 否 | 否 | 按复核人过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Review>`。

**请求示例**

```http
GET /api/v1/reviews?kind=card&status=pending&limit=50
```

#### API-404 复核工单详情 {: #api-404 }

`GET /api/v1/reviews/{review_id}` · 本期

**关联需求**：[FR-403 人工复核工单](product-requirements.md#fr-403)、[FR-404 版本替换复核](product-requirements.md#fr-404)。

返回 `ReviewDetail`：`check_id` 非空时包含 `check`（含两侧快照），`kind=version` 时包含同组未结工单 `group`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `review_id` | string(ulid) | 是 | 否 | 复核工单主键 |

**响应**：`200` `ReviewDetail`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/reviews/01J9Z6K3M8Q2R5T7V0W1X2Y3A2
```

#### API-405 领取/开始处理 {: #api-405 }

`POST /api/v1/reviews/{review_id}/start` · 本期

**关联需求**：[FR-403 人工复核工单](product-requirements.md#fr-403)、[FR-404 版本替换复核](product-requirements.md#fr-404)。

将 `pending` 工单领取为 `in_review` 并记录 `reviewer`；`kind=version` 时同组未结工单一并进入 `in_review`。已结单或已处于 `in_review` 时返回 `409 INVALID_STATE`。更高版本到达后，服务端可能更新替换目标并把工单退回 `pending`。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `review_id` | string(ulid) | 是 | 否 | 复核工单主键 |
| body | `reviewer` | string | 是 | 否 | 复核人 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `ReviewDetail` | 更新后的工单及组 |
| 404 | `NOT_FOUND` | 工单不存在 |
| 409 | `INVALID_STATE` | 工单已结单或已处于 `in_review` |

**请求示例**

```http
POST /api/v1/reviews/01J9Z6K3M8Q2R5T7V0W1X2Y3A2/start
Content-Type: application/json

{
  "reviewer": "bob"
}
```

#### API-406 提交复核决定 {: #api-406 }

`POST /api/v1/reviews/{review_id}/decision` · 本期

**关联需求**：[FR-402 校验结论处理](product-requirements.md#fr-402)、[FR-403 人工复核工单](product-requirements.md#fr-403)、[FR-404 版本替换复核](product-requirements.md#fr-404)。

仅允许 `pending`/`in_review` 工单。`kind=card` 时写入 `source=human` 的校验并更新锚点，驳回触发英文主卡片重写及后续重译；`kind=version` 时同组未结工单一起关闭，通过则旧版本英文主卡片及全部中文译本置 `superseded`。规则见 [FR-402](product-requirements.md#fr-402)、[FR-403](product-requirements.md#fr-403)、[FR-404](product-requirements.md#fr-404)。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `review_id` | string(ulid) | 是 | 否 | 复核工单主键 |
| body | `decision` | string(enum) | 是 | 否 | `approve` 或 `reject` |
| body | `comment` | string | 否 | 是 | 结论说明 |
| body | `reviewer` | string | 是 | 否 | 复核人 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `ReviewDecisionResult` | 更新后的工单及受影响的编号 |
| 404 | `NOT_FOUND` | 工单不存在 |
| 409 | `INVALID_STATE` | 工单已结单或状态不允许 |

**请求示例**

```http
POST /api/v1/reviews/01J9Z6K3M8Q2R5T7V0W1X2Y3A2/decision
Content-Type: application/json

{
  "decision": "approve",
  "comment": "数字与原文一致",
  "reviewer": "bob"
}
```

### 5.5 项目（API-5xx）

#### API-501 项目列表 {: #api-501 }

`GET /api/v1/projects` · 本期

**关联需求**：[FR-501 项目](product-requirements.md#fr-501)。

分页返回项目，按 `created_at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `active` | boolean | 否 | 否 | 按启停状态过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Project>`。

**请求示例**

```http
GET /api/v1/projects?active=true&limit=50
```

#### API-502 新建项目 {: #api-502 }

`POST /api/v1/projects` · 本期

**关联需求**：[FR-501 项目](product-requirements.md#fr-501)。

创建项目；创建后 `active=true`。项目名唯一。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `name` | string | 是 | 否 | 项目名，唯一 |
| body | `note` | string | 否 | 是 | 说明 |

**响应**：`201` `Project`；`409` `CONFLICT`（名称冲突）。

**请求示例**

```http
POST /api/v1/projects
Content-Type: application/json

{
  "name": "antibody-design",
  "note": "抗体设计与亲和力研究"
}
```

#### API-503 项目详情 {: #api-503 }

`GET /api/v1/projects/{project_id}` · 本期

**关联需求**：[FR-501 项目](product-requirements.md#fr-501)。

返回项目。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `project_id` | string(ulid) | 是 | 否 | 项目主键 |

**响应**：`200` `Project`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/projects/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4
```

#### API-504 修改项目/启停 {: #api-504 }

`PATCH /api/v1/projects/{project_id}` · 本期

**关联需求**：[FR-501 项目](product-requirements.md#fr-501)。

按字段合并修改项目；省略字段不修改，显式 `null` 清空可空字段。停用项目不参与检索过滤，不物理删除。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `project_id` | string(ulid) | 是 | 否 | 项目主键 |
| body | `name` | string | 否 | 否 | 项目名，唯一 |
| body | `note` | string | 否 | 是 | 说明 |
| body | `active` | boolean | 否 | 否 | 启停状态 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `Project` | 更新后的项目 |
| 404 | `NOT_FOUND` | 项目不存在 |
| 409 | `CONFLICT` | 名称冲突 |

**请求示例**

```http
PATCH /api/v1/projects/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4
Content-Type: application/json

{
  "active": false
}
```

#### API-505 项目文献关联 {: #api-505 }

`GET /api/v1/projects/{project_id}/papers` · 本期

**关联需求**：[FR-502 项目与文献关联](product-requirements.md#fr-502)。

分页返回项目的文献关联，按 `added_at` 倒序；每项为 `ProjectPaper`，带文献摘要 `paper`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `project_id` | string(ulid) | 是 | 否 | 项目主键 |
| query | `active` | boolean | 否 | 否 | 按关联是否有效过滤 |
| query | `role` | string(enum) | 否 | 否 | `core`、`reference`、`to_read` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<ProjectPaper>`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/projects/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4/papers?active=true&role=core&limit=50
```

#### API-506 添加或恢复关联 {: #api-506 }

`PUT /api/v1/projects/{project_id}/papers/{paper_id}` · 本期

**关联需求**：[FR-502 项目与文献关联](product-requirements.md#fr-502)。

不存在则新建有效关联，已存在则恢复并更新角色；同一项目+文献始终只有一行。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `project_id` | string(ulid) | 是 | 否 | 项目主键 |
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| body | `role` | string(enum) | 是 | 否 | `core`、`reference`、`to_read` |

**响应**：`200` `ProjectPaper`；`404` `NOT_FOUND`（项目或文献不存在）。

**请求示例**

```http
PUT /api/v1/projects/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
Content-Type: application/json

{
  "role": "core"
}
```

#### API-507 取消关联（软取消） {: #api-507 }

`DELETE /api/v1/projects/{project_id}/papers/{paper_id}` · 本期

**关联需求**：[FR-502 项目与文献关联](product-requirements.md#fr-502)。

将关联置为 `active=false`，不删除行；已取消的关联再次调用按目标状态返回成功。关联不存在返回 `404`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `project_id` | string(ulid) | 是 | 否 | 项目主键 |
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |

无请求体。

**响应**：`200` `ProjectPaper`；`404` `NOT_FOUND`。

**请求示例**

```http
DELETE /api/v1/projects/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
```

### 5.6 索引（API-6xx）

#### API-601 索引构建列表 {: #api-601 }

`GET /api/v1/index-builds` · 本期

**关联需求**：[FR-503 索引构建与当前索引](product-requirements.md#fr-503)。

分页返回构建记录，按 `started_at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `scope` | string(enum) | 否 | 否 | `full`、`incremental`、`paper` |
| query | `ok` | boolean | 否 | 否 | 成功状态 |
| query | `is_current` | boolean | 否 | 否 | 是否为当前构建 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<IndexBuild>`。

**请求示例**

```http
GET /api/v1/index-builds?scope=full&limit=50
```

#### API-602 当前索引构建 {: #api-602 }

`GET /api/v1/index-builds/current` · 本期

**关联需求**：[FR-503 索引构建与当前索引](product-requirements.md#fr-503)、[FR-504 可索引判定、分块与过期](product-requirements.md#fr-504)。

返回当前成功构建；没有当前构建时返回 `404`。

**请求**

无请求参数。

**响应**：`200` `IndexBuild`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/index-builds/current
```

#### API-603 发起构建 {: #api-603 }

`POST /api/v1/index-builds` · 本期

**关联需求**：[FR-503 索引构建与当前索引](product-requirements.md#fr-503)、[FR-504 可索引判定、分块与过期](product-requirements.md#fr-504)。

请求异步构建；提交后通过 API-604 查询。`incremental`、`paper` 需要已有当前构建且模型/配置未变化；同一 target 同时只允许一个运行中构建。构建成功后成为当前构建，失败不改变当前构建。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `scope` | string(enum) | 是 | 否 | `full`、`incremental`、`paper` |
| body | `paper_id` | string(ulid) | 否 | 是 | `scope=paper` 时必填，且必须为当前版本 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"index_build_id": string(ulid)}` | 构建已受理 |
| 404 | `NOT_FOUND` | `paper_id` 对应的文献不存在 |
| 409 | `CONFLICT` | 同一 target 已有运行中构建 |
| 409 | `INVALID_STATE` | 当前状态不允许该范围，或模型/配置已变化却未使用 `full` |

**请求示例**

```http
POST /api/v1/index-builds
Content-Type: application/json

{
  "scope": "full"
}
```

#### API-604 构建详情 {: #api-604 }

`GET /api/v1/index-builds/{build_id}` · 本期

**关联需求**：[FR-503 索引构建与当前索引](product-requirements.md#fr-503)。

返回一条构建记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `build_id` | string(ulid) | 是 | 否 | 索引构建主键，对应 `index_builds.id` |

**响应**：`200` `IndexBuild`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/index-builds/01J9Z6K3M8Q2R5T7V0W1X2Y3A3
```

#### API-605 指定当前构建/回退 {: #api-605 }

`POST /api/v1/index-builds/{build_id}/set-current` · 本期

**关联需求**：[FR-503 索引构建与当前索引](product-requirements.md#fr-503)。

仅允许指定成功完成的构建；调用不重建向量。目标已是当前时按目标状态返回成功。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `build_id` | string(ulid) | 是 | 否 | 索引构建主键，对应 `index_builds.id` |

无请求体。

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `IndexSwitchResult` | 当前构建已切换 |
| 404 | `NOT_FOUND` | 构建不存在 |
| 409 | `INVALID_STATE` | 构建失败或未完成 |

**请求示例**

```http
POST /api/v1/index-builds/01J9Z6K3M8Q2R5T7V0W1X2Y3A3/set-current
```

### 5.7 阅读、检索与问答（API-7xx）

#### API-701 知识卡片列表 {: #api-701 }

`GET /api/v1/knowledge-cards` · 本期

**关联需求**：[FR-506 阅读与出处定位](product-requirements.md#fr-506)。

分页返回文献族视图，每篇只返回一条；仅包含当前版本且英文主卡片 `status=ok` 的文献，撤稿文献不返回，中文译本可选。不要求卡片当前可索引，但响应带 `indexable`。按当前卡片 `created_at` 倒序。`project_id` 过滤语义同 API-201。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `project_id` | string(ulid) | 否 | 否 | 项目过滤 |
| query | `keyword` | array<string> | 否 | 否 | 可重复；关键词/研究领域过滤，同时匹配 `keywords` 与 `domains` |
| query | `stage` | string(enum) | 否 | 否 | `identified`、`archived`、`extracted`、`carded`、`checked`、`reviewed`、`indexed` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<KnowledgeCard>`。

**请求示例**

```http
GET /api/v1/knowledge-cards?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&keyword=antibody-design&limit=50
```

#### API-702 知识卡片详情 {: #api-702 }

`GET /api/v1/knowledge-cards/{paper_id}` · 本期

**关联需求**：[FR-303 引用锚点](product-requirements.md#fr-303)、[FR-506 阅读与出处定位](product-requirements.md#fr-506)。

`paper_id` 必须是当前版本，否则返回 `409 INVALID_STATE`；英文主卡片必须为 `ok`，否则返回 `404`。返回 `KnowledgeCardDetail`；中文可用时一并返回，不可用时仅返回英文。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 当前版本的文献主键 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `KnowledgeCardDetail` | 当前版本知识卡片 |
| 404 | `NOT_FOUND` | 文献不存在或英文主卡片不可用 |
| 409 | `INVALID_STATE` | `paper_id` 不是当前版本 |

**请求示例**

```http
GET /api/v1/knowledge-cards/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
```

#### API-703 向量检索 {: #api-703 }

`POST /api/v1/search` · 本期

**关联需求**：[FR-504 可索引判定、分块与过期](product-requirements.md#fr-504)、[FR-505 检索与问答](product-requirements.md#fr-505)。

使用当前索引检索，只返回满足 PRD 3.5 可索引条件的卡片，查询支持中文或英文；不生成答案、不写 `chat_log`。过滤语义同 API-201：同字段多值 OR，不同字段 AND。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `query` | string | 是 | 否 | 查询文本 |
| body | `filters` | `SearchFilters` | 否 | 是 | 项目、关键词/研究领域、阶段过滤 |
| body | `top_k` | integer | 否 | 否 | 默认 8，最大 50 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `SearchResult` | 命中分块和所用构建 |
| 409 | `INDEX_NOT_AVAILABLE` | 没有当前可用索引 |
| 502 | `UPSTREAM_FAILED` | 同步嵌入调用失败 |

**请求示例**

```http
POST /api/v1/search
Content-Type: application/json

{
  "query": "抗体亲和力的关键结果是什么？",
  "filters": {
    "project_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4",
    "keywords": [
      "antibody-design"
    ],
    "stage": "checked"
  },
  "top_k": 8
}
```

#### API-704 问答 {: #api-704 }

`POST /api/v1/qa` · 本期

**关联需求**：[FR-303 引用锚点](product-requirements.md#fr-303)、[FR-504 可索引判定、分块与过期](product-requirements.md#fr-504)、[FR-505 检索与问答](product-requirements.md#fr-505)。

检索并生成带出处的答案；`session_id` 省略时新建 ULID 并返回，提供时沿用。无命中时返回固定提示、`citations=[]`、`hits=[]`、`model=null`，仍写 `chat_log`。模型调用或引用校验失败返回 `502`，可写 `answer=null` 的 `chat_log`。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `question` | string | 是 | 否 | 问题 |
| body | `session_id` | string(ulid) | 否 | 是 | 省略时新建 |
| body | `filters` | `SearchFilters` | 否 | 是 | 检索过滤 |
| body | `top_k` | integer | 否 | 否 | 默认 8，最大 50 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `QAResponse` | 成功或无命中 |
| 409 | `INDEX_NOT_AVAILABLE` | 没有当前可用索引 |
| 502 | `UPSTREAM_FAILED` | 模型调用或引用校验失败 |

**请求示例**

```http
POST /api/v1/qa
Content-Type: application/json

{
  "question": "抗体亲和力的关键结果是什么？",
  "session_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3A7",
  "filters": {
    "project_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4",
    "keywords": [],
    "stage": null
  },
  "top_k": 8
}
```

#### API-705 问答记录/会话历史 {: #api-705 }

`GET /api/v1/chat-logs` · 本期

**关联需求**：[FR-505 检索与问答](product-requirements.md#fr-505)。

分页返回问答记录，按 `at` 倒序，用于会话回放和质检。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `session_id` | array<string(ulid)> | 否 | 否 | 可重复；按会话过滤 |
| query | `index_build_id` | string(ulid) | 否 | 否 | 按所用构建过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<ChatLog>`。

**请求示例**

```http
GET /api/v1/chat-logs?session_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A7&limit=50
```

### 5.8 订阅（API-8xx）

#### API-801 订阅列表 {: #api-801 }

`GET /api/v1/subscriptions` · 本期

**关联需求**：[FR-601 订阅管理](product-requirements.md#fr-601)。

分页返回订阅，按 `created_at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `active` | boolean | 否 | 否 | 按启停状态过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Subscription>`。

**请求示例**

```http
GET /api/v1/subscriptions?active=true&limit=50
```

#### API-802 新建订阅 {: #api-802 }

`POST /api/v1/subscriptions` · 本期

**关联需求**：[FR-601 订阅管理](product-requirements.md#fr-601)。

创建按作者、主题或期刊的订阅；`active` 省略时为 `true`。`project_id` 可选，提供时必须存在且启用。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `kind` | string(enum) | 是 | 否 | `author`、`topic`、`journal` |
| body | `value` | string | 是 | 否 | 作者名、主题词或刊名 |
| body | `project_id` | string(ulid) | 否 | 是 | 省略或 `null` 时不绑定项目 |
| body | `active` | boolean | 否 | 否 | 默认 `true` |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 201 | `Subscription` | 创建成功 |
| 404 | `NOT_FOUND` | 提供的项目不存在 |
| 409 | `INVALID_STATE` | 提供的项目已停用 |

**请求示例**

```http
POST /api/v1/subscriptions
Content-Type: application/json

{
  "kind": "author",
  "value": "Harris CR",
  "project_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4",
  "active": true
}
```

#### API-803 订阅详情 {: #api-803 }

`GET /api/v1/subscriptions/{sub_id}` · 本期

**关联需求**：[FR-601 订阅管理](product-requirements.md#fr-601)。

返回一条订阅记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `sub_id` | string(ulid) | 是 | 否 | 订阅主键 |

**响应**：`200` `Subscription`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/subscriptions/01J9Z6K3M8Q2R5T7V0W1X2Y3A4
```

#### API-804 修改订阅/启停 {: #api-804 }

`PATCH /api/v1/subscriptions/{sub_id}` · 本期

**关联需求**：[FR-601 订阅管理](product-requirements.md#fr-601)。

按字段合并修改；项目变更只影响之后的发现，不回溯已关联文献。游标、最近成功时间和最近错误由轮询维护，不能直接修改。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `sub_id` | string(ulid) | 是 | 否 | 订阅主键 |
| body | `value` | string | 否 | 否 | 订阅值 |
| body | `project_id` | string(ulid) | 否 | 是 | 置 `null` 可解除项目绑定 |
| body | `active` | boolean | 否 | 否 | 启停状态 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `Subscription` | 更新后的订阅 |
| 404 | `NOT_FOUND` | 订阅或项目不存在 |
| 409 | `INVALID_STATE` | 提供的项目已停用 |

**请求示例**

```http
PATCH /api/v1/subscriptions/01J9Z6K3M8Q2R5T7V0W1X2Y3A4
Content-Type: application/json

{
  "active": false
}
```

#### API-805 人工触发一次同步 {: #api-805 }

`POST /api/v1/subscriptions/{sub_id}/sync` · 本期

**关联需求**：[FR-602 订阅轮询与增量发现](product-requirements.md#fr-602)。

按当前 `cursor` 触发一次与定时轮询同语义的同步；不传游标。同步结果通过订阅状态和失败队列查看。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `sub_id` | string(ulid) | 是 | 否 | 订阅主键 |

无请求体。

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"sub_id": string(ulid)}` | 同步已受理 |
| 404 | `NOT_FOUND` | 订阅不存在 |
| 409 | `INVALID_STATE` | 订阅停用，或带项目且项目停用 |
| 409 | `CONFLICT` | 同一订阅已有同步任务在运行 |

**请求示例**

```http
POST /api/v1/subscriptions/01J9Z6K3M8Q2R5T7V0W1X2Y3A4/sync
```

### 5.9 运维（API-9xx）

备份恢复不在在线 HTTP 接口中提供；恢复按工程规范中的受控运维流程停机执行。

#### API-901 失败队列 {: #api-901 }

`GET /api/v1/failures` · 本期

**关联需求**：[FR-701 失败队列与重试](product-requirements.md#fr-701)、[FR-702 超时、巡检与断点恢复](product-requirements.md#fr-702)。

分页返回失败记录，按 `first_seen_at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `module` | string | 否 | 否 | 模块标识 |
| query | `resolved` | boolean | 否 | 否 | 是否已解决 |
| query | `pending_manual` | boolean | 否 | 否 | `attempts>=3` 且未解决 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Failure>`。

**请求示例**

```http
GET /api/v1/failures?module=extractions&resolved=false&pending_manual=true&limit=50
```

#### API-902 失败详情 {: #api-902 }

`GET /api/v1/failures/{failure_id}` · 本期

**关联需求**：[FR-701 失败队列与重试](product-requirements.md#fr-701)。

返回一条失败记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `failure_id` | string(ulid) | 是 | 否 | 失败记录主键 |

**响应**：`200` `Failure`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/failures/01J9Z6K3M8Q2R5T7V0W1X2Y3A5
```

#### API-903 人工重试 {: #api-903 }

`POST /api/v1/failures/{failure_id}/retry` · 本期

**关联需求**：[FR-701 失败队列与重试](product-requirements.md#fr-701)、[FR-702 超时、巡检与断点恢复](product-requirements.md#fr-702)。

未解决项可调用（包括 `attempts>=3`）；接口把该项排入重试调度，`attempts` 在重跑开始时继续累计，成功后写 `resolved_at`。规则见 [FR-701](product-requirements.md#fr-701)。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `failure_id` | string(ulid) | 是 | 否 | 失败记录主键 |

无请求体。

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `Failure` | 重试已排入调度 |
| 404 | `NOT_FOUND` | 失败记录不存在 |
| 409 | `INVALID_STATE` | 失败记录已解决 |
| 409 | `CONFLICT` | 正在重跑 |

**请求示例**

```http
POST /api/v1/failures/01J9Z6K3M8Q2R5T7V0W1X2Y3A5/retry
```

#### API-904 只读统计 {: #api-904 }

`GET /api/v1/stats/overview` · 本期

**关联需求**：[PRD 4.9.3 统计口径](product-requirements.md#493)、[NFR-08 可运维性](product-requirements.md#5)。

返回只读统计，不写业务表；字段见 `StatsOverview`，口径见 [PRD 4.9.3](product-requirements.md#493)。待人工失败数按当前快照，其他指标按时间窗口内记录计算。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `from` | string(date-time) | 否 | 否 | 窗口起点（含）；省略表示不设下界 |
| query | `to` | string(date-time) | 否 | 否 | 窗口终点（不含）；省略表示不设上界 |

**响应**：`200` `StatsOverview`。

**请求示例**

```http
GET /api/v1/stats/overview?from=2026-12-01T00:00:00Z&to=2026-12-22T00:00:00Z
```

#### API-905 备份记录 {: #api-905 }

`GET /api/v1/backups` · 本期

**关联需求**：[FR-703 备份与恢复](product-requirements.md#fr-703)。

分页返回备份记录，按 `started_at` 倒序。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `kind` | string(enum) | 否 | 否 | `db`、`files`、`config` |
| query | `ok` | boolean | 否 | 否 | 备份是否成功 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.2](#22) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.2](#22) |

**响应**：`200` `CursorPage<Backup>`。

**请求示例**

```http
GET /api/v1/backups?kind=db&ok=true&limit=50
```

#### API-906 备份详情 {: #api-906 }

`GET /api/v1/backups/{backup_id}` · 本期

**关联需求**：[FR-703 备份与恢复](product-requirements.md#fr-703)。

返回一条备份记录。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `backup_id` | string(ulid) | 是 | 否 | 备份记录主键 |

**响应**：`200` `Backup`；`404` `NOT_FOUND`。

**请求示例**

```http
GET /api/v1/backups/01J9Z6K3M8Q2R5T7V0W1X2Y3A6
```

#### API-907 触发备份 {: #api-907 }

`POST /api/v1/backups` · 本期

**关联需求**：[FR-703 备份与恢复](product-requirements.md#fr-703)。

请求异步备份，完成后通过 API-906 查看；备份失败保留记录，不覆盖上一次成功。`files` 只备份原件。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `kind` | string(enum) | 是 | 否 | `db`、`files`、`config` |

**响应**：`202` `{"backup_id": string(ulid)}`。

**请求示例**

```http
POST /api/v1/backups
Content-Type: application/json

{
  "kind": "db"
}
```

### 5.10 基础设施

#### 健康检查 {: #healthz }

`GET /healthz` · 基础设施

**关联需求**：无（基础设施端点，仅用于部署探活）。

仅用于部署探活，不带版本号。

**请求**

无请求参数。

**响应**：`200` `{"status": "ok"}`。

**请求示例**

```http
GET /healthz
```

## 6 非 HTTP 接口

以下适配器属于内部接口，不分配 `API-xxx` 编号；业务行为见 PRD，实现方式见工程规范。

### 6.1 元数据来源

- **CrossRef**：按 DOI 获取元数据；`message` 原文删除 `reference` 数组后写入 `raw_metadata_crossref`。
- **PubMed**：CrossRef 无记录时回退，原始记录写入 `raw_metadata_pubmed`。
- **arXiv**：按 arXiv URL 或编号解析标识和元数据；解析出的 DOI 再走 CrossRef。
- 适配器必须区分“无记录”“暂时失败”“限流”“响应格式不合法”；异步流程中的失败写 `failures`，同步调用失败按本文错误结构映射。

### 6.2 模型与嵌入适配器

- 模型适配器覆盖英文卡片生成、中文翻译、自动校验和问答，输入输出及结构校验要求见 [FR-301](product-requirements.md#fr-301)、[FR-401](product-requirements.md#fr-401)、[FR-505](product-requirements.md#fr-505)。
- 只有英文主卡片生成证据候选；中文翻译只读取英文主卡片，不重新读取 PDF；模型名/版本写入卡片或校验记录，提示词和密钥不通过 HTTP 暴露。
- 嵌入适配器接收文本数组并返回同顺序向量数组；向量维度必须与当前 `index_builds.embedding_dim` 一致。当前构建、英文主卡片和中文译本共用同一模型与向量空间，查询使用当前构建的同一模型。

### 6.3 订阅源适配器

- `poll(cursor) → {items, next_cursor}`：返回本轮发现条目；每项至少带可解析的条目标识。
- `resolve(item_id) → {doi?, url?, metadata?}`：解析发现项为可入库的投递信息。
- 只有本轮轮询全部成功后才推进游标；失败保持原值，重试必须能重放同一区间。

### 6.4 提取与存储

PDF 解析由 MinerU 适配器完成，属于内部适配器；其输出映射到 `extractions` 的 `text_file_id`、`layout_file_id`、`assets` 及 `files`，不单独暴露 HTTP 接口。提取流程同时从正文的作者关键词段识别作者关键词，写入 `extractions.keywords` 并回写 `papers.keywords`（见 PRD FR-203），不由卡片模型生成。存储根目录、备份目标和文件写入规则由部署配置和工程规范决定。

### 6.5 全文获取（后续版本）

来源顺序、触发条件、状态和用户提示见 [PRD 6.3](product-requirements.md#63)；人工触发协议见 API-209。本期不实现。

## 7 变更记录

| 日期 | 变更 | 说明 |
|---|---|---|
| 2026-12-22 | 关键词改取文章作者关键词 | 英文主卡片模型输出不再包含 `keywords`；`KnowledgeCard.keywords` 来自文章作者关键词（`extractions.keywords` 回写 `papers.keywords`）；分节内容与展示形式以卡片内容规范 §6 为准 |
| 2026-12-22 | 规范卡片展示与内容 | `KnowledgeCard` 增加 `authors`、`domains`、`journal`、`doi`；卡片直接使用文献题名；`body_json` 使用五节 `schema 2` 与内嵌 `citations`；`keywords`/`domains` 分别返回；展示结构和 LLM 输出规则见卡片内容规范 |
| 2026-12-22 | 每个接口详情补充关联需求 | 在方法路径下列出总览映射的功能需求名称与链接，总览仍是唯一维护入口；接口文档规范同步要求 |
| 2026-12-22 | 为全部接口补充请求示例 | 54 个业务接口和 `healthz` 均给出具体请求示例，包含 URL、路径参数、query/header 及 body/formData 的示例值；更新 §5 和接口文档规范 |
| 2026-12-22 | 明确请求体和布尔查询参数 | 除通用 HTTP 头外只接受请求表列出的业务参数；未列 `body`/`formData` 的接口不接收请求体；查询布尔值统一为 `true`/`false`，下载示例改为 `?download=true` |
| 2026-12-22 | 补全列表接口分页请求参数 | 16 个返回 `CursorPage<T>` 的列表接口在请求表逐项列出 `limit`、`cursor`；更新 §2.2、§5 和接口文档规范 |
| 2026-12-22 | 统一补全请求路径参数 | 所有带路径参数的接口均在请求表列出实际参数；接口文档规范同步要求 |
| 2026-12-22 | 补全 API-104 请求与响应 | 明确路径参数 `intake_id`，列出 `Intake` 返回范围与 `404 NOT_FOUND`，补充响应示例 |
| 2026-12-22 | PDF 提取统一为 MinerU | `Extraction.engine` 本期固定为 `mineru`，OCR、表格与版式由 MinerU 处理 |
| 2026-12-21 | 按接口文档规范重组接口文档；增加接口总览和需求映射；统一共享模型和接口条目 | 保留路径、方法和既有错误码；列表统一分页，补充 405、416 错误；API-406、API-605、API-805、API-904 的响应结构在本次规范化中明确 |

> 本版为规范化草案。新增的错误码、分页和响应结构需在接口评审中确认。
