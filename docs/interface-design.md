# CLB 接口设计文档

> 本文定义 CLB 的 HTTP 接口契约，是前端、后端、联调和测试共同使用的协议来源。
>
> 业务规则以[产品需求文档](product-requirements.md)为准，字段和约束以[数据与记录设计](data-design.md)为准，实现约定以[工程规范](engineering-standards.md)为准。本文只定义 HTTP 协议、接口视图和接口与需求的映射，不重复上述文档中的规则。
>
> 编写和维护方式见[接口文档规范](api-documentation-standard.md)。当前契约载体为 Markdown；实现后由 FastAPI 导出 OpenAPI 3.1 作为机器契约，Postman 集合从契约导入，不单独作为字段定义的来源。
>
> 本文只呈现当前生效的最终设计，不记录修改过程，不保留已合并、移除或更名的接口编号、路径和旧描述。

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
    C["提取 Extractions / 卡片 Cards<br/>API-3xx"]:::chain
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
| 关联文档 | 产品需求、数据与记录设计、工程规范、接口文档规范 |
| 接口规模 | 本期业务接口 36 个；后续版本业务接口 1 个；基础设施端点 1 个 |

## 2 通用约定

### 2.1 接口组织原则

- **一个资源集合只有一个查询入口。** 集合读取统一为 `GET /api/v1/<resources>` 并返回 `CursorPage<T>`。按主键查询一条记录时，把主键作为同一集合接口的过滤参数（例如 `GET /api/v1/intakes?intake_id=<ulid>`），不另设 `GET /.../{id}` 详情端点。按父资源归属的集合（某篇文献的文件、提取、卡片等）同样通过对应集合接口的 `paper_id` 过滤，不按父资源再开列表。
- **写操作按资源语义选择方法。** 创建用 `POST`，状态更新用 `PATCH`，关联的新增或恢复用 `PUT`、取消用 `DELETE`；无法用资源状态表达的动作使用 `POST /<resource>/{id}/<action>`。查询接口不改变资源状态，写接口不使用列表过滤参数。
- **同一操作只有一个接口。** 输入形式差异用一个字段自动识别，不按输入形式复制路由；不同请求语义或不同请求载体的操作不强行合并。
- **异步操作统一为 `202` + 资源编号。** 进度与结果通过该资源的同一个查询接口读取，不另建轮询端点。
- **派生视图只因返回结构不同而独立。** 知识卡片、检索、问答、统计是独立的只读视图，不复制底层资源的增删改入口。
- **同一资源只定义一套返回模型。** 完整视图明显更大时，用 `view=summary|detail` 在同一查询接口切换；不因此拆接口。

### 2.2 路径、格式与公共类型

