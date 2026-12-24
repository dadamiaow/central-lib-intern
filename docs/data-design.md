# CLB 数据与记录设计

> 本文档是 CLB 的数据字典正文。业务规则见《产品需求文档》。
>
> 本文只保留字段与数据约束；业务行为见产品需求文档。

> 主键 `paper_id` 贯穿全库。本期共 **17 张表**；`acquisition` 为后续版本预留表，不计入本期表数。
> 字段含义后标 `｜` 的，说明**这个值是怎么算出来或判断出来的**。
> 本文件只写数据与记录；触发、调度、超时阈值等流程细节见《产品需求文档》4.8 节。

## 通用约定与边界

- **标识**：单列主键由系统生成，用 ULID；关联表（如 `project_papers`）用联合主键。`paper_id` 贯穿全库；其他表只存 `file_id`、`card_id` 等引用，不存路径。
- **派生字段**：字段说明中带 `｜` 的由程序写入，禁止手填。「原件」由 `role` 判定——`pdf`/`supplement`/`dataset`/`code` 是原件（必须备份），`text`/`layout`/`figure`/`table` 是派生（可重建）。
- **时间**：一律存 UTC ISO-8601 文本（如 `2026-12-16T05:00:00Z`），展示按本地时区。
- **空值**：可空列一律 NULL，不存空串；唯一列无值存 NULL。
- **外键**：开启 `PRAGMA foreign_keys=ON`；外键一律 `RESTRICT`，不级联删除；`failures.module`+`ref_id` 是逻辑引用，不建外键。
- **只增不删**：业务行不物理删除。撤稿用 `retracted_at`，取消项目关联用 `project_papers.active=0`，旧版本卡片用 `superseded`，校验历史保留；仅派生文件可按 `extraction_id` 清理半成品。
- **进度流**：`identified → archived → extracted → carded → checked → [reviewed] → indexed`；`reviewed` 仅在该篇有复核工单时出现。失败看 `failures`，撤稿看 `retracted_at`。`needs_review`、`disputed`、`superseded` 等是分支状态，不是进度。
- **边界**：不做文献合并（错判的重复行不建卡、不索引；错判可人工改 `intake.decision`，但不合并行）；不建用户表，`actor`/`reviewer` 记调用方传入的名字，不校验身份；本期不做登录与权限；本期不实现自动获取全文，缺 PDF 时等用户补传，后续版本由模块 1 预留的 `acquisition` 承接 DOI / 链接 / 订阅获取 PDF（本期不建表）；流程事件与日志本期不设计；图表锚点等有图像坐标后再加。HTTP `Idempotency-Key` 的短保留期映射属于接入层基础设施，不计入 17 张业务表，也不替代 `file_sha256` 判重。

## 总览

| 模块 | 表 | 主键 | 主要外键 | 用途 |
|---|---|---|---|---|
| 1 获取文献 | `intake` | `id` | `project_id` → `projects`；`paper_id` → `papers` | 统一收件流水；本期直接上传入口为 `by_file`，订阅发现（FR-602 当前语义）可写 `by_subscription`，后续 acquisition 成功交回时保留 `by_doi`/`by_link`/`by_subscription`；未入库也留档；项目可选 |
| 2 识别与去重 | `papers` | `paper_id` | `parent_id` → `papers` | 一篇文献一行，同作品多版本归族 |
| 3 归档原件 | `files` | `file_id` | `paper_id` → `papers`；`extraction_id` → `extractions` | 原件与派生文件的唯一登记处 |
| 4 提取全文与图表 | `extractions` | `id` | `paper_id`；`source_file_id` / `text_file_id` / `layout_file_id` → `files` | 每次提取尝试；当前结果取最新 `ok` |
| 5 撰写卡片与翻译 | `cards` | `card_id` | `paper_id`；`source_extraction_id` → `extractions`；`source_card_id` → `cards`（中文译本） | 五节卡片，英文主卡片 + 中文译本 |
|  | `anchors` | `anchor_id` | `card_id` → `cards`；`source_file_id` → `files` | 文字与数字锚点，点到原文位置 |
|  | `card_chunks` | `chunk_id` | `card_id` → `cards` | 卡片分块，供向量化 |
|  | `card_vectors` | `vector_id` | `chunk_id` → `card_chunks`；`index_build_id` → `index_builds` | 分块到向量的映射 |
| 6 自动校验 | `checks` | `id` | `anchor_id` → `anchors` | 锚点校验结论与双快照 |
| 7 人工复核 | `reviews` | `review_id` | `paper_id`；`card_id`；`check_id` → `checks` | 复核工单：卡片复核与版本替换 |
| 8 项目关联 | `projects` | `project_id` | — | 项目 |
|  | `project_papers` | (`project_id`, `paper_id`) | `project_id`；`paper_id` | 项目↔文献，取消只置 `active=0` |
| 9 建立检索索引 | `index_builds` | `id` | — | 每次构建的模型配置与结果 |
| 10 检索、阅读与问答 | `chat_log` | `id` | `index_build_id` → `index_builds` | 问答与检索快照 |
| 11 订阅与增量发现 | `subscriptions` | `sub_id` | `project_id` → `projects` | 订阅源与同步游标 |
| 12 失败与重试处理 | `failures` | `id` | —（`module`+`ref_id` 逻辑引用） | 失败队列、巡检与转人工 |
| 13 备份与恢复 | `backups` | `id` | — | 备份清单与恢复依据 |

> 后续版本预留：`acquisition`（获取请求）不计入本期 17 张表，见模块 1 末尾。

## 关系图

```mermaid
erDiagram
    papers |o--o{ intake : "paper_id"
    papers |o--o{ papers : "parent_id"
    papers ||--o{ files : "paper_id"
    papers ||--o{ extractions : "paper_id"
    papers ||--o{ cards : "paper_id"
    papers ||--o{ project_papers : "paper_id"
    projects ||--o{ project_papers : "project_id"
    projects ||--o{ intake : "project_id"
    projects ||--o{ subscriptions : "project_id"
    extractions |o--o{ files : "extraction_id（派生）"
    extractions ||--o{ cards : "source_extraction_id"
    cards |o--o{ cards : "source_card_id（中文译本）"
    files ||--o{ anchors : "source_file_id"
    cards ||--o{ anchors : "card_id"
    anchors ||--o{ checks : "anchor_id"
    cards ||--o{ card_chunks : "card_id"
    card_chunks ||--o{ card_vectors : "chunk_id"
    index_builds ||--o{ card_vectors : "index_build_id"
    index_builds ||--o{ chat_log : "index_build_id"
    papers ||--o{ reviews : "paper_id"
    cards ||--o{ reviews : "card_id"
    checks |o--o{ reviews : "check_id"
    failures {
        string id PK
    }
    backups {
        string id PK
    }
```

> 仅画主要外键关系；完整约束见各表字段。`papers.parent_id` 为版本族自关联；`failures`、`backups` 没有数据库外键，单独列出。后续版本预留的 `acquisition` 不计入本期关系图；启用后每条 `acquisition` 至多交回一条 `intake`（`intake_id`，可空）。

---

## 1 获取文献

### 表 `intake`（收件流水）

