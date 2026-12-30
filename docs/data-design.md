# CLB 数据与记录设计

> 本文档是 CLB 的数据字典正文。业务规则见《产品需求文档》。
>
> 第一版按主链精简：共 **10 个模块、15 张表**（含独立向量库中的 1 张 sqlite-vec 虚拟表）。只保留 PDF 收件 → 提取 → 英文卡片/锚点 → 校验/复核 → 索引 → 检索问答所需数据。订阅、自动获取 PDF、备份、版本替换人工复核不在第一版。
>
> 主键 `paper_id` 贯穿全库。字段含义后标 `｜` 的，说明**这个值是怎么算出来或判断出来的**。触发、调度、超时阈值见《产品需求文档》。

## 通用约定与边界

- **标识**：单列主键由系统生成，用 ULID；关联表（如 `project_papers`）用联合主键。`paper_id` 贯穿全库；其他表只存 `file_id`、`card_id` 等引用，不存路径。
- **派生字段**：字段说明中带 `｜` 的由程序写入，禁止手填。`pdf` 为原件；`text`/`layout`/`figure`/`table` 为派生文件，可重建。
- **时间**：一律存 UTC ISO-8601 文本，展示按本地时区。
- **空值**：可空列一律 NULL，不存空串；唯一列无值存 NULL。
- **外键**：开启 `PRAGMA foreign_keys=ON`；外键一律 `RESTRICT`，不级联删除；`failures.module` + `ref_id` 是逻辑引用，不建外键。
- **只增不删**：业务行不物理删除。撤稿用 `retracted_at`，取消项目关联用 `project_papers.active=0`，旧版本卡片用 `superseded`，复核工单用 `cancelled` 结束，校验历史保留；仅失败提取的派生文件可按 `extraction_id` 清理。索引按卡片版本完整发布；失效内容先由查询实时排除，映射和向量按保留规则回收。
- **进度流**：`identified → archived → extracted → carded → checked → indexed`。`papers.stage` 是历史最高里程碑，只前进、不后退，不表示当前卡此刻的校验或索引状态，也不用于补扫或索引资格；重写、换版或撤稿后当前状态由当前有效英文卡、锚点、未结工单、已发布分块映射和检索资格重新推导。`reviewed` 不再作为阶段；人工复核是否完成由 `reviews` 判断。失败看 `failures`，撤稿看 `retracted_at`。`needs_review`、`disputed`、`superseded` 是分支状态，不是进度。
- **第一版边界**：不做登录与权限；不做文献合并；不实现 DOI/链接/订阅自动获取全文；不做订阅轮询；不做应用层备份；不做图表坐标锚点。`actor`/`reviewer` 只记录调用方传入的名字。

## 总览