- 业务接口基础路径为 `/api/v1`；`GET /healthz` 是不带版本号的部署探活端点。
- JSON 请求和响应使用 UTF-8；普通接口使用 `application/json`，文件上传使用 `multipart/form-data`。
- 时间使用 UTC ISO-8601 文本，例如 `2026-12-16T05:00:00Z`；标识使用 ULID。
- JSON 列以 JSON 对象或数组返回，不返回二次转义的字符串；数据库 `0/1` 标志在接口中暴露为布尔值；无值返回 `null`，不用空串占位。
- 除通用 HTTP 头外，只接受请求表中列出的业务参数；未列出 `body` 或 `formData` 的接口不接收请求体。查询参数中的布尔值使用 `true`、`false`。
- 字段名用 `snake_case`；枚举值区分大小写。业务字段的名称、含义和约束沿用数据设计，API 补充字段在[第 3 节](#3)定义。
- 创建或提交接口返回的 `<resource>_id` 与对象主键对应关系：`intake_id` ↔ `Intake.id`、`build_id` ↔ `IndexBuild.id`、`backup_id` ↔ `Backup.id`、`sub_id` ↔ `Subscription.sub_id`。
- 路径参数、主键过滤参数与数据表主键的对应如下；这些参数的类型均为 `string(ulid)`（`slug` 除外）：

| 参数 | 对应主键 |
|---|---|
| `intake_id` | `intake.id` |
| `paper_id` | `papers.paper_id` |
| `file_id` | `files.file_id` |
| `extraction_id` | `extractions.id` |
| `card_id` | `cards.card_id` |
| `anchor_id` | `anchors.anchor_id` |
| `check_id` | `checks.id` |
| `review_id` | `reviews.review_id` |
| `project_id` | `projects.project_id` |
| `build_id` | `index_builds.id` |
| `sub_id` | `subscriptions.sub_id` |
| `failure_id` | `failures.id` |
| `backup_id` | `backups.id` |
| `chat_log_id` | `chat_log.id` |
| `slug` | `papers.slug`（`string`，唯一） |

### 2.3 集合读取、过滤与分页

- 所有集合读取接口返回 `CursorPage<T>`：`{"items": [...], "next_cursor": string|null}`，不返回裸数组。
- 集合读取接口统一接受 `limit`（integer，默认 50，最大 200）和 `cursor`（不透明 string）。省略 `cursor` 取第一页；没有更多数据时 `next_cursor` 为 `null`。非法 `limit` 或 `cursor` 返回 `400 INVALID_ARGUMENT`。
- 按主键查询一条记录时，在同一集合接口上使用主键过滤参数，例如 `GET /api/v1/intakes?intake_id=<ulid>`。`items` 最多 1 条（也可传 `limit=1`）；没有匹配项时返回 `200` 和空 `items`，不返回 `404`。`404` 只用于路径上被操作的目标或关联对象不存在。
- `GET` 查询参数中的多值过滤使用同名参数重复表达，例如 `?keyword=a&keyword=b`，不使用逗号拼接。同一字段多值为 OR；不同字段之间为 AND。
- 各列表接口列出的过滤参数之外，不再接受未声明的过滤语义。过滤参数的枚举值沿用数据设计中对应字段的取值。
- 每个集合读取接口在说明中给出排序；未明确说明时按最新记录在前排序。分页必须使用稳定排序：主排序字段相同时以主键或等价的唯一键兜底。
- 过滤参数只影响查询结果，不改变资源状态；写接口不使用列表过滤参数。
- 每个集合读取接口的请求表逐项列出它支持的过滤参数（含 `limit`、`cursor`），不省略。

### 2.4 读取视图

- 默认情况下，资源只使用一个完整视图（如 `Intake`、`Paper`、`File`、`Extraction`、`Check`、`ChatLog`），数据量小的资源直接返回全部字段。
- `cards`、`reviews`、`knowledge-cards` 额外支持 `view=summary|detail`，默认 `summary`：
  - `cards?view=detail` 返回 `CardDetail`（`CardSummary` + `body_json` + `anchors`）；
  - `reviews?view=detail` 返回 `ReviewDetail`（`Review` + `check` + `group`）；
  - `knowledge-cards?view=detail` 返回 `KnowledgeCardDetail`（`KnowledgeCard` + 每语言的正文、锚点与生成信息）。
- `view` 只改变返回字段，不改变过滤语义、排序或分页；查询单条完整数据仍使用同一集合接口加主键过滤，不新增路径。
- 写接口返回更新后的资源视图，具体模型在各接口响应中说明。

### 2.5 错误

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
| 404 | `NOT_FOUND` | 路径上的资源或关联对象不存在 |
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
- 集合按主键过滤但没有匹配项时返回 `200` 空页，不是 `404`。`404` 表示被路径指定的可操作资源或其目标不存在。

### 2.6 异步、幂等与并发

- 提交类异步接口返回 `202 Accepted` 和资源编号；`202` 仅表示已受理，完成状态通过对应的集合查询接口查询。后台失败写入 `failures`，提交接口不因后台失败改写本次 HTTP 响应。
- 同步问答的模型调用或引用校验失败返回 `502 UPSTREAM_FAILED`，可写一条 `answer=null` 的 `chat_log`；用户重新提问，不自动重跑、不进入失败队列。
- 本版本不提供通用 `Idempotency-Key`。重复投递会各自留下 `intake` 记录，但业务唯一约束和判重流程保证不重复建立文献或文件；同一文献内 `sha256` 相同的文件不重复登记。
- 项目关联使用 `PUT`，重复调用按目标状态幂等；撤稿、指定当前构建在目标状态已达成时按已生效处理；取消项目关联对已取消的关联也按目标状态处理。调用不存在的资源仍返回 `404`。
- 复核工单的领取和裁决都是同一资源的状态更新，统一由 `PATCH /api/v1/reviews/{review_id}` 完成；只有当前状态允许的转换可以执行。
- 同一索引 target 已有运行中的构建、同一订阅已有运行中的同步、同一失败项正在重跑时返回 `409 CONFLICT`；已结单工单再次领取或裁决返回 `409 INVALID_STATE`。

### 2.7 文件

- 上传字段名固定为 `file`；`role` 可选，只接受原件角色 `pdf`、`supplement`、`dataset`、`code`。省略 `role` 时按文件类型推断（PDF 为 `pdf`）。
- 类型白名单、单文件大小上限、存储根目录由部署配置决定。类型不允许返回 `415 UNSUPPORTED_FILE_TYPE`；超过大小返回 `413 FILE_TOO_LARGE`；`role` 与文件类型不匹配返回 `400 INVALID_ARGUMENT`。
- 文件完整写入后才返回；`sha256` 和 `bytes` 由服务端计算，不信任客户端提供的路径、哈希、大小或文件名。
- `GET /api/v1/files/{file_id}/content` 返回二进制流，媒体类型按登记角色/文件确定。`?download=true` 使用 `Content-Disposition: attachment`，否则为 `inline`。PDF 支持 HTTP `Range`：成功分片返回 `206`，无效范围返回 `416`，并返回 `Accept-Ranges: bytes`、`Content-Range`。
- 文件元数据使用 `File` 模型；数据库 `files.path` 是内部字段，不进入 HTTP 接口视图。下载和预览通过 `GET /api/v1/files/{file_id}/content`，以 `file_id` 定位。
- 给已有文献补传原件使用 `POST /api/v1/papers/{paper_id}/files`；文件投递使用 `POST /api/v1/intakes/file`，两者都会校验同样的文件规则。

### 2.8 认证与操作者字段

- 本期是单机、内网、受信任服务：不提供登录、注册、token、用户或权限接口，不返回 401/403 认证语义，不得直接暴露公网。
- 用户投递接口必须传 `actor`（string）；可选 `project_id` 必须是存在且 `active=true` 的项目。提交时项目不存在返回 `404`，已停用返回 `409 INVALID_STATE`，校验失败时不写 `intake`。
- 复核领取和裁决必须传 `reviewer`（string），写入 `reviews.reviewer`。`actor`/`reviewer` 只是调用方传入的名称，不作为身份认证。
- 数据设计没有操作者字段的动作不强制传操作者，也不额外记录；系统订阅以 `ai:<sub_id>` 作为 `intake.actor`。

### 2.9 编号、版本与文档维护

- `API-xxx` 是接口编号，在本文内唯一；OpenAPI 的 `operationId` 以 `API-xxx` 开头，当前直接使用 `API-xxx`。本文接口标题的锚点与编号一致。
- 生命周期使用 `本期`、`后续版本`、`待确认`；本文档状态使用 `草案`、`已冻结`。
- 接口按业务资源分组。一个接口可以关联多个需求，一个需求可以出现在多个接口行；需求映射以[第 4 节](#4)总览为维护入口，接口详情同步列出同一组需求，不按需求拆接口。
- 当前阶段以本文为契约源；实现后 OpenAPI 3.1 接管机器契约。行为或协议变更时，同一次变更同步 PRD、数据设计、本文、工程规范和测试。
- 路径主版本为 v1；响应字段的新增保持兼容，删除、改名、改类型等破坏性变更必须升主版本。
- 本文只呈现当前生效的最终契约。文档不设变更记录，不写“删除 / 合并 / 替换 / 改名 / 原先”等修改过程；已不存在的接口编号、路径、旧视图和旧字段不进入本文、需求文档、数据设计、工程规范或索引页。

## 3 共享模型

业务字段的名称、含义和约束以[数据与记录设计](data-design.md)为准。本节只定义接口视图、API 补充字段、包裹对象和 API 专属枚举。

### 3.1 表行视图

| 模型 | 定义 |
|---|---|
| `Intake` | [`intake`](data-design.md#intake) 表全部字段，排除 `raw_metadata_crossref`、`raw_metadata_pubmed` |
| `Paper` | [`papers`](data-design.md#papers) 表全部字段 + `retracted`、`family_id`、`is_current`；后续启用全文获取后增加 `fulltext_state` |
| `File` | [`files`](data-design.md#files) 表全部字段，排除内部 `path` |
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
| `Failure` | [`failures`](data-design.md#failures) 表全部字段 + `pending_manual` |
| `Backup` | [`backups`](data-design.md#backups) 表全部字段 + `state` |
| `ChatLog` | [`chat_log`](data-design.md#chat_log) 表全部字段 |

API 补充字段：

| 字段 | 所在模型 | 类型 | 说明 |
|---|---|---|---|
| `retracted` | `Paper` | boolean | `retracted_at` 非空时为 `true` |
| `family_id` | `Paper` | string(ulid) | 同族根行的 `paper_id`；根行为自身，子版本为 `parent_id` |
| `is_current` | `Paper` | boolean | 按 PRD 3.4 的同族版本规则判定为当前版本 |
| `fulltext_state` | `Paper` | string(enum) | 后续启用全文获取后才有；值见 PRD 6.3 |
| `is_current` | `Extraction` | boolean | 同篇最新 `status=ok` 且 `text_file_id` 非空的提取 |
| `state` | `IndexBuild`、`Backup` | string(enum) | `running`、`succeeded`、`failed`；运行中 `ok=null`、`finished_at=null`，成功 `ok=true`，失败 `ok=false` |
| `pending_manual` | `Failure` | boolean | `attempts>=3` 且 `resolved_at` 为空 |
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

- 知识卡片列表每篇文献族只返回当前版本且英文主卡片 `status=ok` 的一条；中文译本可用时一并返回，不单独决定列表是否存在。
- 详情中 `languages` 只包含 `status=ok` 的可用语言；中文不可用时只用英文，不伪造中文。翻译过程状态通过 `GET /api/v1/cards?paper_id=<paper_id>` 查询。
- 旧版本卡片不进入知识卡片对象；查询旧版本使用 `GET /api/v1/cards?paper_id=<paper_id>`。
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

### 3.4 统计对象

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

本表是接口与需求映射的唯一维护入口：一个接口可列出多个需求，一个需求也可出现在多个接口行；编号、路径和需求发生变化时先改本表，再同步各接口详情中的关联需求。接口按业务域分组：`API-1xx` 投递、`API-2xx` 文献与文件、`API-3xx` 提取与卡片、`API-4xx` 校验与复核、`API-5xx` 项目、`API-6xx` 索引、`API-7xx` 阅读/检索/问答、`API-8xx` 订阅、`API-9xx` 运维。关联需求为主要承载或直接触发该接口的功能需求；没有对应 FR 的接口可引用相关 PRD 条目或 NFR，不替代 PRD 的完整规则；后台处理需求可以没有直接 HTTP 接口。

| 编号 | 方法与路径 | 用途 | 关联需求 | 状态 |
|---|---|---|---|---|
| API-101 | `POST /api/v1/intakes` | 提交 DOI 或链接投递 | [FR-101]、[FR-102]、[FR-103]、[FR-104] | 本期 |
| API-102 | `POST /api/v1/intakes/file` | 上传文件投递 | [FR-101]、[FR-102]、[FR-103]、[FR-104]、[FR-107]、[FR-202] | 本期 |
| API-103 | `GET /api/v1/intakes` | 查询投递（含按主键单条） | [FR-101]、[FR-102]、[FR-103]、[FR-104]、[FR-106]、[FR-107] | 本期 |
| API-104 | `PATCH /api/v1/intakes/{intake_id}` | 人工改判 | [FR-104]、[FR-106] | 本期 |
| API-201 | `GET /api/v1/papers` | 文献列表、版本族与元数据精确检索 | [FR-105]、[FR-201]、[FR-502]、[FR-507] | 本期 |
| API-202 | `PATCH /api/v1/papers/{paper_id}` | 人工标记撤稿 | [FR-205] | 本期 |
| API-203 | `POST /api/v1/papers/{paper_id}/files` | 给已有文献补传原件 | [FR-202] | 本期 |
| API-204 | `GET /api/v1/files` | 查询文件 | [FR-202] | 本期 |
| API-205 | `GET /api/v1/files/{file_id}/content` | 下载/预览文件 | [FR-202]、[FR-506] | 本期 |
| API-206 | `POST /api/v1/papers/{paper_id}/fulltext/acquire` | 人工触发全文获取 | [PRD 6.3][PRD-6.3] | 后续版本 |
| API-301 | `GET /api/v1/extractions` | 提取记录 | [FR-203]、[FR-204] | 本期 |
| API-302 | `GET /api/v1/cards` | 语言卡片（含锚点） | [FR-301]、[FR-302]、[FR-303] | 本期 |
| API-401 | `GET /api/v1/checks` | 校验记录 | [FR-401]、[FR-402] | 本期 |
| API-402 | `GET /api/v1/reviews` | 复核工单 | [FR-403]、[FR-404] | 本期 |
| API-403 | `PATCH /api/v1/reviews/{review_id}` | 领取或裁决复核工单 | [FR-402]、[FR-403]、[FR-404] | 本期 |
| API-501 | `GET /api/v1/projects` | 项目列表 | [FR-501] | 本期 |
| API-502 | `POST /api/v1/projects` | 新建项目 | [FR-501] | 本期 |
| API-503 | `PATCH /api/v1/projects/{project_id}` | 修改项目/启停 | [FR-501] | 本期 |
| API-504 | `GET /api/v1/project-papers` | 项目文献关联 | [FR-502] | 本期 |
| API-505 | `PUT /api/v1/project-papers/{project_id}/{paper_id}` | 添加或恢复关联 | [FR-502] | 本期 |
| API-506 | `DELETE /api/v1/project-papers/{project_id}/{paper_id}` | 取消关联（软取消） | [FR-502] | 本期 |
| API-601 | `GET /api/v1/index-builds` | 索引构建列表 | [FR-503] | 本期 |
| API-602 | `POST /api/v1/index-builds` | 发起构建 | [FR-503]、[FR-504] | 本期 |
| API-603 | `PATCH /api/v1/index-builds/{build_id}` | 指定当前构建/回退 | [FR-503] | 本期 |
| API-701 | `GET /api/v1/knowledge-cards` | 知识卡片列表（含单篇详情） | [FR-303]、[FR-506] | 本期 |
| API-702 | `POST /api/v1/search` | 向量检索（不生成答案） | [FR-504]、[FR-505] | 本期 |
| API-703 | `POST /api/v1/qa` | 检索 + 生成带出处答案 | [FR-303]、[FR-504]、[FR-505] | 本期 |
| API-704 | `GET /api/v1/chat-logs` | 问答记录/会话历史 | [FR-505] | 本期 |
| API-801 | `GET /api/v1/subscriptions` | 订阅列表 | [FR-601] | 本期 |
| API-802 | `POST /api/v1/subscriptions` | 新建订阅 | [FR-601] | 本期 |
| API-803 | `PATCH /api/v1/subscriptions/{sub_id}` | 修改订阅/启停 | [FR-601] | 本期 |
| API-804 | `POST /api/v1/subscriptions/{sub_id}/sync` | 人工触发一次同步 | [FR-602] | 本期 |
| API-901 | `GET /api/v1/failures` | 失败队列 | [FR-701]、[FR-702] | 本期 |
| API-902 | `POST /api/v1/failures/{failure_id}/retry` | 人工重试 | [FR-701]、[FR-702] | 本期 |
| API-903 | `GET /api/v1/stats/overview` | 只读统计 | [PRD 4.9.3][PRD-4.9.3]、[NFR-08 可运维性][NFR-08] | 本期 |
| API-904 | `GET /api/v1/backups` | 备份记录 | [FR-703] | 本期 |
| API-905 | `POST /api/v1/backups` | 触发备份 | [FR-703] | 本期 |

基础设施端点：

| 标识 | 方法与路径 | 用途 | 状态 |
|---|---|---|---|
| healthz | `GET /healthz` | 部署探活，返回 `{"status":"ok"}` | 基础设施、未版本化 |

## 5 关键流程

### 5.1 投递、PDF 预解析与 CrossRef 元数据

```mermaid
sequenceDiagram
    participant C as 客户端
    participant A as HTTP API
    participant Q as 后台流水线
    participant X as CrossRef / PubMed

    C->>A: POST /api/v1/intakes/file（或 POST /api/v1/intakes）
    A-->>C: 202 {intake_id, file_sha256?}
    A->>Q: 写 intake（doi_status=pending）
    Q->>Q: PDF 预解析：元数据 → 前 2 页文本 → 限页 OCR
    Q->>Q: 得到 doi 或 not_found
    Q->>X: DOI → CrossRef（无记录时回退 PubMed）
    X-->>Q: 元数据
    Q->>Q: 元数据校验 → 判重 → decision / paper_id
    C->>A: GET /api/v1/intakes?intake_id=...
    A-->>C: CursorPage<Intake>
    alt 预解析 / 元数据 / 判重失败
        C->>A: GET /api/v1/failures?module=intake&ref_id=...
        C->>A: POST /api/v1/failures/{failure_id}/retry
    end
```

`POST /api/v1/intakes/file` 在文件完整落盘后返回 `202`、`intake_id` 和 `file_sha256`，不等待解析完成；`POST /api/v1/intakes` 的 JSON 投递走同一后台流程，但不执行 PDF 预解析。两者受理后，客户端都通过 `GET /api/v1/intakes?intake_id=<intake_id>` 读取同一份 `Intake` 当前快照（返回 `CursorPage<Intake>`）：

- `doi_status=pending` 表示标识仍在解析（文件投递包括在等待 PDF 预解析）；完成后为 `found`、`not_found` 或 `failed`。`doi_source` 记录来源：`from_input`、`from_link`、`from_pdf_metadata`、`from_pdf_text`、`from_pdf_url`、`from_arxiv_id`、`from_crossref`。
- PDF 预解析由 `POST /api/v1/intakes/file` 异步触发，是 `intake` 处理流水线中的一步，不单独暴露 HTTP 接口：先读 PDF 信息字典/XMP，再读前 2 页文本；没有可用文本层时由 MinerU 只对这几页做 OCR。依次尝试 PDF 元数据（`from_pdf_metadata`）、正文（`from_pdf_text`）、正文中的 URL（`from_pdf_url`）取得 DOI。预解析只写 `intake` 的 `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status`，不创建 `extractions`、`files`、`anchors` 或 `papers`。
- 取得 DOI 后，后台调用 CrossRef；CrossRef 无记录时回退 PubMed。这是内部适配器，不暴露 HTTP 接口。规范化后的 8 键题录写入 `metadata_json`；`metadata_status=ok` 才继续判重，随后把 `decision`、`dedup_by`、`paper_id` 回写到原来的 `intake`。
- 判重完成后 `decision=needs_review` 时，用 `PATCH /api/v1/intakes/{intake_id}` 提交人工改判：`decision` 可取 `create_paper`、`create_version`、`duplicate`、`attach_file`；`duplicate` 和 `attach_file` 需带 `target_paper_id`。
- 预解析、元数据获取或判重失败时，`decision=failed`（或 `doi_status`/`metadata_status` 为 `failed`）。用 `GET /api/v1/failures?module=intake&ref_id=<intake_id>` 找到失败项，再用 `POST /api/v1/failures/{failure_id}/retry` 重试；重试从该次投递未完成的步骤继续。`incomplete_metadata` 走同一失败队列，`needs_review` 不进失败队列。
- 文献建立后的正式提取用 `GET /api/v1/extractions?paper_id=<paper_id>` 查看；它与 `intake` 上的 PDF 预解析不是同一概念。

PDF 文件投递取得 DOI、元数据通过后，查询到的典型记录（只列关键字段）：

```json
{
  "items": [
    {
      "id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z8",
      "channel": "by_file",
      "input_value": "paper.pdf",
      "doi": "10.1000/xyz",
      "doi_status": "found",
      "doi_source": "from_pdf_text",
      "metadata_status": "ok",
      "decision": "create_paper",
      "paper_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5"
    }
  ],
  "next_cursor": null
}
```

## 6 接口详情

本节按业务域列出每个接口的请求参数、响应和请求示例。路径参数是所属接口请求表的一部分；集合读取接口的全部过滤参数（含 `limit`、`cursor`）逐项列出。共享模型见[第 3 节](#3)，分页和过滤通用规则见 [2.3](#23)，读取视图约定见 [2.4](#24)。每个接口的关联需求与总览同步；示例中的编号、文本和查询值为演示数据。

### 6.1 投递（API-1xx）

投递通过 `POST /api/v1/intakes`（DOI 或链接）或 `POST /api/v1/intakes/file`（文件）创建；两者都写入一条 `intake` 并异步处理。处理顺序和字段变化见 [5.1](#51-pdf-crossref)；客户端用 `GET /api/v1/intakes` 持续读取同一快照。

#### API-101 提交 DOI 或链接 {: #api-101 }

`POST /api/v1/intakes` · 本期

**关联需求**：[FR-101 投递入口][FR-101]、[FR-102 DOI 解析][FR-102]、[FR-103 元数据获取与校验][FR-103]、[FR-104 判重][FR-104]。

提交 DOI 或链接。服务端按输入形式分类：合法裸 DOI 记 `channel=by_doi`、`doi_source=from_input`；`http(s)` URL 记 `channel=by_link`，从 URL 解析出的 DOI 记 `from_link`。URL 只解析标识，不抓取任意网页。后台执行标识解析、元数据补全和判重；`202` 只表示投递已受理，不代表文献已创建。重复调用会各自创建 `intake`，不提供 `Idempotency-Key`。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `input_value` | string | 是 | 否 | 非空；合法裸 DOI 或 `http(s)` 绝对 URL，服务端按输入形式识别 |
| body | `actor` | string | 是 | 否 | 提交者，写入 `intake.actor` |
| body | `project_id` | string(ulid) | 否 | 是 | 省略或 `null` 表示不关联；提供时须存在且启用 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"intake_id": string(ulid)}` | 已受理，异步处理 |
| 400 | `INVALID_ARGUMENT` | `input_value` 既不是合法 DOI，也不是合法 `http(s)` URL |
| 404 | `NOT_FOUND` | 提供的项目不存在 |
| 409 | `INVALID_STATE` | 提供的项目已停用 |

**请求示例**

```http
POST /api/v1/intakes
Content-Type: application/json

{
  "input_value": "10.1000/xyz",
  "actor": "alice",
  "project_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z4"
}
```

同一接口提交链接：

```http
POST /api/v1/intakes
Content-Type: application/json

{
  "input_value": "https://doi.org/10.1000/xyz",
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

#### API-102 上传文件投递 {: #api-102 }

`POST /api/v1/intakes/file` · 本期

**关联需求**：[FR-101 投递入口][FR-101]、[FR-102 DOI 解析][FR-102]、[FR-103 元数据获取与校验][FR-103]、[FR-104 判重][FR-104]、[FR-107 PDF 投递预解析][FR-107]、[FR-202 原件与派生文件归档][FR-202]。

上传文件并创建投递；文件完整落盘后才返回 `202`，不等待解析完成。`role=pdf` 时由该请求在后台按 FR-107 从 PDF 元数据和前若干页文本/OCR 预解析标识与题录，再进入统一的元数据获取、判重流程；这一步不创建提取记录，正式提取在文献建立后进行。PDF 预解析是 `intake` 处理流水线中的步骤，没有单独的 HTTP 接口，结果由 `GET /api/v1/intakes` 查询。其他角色不用于预解析。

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
| 202 | `{"intake_id": string(ulid), "file_sha256": string}` | 已受理，异步处理；后续用 `GET /api/v1/intakes?intake_id=...` 查询解析结果 |
| 400 | `INVALID_ARGUMENT` | 请求字段非法，或 `role` 与文件类型不匹配 |
| 404 | `NOT_FOUND` | 提供的项目不存在 |
| 409 | `INVALID_STATE` | 提供的项目已停用 |
| 413 | `FILE_TOO_LARGE` | 文件超过大小限制 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 文件类型不允许 |

**请求示例**

```text
POST /api/v1/intakes/file
Content-Type: multipart/form-data

file = paper.pdf (binary)
actor = alice
project_id = 01J9Z6K3M8Q2R5T7V0W1X2Y3Z4
role = pdf
```

#### API-103 查询投递 {: #api-103 }

`GET /api/v1/intakes` · 本期

**关联需求**：[FR-101 投递入口][FR-101]、[FR-102 DOI 解析][FR-102]、[FR-103 元数据获取与校验][FR-103]、[FR-104 判重][FR-104]、[FR-106 人工改判与收件失败分支][FR-106]、[FR-107 PDF 投递预解析][FR-107]。

分页返回投递记录，按 `at` 倒序。传入 `intake_id` 时返回该条记录的当前快照（`items` 最多 1 条），后台继续更新同一条记录；这是读取单条投递的唯一入口。`doi_status`、`doi_source`、`metadata_status`、`decision`、`paper_id` 的含义和推进顺序见 [5.1](#51-pdf-crossref)。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `intake_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `project_id` | array<string(ulid)> | 否 | 否 | 按项目过滤 |
| query | `channel` | array<string(enum)> | 否 | 否 | `by_doi`、`by_link`、`by_file`、`by_subscription` |
| query | `decision` | array<string(enum)> | 否 | 否 | `create_paper`、`create_version`、`attach_file`、`duplicate`、`needs_review`、`incomplete_metadata`、`failed` |
| query | `doi_status` | array<string(enum)> | 否 | 否 | `pending`、`found`、`not_found`、`failed` |
| query | `metadata_status` | array<string(enum)> | 否 | 否 | `ok`、`incomplete`、`conflict`、`failed` |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按已关联文献过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Intake>`。没有匹配项返回空 `items`，不返回 `404`。

**请求示例**

```http
GET /api/v1/intakes?intake_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z7&limit=1
```

按条件查列表：

```http
GET /api/v1/intakes?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&decision=needs_review&limit=50
```

#### API-104 人工改判 {: #api-104 }

`PATCH /api/v1/intakes/{intake_id}` · 本期

**关联需求**：[FR-104 判重][FR-104]、[FR-106 人工改判与收件失败分支][FR-106]。

仅当当前 `decision=needs_review` 时调用；只改判并触发该次投递重跑，不合并文献行，不额外记录改判人，沿用 `intake.project_id`。`attach_file` 只把本次原件挂到 `target_paper_id` 指定的文献，不重复建文献行。规则见 [FR-106][FR-106]。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `intake_id` | string(ulid) | 是 | 否 | 投递记录主键 |
| body | `decision` | string(enum) | 是 | 否 | `create_paper`、`create_version`、`duplicate`、`attach_file` |
| body | `target_paper_id` | string(ulid) | 否 | 否 | `duplicate` 或 `attach_file` 时必填；`create_version` 的目标由服务端按判重结果确定，`create_paper` 不指定目标文献 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `Intake` | 更新后的投递记录 |
| 404 | `NOT_FOUND` | 投递或 `target_paper_id` 不存在 |
| 409 | `INVALID_STATE` | 当前 `decision` 不是 `needs_review` |

**请求示例**

```http
PATCH /api/v1/intakes/01J9Z6K3M8Q2R5T7V0W1X2Y3Z7
Content-Type: application/json

{
  "decision": "duplicate",
  "target_paper_id": "01J9Z6K3M8Q2R5T7V0W1X2Y3Z5"
}
```

### 6.2 文献与文件（API-2xx）

#### API-201 文献列表、版本族与元数据精确检索 {: #api-201 }

`GET /api/v1/papers` · 本期

**关联需求**：[FR-105 版本归族][FR-105]、[FR-201 文献主档与标识][FR-201]、[FR-502 项目与文献关联][FR-502]、[FR-507 文献元数据精确检索][FR-507]。

分页返回文献，按 `added_at` 倒序。这是结构化检索，不依赖当前索引、不调用嵌入模型，没有卡片或文件的文献也可返回。`project_id` 只返回启用项目及其有效关联；项目已停用时不返回结果。作者、期刊按去首尾空白、大小写不敏感匹配。同字段多值 OR，不同字段 AND。`family_id` 过滤返回该文献族（根行及其全部版本）；`slug` 唯一，可按短名定位；`is_current=true` 只返回每族当前版本；传 `paper_id` 时返回该条文献。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `family_id` | array<string(ulid)> | 否 | 否 | 文献族根行的 `paper_id`；返回根行及全部版本 |
| query | `slug` | string | 否 | 否 | 文献短名精确匹配 |
| query | `project_id` | array<string(ulid)> | 否 | 否 | 项目过滤 |
| query | `keyword` | array<string> | 否 | 否 | 可重复；关键词/研究领域过滤，同时匹配 `keywords` 与 `domains` |
| query | `author` | array<string> | 否 | 否 | 可重复；作者姓名精确匹配 |
| query | `journal` | array<string> | 否 | 否 | 可重复；刊名精确匹配 |
| query | `year` | integer | 否 | 否 | 年份精确匹配 |
| query | `stage` | array<string(enum)> | 否 | 否 | `identified`、`archived`、`extracted`、`carded`、`checked`、`reviewed`、`indexed` |
| query | `kind` | array<string(enum)> | 否 | 否 | `paper`、`preprint`、`patent`、`dataset` |
| query | `retracted` | boolean | 否 | 否 | 是否撤稿；由 `retracted_at` 推导 |
| query | `is_current` | boolean | 否 | 否 | 是否同族当前版本 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Paper>`。

**请求示例**

```http
GET /api/v1/papers?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&keyword=antibody-design&stage=checked&limit=50
```

查一条文献：

```http
GET /api/v1/papers?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
```

查一个版本族：

```http
GET /api/v1/papers?family_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
```

#### API-202 人工标记撤稿 {: #api-202 }

`PATCH /api/v1/papers/{paper_id}` · 本期

**关联需求**：[FR-205 撤稿][FR-205]。

人工标记撤稿，不删除文献、文件、卡片或失败记录；重复撤稿返回当前值，不重复改时间。只允许设置 `retracted_at`，不支持清空。规则见 [FR-205][FR-205]。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |
| body | `retracted_at` | string(date-time) | 否 | 否 | 缺省取当前 UTC 时间 |

**响应**：`200` `Paper`；`404` `NOT_FOUND`。

**请求示例**

```http
PATCH /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
Content-Type: application/json

{
  "retracted_at": "2026-12-16T05:00:00Z"
}
```

#### API-203 给已有文献补传原件 {: #api-203 }

`POST /api/v1/papers/{paper_id}/files` · 本期

**关联需求**：[FR-202 原件与派生文件归档][FR-202]。

上传并直接登记到已有文献，不创建 `intake`。同一文献已有相同 `sha256` 的原件时返回已有 `File`（`200`），不新增行；新文件归档后返回 `201`。PDF 补传属于同一版本换文件，后续提取和卡片失效按 [FR-202][FR-202]、[FR-203][FR-203]、[FR-302][FR-302] 处理。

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

#### API-204 查询文件 {: #api-204 }

`GET /api/v1/files` · 本期

**关联需求**：[FR-202 原件与派生文件归档][FR-202]。

分页返回文件元数据，按 `stored_at` 倒序；`extraction_id` 非空的为派生文件。传 `paper_id` 查到该文献的原件与派生文件，传 `file_id` 查单个文件元数据；返回的 `File` 不包含内部 `path`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `file_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按所属文献过滤 |
| query | `extraction_id` | array<string(ulid)> | 否 | 否 | 按来源提取过滤 |
| query | `role` | array<string(enum)> | 否 | 否 | `pdf`、`supplement`、`dataset`、`code`、`text`、`layout`、`figure`、`table` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<File>`。

**请求示例**

```http
GET /api/v1/files?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5&limit=50
```

查单个文件元数据：

```http
GET /api/v1/files?file_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z6
```

#### API-205 下载/预览文件 {: #api-205 }

`GET /api/v1/files/{file_id}/content` · 本期

**关联需求**：[FR-202 原件与派生文件归档][FR-202]、[FR-506 阅读与出处定位][FR-506]。

返回文件二进制流。默认 `inline` 展示；`?download=true` 时作为附件。PDF 支持 `Range`，类型由登记的 `role` 决定。内部 `files.path` 不通过任何 HTTP 接口返回。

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

#### API-206 人工触发全文获取（后续版本） {: #api-206 }

`POST /api/v1/papers/{paper_id}/fulltext/acquire` · 后续版本

**关联需求**：[PRD 6.3 后续版本设计：全文获取（本期不实现）][PRD-6.3]。

后续版本设计，见 [PRD 6.3](product-requirements.md#63)；本期不实现、不开放调用。功能启用后，仅当前版本、没有完整 PDF、`fulltext_state` 为 `unchecked` 或 `unavailable` 时受理；与自动获取共用同一任务和状态机。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `paper_id` | string(ulid) | 是 | 否 | 文献主键 |

无请求体。

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"paper_id": string(ulid)}` | 已受理；用 `GET /api/v1/papers?paper_id=...` 读取 `fulltext_state` |
| 404 | `NOT_FOUND` | 文献不存在 |
| 409 | `INVALID_STATE` | 目标不是当前版本、已有完整 PDF、状态不允许，或功能未启用 |
| 409 | `CONFLICT` | 获取任务运行中，或存在未解决的 `fulltext` 失败记录（后者用 `POST /api/v1/failures/{failure_id}/retry` 重试） |

**请求示例**

```http
POST /api/v1/papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5/fulltext/acquire
```

### 6.3 提取与卡片（API-3xx）

提取、卡片生成和翻译由后台流水线自动触发，本组只提供查询；失败重试使用 `POST /api/v1/failures/{failure_id}/retry`。

#### API-301 查询提取记录 {: #api-301 }

`GET /api/v1/extractions` · 本期

**关联需求**：[FR-203 提取全文与图表][FR-203]、[FR-204 提取资格与版本阻塞][FR-204]。

分页返回提取尝试记录，按 `at` 倒序；每项带 `is_current`，`assets` 随记录返回。传 `paper_id` 查某篇文献的全部尝试，传 `extraction_id` 查单条；`is_current=true` 只返回当前提取（同篇最新 `status=ok` 且 `text_file_id` 非空）。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `extraction_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按文献过滤 |
| query | `status` | array<string(enum)> | 否 | 否 | `running`、`ok`、`failed` |
| query | `is_current` | boolean | 否 | 否 | 是否当前提取 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Extraction>`。

**请求示例**

```http
GET /api/v1/extractions?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5&limit=50
```

查单条：

```http
GET /api/v1/extractions?extraction_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z8
```

#### API-302 查询语言卡片与锚点 {: #api-302 }

`GET /api/v1/cards` · 本期

**关联需求**：[FR-301 英文主卡片生成与中文翻译][FR-301]、[FR-302 卡片版本、过期与关键词][FR-302]、[FR-303 引用锚点][FR-303]。

分页返回语言卡片，按 `created_at` 倒序。保留 `generating`、`failed`、`ok`、`superseded` 全部状态，用于内部审核和版本历史；面向读者的当前知识卡片使用 `GET /api/v1/knowledge-cards`。默认 `view=summary` 返回 `CardSummary`；`view=detail` 返回 `CardDetail`（含 `body_json` 与 `anchors`）。中文译本的 `source_card_id` 指向同篇英文主卡片；不存在中文译本表示尚未翻译。传 `card_id` 查单张，`paper_id` 查某版本的全部语言卡片。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `card_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按文献过滤 |
| query | `lang` | array<string(enum)> | 否 | 否 | `en`、`zh` |
| query | `status` | array<string(enum)> | 否 | 否 | `generating`、`ok`、`failed`、`superseded` |
| query | `version` | integer | 否 | 否 | 同语言版本号 |
| query | `source_extraction_id` | array<string(ulid)> | 否 | 否 | 按来源提取过滤 |
| query | `view` | string(enum) | 否 | 否 | `summary`（默认）、`detail`；见 [§2.4](#24) |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<CardSummary>`（`summary`）或 `CursorPage<CardDetail>`（`detail`）。

**请求示例**

```http
GET /api/v1/cards?card_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z9&view=detail
```

查某版本的全部语言卡片：

```http
GET /api/v1/cards?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5&limit=50
```

### 6.4 校验与复核（API-4xx）

#### API-401 查询校验记录 {: #api-401 }

`GET /api/v1/checks` · 本期

**关联需求**：[FR-401 自动校验][FR-401]、[FR-402 校验结论处理][FR-402]。

分页返回完整校验历史，按 `at` 倒序。传 `paper_id`、`card_id` 或 `anchor_id` 时按对应关联过滤，传 `check_id` 查单条。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `check_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按文献过滤（经锚点与卡片关联） |
| query | `card_id` | array<string(ulid)> | 否 | 否 | 按卡片过滤 |
| query | `anchor_id` | array<string(ulid)> | 否 | 否 | 按锚点过滤 |
| query | `verdict` | array<string(enum)> | 否 | 否 | `pass`、`fail`、`uncertain` |
| query | `source` | array<string(enum)> | 否 | 否 | `llm`、`human` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Check>`。

**请求示例**

```http
GET /api/v1/checks?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5&verdict=uncertain&source=llm&limit=50
```

查单条：

```http
GET /api/v1/checks?check_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A1
```

#### API-402 查询复核工单 {: #api-402 }

`GET /api/v1/reviews` · 本期

**关联需求**：[FR-403 人工复核工单][FR-403]、[FR-404 版本替换复核][FR-404]。

分页返回复核工单，按 `opened_at` 倒序。默认 `view=summary` 返回 `Review`；`view=detail` 返回 `ReviewDetail`：`check_id` 非空时包含 `check`（含两侧快照），`kind=version` 时包含同组未结工单 `group`。传 `review_id` 查一条。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `review_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `kind` | array<string(enum)> | 否 | 否 | `card`、`version` |
| query | `status` | array<string(enum)> | 否 | 否 | `pending`、`in_review`、`approved`、`rejected` |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按文献过滤 |
| query | `card_id` | array<string(ulid)> | 否 | 否 | 按卡片过滤 |
| query | `check_id` | array<string(ulid)> | 否 | 否 | 按触发校验过滤 |
| query | `reviewer` | array<string> | 否 | 否 | 按复核人过滤 |
| query | `view` | string(enum) | 否 | 否 | `summary`（默认）、`detail`；见 [§2.4](#24) |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Review>`（`summary`）或 `CursorPage<ReviewDetail>`（`detail`）。

**请求示例**

```http
GET /api/v1/reviews?kind=card&status=pending&limit=50
```

查一条工单的完整视图：

```http
GET /api/v1/reviews?review_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A2&view=detail
```

#### API-403 领取或裁决复核工单 {: #api-403 }

`PATCH /api/v1/reviews/{review_id}` · 本期

**关联需求**：[FR-402 校验结论处理][FR-402]、[FR-403 人工复核工单][FR-403]、[FR-404 版本替换复核][FR-404]。

更新复核工单状态。`status=in_review` 为领取：把 `pending` 工单置为 `in_review` 并记录 `reviewer`；`status=approved` 或 `status=rejected` 为裁决。`kind=card` 裁决时写入 `source=human` 的校验并更新锚点，驳回触发英文主卡片重写及后续重译；`kind=version` 时同组未结工单一起进入 `in_review` 或一起关闭，通过则旧版本英文主卡片及全部中文译本置 `superseded`。规则见 [FR-402][FR-402]、[FR-403][FR-403]、[FR-404][FR-404]。更高版本到达后，服务端可能更新替换目标并把工单退回 `pending`。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `review_id` | string(ulid) | 是 | 否 | 复核工单主键 |
| body | `status` | string(enum) | 是 | 否 | `in_review`（领取）、`approved`、`rejected` |
| body | `reviewer` | string | 是 | 否 | 复核人，写入 `reviews.reviewer` |
| body | `comment` | string | 否 | 是 | 结论说明；裁决时可填写 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `ReviewDetail` | 更新后的工单及组 |
| 404 | `NOT_FOUND` | 工单不存在 |
| 409 | `INVALID_STATE` | 工单已结单，或该状态转换不允许 |

**请求示例**

领取：

```http
PATCH /api/v1/reviews/01J9Z6K3M8Q2R5T7V0W1X2Y3A2
Content-Type: application/json

{
  "status": "in_review",
  "reviewer": "bob"
}
```

提交复核决定：

```http
PATCH /api/v1/reviews/01J9Z6K3M8Q2R5T7V0W1X2Y3A2
Content-Type: application/json

{
  "status": "approved",
  "reviewer": "bob",
  "comment": "数字与原文一致"
}
```

### 6.5 项目与项目文献（API-5xx）

#### API-501 查询项目 {: #api-501 }

`GET /api/v1/projects` · 本期

**关联需求**：[FR-501 项目][FR-501]。

分页返回项目，按 `created_at` 倒序。传 `project_id` 查一条。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `project_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `active` | boolean | 否 | 否 | 按启停状态过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Project>`。

**请求示例**

```http
GET /api/v1/projects?active=true&limit=50
```

查单条：

```http
GET /api/v1/projects?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4
```

#### API-502 新建项目 {: #api-502 }

`POST /api/v1/projects` · 本期

**关联需求**：[FR-501 项目][FR-501]。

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

#### API-503 修改项目/启停 {: #api-503 }

`PATCH /api/v1/projects/{project_id}` · 本期

**关联需求**：[FR-501 项目][FR-501]。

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

#### API-504 查询项目文献关联 {: #api-504 }

`GET /api/v1/project-papers` · 本期

**关联需求**：[FR-502 项目与文献关联][FR-502]。

分页返回项目文献关联，按 `added_at` 倒序；每项为 `ProjectPaper`，带文献摘要 `paper`。传 `project_id` 查某项目的关联，传 `paper_id` 查某文献所属的项目关联。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `project_id` | array<string(ulid)> | 否 | 否 | 按项目过滤 |
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 按文献过滤 |
| query | `active` | boolean | 否 | 否 | 按关联是否有效过滤 |
| query | `role` | array<string(enum)> | 否 | 否 | `core`、`reference`、`to_read` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<ProjectPaper>`。

**请求示例**

```http
GET /api/v1/project-papers?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&active=true&role=core&limit=50
```

#### API-505 添加或恢复关联 {: #api-505 }

`PUT /api/v1/project-papers/{project_id}/{paper_id}` · 本期

**关联需求**：[FR-502 项目与文献关联][FR-502]。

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
PUT /api/v1/project-papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
Content-Type: application/json

{
  "role": "core"
}
```

#### API-506 取消关联（软取消） {: #api-506 }

`DELETE /api/v1/project-papers/{project_id}/{paper_id}` · 本期

**关联需求**：[FR-502 项目与文献关联][FR-502]。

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
DELETE /api/v1/project-papers/01J9Z6K3M8Q2R5T7V0W1X2Y3Z4/01J9Z6K3M8Q2R5T7V0W1X2Y3Z5
```

### 6.6 索引（API-6xx）

#### API-601 查询索引构建 {: #api-601 }

`GET /api/v1/index-builds` · 本期

**关联需求**：[FR-503 索引构建与当前索引][FR-503]。

分页返回构建记录，按 `started_at` 倒序。传 `build_id` 查一条；`is_current=true` 取当前构建（`limit=1` 取第一页）；没有当前构建时返回空 `items`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `build_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `target` | array<string(enum)> | 否 | 否 | 本期固定 `cards` |
| query | `scope` | array<string(enum)> | 否 | 否 | `full`、`incremental`、`paper` |
| query | `state` | array<string(enum)> | 否 | 否 | `running`、`succeeded`、`failed` |
| query | `is_current` | boolean | 否 | 否 | 是否为当前构建 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<IndexBuild>`。

**请求示例**

```http
GET /api/v1/index-builds?scope=full&limit=50
```

查询当前构建：

```http
GET /api/v1/index-builds?is_current=true&limit=1
```

查单条：

```http
GET /api/v1/index-builds?build_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A3
```

#### API-602 发起构建 {: #api-602 }

`POST /api/v1/index-builds` · 本期

**关联需求**：[FR-503 索引构建与当前索引][FR-503]、[FR-504 可索引判定、分块与过期][FR-504]。

请求异步构建；提交后通过 `GET /api/v1/index-builds?build_id=...` 查询。`incremental`、`paper` 需要已有当前构建且模型/配置未变化；同一 target 同时只允许一个运行中构建。构建成功后成为当前构建，失败不改变当前构建。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| body | `scope` | string(enum) | 是 | 否 | `full`、`incremental`、`paper` |
| body | `paper_id` | string(ulid) | 否 | 是 | `scope=paper` 时必填，且必须为当前版本 |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 202 | `{"build_id": string(ulid)}` | 构建已受理 |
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

#### API-603 指定当前构建/回退 {: #api-603 }

`PATCH /api/v1/index-builds/{build_id}` · 本期

**关联需求**：[FR-503 索引构建与当前索引][FR-503]。

仅允许把状态为 `succeeded` 的构建设为当前；调用不重建向量。目标已是当前时按目标状态返回成功。

**请求**

`application/json`。

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| path | `build_id` | string(ulid) | 是 | 否 | 索引构建主键，对应 `index_builds.id` |
| body | `is_current` | boolean | 是 | 否 | 仅允许 `true` |

**响应**

| 状态 | 返回 | 说明 |
|---|---|---|
| 200 | `IndexBuild` | 调用后的当前构建 |
| 404 | `NOT_FOUND` | 构建不存在 |
| 409 | `INVALID_STATE` | 构建失败或未完成 |

**请求示例**

```http
PATCH /api/v1/index-builds/01J9Z6K3M8Q2R5T7V0W1X2Y3A3
Content-Type: application/json

{
  "is_current": true
}
```

### 6.7 知识卡片、检索与问答（API-7xx）

#### API-701 知识卡片列表与详情 {: #api-701 }

`GET /api/v1/knowledge-cards` · 本期

**关联需求**：[FR-303 引用锚点][FR-303]、[FR-506 阅读与出处定位][FR-506]。

分页返回知识卡片视图，每篇文献族只返回一条；仅包含当前版本且英文主卡片 `status=ok` 的文献，撤稿文献不返回，中文译本可选。不要求卡片当前可索引，但响应带 `indexable`。按当前卡片 `created_at` 倒序。`project_id` 过滤语义同 API-201。传 `paper_id` 或 `slug` 查单篇；`view=detail` 返回 `KnowledgeCardDetail`，含各语言的 `body_json`、`anchors` 与生成信息。当前版本不可用或英文主卡片不可用时，集合返回空 `items`，不返回 `404`。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `paper_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单篇时传一次 |
| query | `slug` | string | 否 | 否 | 文献短名精确匹配 |
| query | `project_id` | array<string(ulid)> | 否 | 否 | 项目过滤 |
| query | `keyword` | array<string> | 否 | 否 | 可重复；关键词/研究领域过滤，同时匹配 `keywords` 与 `domains` |
| query | `stage` | array<string(enum)> | 否 | 否 | `identified`、`archived`、`extracted`、`carded`、`checked`、`reviewed`、`indexed` |
| query | `view` | string(enum) | 否 | 否 | `summary`（默认）、`detail`；见 [§2.4](#24) |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<KnowledgeCard>`（`summary`）或 `CursorPage<KnowledgeCardDetail>`（`detail`）。

**请求示例**

```http
GET /api/v1/knowledge-cards?paper_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z5&view=detail
```

按项目浏览：

```http
GET /api/v1/knowledge-cards?project_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z4&keyword=antibody-design&limit=50
```

#### API-702 向量检索 {: #api-702 }

`POST /api/v1/search` · 本期

**关联需求**：[FR-504 可索引判定、分块与过期][FR-504]、[FR-505 检索与问答][FR-505]。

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
    "keywords": ["antibody-design"],
    "stage": "checked"
  },
  "top_k": 8
}
```

#### API-703 问答 {: #api-703 }

`POST /api/v1/qa` · 本期

**关联需求**：[FR-303 引用锚点][FR-303]、[FR-504 可索引判定、分块与过期][FR-504]、[FR-505 检索与问答][FR-505]。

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

#### API-704 查询问答记录/会话历史 {: #api-704 }

`GET /api/v1/chat-logs` · 本期

**关联需求**：[FR-505 检索与问答][FR-505]。

分页返回问答记录，按 `at` 倒序，用于会话回放和质检。传 `chat_log_id` 查单条，`session_id` 查某会话，`index_build_id` 查使用某构建的问答。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `chat_log_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `session_id` | array<string(ulid)> | 否 | 否 | 可重复；按会话过滤 |
| query | `index_build_id` | array<string(ulid)> | 否 | 否 | 按所用构建过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<ChatLog>`。

**请求示例**

```http
GET /api/v1/chat-logs?session_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A7&limit=50
```

查单条：

```http
GET /api/v1/chat-logs?chat_log_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z7
```

### 6.8 订阅（API-8xx）

#### API-801 查询订阅 {: #api-801 }

`GET /api/v1/subscriptions` · 本期

**关联需求**：[FR-601 订阅管理][FR-601]。

分页返回订阅，按 `created_at` 倒序。传 `sub_id` 查一条。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `sub_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `active` | boolean | 否 | 否 | 按启停状态过滤 |
| query | `kind` | array<string(enum)> | 否 | 否 | `author`、`topic`、`journal` |
| query | `project_id` | array<string(ulid)> | 否 | 否 | 按绑定项目过滤 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Subscription>`。

**请求示例**

```http
GET /api/v1/subscriptions?active=true&limit=50
```

查单条：

```http
GET /api/v1/subscriptions?sub_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A4
```

#### API-802 新建订阅 {: #api-802 }

`POST /api/v1/subscriptions` · 本期

**关联需求**：[FR-601 订阅管理][FR-601]。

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

#### API-803 修改订阅/启停 {: #api-803 }

`PATCH /api/v1/subscriptions/{sub_id}` · 本期

**关联需求**：[FR-601 订阅管理][FR-601]。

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

#### API-804 人工触发一次同步 {: #api-804 }

`POST /api/v1/subscriptions/{sub_id}/sync` · 本期

**关联需求**：[FR-602 订阅轮询与增量发现][FR-602]。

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

### 6.9 运维（API-9xx）

备份恢复不在在线 HTTP 接口中提供；恢复按工程规范中的受控运维流程停机执行。

#### API-901 查询失败队列 {: #api-901 }

`GET /api/v1/failures` · 本期

**关联需求**：[FR-701 失败队列与重试][FR-701]、[FR-702 超时、巡检与断点恢复][FR-702]。

分页返回失败记录，按 `first_seen_at` 倒序。传 `failure_id` 查一条，`module` 加 `ref_id` 定位某条业务记录的失败。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `failure_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `module` | array<string> | 否 | 否 | 模块标识，如 `intake`、`extractions`、`cards`、`checks`、`index_builds` |
| query | `ref_id` | array<string(ulid)> | 否 | 否 | 原表行号 |
| query | `resolved` | boolean | 否 | 否 | 是否已解决 |
| query | `pending_manual` | boolean | 否 | 否 | `attempts>=3` 且未解决 |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Failure>`。

**请求示例**

```http
GET /api/v1/failures?module=extractions&resolved=false&pending_manual=true&limit=50
```

查某次投递的失败：

```http
GET /api/v1/failures?module=intake&ref_id=01J9Z6K3M8Q2R5T7V0W1X2Y3Z7
```

查单条：

```http
GET /api/v1/failures?failure_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A5
```

#### API-902 人工重试 {: #api-902 }

`POST /api/v1/failures/{failure_id}/retry` · 本期

**关联需求**：[FR-701 失败队列与重试][FR-701]、[FR-702 超时、巡检与断点恢复][FR-702]。

未解决项可调用（包括 `attempts>=3`）；接口把该项排入重试调度，`attempts` 在重跑开始时继续累计，成功后写 `resolved_at`。规则见 [FR-701][FR-701]。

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

#### API-903 只读统计 {: #api-903 }

`GET /api/v1/stats/overview` · 本期

**关联需求**：[PRD 4.9.3 统计口径][PRD-4.9.3]、[NFR-08 可运维性][NFR-08]。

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

#### API-904 查询备份记录 {: #api-904 }

`GET /api/v1/backups` · 本期

**关联需求**：[FR-703 备份与恢复][FR-703]。

分页返回备份记录，按 `started_at` 倒序。传 `backup_id` 查一条。

**请求**

| 位置 | 字段 | 类型 | 必填 | 可空 | 说明 |
|---|---|---|---|---|---|
| query | `backup_id` | array<string(ulid)> | 否 | 否 | 可重复；按主键过滤；查单条时传一次 |
| query | `kind` | array<string(enum)> | 否 | 否 | `db`、`files`、`config` |
| query | `state` | array<string(enum)> | 否 | 否 | `running`、`succeeded`、`failed` |
| query | `limit` | integer | 否 | 否 | 默认 50，最大 200；见 [§2.3](#23) |
| query | `cursor` | string | 否 | 否 | 不透明游标，省略取第一页；见 [§2.3](#23) |

**响应**：`200` `CursorPage<Backup>`。

**请求示例**

```http
GET /api/v1/backups?kind=db&state=succeeded&limit=50
```

查单条：

```http
GET /api/v1/backups?backup_id=01J9Z6K3M8Q2R5T7V0W1X2Y3A6
```

#### API-905 触发备份 {: #api-905 }

`POST /api/v1/backups` · 本期

**关联需求**：[FR-703 备份与恢复][FR-703]。

请求异步备份，完成后通过 `GET /api/v1/backups?backup_id=...` 查看；备份失败保留记录，不覆盖上一次成功。`files` 只备份原件。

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

### 6.10 基础设施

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

## 7 非 HTTP 接口

以下适配器属于内部接口，不分配 `API-xxx` 编号；业务行为见 PRD，实现方式见工程规范。

### 7.1 元数据来源

- **CrossRef**：按 DOI 获取元数据；`message` 原文删除 `reference` 数组后写入 `raw_metadata_crossref`。
- **PubMed**：CrossRef 无记录时回退，原始记录写入 `raw_metadata_pubmed`。
- **arXiv**：按 arXiv URL 或编号解析标识和元数据；解析出的 DOI 再走 CrossRef。
- **链接标识解析**：只从用户提交的 URL 或 PDF 中识别到的 URL 提取 DOI/arXiv 等标识，或交给配置的标识解析服务；不得请求任意用户网页。无法解析的 URL 不拦截收件，按 `doi_status='not_found'` 继续。
- 适配器必须区分“无记录”“暂时失败”“限流”“响应格式不合法”；异步流程中的失败写 `failures`，同步调用失败按本文错误结构映射。
- PDF 投递的标识提取是 `intake` 的后台步骤：PDF 元数据 → 前若干页文本 → 限页 OCR，再按上述来源补全元数据。其进度和结果只通过 `Intake` 的 `doi`、`doi_status`、`doi_source`、`metadata_json`、`metadata_status` 暴露，不设单独的 HTTP 接口。

### 7.2 模型与嵌入适配器

- 模型适配器覆盖英文卡片生成、中文翻译、自动校验和问答，输入输出及结构校验要求见 [FR-301][FR-301]、[FR-401][FR-401]、[FR-505][FR-505]。
- 只有英文主卡片生成证据候选；中文翻译只读取英文主卡片，不重新读取 PDF；模型名/版本写入卡片或校验记录，提示词和密钥不通过 HTTP 暴露。
- 嵌入适配器接收文本数组并返回同顺序向量数组；向量维度必须与当前 `index_builds.embedding_dim` 一致。当前构建、英文主卡片和中文译本共用同一模型与向量空间，查询使用当前构建的同一模型。

### 7.3 订阅源适配器

- `poll(cursor) → {items, next_cursor}`：返回本轮发现条目；每项至少带可解析的条目标识。
- `resolve(item_id) → {doi?, url?, metadata?}`：解析发现项为可入库的投递信息。
- 只有本轮轮询全部成功后才推进游标；失败保持原值，重试必须能重放同一区间。

### 7.4 提取与存储

正式 PDF 提取由 MinerU 适配器完成，属于内部适配器；其输出映射到 `extractions` 的 `text_file_id`、`layout_file_id`、`assets` 及 `files`，不单独暴露 HTTP 接口。收件阶段的 PDF 预解析（FR-107）只读取 PDF 元数据和前若干页文本/OCR，属于内部流程；不生成 `extractions`、派生文件、锚点或 `papers`，结果只写 `intake`，没有单独 HTTP 接口。正式提取流程同时从正文的作者关键词段识别作者关键词，写入 `extractions.keywords` 并回写 `papers.keywords`（见 PRD FR-203），不由卡片模型生成。存储根目录、备份目标和文件写入规则由部署配置和工程规范决定。

### 7.5 全文获取（后续版本）

来源顺序、触发条件、状态和用户提示见 [PRD 6.3](product-requirements.md#63)；人工触发协议见 API-206。本期不实现。

<!-- 文档内引用定义（不渲染） -->

[FR-101]: product-requirements.md#fr-101
[FR-102]: product-requirements.md#fr-102-doi
[FR-103]: product-requirements.md#fr-103
[FR-104]: product-requirements.md#fr-104
[FR-105]: product-requirements.md#fr-105
[FR-106]: product-requirements.md#fr-106
[FR-107]: product-requirements.md#fr-107-pdf
[FR-201]: product-requirements.md#fr-201
[FR-202]: product-requirements.md#fr-202
[FR-203]: product-requirements.md#fr-203
[FR-204]: product-requirements.md#fr-204
[FR-205]: product-requirements.md#fr-205
[FR-301]: product-requirements.md#fr-301
[FR-302]: product-requirements.md#fr-302
[FR-303]: product-requirements.md#fr-303
[FR-401]: product-requirements.md#fr-401
[FR-402]: product-requirements.md#fr-402
[FR-403]: product-requirements.md#fr-403
[FR-404]: product-requirements.md#fr-404
[FR-501]: product-requirements.md#fr-501
[FR-502]: product-requirements.md#fr-502
[FR-503]: product-requirements.md#fr-503
[FR-504]: product-requirements.md#fr-504
[FR-505]: product-requirements.md#fr-505
[FR-506]: product-requirements.md#fr-506
[FR-507]: product-requirements.md#fr-507
[FR-601]: product-requirements.md#fr-601
[FR-602]: product-requirements.md#fr-602
[FR-701]: product-requirements.md#fr-701
[FR-702]: product-requirements.md#fr-702
[FR-703]: product-requirements.md#fr-703
[PRD-6.3]: product-requirements.md#63
[PRD-4.9.3]: product-requirements.md#493
[NFR-08]: product-requirements.md#5