| 字段 | 含义 |
|---|---|
| `id` | 收件编号｜系统生成 |
| `project_id` | 所属项目｜用户投递和订阅投递均可选；提供时必须存在且 `active=1`；订阅带项目时继承 `subscriptions.project_id`，后续 acquisition 交回时继承 `acquisition.project_id` |
| `channel` | 途径：`by_file`（上传文件，本期直接上传入口）/ `by_doi`（DOI 获取）/ `by_link`（链接获取）/ `by_subscription`（订阅发现）｜本期直接上传入口只产生 `by_file`；订阅发现（FR-602 当前语义）仍可写 `by_subscription`；未来 acquisition 拿到 PDF 后沿用来源记录 `by_doi`/`by_link`/`by_subscription` |
| `actor` | 提交者：用户名 / `admin` / `ai:<sub_id>`｜订阅场景记 `ai:<sub_id>`；acquisition 交回时继承其 `actor` |
| `input_value` | 投递值，形态随 `channel`：文件投递时为上传时的原始文件名（不是服务器路径）/ 本期订阅发现时为订阅条目 ID / 未来 acquisition 交回时为 DOI / URL / 订阅条目 ID｜投递方或 acquisition 提供 |
| `at` | 收件时间｜写入时刻 |
| `file_sha256` | 文件哈希｜前置准备阶段计算，创建 `intake` 时写入；命中 `files.sha256` 即同一文件 |
| `doi` | 归一化后的 DOI｜由 PDF 元数据（XMP/Info）、首页文本、首页 URL、arXiv 号、未来输入或可选外部补全取得；确实没有则留空 |
| `doi_status` | `pending`（待查）/ `found`（已拿到）/ `not_found`（查不到）/ `failed`（查询失败）｜`found` 可用于强标识判重；`not_found` 走无 DOI 判重；`failed` 进 `failures` 重试；`pending` 不进入判重 |
| `doi_source` | DOI 从哪来：`from_input` / `from_link` / `from_pdf_metadata` / `from_pdf_text` / `from_pdf_url` / `from_arxiv_id` / `from_crossref`｜由 PDF 轻量解析或可选外部补全回写；`from_input`/`from_link` 保留给未来 DOI/链接获取，`from_pdf_url` 表示从 PDF 首页 URL 识别 |
| `raw_metadata_crossref` | CrossRef 返回的 `message` 原文（JSON 文本）｜可选外部元数据补全启用且来源为 CrossRef 时写入；写入前删除 `reference` 数组（参考文献列表，单条可达数 MB），其余不改动；默认离线或未调用时为空 |
| `raw_metadata_pubmed` | PubMed 返回的 `result.<uid>` 原文（JSON 文本）｜可选外部元数据补全启用且来源为 PubMed 时写入，可仅在 CrossRef 无记录时回退写入；默认离线或未调用时为空 |
| `metadata_json` | 规范化元数据，固定 8 键 `title`、`kind`、`doi`、`year`、`authors`、`journal`、`pmid`、`arxiv_id`｜由 PDF 轻量解析（XMP/Info/首页文本）与可选外部补全得到，其中 `kind` 由解析线索映射为 `paper`/`preprint`/`patent`/`dataset`；不扩充键；`papers` 只读这一列 |
| `metadata_status` | `ok`（校验通过）/ `incomplete`（已取得内容，但必填缺失或格式非法）/ `conflict`（校验结果自相矛盾）/ `failed`（读取或获取失败，未能得到可校验结果）｜必填 `title`、`kind`、`year`；`ok` 才允许进入判重并写 `decision`；其余值不写 `decision`、不建 `papers` |
| `metadata_conflict` | 校验不通过的证据，如 `{"doi":"期望 x，返回 y"}`｜仅 `conflict` 时填 |
| `version_relation_json` | 显式版本关系 JSON，可空，如 `{"relation":"is-preprint-of","target_doi":"10.xxxx/..."}`｜仅记录 PDF 元数据、解析或可选外部补全中明确声明的版本关系，目标用 DOI / arXiv_id / PMID 之一指定；只用于 `create_version` 判重与 `parent_id` 关联，不从 `kind`/`year`/标题相似度推断；不扩充 `metadata_json` 的固定 8 键 |
| `decision` | 判重结论（执行前或门禁未过为 NULL）：`create_paper`（新作品，建新文献）/ `create_version`（元数据显式声明版本关系且目标已在库，建新行并设 `parent_id`）/ `duplicate`（已有同一文献/同一版本，复用已有 `paper_id`）/ `needs_review`（无强标识但疑似重复，留档待人工）｜判重步骤回写；`attach_file`、`incomplete_metadata`、`failed` 不再是 `decision` 值 |
| `dedup_by` | 命中的判重依据：`by_file_hash`（文件哈希相同）/ `by_doi`（DOI 相同）/ `by_pmid`（PMID 相同）/ `by_arxiv_id`（arXiv 编号相同）/ `by_version_relation`（显式版本关系命中）｜仅自动命中时填；`title_key` 候选只生成 `needs_review`，不写自动命中依据 |
| `paper_id` | 指向 `papers`｜`create_paper`/`create_version` 回填新建行；`duplicate` 回填命中的已有文献；门禁未过、`needs_review` 或未执行判重时为 NULL |

**判重顺序**：`file_sha256` → DOI → PMID → arXiv_id → 显式版本关系（`version_relation_json`）→ `title_key` 候选；强标识或显式版本关系命中即停并自动下结论，`title_key` 候选一致只生成 `needs_review`，不自动命中；`kind` 不参与判重。

**门禁**：先完成 PDF 轻量解析与可选外部元数据补全，统一写 `metadata_json` / `metadata_status` / `doi_status` / `doi_source`。仅当 `metadata_status='ok'`（`title`、`kind`、`year` 齐全且格式合法）且 `doi_status` 为 `found` 或 `not_found` 时进入判重并写 `decision`；门禁未过（`incomplete`/`conflict`）或执行失败（`metadata_status='failed'`/`doi_status='failed'`）时 `decision` 保持 NULL，不建 `papers`，并写 `failures(module='intake', ref_id=intake.id)` 按统一失败规则重试；`needs_review` 不进失败队列。

**项目关联**：投递带 `project_id` 时，项目须存在且有效；不提供时仍可收件，不自动建立项目关联，之后可人工关联。判重得到 `paper_id` 后（`create_paper`/`create_version`/`duplicate`），由模块 8 按非空的 `intake.project_id` 自动建立或恢复 `project_papers` 关联；新建关联的 `role` 默认 `to_read`，已存在且有效的关联不覆盖角色，已取消的关联恢复同一行并置 `active=1`。关联唯一约束冲突按已存在处理；关联失败按统一失败处理，不重复建关联。

**前置准备与暂存（不写库）**：文件先进入独立临时暂存区，完成类型、大小、`%PDF-` 魔数、安全文件名与完整写入后的 `sha256` 校验；此阶段不写数据库，也不进入 `incoming_root/<intake_id>/`。校验通过后分配 `intake_id`，将文件原子移入 `incoming_root/<intake_id>/`（文件名为服务端生成的安全名），再插入 `intake` 行；以 `intake` 行存在且目录内文件可校验（`sha256`、字节数、约定文件名）作为前置准备完成的标志。崩溃恢复：无对应 `intake` 行的暂存/incoming 目录视为孤儿清理；有行但文件缺失或校验失败则记 intake 失败并等待补传或恢复，不重建第二条 `intake`；入队失败的已提交行按 `intake_id` 重新入队；重跑从 PDF 轻量解析继续。具体临时目录、锁和巡检实现由部署决定，数据层只约束“先原子落文件、后提交行、行存在且文件可验证”；数据库事务只覆盖 `intake` 行插入，不跨文件系统，二者通过原子改名与提交标记对账。

**PDF 投递预解析（FR-107）**：只对已创建 `intake` 的 PDF 文件执行（本期直接上传入口 `channel='by_file'`，未来 acquisition 交回后同样执行）。文件此时位于 `incoming_root/<intake_id>/`，尚无 `files` 行和 `paper_id`。轻量解析读取 XMP、Info、首页文本（前 `intake.pdf_preparse_pages` 页，默认 2），提取 DOI、标题、作者、年份、期刊、arXiv/PMID 线索、kind 线索及显式版本关系；结果只写 `intake` 的 `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status`、`metadata_conflict`、`version_relation_json`，不建新表，不写 `extractions`/`files`/`anchors`，不建 `papers`，也不调用完整 MinerU 提取。`input_value` 保存原始文件名；暂存路径由 `intake_id` 与服务端生成的安全文件名确定，不通过 API 暴露。

**预解析来源**：PDF 元数据（XMP/Info）中的 DOI 记 `from_pdf_metadata`；首页文本中的 DOI 记 `from_pdf_text`；首页 URL 中直接识别或经解析适配器得到的 DOI 记 `from_pdf_url`；由 arXiv 号反查记 `from_arxiv_id`；可选外部补全为 CrossRef 时记 `from_crossref`；都取不到时 `doi_status='not_found'` 并走无 DOI 判重。PDF 加密/损坏、读取或解析失败/超时记 `metadata_status='failed'`（需要重试 DOI 查询时同时记 `doi_status='failed'`），不写 `decision`，写 `failures(module='intake', ref_id=intake.id)`；可读但缺 `title`/`kind`/`year` 或格式非法记 `metadata_status='incomplete'`，自相矛盾记 `metadata_status='conflict'` 并写 `metadata_conflict`，均不写 `decision`、不建 `papers`，并写 `failures(module='intake')` 按统一失败规则重试，达到上限后等待人工处理。`failures` 的重试单元是一次投递，从 PDF 轻量解析步骤重跑，不重复创建文献。

**可选外部元数据补全（resolver seam，默认离线）**：仅当部署配置启用外部来源时调用；默认不联网，未调用时 `raw_metadata_crossref` / `raw_metadata_pubmed` 为空，`doi`、`metadata_json` 保持轻量解析结果。启用后只补全已有线索并遵循同一门禁；CrossRef/PubMed 原文分别写现有 `raw_metadata_crossref` / `raw_metadata_pubmed`，本期不新增联网字段；其他 resolver 来源记录在后续详细设计中确定。外部补全超时或报错属于执行失败，不写 `decision`，写 `failures(module='intake')`；重跑从可选外部补全步骤继续，不重复创建 `intake`。