| 模块 | 表 | 主键 | 主要外键 | 用途 |
|---|---|---|---|---|
| 1 获取文献 | `intake` | `id` | `project_id` → `projects`；`paper_id` → `papers` | 收件流水；未入库也留档；项目可选 |
| 2 识别与去重 | `papers` | `paper_id` | `parent_id` → `papers` | 一篇文献一行，同作品多版本归族 |
| 3 归档原件 | `files` | `file_id` | `paper_id` → `papers`；`extraction_id` → `extractions` | 原件与派生文件的唯一登记处 |
| 4 提取全文与图表 | `extractions` | `id` | `paper_id`；`source_file_id` / `text_file_id` / `layout_file_id` → `files` | 每次提取尝试；当前结果取最新 `ok` |
| 5 英文卡片与索引 | `cards` | `card_id` | `paper_id`；`source_extraction_id` → `extractions`；`previous_card_id` → `cards` | 英文卡版本与本轮修复进度 |
|  | `anchors` | `anchor_id` | `card_id` → `cards`；`source_file_id` → `files`；`current_check_id` → `checks` | 原文证据和所在段当前结论 |
|  | `card_chunks` | `chunk_id` | `card_id` → `cards`；`vector_id` → `card_vectors` | 已发布卡片的分块与向量映射 |
|  | `card_vectors` | `vector_id` | `vec_ref` → `card_embeddings`（逻辑引用） | 可复用向量及其输入、模型和配置指纹 |
|  | `card_embeddings` | `rowid` | — | sqlite-vec 向量本体，可被多个分块复用 |
| 6 自动校验 | `checks` | `id` | `card_id` → `cards`；`review_id` → `reviews`；`reused_from_check_id` → `checks` | 整段快照、结论和复用来源 |
| 7 人工复核 | `reviews` | `review_id` | `card_id` → `cards`；`check_id` → `checks` | 按段复核工单 |
| 8 项目关联 | `projects` | `project_id` | — | 项目 |
|  | `project_papers` | (`project_id`, `paper_id`) | `project_id` → `projects`；`paper_id` → `papers` 根行 | 项目↔文献族，取消只置 `active=0` |
| 9 检索、阅读与问答 | `chat_log` | `id` | —（快照不引用索引表） | 问答与检索不可变快照 |
| 10 失败与重试 | `failures` | `id` | —（`module` + `ref_id` 逻辑引用） | 失败队列与重试 |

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
    projects |o--o{ intake : "project_id"
    extractions |o--o{ files : "extraction_id（派生）"
    extractions ||--o{ cards : "source_extraction_id"
    files ||--o{ anchors : "source_file_id"
    cards ||--o{ anchors : "card_id"
    cards |o--o| cards : "previous_card_id"
    cards ||--o{ checks : "card_id"
    checks |o--o{ anchors : "current_check_id"
    checks |o--o{ checks : "reused_from_check_id"
    cards ||--o{ card_chunks : "card_id"
    card_vectors ||--o{ card_chunks : "vector_id"
    card_vectors ||--|| card_embeddings : "vec_ref（向量库）"
    cards ||--o{ reviews : "card_id"
    checks ||--o{ reviews : "check_id"
    reviews |o--o| checks : "review_id"
    failures {
        string id PK
    }
```

> 仅画主要外键关系；完整约束见各表字段。`papers.parent_id` 为版本族自关联；`failures` 没有数据库外键。`card_vectors.vec_ref` 到 `card_embeddings` 跨独立向量库，是应用维护的逻辑引用，不受 SQLite 外键约束。

---

## 1 获取文献

### 表 `intake`（收件流水）

| 字段 | 含义 |
|---|---|
| `id` | 收件编号｜系统生成 |
| `project_id` | 所属项目｜可选；提供时必须存在且 `active=1` |
| `channel` | 途径：本期直接上传为 `by_file`；`by_doi` / `by_link` / `by_subscription` 为后续获取能力预留 |
| `actor` | 提交者｜调用方传入的名字 |
| `input_value` | 投递值｜上传时为原始文件名，不是服务器路径 |
| `at` | 收件时间｜写入时刻 |
| `file_sha256` | 文件哈希｜前置准备阶段计算；命中已有 `files.sha256` 即同一文件 |
| `doi` | 归一化 DOI｜从 PDF 元数据、首页文本或首页 URL 取得；没有则为空 |
| `doi_status` | `pending` / `found` / `not_found` / `failed`｜无 DOI 不拦截后续流程；`failed` 写 `failures` 重试 |
| `doi_source` | DOI 来源｜如 `from_pdf_metadata`、`from_pdf_text`、`from_pdf_url` |
| `raw_metadata_crossref` | CrossRef 返回原文 JSON｜仅启用外部补全时写；未调用时为空 |
| `raw_metadata_pubmed` | PubMed 返回原文 JSON｜仅启用外部补全时写；未调用时为空 |
| `metadata_json` | 规范化元数据｜固定 8 键：`title`、`kind`、`doi`、`year`、`authors`、`journal`、`pmid`、`arxiv_id` |
| `metadata_status` | `ok` / `incomplete` / `conflict` / `failed`｜必填 `title`、`kind`、`year`；只有 `ok` 才可继续判重 |
| `metadata_conflict` | 元数据冲突说明（JSON 文本）｜仅 `conflict` 时填 |
| `version_relation_json` | 显式版本关系 JSON，可空｜只记录元数据中明确声明的版本关系，用于 `create_version` |
| `decision` | 判重结论｜`create_paper` / `create_version` / `duplicate` / `needs_review`；执行前或门禁未过为 NULL |
| `dedup_by` | 自动判重依据｜`by_file_hash` / `by_doi` / `by_pmid` / `by_arxiv_id` / `by_version_relation`；`needs_review` 为空 |
| `paper_id` | 指向 `papers`｜`create_paper` / `create_version` 回填新建行；`duplicate` 回填已有文献；其他情况为 NULL |

**收件**：先同步校验文件类型、大小、`%PDF-` 魔数、文件名、临时暂存和 `file_sha256`；全部通过才创建 `intake` 并入队。校验失败不写库，也不产生 `intake`。`input_value` 只记原始文件名，不信任客户端提供的路径。

**门禁与判重**：解析 PDF 元数据和前几页文本，写 `metadata_json`、`metadata_status`、`doi`、`doi_status`、`doi_source`；可选外部补全可写 `raw_metadata_crossref` / `raw_metadata_pubmed`。只有 `metadata_status='ok'`（`title`、`kind`、`year` 均具备）且 `doi_status` 不是 `failed` 时，才写 `decision` 并创建或复用文献。门禁未过或解析失败时 `decision` 保持 NULL，写 `failures(module='intake', ref_id=intake.id)`，不创建 `papers`。

**判重顺序**：

| 顺序 | 命中条件 | decision | 后续动作 |
|---|---|---|---|
| 1 | `file_sha256` 相同 | `duplicate` | 目标为当前版本且缺 PDF 时才补挂本次文件；命中已 `superseded` 的旧版只记录重复，不改写/补挂旧版 |
| 2 | DOI / PMID / arXiv_id 任一规范值命中 | `duplicate` | 同上：当前版本缺 PDF 可补挂，命中旧版只记录重复 |
| 3 | 显式版本关系命中且目标文献已入库 | `create_version` | 建立新版本行，`parent_id` 指向同族根行 |
| 4 | 无强标识，但标题、第一作者姓、年份高度一致 | `needs_review` | 保留 `intake`，等待人工改判 |
| 5 | 以上都未命中 | `create_paper` | 新建文献 |

`kind` 不参与判重；不从 `kind`、年份或标题相似度自动建版本。`attach_file` 不是 `decision`，同一文献缺 PDF 时仍判 `duplicate`，随后补挂文件；目标为已 `superseded` 的旧版本时只记录重复，不向旧版补挂。

**项目关联**：投递带 `project_id` 且判重得到 `paper_id` 后，按该 `paper_id` 所在文献族的**根行**建立或恢复 `(project_id, root_paper_id)` 关联；未带项目不自动关联。任何版本入库只找到根行写关联，不新增指向版本行的项目关联。

**状态**：`decision` 为 `needs_review` 时，保留 `intake` 等待人工改判为 `create_paper`、`create_version` 或 `duplicate`。按人工结论继续落库和归档，不再自动判重。待确认不属于失败，不进入 `failures`。

**PDF 预解析**：只读取 PDF 元数据和前几页文本，写 `intake` 的元数据字段，不写 `extractions`、`files`、`anchors`，也不创建 `papers`。预解析失败写 `failures(module='intake')`，经重试后再继续；没有 DOI 时走无 DOI 路径。

### 无 DOI 与版本判定

- DOI 不是必填；没有 DOI 也可凭 `title`、`kind`、`year` 通过门禁，再按文件哈希或强标识判重。
- 只有显式声明版本关系且目标文献已入库时才 `create_version`，新版本挂到同一根行（`parent_id`）。
- 第一版不做版本替换人工复核：正式版（`kind='paper'`）优先于预印本（`kind='preprint'`）作为当前版本，同优先级取最新入库；旧版本的卡片置 `superseded`，不再展示和索引。
- 一篇文献的一级版本族为根行及其 `parent_id` 指向根行的行。

---

## 2 识别与去重

### 表 `papers`（文献主表）

| 字段 | 含义 |
|---|---|
| `paper_id` | 文献主键｜系统生成 |
| `slug` | 短名，用于文件名与 URL，唯一；建行后冻结｜由首作者姓 + 年份生成，重名加序号 |
| `title` | 标题｜取自 `intake.metadata_json.title` |
| `title_key` | 归一化标题｜转小写、统一标点并合并空白，用于生成 `needs_review` 候选 |
| `kind` | 类型：paper / preprint / patent / dataset｜取自 `intake.metadata_json.kind` |
| `doi` | DOI，唯一｜取自 `intake.metadata_json.doi` |
| `pmid` | PubMed ID，唯一｜可为空 |
| `arxiv_id` | arXiv 编号，唯一｜可为空 |
| `journal` | 期刊或会议，可空 |
| `year` | 发表年份 |
| `authors` | 作者 JSON 数组｜`[{"name":"Harris CR","orcid":"","order":1}]` |
| `keywords` | 作者关键词 JSON 数组｜提取成功时从原文的作者关键词段识别；保留原文语言、大小写和顺序，无关键词为 `[]` |
| `domains` | 研究领域 JSON 数组｜英文主卡片生成时按配置的 `domains` 命中写入，中文不重新生成 |
| `stage` | 历史最高里程碑：identified / archived / extracted / carded / checked / indexed｜只前进不后退；不代表当前卡状态，也不再设 `reviewed` 阶段 |
| `parent_id` | 同作品根行｜新版本指向首次入库行；根行为 NULL |
| `retracted_at` | 撤稿时间｜人工设置；对该文献族所有版本生效，全部版本从展示和检索中排除，卡片置 `superseded`，查询立即过滤；旧映射待按保留规则回收，保留行与时间作为记录 |
| `added_at` | 首次入库时间｜写入时刻 |
| `updated_at` | 最后变更时间｜字段变更时刷新 |

**作用**：一篇文献一行，其余模块全部指向它；同作品的多个版本按 `parent_id` 归族。

---

## 3 归档原件

### 表 `files`（文件）

| 字段 | 含义 |
|---|---|
| `file_id` | 文件编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `role` | 用途：pdf（上传原件）/ text（正文 Markdown）/ layout（版式坐标 JSON）/ figure（图片）/ table（表格图片） |
| `extraction_id` | 所属提取｜仅派生文件填，指向 `extractions.id`；原件为 NULL |
| `path` | 绝对路径，唯一｜按存储路径规范生成 |
| `sha256` | 内容哈希｜完整写完后再写入；为空表示尚未完成 |
| `bytes` | 字节数｜完整写完后再取 |
| `stored_at` | 落盘时间｜写入时刻 |

**规则**：`pdf` 是原始文件；`text`、`layout`、`figure`、`table` 是派生文件，可重建。全文提取只使用 `sha256` 非空的 `pdf`。文件不覆盖旧文件，同角色多文件加序号。失败提取的派生文件可按 `extraction_id` 清理。

### 存储路径规范

```text
incoming_root/<intake_id>/                   收件暂存；归档成功后删除
raw_root/<slug>/main.pdf                     原件
extracted_root/<slug>/<extraction_id>/        派生文件
  main.md                                   正文 Markdown
  layout.json                               版式坐标
  figures/fig-01.png                         图片
  tables/table-01.png                        表格

vector_root/vectors.sqlite                    sqlite-vec 向量库；固定 vec0 表 card_embeddings
```

- 文件名只用小写字母、数字、`-`、`.`；同角色多文件加序号。
- 派生文件按 `<extraction_id>/` 分层，重跑不覆盖旧产物。
- `slug`：正式版为「首作者姓 + 年份」；预印本、专利、数据集分别加 `-preprint`、`-patent`、`-dataset`；重名加序号。无姓时用 DOI 末段或 `paper-<paper_id 前 8 位>`。

---

## 4 提取全文与图表

### 表 `extractions`（提取结果）

| 字段 | 含义 |
|---|---|
| `id` | 提取编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `source_file_id` | 被提取的 PDF｜指向 `files` 中 `role=pdf` 的行 |
| `text_file_id` | 正文 Markdown｜指向 `files` 中 `role=text` 的行；成功时必填 |
| `layout_file_id` | 版式坐标 JSON｜指向 `files` 中 `role=layout` 的行；有坐标时为非空 |
| `assets` | 图片与表格清单 JSON｜`[{"file_id":"...","kind":"figure","page":3}]`，按原文顺序排列 |
| `keywords` | 作者关键词 JSON 数组｜成功时从正文的作者关键词段识别，未找到为 `[]` |
| `status` | 状态：running / ok / failed |
| `at` | 提取开始时间｜写入时刻；每次提取尝试新建一行 |

**作用**：记录每次提取尝试；当前提取结果取同篇 `status='ok'` 且 `text_file_id` 非空、`at` 最新的一行。产物路径一律从 `files` 查。

**调用**：只对当前版本有完整 PDF 的文献提取；提取成功回写 `papers.keywords` 并推进 `papers.stage='extracted'`。提取失败或超时写 `failures(module='extractions', ref_id=paper_id)` 重试。仅元数据、没有 PDF 的文献不提取。

---

## 5 英文卡片、锚点与索引

### 表 `cards`（卡片）

| 字段 | 含义 |
|---|---|
| `card_id` | 卡片编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `source_extraction_id` | 依据的提取｜指向 `extractions` 中 `status='ok'` 的行 |
| `version` | 同篇卡片版本，重写时取该 `paper_id` 已有最大版本 +1 |
| `previous_card_id` | 仅修复生成的新版填写，指向直接上一版 `cards.card_id`；首次成卡或重新提取后为 NULL |
| `repair_json` | 本版作为退回原卡时的修复任务；未退回为 NULL，不属于卡片正文 |
| `tldr` | 英文一句话摘要 |
| `body_json` | 英文正文 JSON（`schema=2`）｜固定五节与段落，见[卡片内容规范](card-content-standard.md) |
| `source_hash` | 生成时依据正文的哈希｜**等于** `source_extraction_id` 对应 `text_file_id` 的 `files.sha256`；`source_extraction_id` 不是当前提取或哈希不一致即卡片过期 |
| `status` | 状态：generating / ok / failed / superseded｜旧版本或被替代的 `ok` 卡改 `superseded`；同一 `paper_id` 同时最多一张 `ok` 卡 |
| `created_at` | 生成时间｜写入时刻 |

**英文主卡片**：读取当前提取结果生成，包含固定五节、`tldr` 和 `domains`；模型在 `citations[]` 中给出 `after` 和证据候选，由系统定位原文并建立锚点；结构校验和锚点建立成功后写 `ok`，并推进 `papers.stage='carded'`。

**语言边界**：`cards` 只存英文，中文是阅读视图，持久化规则见第 9 节。卡片版本不按语言拆分。

**过期与替代**：当前提取或正文哈希不再匹配时，卡片立即失效。新版完成结构校验和定位后，在同一事务将旧 `ok` 卡置 `superseded`，再写新卡 `ok`，取消旧卡未结工单。每版 `card_id` 不变且不复用，正文或锚点修复均产生新版。

**关键词与领域**：`papers.keywords` 来自提取正文的作者关键词，不使用模型补写；`papers.domains` 由英文主卡片按配置命中生成。两者分开存储、分别返回，中文翻译不重新生成。

### 一批错误段如何生成一个新版

一版原卡只接收一批汇总结果。02 在原卡的 `repair_json` 登记和续跑任务，不另建段落表，也不把业务修复放进 `failures`。原卡正文和证据不变。

| 任务内容 | 记录与约束 |
|---|---|
| 身份与额度 | 所在行 `card_id` 是原卡。`root_card_id` 是首次退回的卡；`repair_no` 是链内第 1 或 2 轮。新一轮沿 `previous_card_id` 读取上轮计数，不用版本号推算 |
| 退回清单 | `check_ids` 按正文顺序去重，每段一条当前失败记录。登记后固定；先按原卡查已有任务，重复通知或人工放行部分段落都不另起一轮 |
| 分段进度 | `blocks` 按 `block_id` 保存对应 `check_id`、进度（待修、已修、待人工、保留原段）和已校验格式的暂存结果或原因。每段完成即保存，技术重试只续跑未完成项 |
| 批次结果 | `replaced_block_ids` 只列实际替换段；`new_card_id` 记录成功生成的新版；无需换版或停止时记录 `stop_reason`，不得重开已结束的任务 |

首次登记时原子核对原卡、来源、额度及每段当前失败指针。提交时复查原卡和各段当前裁决，获人工放行的原段不再替换。全部结果齐备后，写新版及其锚点、停用旧卡、取消旧待办和登记批次结果同事务完成。提交后可清除暂存正文，保留进度和结果。若全部保留原段，只重判原卡资格，不生成空版本。

### 表 `anchors`（引用锚点）

| 字段 | 含义 |
|---|---|
| `anchor_id` | 锚点编号｜系统生成 |
| `card_id` | 所属英文主卡片｜指向 `cards` 中的英文卡；中文视图复用这些锚点 |
| `block_id` | 卡片里的段落编号｜指向 `body_json.sections[].blocks[].id` |
| `kind` | 类型：text / number |
| `value` | 数字原文（字符串）｜仅 `kind=number` 时填 |
| `unit` | 单位（字符串）｜仅 `kind=number` 时填 |
| `source_file_id` | 原文文件｜指向 `files` 中 `role=pdf` 的行 |
| `source_page` | 原文页码｜从 `layout.json` 取得 |
| `source_quote` | 当前提取正文中的连续摘录，来自 `evidence[].quote` |
| `source_text` | 02 定位时保存的不可变原文片段，含上述摘录及核对所需的原文上下文 |
| `source_rect` | PDF 坐标矩形 `[x0,y0,x1,y1]`｜无坐标时为 NULL；跳转后有坐标则高亮 |
| `round_no` | 本段校验轮次，初始为 1；技术重试时该段全部锚点同步递增，与内容修复的 `repair_no` 无关 |
| `current_check_id` | 当前已接受校验｜指向 `checks.id`；只有当前轮次的有效结论才会被接受 |
| `state` | 状态：extracted / uncertain / verified / disputed｜未校验为 extracted；存疑待人工为 uncertain；校验/裁决后回写 verified 或 disputed |

**证据归属**：每个非空段至少有一个有效锚点。该段 `citations[].refs` 的并集必须恰好等于本卡本段的锚点集合。一处引用可用多条证据，同一锚点可在段内重复引用。02 保存位置与原文，段落正文只在本版 `body_json` 保留一份。新锚点从 `extracted`、空指针开始；03 按段统一更新状态和指针。中文阅读不另建锚点。

### 表 `card_chunks`（已发布卡片分块）

| 字段 | 含义 |
|---|---|
| `chunk_id` | 分块编号｜系统生成 |
| `card_id` | 所属卡片｜指向 `cards`；一张卡的所有分块在同一发布事务写入 |
| `vector_id` | 该分块引用的可复用向量｜指向 `card_vectors`；同一向量可被多个分块引用 |
| `block_id` | 对应段落｜指向 `cards.body_json` 的 block；段落过长时拆成多块 |
| `anchor_ids` | 本分块所含完整陈述的 `refs` 去重列表，仅指向本版、本段证据；不从旧向量继承 |
| `seq` | 卡片内顺序号｜从 1 开始 |
| `text` | 片段文本｜卡片正文中切出的内容，送入 embedding |
| `tokens` | token 数｜打包上下文时控制长度 |
| `content_hash` | 片段文本哈希｜用于识别文本变化，不能单独作为向量复用依据 |

**作用与规则**：只切分英文 `cards.body_json` 的段落文本，不取 PDF 或译文。每个分块引用一条 `card_vectors`，同一向量可供多张卡片和多个版本复用。只有完整发布的映射才能命中；过期内容先过滤、后回收。

### 表 `card_vectors`（可复用向量）

| 字段 | 含义 |
|---|---|
| `vector_id` | 向量编号｜系统生成 |
| `input_hash` | 实际送入嵌入模型的输入文本哈希｜按模型要求的规范化后的输入计算；与 `card_chunks.content_hash` 区分 |
| `embed_model` | 生成该向量的嵌入模型名称 |
| `embed_version` | 模型版本或权重版本 |
| `embed_dim` | 向量维度｜必须与模型输出和 `card_embeddings` 中的维度一致 |
| `embed_config_hash` | 影响输出的嵌入配置哈希｜含模型要求的提示/前缀、规范化和其他会影响向量的配置 |
| `vec_ref` | 向量存储引用｜指向 `card_embeddings` 的 rowid；一对一 |
| `created_at` | 向量生成时间｜写入时刻 |

**作用与复用**：这是可跨卡片版本复用的向量元数据，不保存 `card_id`、`block_id`、`anchor_id` 等出处。`(input_hash, embed_model, embed_version, embed_dim, embed_config_hash)` 唯一确定一个可复用向量；新版本分块只有在这五项全部一致时才能在 `card_chunks.vector_id` 引用旧 `vector_id`。复用后出处取自新卡的 `card_id`、`block_id` 和锚点，不继承旧卡出处。切分规则变化时必须重新核对分块和实际输入，不能沿用旧块或整篇 `source_hash` 判断。

### 表 `card_embeddings`（向量本体）

位于独立向量库 `vector_root/vectors.sqlite` 的 sqlite-vec `vec0` 虚拟表；只保存向量本体，元数据在 `card_vectors`。

| 字段 | 含义 |
|---|---|
| `rowid` | 向量存储行号｜由 `card_vectors.vec_ref` 引用 |
| `embedding` | 浮点向量本体｜维度与 `embed_dim` 一致；不同模型空间不能比较 |

**发布、复用与回收**：

- 新卡按当前 `cards.body_json` 逐 block 重新切分，并生成实际输入指纹；优先查找已存在的可复用 `card_vectors`，只对缺失或输入/模型/维度/配置发生变化的块调用嵌入模型。`card_vectors`/`card_embeddings` 可先准备好等待引用，但没有 `card_chunks.vector_id` 映射的向量不能命中。
- 全部所需分块与向量就绪后，在单个主库事务中写入该卡全部 `card_chunks`；任一失败或超时都不写入分块，也不发布半张卡。不同 `card_id` 的分块各自发布，不覆盖旧版；新版使用新 `card_id`，旧版置 `superseded`。首次有卡完整发布时，才把该文献的 `papers.stage` 推进到 `indexed`。
- 复用与幂等检查须同时确认映射和 `card_embeddings` 本体存在。巡检或查询发现本体缺失时，关联卡整卡不可用。按复用键合并补算，复用原 `vector_id`，补齐本体并校正 `vec_ref`；不重复插入 `(card_id, seq)`。恢复后逐卡复查资格与完整性。
- 到期先删失效分块映射。确认没有保留映射或在途任务引用，才删向量元数据，主库提交后再删本体。未被引用的准备向量与崩溃遗留的孤儿同样按保留期回收；物理行号不得误指新向量。历史 `chat_log` 快照不依赖这些行。
- 不同 `embed_model`/`embed_version`/`embed_dim`/`embed_config_hash` 属于不同向量空间，查询只使用与当前查询模型完全匹配的记录；模型迁移另行设计。
- 同一 `card_embeddings` 物理表只能存一个向量维度，建表和写入时必须与 `embed_dim` 一致；不同维度不得混写同一 `vec0` 表。模型或维度切换属于另行的迁移/重算方案。

---

## 6 自动校验

### 表 `checks`（段落校验结果）

| 字段 | 含义 |
|---|---|
| `id` | 校验编号，对外交接称 `check_id` |
| `card_id` | 本版英文卡，指向 `cards` |
| `block_id` | 本版 `body_json` 中的段落编号，不能脱离 `card_id` 单独使用 |
| `round_no` | 与该段全部锚点的当前轮次一致；人工裁决沿用触发轮次 |
| `card_text` | 完整英文段落快照，不截取单句 |
| `evidence_json` | 所属节标识和标题、原始 `citations[]`（含 `after → refs`）及按引用顺序去重的 `evidence[]` |
| `verdict` | `pass` 通过、`fail` 判错、`uncertain` 存疑 |
| `reason` | 整段判定理由或人工意见 |
| `issues` | 问题数组：原段片段 `quote`、相关 `anchor_ids`、原因 `reason`；片段重复时用从 0 开始的 `start` 区分。不得虚构锚点 |
| `source` | `llm` 自动判定、`human` 人工裁决、`reuse` 复用通过结论 |
| `review_id` | 仅人工记录必填，指向 `reviews.review_id`，同一工单只追加一次 |
| `reused_from_check_id` | 仅复用记录必填，指向直接上一版同段的有效通过记录 `checks.id` |
| `at` | 写入时间 |

**一次核验，一条结论。** 每条证据包含 `anchor_id`、`source_quote`、`source_text`、文件、页码、可选坐标、类型及适用的数值和单位。03 读取整段与全部证据，一次调用联合判断。取得有效结果后，同事务核对当前版本、来源、锚点集合、轮次和任务有效性，写一条记录并更新本段所有 `current_check_id`。迟到结果丢弃，技术失败不写结论。状态代表整段能否使用，具体错处看 `issues`。

| 结论 | 段内全部锚点 | 汇总时处理 |
|---|---|---|
| `pass` | `verified` | 计入本版通过段 |
| `uncertain` | `uncertain` | 全部段有结果后，按段开单 |
| `fail` | `disputed` | 继续其他段，收齐裁决后汇总失败编号交 02 |

**增量校验。** 仅考虑同一修复链、同一提取来源、相同 `block_id`、未被替换且上一版已通过的段。按首次出现顺序临时归一化锚点编号，比较整段、节信息、引用位置与对应关系及全部证据。仅编号变化可复用；有差异、无法确认或未通过则重新核验。复用时写新版快照和新编号，`source=reuse`、`verdict=pass`、`issues=[]`、`review_id=NULL`，不复制旧工单。沿来源可追溯到原自动或人工结论。

---

## 7 人工复核

### 表 `reviews`（复核工单）

| 字段 | 含义 |
|---|---|
| `review_id` | 工单编号｜系统生成 |
| `card_id` | 送审英文主卡片｜指向 `cards` 中的英文卡 |
| `block_id` | 本卡待复核段；同一版本、同一段同时最多一张未结工单 |
| `check_id` | 触发工单的自动记录 `checks.id`，必须属于同卡同段，裁决后仍指向原记录 |
| `status` | 状态：pending / approved / rejected / cancelled |
| `reviewer` | 复核人｜提交决策时记录调用方传入的名字；pending 时为空 |
| `opened_at` | 开单时间｜写入时刻 |
| `closed_at` | 结单时间｜状态变为 approved / rejected / cancelled 时写入 |
| `comment` | 结论说明｜人工填写 |

**开单**：本轮自动结果齐备后，每个存疑段只开一张 `pending` 工单。自动判错但证据不足以修复或已用完两轮时，也由人工接管。工单展示该段全部证据、引用及问题，不靠单个锚点代表整段。

**裁决**：同事务核对当前有效卡、段内指针和待办状态；关闭工单，记录提交的 `reviewer` 和意见，追加同轮人工 `checks` 并更新整段指针和状态。通过记 `pass`，驳回记 `fail`。每次裁决后重新协调，等全部裁决结束再汇总，不因某一段判错就取消其他段的待办。

**停止**：人工驳回且无法再修复时保留争议，停止整卡处理。整卡终止、卡片被替换、文献换版或撤稿时，取消失效卡剩余待办；已结单或已失效的工单不能再裁决。

---

## 8 项目关联

### 表 `projects`（项目）

| 字段 | 含义 |
|---|---|
| `project_id` | 项目编号｜系统生成 |
| `name` | 项目名｜人工建立，唯一 |
| `note` | 说明｜人工填写 |
| `active` | 1 有效 / 0 已停用｜人工开关；停用项目不参与检索筛选 |
| `created_at` | 建立时间｜写入时刻 |

### 表 `project_papers`（项目↔文献）

| 字段 | 含义 |
|---|---|
| `project_id` | 项目｜指向 `projects` |
| `paper_id` | 文献族根行｜指向 `papers.parent_id IS NULL` 的根行；一个项目对同一文献族只有一行 |
| `active` | 1 有效 / 0 已取消｜取消关联置 0，不删行 |
| `added_at` | 关联时间｜写入时刻 |

**规则**：一篇文献族可属多个项目，同一项目+文献族一行。投递带项目且得到 `paper_id` 后，解析到该族根行再自动建立或恢复关联（`paper_id` 仍以根行存储）；取消时置 `active=0`，重新关联恢复原行。项目过滤按 `project_papers.paper_id` 找到族根，再取该族当前版本展示和检索；新版本入库不需要复制或迁移关联。项目只做关联与检索过滤，不复制卡片正文。

---

## 9 检索、阅读与问答

### 中文译文与引用关系（持久化）

由 `storage/index_repo.py` 按英文 `card_id` 读写，每版最多一份有效中文译文。逻辑内容包括中文 `tldr`、`body_json` 与恢复后的引用关系，复用英文锚点。物理存储结构待定。通过[展示校验](card-content-standard.md#62)后一次保存整版，失败不写部分内容。译文不随索引回收而清理。

写入及返回前核对当前版本和可检索性。过期结果丢弃，失效版本不展示。新版独立翻译，不能按文献编号或正文哈希复用旧版。翻译失败归入 `indexing`，按任务类型与卡号独立重试，不重发索引。

### 表 `chat_log`（问答记录）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `session_id` | 会话编号｜由会话建立时生成 |
| `question` | 提问｜用户输入 |
| `answer_lang` | 请求的回答语言｜`zh`（默认）或 `en`，独立于提问语言和证据语言 |
| `answer` | 回答或提示（无结果、证据不足、证据异常）｜模型调用或引用校验失败时为 NULL |
| `retrieval` | 不可变命中快照 JSON｜含 `filters`、本次查询模型/版本和 `hits[]`；每个 hit 至少 `chunk_id`、`card_id`、`block_id`、`lang`（固定 `en`）、英文 `text`、`content_hash`、`score`、`anchors[]`；锚点快照含 `anchor_id`、`block_id`、`source_file_id`、`source_page`、`source_rect`、`source_quote` |
| `citations` | 答案实际使用的引用 JSON｜`chunk_id`、`card_id`、`anchor_ids`；必须来自本次实际选入模型的 hits；无答案为 `[]` |
| `model` | 生成答案的模型｜无命中未调模型时为 NULL |
| `at` | 时间｜写入时刻 |

**调用**：只记录问答模式下的非空提问，按会话生成或沿用 `session_id`，记录不删除。没有匹配模型空间的已发布向量、没有有效命中或预算内未选入任何证据时，`hits=[]`、`answer` 为固定提示、`model=NULL`、`citations=[]`，仍写 `chat_log`。证据不足或异常时，保留选入的 `hits` 和模型名，记录相应提示及空引用。模型调用或引用校验失败时 `answer=NULL`、`citations=[]`，同步问答失败不进入 `failures`。卡片被替代、分块映射或向量回收不删除 `chat_log` 快照，历史问答仍可查看当时的命中文本、语言和引用。

---

## 10 失败与重试

### 表 `failures`（失败队列）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `module` | 出错模块｜`intake` / `extractions` / `cards` / `checks` / `indexing` |
| `ref_id` | 重试对象｜通常为业务行主键；`indexing` 使用 `update:<card_id>`、`invalidate:<card_id>` 或翻译任务（建议 `translate:<card_id>`），回收用 `gc:<对象类型>:<编号>` |
| `error` | 错误摘要｜异常信息前 2KB |
| `first_seen_at` | 首次失败时间｜首次写入记录 |
| `attempts` | 已尝试次数（含首次）｜首次失败写 1；每次重跑 +1 |
| `next_retry_at` | 下次重跑时间｜自动重试 2 次，第三次失败后置 NULL |
| `resolved_at` | 解决时间｜成功重跑后写入 |

**规则**：后台任务失败或超时写 `failures`。按 `module + ref_id` 合并未解决失败，默认自动重试两次（总尝试 3 次），之后转人工。成功或任务过期时仅关闭本操作的记录，写 `resolved_at`。同步问答、人工复核及 `needs_review` 不进入失败队列。

**重试单元**：`intake` 按投递、`extractions` 按文献。下表区分段落核验与内容修复，`ref_id` 是逻辑标识，不要求是单列外键。

| `module` | `ref_id` | 恢复范围 |
|---|---|---|
| `checks` | `card_id:block_id` | 只重试该版该段的联合校验 |
| `cards` | `card_id` | 首次成卡尝试 |
| `cards` | `repair:card_id:block_id` | 原卡修复任务中未完成的指定段 |
| `cards` | `commit:card_id` | 原卡整批换版提交，不重调已成功的模型 |

重试前核对任务、版本和来源，不能重启已停止的修复或恢复旧卡。索引通知先按范围解析为单卡操作，更新、失效与翻译分别记账，同一卡仍串行。

---

## 附录：索引与唯一约束

| 表 | 索引 / 唯一约束 |
|---|---|
| `intake` | 索引：`project_id`、`doi`、`file_sha256` |
| `papers` | 唯一：`slug`、`doi`、`pmid`、`arxiv_id`；索引：`title_key`、`stage`、`year`、`journal`、`parent_id` |
| `files` | 唯一：`path`；索引：`sha256`、`paper_id`、`extraction_id` |
| `extractions` | 索引：`paper_id`、`status` |
| `cards` | 唯一：`(paper_id, version)`、`previous_card_id`（非空时唯一，每张原卡最多一个直接后继）；部分唯一：`paper_id WHERE status='ok'`；索引：`paper_id`、`status` |
| `anchors` | 索引：`card_id`、`block_id`、`kind`、`state`、`round_no`；外键 `current_check_id` |
| `card_chunks` | 唯一：`(card_id, seq)`；索引：`card_id`、`vector_id`、`(card_id, block_id)` |
| `card_vectors` | 唯一：`(input_hash, embed_model, embed_version, embed_dim, embed_config_hash)`、`vec_ref`；索引：`vec_ref`、`embed_model` |
| `card_embeddings` | `vec0` 虚拟表；主键 `rowid`，由 `card_vectors.vec_ref` 一对一引用 |
| `checks` | 部分唯一：`(card_id, block_id, round_no) WHERE source IN ('llm','reuse')`、`review_id WHERE review_id IS NOT NULL`；索引：`reused_from_check_id` |
| `reviews` | 索引：`card_id`、`status`、`check_id`；部分唯一：`(card_id, block_id) WHERE status='pending'` |
| `projects` | 唯一：`name` |
| `project_papers` | 唯一：`(project_id, paper_id)`；索引：`paper_id` |
| `chat_log` | 索引：`session_id`、`at` |
| `failures` | 索引：`(resolved_at, next_retry_at)`、`(module, ref_id)`；部分唯一：`(module, ref_id) WHERE resolved_at IS NULL` |

判重路径使用索引：`intake.file_sha256` → `files.sha256`，`intake.doi` → `papers.doi`；`metadata_json.pmid` / `arxiv_id` 查 `papers.pmid` / `papers.arxiv_id` 唯一索引，`title_key` 候选查 `papers.title_key` 索引。