**作用**：统一收件流水；本期直接上传入口只有上传 PDF（`channel='by_file'`），订阅发现（FR-602 当前语义）本期仍可直接写 `intake`（`by_subscription`）；后续版本由 `acquisition` 成功获取 PDF 后沿用 `channel='by_doi'/'by_link'/'by_subscription'` 与 `input_value` 交回同一管线；未入库的也留档。有无 DOI 走同一套流程。

**调用**：模块 2 用 `file_sha256`、强标识与 `version_relation_json` 判重，用 `metadata_json` 建 `papers`，`title_key` 只用于生成 `needs_review` 候选；模块 8 在 `intake.project_id` 非空时按该项目与 `paper_id` 建立或恢复项目关联；模块 11 本期订阅发现直接写 `intake`（`channel='by_subscription'`），后续版本先写 `acquisition`，成功交回时保留 `channel='by_subscription'` 并继承订阅的 `project_id`；按 `doi_source` 统计 DOI 提取率，按 `decision` 统计新增/版本数量及新增占比，按 `metadata_status` 统计元数据合格率。

`needs_review` 不是失败、不进 `failures`：人工在 `intake` 上把 `decision` 改为 `create_paper` / `create_version` / `duplicate` 后，重跑单元仍是一次投递；改判 `duplicate` 时回填已有 `paper_id`，缺 PDF 则补挂文件。

**字段写入时序**（同一张 `intake` 的字段按阶段写入/更新，未列字段不在该阶段提前写入）：

| 阶段 | 写入或更新字段 |
|---|---|
| 投递接收（前置准备通过后） | `id`、`project_id`、`channel`、`actor`、`input_value`、`at`、`doi_status='pending'`；本期 `channel='by_file'` 另写 `file_sha256`；不写 `decision` |
| PDF 轻量解析 | `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status`、`metadata_conflict`（仅冲突时）、`version_relation_json`（仅显式关系时） |
| 可选外部元数据补全（默认离线） | 启用时写 `raw_metadata_crossref`、`raw_metadata_pubmed`，并更新 `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status`、`metadata_conflict`、`version_relation_json`；未调用时不写 |
| 元数据门禁 | 写 `metadata_status`（`ok`/`incomplete`/`conflict`/`failed`）及 `metadata_conflict`（仅冲突时）；门禁未过不写 `decision` |
| 判重 | `decision`、`dedup_by`、`paper_id`；仅门禁通过后写 |

`raw_metadata_*` 按实际调用写，`metadata_conflict` 仅冲突时写；`dedup_by` 仅自动命中时写；`needs_review` 时 `paper_id` 为 NULL；`decision` 在执行前或门禁未过时为 NULL。

**接口层 state（推导值，不新增数据库列）**：接口返回的 `state` 由现有字段推导，不新增 `intake.state` 列，优先级为 `completed` > `needs_review` > `failed` > `processing`：`completed`＝`decision` 为 `duplicate`/`create_version`/`create_paper` 且 `paper_id` 非空；`needs_review`＝`decision='needs_review'`；`failed`＝存在未解决的 `failures(module='intake', ref_id=intake.id)`，或 `metadata_status='failed'` / `doi_status='failed'`；其余为 `processing`。

**最小重跑**：同一 `intake.id` 内重跑以 `intake.id` 为幂等键；PDF 读取失败从轻量解析重跑，外部补全失败从补全步骤重跑，判重/落库失败从判重步骤重跑，已写 `decision` 且 `paper_id` 非空时不重复建文献；不重复创建 `intake`。

### 无 DOI 与版本判定

DOI 不是必填。有无 DOI 都按同一顺序判重：`file_sha256` → DOI / PMID / arXiv_id 等强标识 → 显式版本关系 → `title_key` + 第一作者姓 + 年份候选。只有强标识或显式版本关系可以自动下结论；`title_key` 只生成 `needs_review` 候选，`kind`、`year` 不参与判重或版本推断。

`version_relation_json` 只记录来源元数据中**显式声明**的版本关系（如 `is-preprint-of` / `is-version-of` / `has-version`），目标用 DOI / arXiv_id / PMID 指定；只有该目标已在库时才 `create_version`，`parent_id` 指向目标作品根行（首次入库的行）。未声明版本关系、目标不在库或关系不明确时，不自动建版本：有强标识命中按 `duplicate`，无强标识但标题候选一致按 `needs_review`，否则 `create_paper`。

| 情况 | 处理 |
|---|---|
| `file_sha256` 或 DOI / PMID / arXiv_id 命中 | `duplicate`，复用已有 `paper_id`；已有文献缺 PDF 时补挂文件，不作为新的 `decision` |
| 显式版本关系命中且目标已入库 | `create_version`，`parent_id` 指向目标作品根行 |
| 无强标识，但 `title_key` + 第一作者姓 + 年份高度一致 | `needs_review`，保留 `intake` 等待人工确认；不自动建版本 |
| 以上均未命中 | `create_paper`，新建文献 |

版本入族后的提取、建卡与替换仍按模块 5 的复核规则处理；版本先后不由 `kind`/`year` 自动推断。

**同族卡片规则**：同一文献族只在知识库中展示当前版本的一张知识卡片（英文主卡片及可用的中文译本，页面提供中/英切换）；`cards` 按语言分别存行。英文主卡片是唯一内容来源，同一版本至多一张 `ok` 的英文主卡片；中文译本必须是其英文主卡片的翻译，`source_card_id` 指向同篇、同提取的当前英文主卡片，同一版本至多一张 `ok` 中文译本。新版本替换通过时，旧版本英文主卡片及全部中文译本置 `superseded`。建卡完成准备写 `ok` 时再查一次同族：英文主卡片遇到已有其他版本的 `ok` 卡片或已出现更新的当前版本，则不写 `ok`，改开版本工单；中文译本只在其来源英文主卡片仍为当前有效主卡片时写 `ok`。

**查询**：

```sql
-- 新增还是版本
SELECT date(at) AS day,
       sum(decision='create_paper')   AS new_papers,
       sum(decision='create_version') AS new_versions
FROM intake GROUP BY day ORDER BY day;

-- 某作品的版本族（根行＝该作品首次入库的行）
SELECT paper_id, slug, kind, year, doi, arxiv_id, stage
FROM papers WHERE paper_id = :root OR parent_id = :root
ORDER BY year, added_at;
```

### 后续版本预留：表 `acquisition`（获取请求，本期不实现）

> 后续版本启用 DOI / 链接 / 订阅获取 PDF 时新增本表，**不计入本期 17 张表**；本期不建表、不写数据。获取只负责找到并校验 PDF，成功后调用统一收件管线，仍经过前置准备并创建 `intake`。

| 字段 | 含义 |
|---|---|
| `id` | 获取请求编号｜系统生成 ULID |
| `channel` | 来源：`by_doi` / `by_link` / `by_subscription`｜由请求来源决定；不含直接文件上传 `by_file` |
| `input_value` | 原始输入：DOI / URL / 订阅条目 ID｜请求方或订阅轮询写入 |
| `identifier` | 归一化后的强标识（DOI / arXiv_id / PMID）或规范化 URL｜用于 resolver 查询与同规范标识请求合并；无法归一化时可为空 |
| `project_id` | 关联项目｜可选，指向 `projects`；订阅带项目时继承 |
| `actor` | 提交者：用户名 / `admin` / `ai:<sub_id>`｜订阅场景记 `ai:<sub_id>` |
| `idempotency_key` | 幂等键｜可空；调用方 `Idempotency-Key` 或订阅幂等键（如 `sub:<sub_id>:<entry_id>`），非空时唯一；同一规范标识的并发请求由服务层合并 |
| `state` | `queued`（待领取）/ `resolving`（查询候选来源）/ `fetching`（受限下载）/ `validating`（文件校验与目标匹配）/ `submitted`（已交回 `intake`）/ `needs_pdf`（来源正常但无可用 PDF）/ `failed`（硬失败）｜由获取 worker 推进 |
| `attempt_no` | 已领取次数｜每次 worker 领取时 +1；首次为 0 |
| `lease_token` | 当前租约令牌｜领取时生成；保存结果和交回前按 `id + lease_token + 当前 state` 条件更新，迟到结果丢弃 |
| `last_error` | 最近错误摘要（前 2KB）｜成功或进入 `needs_pdf` 时清空 |
| `resolver_result_json` | 来源记录（候选来源、命中 URL、尝试摘要、`outcome`）｜只记元数据与来源，不存文件内容；可空 |
| `intake_id` | 交回成功后指向 `intake`｜可空；未交回前为 NULL；重试先查此值，已非空则不再创建 `intake` |
| `created_at` | 创建时间｜写入时刻 |
| `updated_at` | 最后变更时间｜任何字段变更时刷新 |

**作用**：记录 DOI / 链接 / 订阅发现的获取请求，不直接写 `papers` 或 `files`；成功校验后的 PDF 仍按前置准备、`intake` 判重和归档进入统一管线。

**状态与失败**：正常路径 `queued → resolving → fetching → validating → submitted`；无可用 PDF 记 `needs_pdf`（软失败，不写 `failures`，不自动重试，等待补传或手动重试）；来源超时/5xx/下载失败等硬失败记 `failed`，写 `failures(module='acquisition', ref_id=acquisition.id)` 走统一退避。

**幂等与重跑**：`idempotency_key` 非空唯一，同一规范 `identifier` 的并发请求由服务层合并；失败从 `resolving` 重跑，只有“文件已校验、仅交回 `intake` 失败”时复用已校验文件与哈希。交回时在同一数据库事务中校验 `id + lease_token + state='validating'`，创建 `intake`、回填 `acquisition.intake_id` 并置 `state='submitted'`；重试先查 `intake_id`，已非空则不重复创建 `intake`。worker 领取时递增 `attempt_no` 并写入 `lease_token`，保存结果和交回时按 `id + lease_token + state` 条件更新，防止迟到的旧 worker 覆盖新结果。

---

## 2 识别与去重

### 表 `papers`（文献主表）

| 字段 | 含义 |
|---|---|
| `paper_id` | 文献主键｜系统生成 ULID |
| `slug` | 短名，用于文件名与 URL，唯一；建行后冻结不随 `kind` 修正而变｜格式见模块 3 的「slug 后缀表」 |
| `title` | 标题｜取自 `intake.metadata_json.title` |
| `title_key` | 归一化标题：对 `title` 做 NFKC 规范化（全角转半角、连字符与破折号统一）、转小写、标点替换为空格、合并多余空白｜由 `title` 生成，用于生成 `needs_review` 候选（`title_key` + 第一作者姓 + 年份），不自动命中判重 |
| `kind` | 类型：paper（论文）/ preprint（预印本）/ patent（专利）/ dataset（数据集）｜取自 `intake.metadata_json.kind` |
| `doi` | DOI，唯一｜取自 `intake.metadata_json.doi` |
| `pmid` | PubMed ID，唯一｜取自 `intake.metadata_json.pmid`；无值时存 NULL |
| `arxiv_id` | arXiv 编号，唯一｜取自 `intake.metadata_json.arxiv_id`；无值时存 NULL |
| `journal` | 期刊或会议，可空｜取自 `intake.metadata_json.journal` |
| `year` | 发表年份｜取自 `intake.metadata_json.year` |
| `authors` | 作者 JSON `[{"name":"Harris CR","orcid":"","order":1}]`｜取自 `intake.metadata_json.authors` |
| `keywords` | 作者关键词 JSON 数组｜来自文章自身，不由 LLM 生成。模块 4 提取成功时从当前提取正文的作者关键词段识别，写入 `extractions.keywords` 并同步回写本字段；保留原文语言、大小写、写法和顺序，只去首尾空白及列表分隔符，去重只去掉完全相同的重复项，不翻译、不改写、不转 kebab-case、不扩充。文章没有作者关键词时为空数组 `[]`，不得用模型补词。以最新成功提取的关键词为准；中文翻译不涉及关键词 |
| `domains` | 研究领域 JSON 数组｜模块 5 写英文主卡片时按 `clb-config.yaml` 的 `domains` 匹配，保存服务端校验后的命中词条，单独存入本字段。中文翻译不重新生成领域。`domains` 为空时由成功的英文主卡片写入，后续成功英文主卡片可补写；非空后不再覆盖 |
| `stage` | 进度：identified（已识别）/ archived（已归档）/ extracted（已提取）/ carded（已建卡）/ checked（已校验）/ reviewed（已复核）/ indexed（已索引）｜由各模块推进，只前进不后退；校验失败或卡片重写时保持原值。`reviewed` 只在该篇有复核工单时写入，无工单可跳过。全库唯一进度来源，失败查 `failures`，撤稿看 `retracted_at` |
| `parent_id` | 同作品根行｜新版本指向该作品首次入库的行（根行），命中行本身是版本时取它的根行；根行为 NULL。版本族查询＝`paper_id = 根 OR parent_id = 根` |
| `retracted_at` | 撤稿时间｜本期不做自动检测，字段预留，由人工置入；不删原行；撤稿后从检索结果和索引中排除 |
| `added_at` | 首次入库时间｜写入时刻 |
| `updated_at` | 最后变更时间｜任何字段变更时刷新 |

**作用**：一篇文献一行，其余模块全部指向它；同作品的多个版本按 `parent_id` 归族。
**调用**：模块 3–9 以 `paper_id` 挂载；模块 10 按 `stage`、`keywords`/`domains` 与项目过滤（关键词过滤同时匹配两者），支持按 `authors` JSON 中的作者姓名、`journal` 和 `year` 做元数据精确检索，卡片再按可索引谓词过滤；模块 4 提取成功后回写 `keywords`，模块 5 生成卡片后回写 `domains`；模块 2 按强标识判重、按显式版本关系挂 `parent_id`，`title_key` 仅用于生成 `needs_review` 候选。

**不支持删除**：文献只增不删。撤稿用 `retracted_at` 标记，退出项目只把 `project_papers.active` 置 0，检索时按撤稿与项目关联状态过滤。

**后续扩展：全文获取不在本表维护状态**：后续版本的 DOI / 链接 / 订阅获取由模块 1 的 `acquisition` 表记录请求、尝试与结果；本表不新增 `fulltext_state`。获取成功后仍经 `intake`、统一前置准备和归档进入 `files`，`papers` 只在判重通过后建立或复用。

---

## 3 归档原件

### 表 `files`（原件与派生文件）

| 字段 | 含义 |
|---|---|
| `file_id` | 文件编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `role` | 用途：pdf（正文）/ supplement（补充材料）/ dataset（数据）/ code（代码）/ text（正文 Markdown）/ layout（版式坐标 JSON）/ figure（图片）/ table（表格图片）｜由文件类型决定；上传原件时可显式指定原件角色并由服务端校验 |
| `extraction_id` | 所属提取｜仅派生文件填，指向 `extractions.id`；原件为 NULL |
| `path` | 绝对路径，唯一｜按存储路径规范生成 |
| `sha256` | 内容哈希，防替换｜文件完整写完后再计算；为空表示还没完成 |
| `bytes` | 字节数｜完整写完后再取；未完成时为 NULL |
| `stored_at` | 落盘时间｜写入时刻 |

规则：

- 原件＝`role` 为 `pdf`/`supplement`/`dataset`/`code`（需备份）；派生＝`role` 为 `text`/`layout`/`figure`/`table`（可重建），派生文件必填 `extraction_id`
- `pdf` 取同篇 `stored_at` 最新一行；`text`/`layout` 由 `extractions.text_file_id`/`layout_file_id` 指定；`figure`/`table` 由 `assets` 指定；附件不覆盖
- 清理某次失败提取的半成品：按 `extraction_id` 删除（只删派生文件）
- 备份只处理原件；卡片正文存 `cards.body_json`，不落盘，二者均不进本表

**作用**：全库文件唯一登记处，`papers` 与 `extractions` 都只存 `file_id`，不存路径。
**调用**：模块 4 取 `role=pdf` 的行作输入、写入 `role=text`/`layout`/`figure`/`table` 的行；模块 5 按 `paper_id` 取正文与图表；模块 13 按原件角色备份。

**后续扩展：自动获取全文（本期不实现）**：后续版本的获取请求、尝试与来源记录由模块 1 的 `acquisition` 表承担；本表不保存获取状态，也暂不新增 `source` / `source_url` / `source_provider` 列。获取到的 PDF 仍需通过前置准备、`intake` 判重与归档，成功后按普通原件写入本表；是否把来源快照落到 `files` 在 acquisition 详细设计时再定。

### 存储路径规范

```
incoming_root/<intake_id>/                   前置准备通过后的暂存目录；仅含可验证文件；归档成功后删除，不进 files
acquisition_root/<acquisition_id>/           后续版本预留：获取下载与校验临时区；交回 intake 后清理，不进 files

raw_root/<slug>/                            原件（pdf/supplement/dataset/code），必须备份
  main.pdf
  main-2.pdf                                同角色多文件加序号
  supplement-01.pdf
  dataset-01.zip
  code-01.zip

extracted_root/<slug>/<extraction_id>/      派生（text/layout/figure/table），每次提取独立目录
  main.md                                   正文 Markdown
  layout.json                               版式坐标（页 + 文字矩形）
  figures/fig-01.png                        图片，按原文顺序编号
  tables/table-01.png                       表格，按原文顺序编号（表格存为图片）

vector_root/                                向量索引
  vectors.sqlite                            sqlite-vec 向量库；每个构建一个 vec0 表，不在 files 登记
```

| 规则 | 规定 |
|---|---|
| 一律用 `slug` | 不用标题，避免中文、空格、超长路径 |
| 文件名只用小写字母、数字、`-`、`.` | 禁止空格与中文 |
| 同角色多文件加序号 | `main.pdf` 换版后为 `main-2.pdf` |
| 图片、表格按原文顺序编号 | `fig-01`、`table-01` |
| 派生文件按 `<extraction_id>/` 分层 | 重跑不覆盖旧产物，可对比两次提取 |
| 卡片正文存库内 `cards.body_json` | 不落盘 |
| 前置准备（不写库） | 文件先在独立临时暂存区完成类型、大小、`%PDF-` 魔数、安全文件名和 `sha256` 校验，不在 `incoming_root/<intake_id>/` 下落盘、不写表；通过后分配 `intake_id`，原子移入 `incoming_root/<intake_id>/`，再插入 `intake` 行 |
| 崩溃与重跑 | 以 `intake` 行存在且目录内文件可校验（`sha256`、字节数、约定文件名）为完成标志；无对应 `intake` 行的暂存/incoming 目录视为孤儿清理；有行但文件缺失/校验失败则记 intake 失败并等待补传或恢复，不重建第二条 `intake`；重跑从 PDF 轻量解析继续 |
| 归档提交顺序 | PDF 先写入 `raw_root/<slug>/` 的最终路径（或同目录临时名后原子改名），成功后再登记 `files` 行；`files.sha256`/`bytes` 为空表示未完成，不对外可见 |
| 后续获取（预留） | `acquisition_root/<acquisition_id>/` 只存下载/校验临时文件；交回 `intake` 后按上述前置准备重新校验，不直接进入 `raw_root` 或 `files` |

**版本与文件命名**

| 情况 | 表示方式 |
|---|---|
| 不同版本（预印本、正式版） | 两行 `papers`，`slug` 后缀区分，目录天然分开 |
| 同一版本换文件 | 同一行 `papers`，`files` 多一行 `role=pdf`，文件名加序号 |

`slug` 后缀由建成时的 `kind` 决定，建行后冻结，不随 `kind` 修正而变：

| `kind` | slug 格式 | 例子 |
|---|---|---|
| `paper`（正式版） | 首作者姓 + 年份 | `zhang2024` |
| `preprint`（预印本） | 首作者姓 + 年份 + `-preprint` | `zhang2024-preprint` |
| `patent`（专利） | 首作者姓 + 年份 + `-patent` | `zhang2024-patent` |
| `dataset`（数据集） | 首作者姓 + 年份 + `-dataset` | `zhang2024-dataset` |
| 重名 | 末尾加序号 | `zhang2024-2` |

姓不可用（机构作者、作者缺失）时用 DOI 末段代替姓；两者都不可用时用 `paper-<paper_id 前 8 位>`。正式版始终占用不带后缀的名字，因此预印本先入库也不会占掉正式版的名字。

---

## 4 提取全文与图表

### 表 `extractions`（提取结果）

| 字段 | 含义 |
|---|---|
| `id` | 提取编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `source_file_id` | 被提取的文件｜指向 `files` 中 `role=pdf`、`sha256` 非空的行 |
| `engine` | 提取引擎：mineru｜MinerU 统一处理 PDF 正文、版式、表格与 OCR；本期固定，一次提取只记一个 |
| `engine_version` | 提取引擎版本｜写入时取当前安装的 MinerU 版本或配置锁定版本 |
| `pages` | 页数｜从 PDF 结构读出，成功时写入 |
| `text_file_id` | 正文 Markdown｜指向 `files` 中 `role=text` 的行；成功时必填，进行中或失败为 NULL |
| `layout_file_id` | 版式坐标 JSON｜指向 `files` 中 `role=layout` 的行，保存每行文字的页码与 PDF 坐标；MinerU 能输出坐标时成功必填，否则为 NULL |
| `assets` | 图片与表格清单 JSON｜`[{"file_id":"01J...","kind":"figure","page":3,"caption":"..."}]`，`kind` 只取 `figure` 或 `table`，按原文阅读顺序排列；`kind` 必须与对应 `files.role` 一致，两处同一次事务写入 |
| `keywords` | 作者关键词 JSON 数组｜成功时从 `text_file_id` 正文的作者关键词段识别并必填（未找到为 `[]`），进行中或失败为 NULL；保留原文语言、大小写、写法和顺序，只去首尾空白及列表分隔符，不做模型改写、翻译或扩充。该字段是文章原始关键词，供模块 4 回写 `papers.keywords`；不依赖卡片生成 |
| `status` | 状态：running（进行中）/ ok（成功）/ failed（失败）｜开始时写 running，结束后改写 |
| `at` | 提取开始时间｜写入时刻；每次重试或引擎版本变化都新建一行 |

**作用**：记录每一次提取尝试，同篇可保留多行用于比较不同提取尝试或版本；当前提取结果取同篇 `status='ok'` 且 `text_file_id` 非空、`at` 最新的一行。产物路径一律从 `files` 查，本表只存 `file_id`。输入只取同族最新版；非最新版或存在未结、已撤销的 `reviews(kind=version)` 的文献停在 `archived`，不提取。
**调用**：模块 4 从 `text_file_id` 正文识别作者关键词写入本表并回写 `papers.keywords`；模块 5 按 `text_file_id`、`layout_file_id`、`assets` 取正文、坐标、图表作卡片素材与锚点依据；模块 9 不直接切正文，只以 `text_file_id` 对应文件的哈希判断卡片是否过期；模块 10 定位到具体页。

---

## 5 撰写卡片与翻译

### 表 `cards`（卡片）

| 字段 | 含义 |
|---|---|
| `card_id` | 卡片编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `source_extraction_id` | 依据的提取｜指向 `extractions` 中 `status='ok'` 的行；卡片的正文、锚点与 `source_hash` 都以这次提取为准 |
| `source_card_id` | 来源英文主卡片｜英文主卡片本字段为 NULL；中文译本必填，指向同 `paper_id`、同 `source_extraction_id` 的英文主卡片，且该英文卡当前有效 |
| `lang` | 语言：en（英文主卡片）/ zh（中文译本）｜英文是唯一内容来源，中文必须由英文翻译而来 |
| `version` | 同语言重写时递增｜同一 `paper_id`+`lang` 已有行则取最大版本 +1，不同语言分别计数 |
| `tldr` | 一句话摘要｜英文由模型产出；中文为英文摘要的译文 |
| `body_json` | 卡片正文 JSON（`schema=2`）｜固定五节与段落，每段带 `citations` 内嵌引用位置及 `refs` 锚点引用；字段和 LLM 输出规范见[卡片内容规范](card-content-standard.md)；中文译本保留英文的节 key、block_id、`citations` 数量与顺序、refs、数字与单位；存库内，不落盘 |
| `source_hash` | 生成时依据正文的哈希｜对 `source_extraction_id` 对应 `text_file_id` 的文件字节算 SHA-256，与 `files.sha256` 同算法、可直接比较；不一致即卡片过期 |
| `model` | 模型名与版本｜英文记录生成模型，中文记录翻译模型 |
| `status` | 状态：generating（生成中）/ ok（成功）/ failed（失败）/ superseded（已被替代）｜开始时写 generating，结束后改写；superseded 不参与检索。同 `paper_id`+`lang` 重写产生新版本时，旧 `ok` 卡改此状态 |
| `created_at` | 生成时间｜写入时刻 |

中英文视图的文献题名都直接取 `papers.title`。

**多语言**：英文主卡片由 LLM 读取当前提取内容生成，并按 FR-303 定位原文建立锚点。中文译本只在英文主卡片 `ok` 后，以英文主卡片的 `tldr`、`body_json`（含节 key、block_id、`citations`、refs、数字与单位）为输入翻译；不重新读取 PDF、不重新提取证据、不建锚点、不改写作者关键词、不生成领域。中文译本必须保留相同的节 key、block_id、`citations` 数量与顺序、refs、数字与单位，`after` 换成中文正文中的唯一对应文本，`source_card_id` 指向该英文主卡片，`source_extraction_id` 与 `source_hash` 与英文主卡片一致。英文主卡片重写或被替代时，旧中文译本必须置 `superseded`，并在新英文主卡片 `ok` 后重译；中文翻译失败只重试中文，不影响英文主卡片。英文主卡片成功即推进 `papers.stage` 到 `carded`（只前进）。

**展示规则**：对外的知识卡片按当前版本的 `paper_id` 显示一张，页面提供 en/zh 切换；旧版本及 `superseded` 卡片不显示。英文主卡片是唯一主内容，中文译本可用时展示同一张卡片的中文视图，不把两种语言当作两个独立板块；英文主卡片不可用时不得只展示中文译本，中文译本不可用时只展示英文主卡、不伪造中文。锚点与校验属于英文主卡片，切换语言不改变锚点目标；中文卡片详情返回源英文主卡片的锚点。

`body_json` 结构（`schema=2`；生成阶段的证据候选和校验规则见[卡片内容规范](card-content-standard.md)）：

```json
{
  "schema": 2,
  "sections": [
    {"key": "background", "heading": "Background and research question", "blocks": [
      {"id": "b1", "text": "Paragraph text...", "citations": [
        {"after": "Paragraph text...", "refs": ["01JANCHOR01"]}
      ]}
    ]},
    {"key": "conclusions", "heading": "Main conclusions", "blocks": []},
    {"key": "results", "heading": "Results and evidence", "blocks": []},
    {"key": "methods", "heading": "Study design and methods", "blocks": []},
    {"key": "limits", "heading": "Scope and limitations", "blocks": []}
  ]
}
```

`citations[].after` 是该 block `text` 中一段唯一文本，引用标记显示在它之后；`citations[].refs` 指向同卡片的锚点。

### 表 `anchors`（引用锚点）

卡片正文里的某一段，指回原文的具体位置。数字与文字共用一张表，靠 `kind` 区分，点击卡片里的文字或数字都能跳转到 PDF 对应页并高亮。

| 字段 | 含义 |
|---|---|
| `anchor_id` | 锚点编号｜系统生成 |
| `card_id` | 所属英文主卡片｜指向 `cards` 中 `lang=en` 的行；中文译本不建锚点，中文正文的 `citations[].refs` 复用该英文主卡片的锚点 |
| `block_id` | 卡片里的段落编号｜指向 `body_json` 的 `blocks[].id` |
| `kind` | 类型：text（文字）/ number（数字）｜由被标注内容决定；图表锚点等有图像坐标后再加 |
| `value` | 数字原文（字符串）｜仅 `kind=number` 时填；保留比较号、范围、分母和有效数字 |
| `unit` | 单位（字符串）｜仅 `kind=number` 时填；无单位为 NULL |
| `source_file_id` | 原文文件｜指向 `files` 中 `role=pdf` 的行 |
| `source_page` | 原文页码｜跳转落点，从 `source_extraction_id` 的 `layout.json` 取得 |
| `source_rect` | PDF 坐标矩形 `[x0,y0,x1,y1]`｜跳转后高亮的范围，从 `layout.json` 取；无坐标时为 NULL |
| `quote` | 原文片段｜从 PDF 截取，供人工核对与漂移检测 |
| `state` | 状态：extracted（已抽取）/ verified（已核）/ disputed（存疑）｜模块 6 校验后改写：通过写 verified，不通过写 disputed，未校验保持 extracted |

**作用**：`body_json` 的 `citations[].refs` 指向本表，点击正文中的标记即跳到原文并高亮 `source_rect`；本表同时是数字的唯一来源（`kind=number`）。
**调用**：模块 6 取 `kind=number` 的行做数值校验；模块 7 复核时按 `block_id` 跳原文核对；模块 10 返回答案时给出页码与坐标。

> 不必给每句话都建锚点，只给**有出处价值**的建：具体数字、引用性结论、图表说明。
> 一段引用多处原文时写多行锚点，对应 `citations[].refs` 里列出多个 `anchor_id`；`citations[].after` 决定标记在段落中的位置。
> 锚点只建立在英文主卡片上；中文译本必须使用相同的 `block_id`、`citations` 与其中 `refs`、数字与单位，不另建锚点。

### 表 `card_chunks`（卡片分块）

把英文主卡片和中文译本的正文分别切成可检索的片段，文本取自 `cards.body_json` 的段落，不涉及 PDF 原文；分块通过 `card_id` 归属到具体语言卡片。

| 字段 | 含义 |
|---|---|
| `chunk_id` | 分块编号｜系统生成 |
| `card_id` | 所属卡片｜指向 `cards` |
| `block_id` | 对应段落｜指向 `body_json` 的 `blocks[].id`；段落过长时拆成多块 |
| `seq` | 卡片内顺序号｜从 1 开始，决定拼接与展示顺序 |
| `text` | 片段文本｜卡片正文中切出的内容，送入 embedding |
| `tokens` | token 数｜打包上下文时控制长度 |
| `content_hash` | 片段文本哈希｜与向量化时记录的哈希不同即需重算 |
| `created_at` | 创建时间｜写入时刻 |

**作用**：卡片是检索单位，英文主卡片和中文译本各自分块，让中文和英文查询都能命中对应语言的内容并回到具体段落；同一段落的中英文分块不合并。
**调用**：本表由模块 9 在构建索引时写入，模块 5 只写 `cards` 与 `anchors`；模块 10 检索命中后按 `block_id` 回到卡片段落并高亮；`content_hash` 供模块 9 判断是否需要重建向量。

### 表 `card_vectors`（卡片向量）

| 字段 | 含义 |
|---|---|
| `vector_id` | 向量编号｜系统生成 |
| `chunk_id` | 所属分块｜指向 `card_chunks` |
| `index_build_id` | 所属构建｜指向 `index_builds.id`；同一分块在不同模型或配置下各有一条 |
| `content_hash` | 向量化时片段文本的哈希｜与 `chunk.content_hash` 不同即过期 |
| `vec_ref` | 向量存储引用｜sqlite-vec 的 rowid，对应 `index_builds.collection` 指定的向量表；向量本体不在本表 |
| `created_at` | 写入时间｜写入时刻 |

**作用**：把分块映射到某次构建下的向量；向量是可删除、可重建的投影，正文与锚点才是权威。模型名、维度、集合名统一记在 `index_builds`，本表不重复。
**调用**：模块 10 检索时按 `vec_ref` 从向量库取命中，再回 `card_chunks` 取片段与 `block_id`。

---

## 6 自动校验

### 表 `checks`（校验结果）

| 字段 | 含义 |
|---|---|
| `id` | 校验编号｜系统生成 |
| `anchor_id` | 被校验的锚点｜指向 `anchors`；一次校验一个锚点 |
| `card_text` | 校验时的英文主卡片原文｜从英文主卡片 `body_json` 对应段落截取，存快照；中文译本不单独校验 |
| `source_text` | 校验时的 PDF 原文｜按锚点页码与坐标从 `layout.json` 取出，存快照 |
| `model` | 判定用模型｜LLM 校验时记录 |
| `verdict` | 结果：pass（一致）/ fail（不一致）/ uncertain（证据不足）｜模型或规则输出 |
| `source` | 判定来源：llm（模型判定）/ human（人工裁定）｜人工裁决 `uncertain` 时补写一行 `human` |
| `reason` | 判定理由｜写清差在哪，如「卡片写 2.5 nM，原文为 2.3 nM」 |
| `at` | 校验时间｜写入时刻 |

**作用**：用 LLM 对英文主卡片中已建锚点的内容（数字锚点与文字锚点）与对应的 PDF 原文逐条比对；两侧文本各存一份快照，卡片或原文日后改动仍能解释当时的结论。中文译本共享这些锚点，不单独校验；未建锚点的句子不在自动校验范围内。
**调用**：`uncertain` 开 `reviews` 工单交模块 7；`fail` 回模块 5 重写；`papers.stage` 推进到 checked 依赖该卡全部锚点通过。

**校验流程**：取英文主卡片下 `kind=number` 与已建锚点的 `kind=text` 段落 → 逐条取卡片段落与 PDF 原文段 → 调 LLM 判定 → 写一行 `checks` → 按下表回写锚点状态。

**结果与去向**：

| verdict | `anchors.state` | 后续 |
|---|---|---|
| `pass` | `verified` | 该锚点完成 |
| `fail` | `disputed` | 回模块 5 重写卡片 |
| `uncertain` | `extracted`（不变） | 开 `reviews` 工单转人工 |

**状态取最新**：同一锚点可能多轮校验，`anchors.state` 与判定结论一律取该锚点 `at` 最大的一条 `checks`，历史行保留不删。

LLM 调用本身失败（超时、限额）不写本表，直接进 `failures` 重试；执行失败与判定失败分开记录。

---

## 7 人工复核

### 表 `reviews`（复核工单）

| 字段 | 含义 |
|---|---|
| `review_id` | 工单编号｜系统生成 |
| `kind` | 类型：card（卡片复核）/ version（版本替换待决）｜开单时指定 |
| `paper_id` | 所属文献｜指向 `papers`；`kind=version` 时为待决的新版本（替换目标），连续出现更高版本时更新为最新当前版本 |
| `card_id` | 送审英文主卡片｜指向 `cards` 中 `lang=en` 的行；`kind=card` 为存疑锚点所属英文主卡片；`kind=version` 为旧版本英文主卡片，同一旧版本同一时刻至多一张待决工单，中文译本不单独开单 |
| `check_id` | 触发本工单的校验｜仅 `kind=card` 且由 `uncertain` 转来时填，指向 `checks.id`；其余为空。每个 `uncertain` 锚点开一张工单，同一卡片可能有多张 pending |
| `status` | 状态：pending（待处理）/ in_review（处理中）/ approved（通过，人工判定替换）/ rejected（驳回，人工撤销替换）｜由人工操作改变；更高版本到达时系统可将 `in_review` 退回 `pending`；没有工单即无需复核 |
| `reviewer` | 复核人｜领取或提交结论时记录调用方传入的名字 |
| `opened_at` | 开单时间｜送审时刻 |
| `closed_at` | 结单时间｜`status` 变为 approved/rejected 时写入 |
| `comment` | 结论说明｜人工填写 |

**作用**：可选分支；没有工单即**无需**复核，不是未复核。两种来源：校验 `uncertain` 转人工、版本替换决策。
**调用**：模块 9 按可索引谓词过滤，未结单的卡片不索引（不要求卡片一定开过工单）；模块 10 结果中显示复核状态；`papers.stage` 只在该篇存在工单且全部结单后推进到 `reviewed`，无工单的篇目跳过本阶段。

**校验存疑**（`kind=card`）：`checks.verdict='uncertain'` 时，为每个存疑锚点建一张工单，`check_id` 指向该条 checks，`card_id` 指向英文主卡片。复核者只依据 checks 中的 `card_text`/`source_text` 快照裁决；通过置 `verified`，驳回置 `disputed` 并回模块 5 重写；`fail` 不走工单。

**版本替换**（`kind=version`）：同一旧版本英文主卡片同一时刻至多一张待决工单；`card_id` 为分组键，`paper_id` 为最新替换目标。连续更高版本的合并、人工替换/撤销和重开规则见 PRD FR-404。替换通过后旧版本英文主卡片及中文译本置 `superseded`；撤销后旧版本卡片保留，高版本保持 `archived`。正式版先到、预印本后到时，预印本为非当前版本，不建卡。

---

## 8 项目关联

### 表 `projects`（项目）

| 字段 | 含义 |
|---|---|
| `project_id` | 项目编号｜系统生成 |
| `name` | 项目名｜人工建立 |
| `note` | 说明｜人工填写 |
| `active` | 1 有效 / 0 已停用｜人工开关；停用项目不参与检索筛选 |
| `created_at` | 建立时间｜写入时刻 |

### 表 `project_papers`（项目↔文献）

| 字段 | 含义 |
|---|---|
| `project_id` | 项目｜指向 `projects` |
| `paper_id` | 文献｜指向 `papers` |
| `role` | 角色：core（核心）/ reference（参考）/ to_read（待读）｜人工设定；系统自动关联新建时默认 `to_read` |
| `active` | 1 有效 / 0 已取消｜**取消关联时置 0，不删行，保住历史** |
| `added_at` | 关联时间｜写入时刻 |

**作用**：一篇可属多个项目，关系必须独立成表。
**调用**：模块 1 在投递得到 `paper_id` 且 `intake.project_id` 非空时自动建立或恢复项目关联；模块 10 按项目过滤检索；模块 11 订阅可选绑定 `project_id`；卡片可带项目上下文。

**自动关联规则**：投递得到 `paper_id` 且 `intake.project_id` 非空时（`create_paper`/`create_version`/`duplicate`；`needs_review` 人工改判得到 `paper_id` 后同样适用），系统按该项目建立或恢复本行；未带项目时不自动关联。新建行的 `role` 默认 `to_read`；已有 `active=1` 的行保持角色不变，已有 `active=0` 的行恢复为 `active=1` 且保留原角色。同一项目+文献始终一行；自动关联不复制文献或卡片内容。

---

## 9 建立检索索引

### 表 `index_builds`（构建记录）

| 字段 | 含义 |
|---|---|
| `id` | 构建编号｜系统生成 |
| `target` | 构建对象｜本期固定 `cards`，只做卡片向量化 |
| `is_current` | 是否当前构建：1/0｜同一 target 至多一行 1；成功构建自动成为当前，人工可指定任一成功旧构建替代；查询固定按它取当前索引 |
| `scope` | 范围：full（全量）/ incremental（增量）/ paper（单篇）｜由触发方式决定；`incremental` 与 `paper` 只重算变化项，但产出的 `collection` 仍是完整快照（其余向量从当前构建复制） |
| `collection` | 向量集合名｜向量库中的 vec0 表名；每次构建用独立命名空间，换模型不覆盖旧集合 |
| `embed_model` | 模型名称｜构建时记录，如 `Qwen3-Embedding-0.6B` |
| `embed_version` | 模型版本或权重版本｜构建时记录 |
| `embedding_dim` | 向量维度｜由模型输出确定 |
| `config_hash` | 配置哈希｜对切块参数、文本拼接方式、归一化等计算；相同才可复用旧向量 |
| `started_at` | 开始时间｜写入时刻 |
| `finished_at` | 结束时间｜成功结束才写；运行中或失败时为空 |
| `docs` | 写入条数｜本次实际写入的向量条数 |
| `ok` | 成功与否：1 成功 / 0 失败｜运行中为 NULL；失败记录保留，不切换当前 |
| `note` | 失败阶段或备注｜失败时记「读取分块 / 向量化 / 写入」中的哪一个 |

**作用**：只管索引的版本与重建，不产出内容。记录每次构建的模型配置与结果；模型名、维度、集合名只记在本表，`card_vectors` 不重复。
**调用**：只为满足可索引谓词的英文主卡片和中文译本建向量，二者进入同一构建；模块 10 按 `is_current=1` 的当前构建选择集合；`card_vectors.index_build_id` 指向本表；是否需要重建按可索引谓词、卡片来源哈希和分块内容哈希变化判断。

**当前索引**：取 `target='cards'` 且 `is_current=1` 的唯一一行；查询/问答固定使用当前构建，并在 `chat_log.index_build_id` 记录所用构建。

- 失败或未完成的构建不能设为当前；切换当前不重算向量。

**构建规则**：

- 每个 `collection` 都是完整快照，不能只含本次重算的向量；新集合写完前，旧构建仍是当前构建。
- `embed_model` 或 `config_hash` 变化只能用 `full`。
- 同一 target 同一时刻只允许一个运行中构建。

**可索引谓词**：

- 英文主卡片同时满足：`status='ok'`；不存在 `anchors.state <> 'verified'` 的锚点（完全不建锚点不算不通过）；不存在 `reviews.status IN ('pending','in_review')` 的工单；`source_hash` 等于所用 `text` 文件的当前 `files.sha256`；所属版本为同族当前版本；所属文献未撤稿（`retracted_at IS NULL`）。
- 中文译本同时满足：自身 `status='ok'`、`source_hash` 与当前正文一致，且 `source_card_id` 指向同篇、同提取、满足上述条件的当前英文主卡片。中文译本没有自己的锚点或卡片复核工单，索引资格跟随英文主卡片。

复核是可选分支：没有工单的英文主卡片可直接索引；有工单的结单后索引，`approved` 不是索引前提。当前版本由版本规则在上层判定，不存字段。

`checked` 由模块 6 在全部锚点 verified 时写入；`reviewed` 只在存在工单时写入；`indexed` 由本模块在至少一张卡写入构建后写入。`stage` 不回退，也不等于检索开关。

---

## 10 检索、阅读与问答

### 表 `chat_log`（问答记录）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `session_id` | 会话编号｜由会话建立时生成 |
| `question` | 提问｜用户输入 |
| `answer` | 回答｜模型产出；模型调用或引用校验失败时为 NULL；无命中时不调用模型，写固定提示 |
| `retrieval` | 命中结果 JSON｜`{"filters":{"project_id":"...","keywords":["..."],"stage":"..."},"hits":[{"chunk_id":"...","card_id":"...","score":0.87}]}`；过滤条件与命中一并存快照 |
| `index_build_id` | 本次使用的索引｜指向 `index_builds.id`；换模型后可回溯当时用的哪套向量 |
| `model` | 生成答案的模型｜调用时记录；无命中未调用模型时为 NULL |
| `at` | 时间｜写入时刻 |

**作用**：带上检索快照，才能解释答案从哪来。
**调用**：回放、质量抽查、按命中率统计。

无命中时 `retrieval.hits=[]`、`answer` 为固定提示、`model=NULL`，仍记录 `chat_log`；模型调用或引用校验失败时 `answer=NULL`，同步问答失败不进入 `failures`，由用户重新提问，不自动重跑。

检索范围：只取满足模块 9「可索引谓词」的卡片，命中后按谓词二次过滤，索引滞后时不会返回已失效的卡片；再按项目、`keywords`/`domains`、`stage` 过滤（关键词过滤同时匹配两者）。

---

## 11 订阅与增量发现

### 表 `subscriptions`（订阅源）

| 字段 | 含义 |
|---|---|
| `sub_id` | 订阅编号｜系统生成 |
| `kind` | 类型：author（作者）/ topic（主题）/ journal（期刊）｜人工配置 |
| `value` | 订阅值（作者名、主题词或刊名）｜人工填写 |
| `project_id` | 关联项目｜可选，人工绑定，指向 `projects`；带项目时发现的投递继承该项目 |
| `active` | 是否启用｜人工开关 |
| `cursor` | 上次同步位置｜本次轮询发现的整页条目持久化后推进；不因单篇无 PDF 或后续获取失败阻塞；轮询失败保持原值以便重放 |
| `last_ok_at` | 最近成功时间｜**轮询成功时写入** |
| `last_error` | 最近错误｜**轮询失败时写入，成功后清空** |
| `created_at` | 建立时间｜写入时刻 |

**作用**：游标是订阅的属性，不单独建表。本期（FR-602 当前语义）发现的新文献直接写 `intake`；后续版本启用 acquisition 后，订阅发现先写 `acquisition`（`channel=by_subscription`、`actor=ai:<sub_id>`、继承 `project_id`），整页条目持久化后推进 `cursor`，再异步获取 PDF；无可用 PDF 的条目保留 `acquisition.state='needs_pdf'`，不阻塞游标，也不创建 `intake`/`papers`。项目不是订阅的必填项，有项目时沿用其项目上下文。
**调用**：本期模块 1 收件时把非空的 `project_id` 写入 `intake`；后续版本 `acquisition` 成功交回 `intake` 时沿用该 `project_id`。模块 2 判重；得到 `paper_id` 后，只有带项目的订阅才由模块 8 自动关联到该项目。带项目且项目停用时该订阅不再产生新投递，恢复启用后从保留的游标继续；无项目订阅不受项目停用影响。

---

## 12 失败与重试处理

### 表 `failures`（失败队列）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `module` | 出错模块｜用标识符而非编号，如 `intake` / `acquisition`（后续版本预留）/ `extractions` / `cards` / `checks` / `index_builds`，避免模块顺序调整后历史记录指错 |
| `ref_id` | 原表行号｜出错方写入自己的行主键 |
| `error` | 错误类别与前 2KB 摘要｜异常信息 |
| `first_seen_at` | 首次失败时间｜首次写入时记录，后续重跑不改 |
| `attempts` | 已尝试次数（含首次）｜首次失败写 1；每次重跑开始时 +1；达到 3 次且未解决即待人工；人工重试继续累计 |
| `next_retry_at` | 下次重跑时间｜自动失败后按退避计算：第 1 次失败 30 秒、第 2 次失败 2 分钟；第 3 次失败后置 NULL；人工重试置为当前时间 |
| `resolved_at` | 解决时间｜重跑成功后写入；为空表示未解决 |

**作用**：统一的重跑、巡检与转人工调度表。
**调用**：调度器扫 `next_retry_at` 重跑；巡检把卡住的步骤写入本表；报表取 `attempts>=3` 且 `resolved_at` 为空。

**重试规则**：自动重试上限、退避、人工重试和超时补扫见 PRD FR-701、FR-702；本表记录失败与调度字段，各模块重跑单元见下表。

**各模块重跑约定**：

| 模块 | 判据 | 重跑单元 | 特例 |
|---|---|---|---|
| intake | 解析/门禁/判重/落库抛错或超时（含 `decision` 已写但 `paper_id` 未回填）；`metadata_status IN ('incomplete','conflict','failed')`；`doi_status='failed'` | 一次投递 | `needs_review` 不进本表；`doi_status='failed'` 从 DOI 查询重跑；PDF 读取或门禁失败从轻量解析/门禁重跑；已 `decision` 且 `paper_id` 非空的投递不重复建文献 |
| acquisition（后续版本预留） | `state='failed'` 或 `resolving`/`fetching`/`validating` 超过租约；`needs_pdf` 不进本表 | 一次获取请求 | 从 `resolving` 重跑；文件已校验、仅交回 `intake` 失败时复用已校验文件与哈希；交回事务校验 `id + lease_token + state='validating'` 后写 `intake`、回填 `acquisition.intake_id` 并置 `submitted`，不重复建 `intake`；旧 `lease_token` 的结果丢弃 |
| papers | `intake.decision` | 一篇 | 唯一冲突按命中处理，不重复建行 |
| files | `sha256` 为空 | 一个文件 | 先删半成品 |
| extractions | `status='failed'` 或 `running` 超时 | 一篇 | 超限转人工 |
| cards | `status='failed'` 或 `generating` 超时 | 一张卡片（英文主卡片或中文译本） | 英文主卡片重跑前比 `source_hash`，未变且已有 `ok` 则复用；英文主卡片重跑成功后旧中文译本转 `superseded` 并重新翻译；中文重试只读其 `source_card_id` 所指的英文主卡片，不重新生成英文主卡片；旧 `ok` 卡转 `superseded` |
| checks | `verdict='fail'` 且已重写卡片 | 一个锚点 | 超限留 `disputed` 等人工 |
| project_papers | 联合主键冲突 | 一条关联 | 已存在即视为成功 |
| index_builds | `ok=false`，或运行中超过阈值 | 整批 | 本次 `collection` 作废，重跑用新构建 |
| chat_log | 同步问答 `answer` 为 NULL | 用户重新提问 | 不进本表，不自动重跑 |
| subscriptions | `last_error` 非空或 `cursor` 未推进 | 一个源 | 重放同一区间 |
| backups | `ok=false` | 一个目标 | 失败记录保留，不覆盖上次成功 |

`reviews` 不重跑：等待不是失败，只看 `status`。同步问答失败不进本表，不自动重跑。`acquisition.needs_pdf` 是软失败，不进本表。

---

## 13 备份与恢复

### 表 `backups`（备份记录）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `kind` | 类型：db（数据库，含主库和向量库）/ files（文件）/ config（配置）｜按备份目标决定；`files` 只备原件（`role` 为 `pdf`/`supplement`/`dataset`/`code`），派生文件不备 |
| `path` | 备份目标｜配置指定 |
| `items` | 备份条数｜db 为主库表数与向量库集合表数之和，files 为文件数，config 为文件数 |
| `bytes` | 备份总大小｜产物汇总后计算 |
| `started_at` | 开始时间｜写入时刻 |
| `finished_at` | 结束时间｜成功结束才写；运行中或失败时为空 |
| `checksum` | 备份产物哈希｜备份完成后对产物计算 |
| `ok` | 成功与否：1 成功 / 0 失败｜运行中为 NULL；失败记录保留，不覆盖上次成功 |

**作用**：备份清单同时是恢复依据；`items` 与实际内容不符即说明备份不完整。`db` 备份包含主库和向量库。恢复后先校验 `checksum`，`files` 再按 `sha256` 抽检，不一致的进 `failures`。
**调用**：恢复时取最近一条 `ok=1` 的记录；按 `kind` 分别恢复 db、files、config。

---

## 附录：索引与唯一约束

| 表 | 索引 / 唯一约束 |
|---|---|
| `intake` | 索引：`project_id`、`doi`、`file_sha256` |
| `acquisition`（后续版本预留，不计入本期 17 张表） | 唯一：非空 `idempotency_key`；索引：`state`、`intake_id`、`identifier`、`(channel, input_value)` |
| `papers` | 唯一：`slug`、`doi`、`pmid`、`arxiv_id`；索引：`title_key`、`stage`、`year`、`journal`、`parent_id` |
| `files` | 唯一：`path`；索引：`sha256`、`paper_id`、`extraction_id` |
| `extractions` | 索引：`paper_id`、`status` |
| `cards` | 唯一：`(paper_id, lang, version)`；索引：`paper_id`、`status`、`source_card_id` |
| `anchors` | 索引：`card_id`、`block_id`、`kind` |
| `card_chunks` | 唯一：`(card_id, seq)`；索引：`card_id` |
| `card_vectors` | 唯一：`(chunk_id, index_build_id)`；索引：`index_build_id` |
| `checks` | 索引：`anchor_id`、`verdict` |
| `reviews` | 索引：`card_id`、`status` |
| `projects` | 唯一：`name` |
| `project_papers` | 唯一：`(project_id, paper_id)`；索引：`paper_id` |
| `index_builds` | 索引：`(target, ok, finished_at)`；唯一：同一 `target` 只允许一行 `is_current=1`（部分唯一索引） |
| `chat_log` | 索引：`session_id`、`at` |
| `subscriptions` | 索引：`active` |
| `failures` | 索引：`(resolved_at, next_retry_at)`、`(module, ref_id)` |
| `backups` | 索引：`(kind, ok, finished_at)` |

判重路径必须走索引：`intake.file_sha256` → `files.sha256`，`intake.doi` → `papers.doi`；`metadata_json.pmid`/`arxiv_id` 查 `papers.pmid`/`papers.arxiv_id` 唯一索引，`title_key` 候选查 `papers.title_key` 索引。
