# CLB 数据与记录设计

> 本文档是 CLB 的数据字典正文。业务规则见《[产品需求文档](../01-需求/product-requirements.md)》，协议见《[接口设计文档](interface-design.md)》，实现约定见《[工程规范](../03-工程规范/engineering-standards.md)》。
>
> 本文只保留字段与数据约束；业务行为见产品需求文档。

> 主键 `paper_id` 贯穿全库。共 **17 张表**。
> 字段含义后标 `｜` 的，说明**这个值是怎么算出来或判断出来的**。
> 本文件只写数据与记录；触发、调度、超时阈值等流程细节见《[产品需求文档](../01-需求/product-requirements.md)》第 5 章。

## 通用约定与边界

- **标识**：单列主键由系统生成，用 ULID；关联表（如 `project_papers`）用联合主键。`paper_id` 贯穿全库；其他表只存 `file_id`、`card_id` 等引用，不存路径。
- **派生字段**：字段说明中带 `｜` 的由程序写入，禁止手填。`files` 不设 `origin`：「原件」由 `role` 判定——`pdf`/`supplement`/`dataset`/`code` 是原件（必须备份），`text`/`layout`/`figure`/`table` 是派生（可重建）。
- **时间**：一律存 UTC ISO-8601 文本（如 `2026-12-16T05:00:00Z`），展示按本地时区。
- **空值**：可空列一律 NULL，不存空串；唯一列无值存 NULL。
- **外键**：开启 `PRAGMA foreign_keys=ON`；外键一律 `RESTRICT`，不级联删除；`failures.module`+`ref_id` 是逻辑引用，不建外键。
- **只增不删**：业务行不物理删除。撤稿用 `retracted_at`，取消项目关联用 `project_papers.active=0`，旧卡片用 `superseded`，校验历史保留；仅派生文件可按 `extraction_id` 清理半成品。
- **进度流**：`identified → archived → extracted → carded → checked → [reviewed] → indexed`；`reviewed` 仅在该篇有复核工单时出现。失败看 `failures`，撤稿看 `retracted_at`。`needs_review`、`disputed`、`superseded` 等是分支状态，不是进度。
- **边界**：不做文献合并（错判的重复行不建卡、不索引；错判可人工改 `intake.decision`，但不合并行）；不建用户表，`actor`/`reviewer` 记调用方传入的名字，不校验身份；本期不做登录与权限；流程事件与日志本期不设计；图表锚点等有图像坐标后再加。

## 总览

| 模块 | 表 | 主键 | 主要外键 | 用途 |
|---|---|---|---|---|
| 1 获取文献 | `intake` | `id` | `paper_id` → `papers` | 四种入口的收件流水；未入库的投递也留档 |
| 2 识别与去重 | `papers` | `paper_id` | `parent_id` → `papers` | 一篇文献一行，同作品多版本归族 |
| 3 归档原件 | `files` | `file_id` | `paper_id` → `papers`；`extraction_id` → `extractions` | 原件与派生文件的唯一登记处 |
| 4 提取全文与图表 | `extractions` | `id` | `paper_id`；`source_file_id` / `text_file_id` / `layout_file_id` → `files` | 每次提取尝试；当前结果取最新 `ok` |
| 5 撰写卡片与翻译 | `cards` | `card_id` | `paper_id`；`source_extraction_id` → `extractions` | 四节卡片，中英各一张 |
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

<a id="er-diagram"></a>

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
    projects ||--o{ subscriptions : "project_id"
    extractions |o--o{ files : "extraction_id（派生）"
    extractions ||--o{ cards : "source_extraction_id"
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

> 仅画主要外键关系；完整约束见各表字段。`papers.parent_id` 为版本族自关联；`failures`、`backups` 没有数据库外键，单独列出。

---

## 1 获取文献

<a id="data-intake"></a>

### 表 `intake`（收件流水）

| 字段 | 含义 |
|---|---|
| `id` | 收件编号｜系统生成 |
| `channel` | 途径：`by_doi`（只给 DOI）/ `by_link`（只给链接）/ `by_file`（上传文件）/ `by_subscription`（订阅发现）｜由投递入口决定 |
| `actor` | 提交者：用户名 / `admin` / `ai:<sub_id>`｜订阅场景记 `ai:<sub_id>` |
| `input_value` | 投递值，形态随 `channel`：DOI / URL / 文件绝对路径 / 订阅条目 ID｜投递方提供 |
| `at` | 收件时间｜写入时刻 |
| `file_sha256` | 文件哈希｜**创建 intake 前必须取得并校验原件后计算；本阶段新 intake 必须非空；命中 `files` 即同一文件** |
| `doi` | 归一化后的 DOI｜**由输入、链接、PDF 元数据、PDF 文本、arXiv 号或 CrossRef 反查取得；确实没有则留空** |
| `doi_status` | `pending`（待查）/ `found`（已拿到）/ `not_found`（查不到）/ `failed`（查询失败）｜`found` 才可用于判重；`not_found` 走无 DOI 流程；`failed` 进 `failures` 重试。DOI 提取率按本列统计 |
| `doi_source` | DOI 从哪来：`from_input` / `from_link` / `from_pdf_metadata` / `from_pdf_text` / `from_arxiv_id` / `from_crossref`｜解析步骤回写 |
| `raw_metadata_crossref` | CrossRef 返回的 `message` 原文（JSON 文本）｜写入前删除 `reference` 数组（参考文献列表，单条可达数 MB），其余不改动；未调用时为空 |
| `raw_metadata_pubmed` | PubMed 返回的 `result.<uid>` 原文（JSON 文本）｜仅 CrossRef 无记录时回退写入，正常流程为空 |
| `metadata_json` | 规范化元数据，固定 8 键 `title`、`kind`、`doi`、`year`、`authors`、`journal`、`pmid`、`arxiv_id`｜由上面两列之一解析而来；无 DOI 时可从 PDF 元数据/正文抽取；`papers` 只读这一列 |
| `metadata_status` | `ok`（校验通过）/ `incomplete`（必填缺失或格式非法）/ `conflict`（校验结果自相矛盾）/ `failed`（解析不出必填项）｜`ok` 才允许建 `papers`；必填 `title`、`kind`、`year`，作者缺失仍可按 `title`+`year` 判重 |
| `metadata_conflict` | 校验不通过的证据，如 `{"doi":"期望 x，返回 y"}`｜仅 `conflict` 时填 |
| `decision` | 判重结论：`create_paper`（新作品，建新文献）/ `create_version`（同作品的新版本，建行并设 `parent_id`）/ `attach_file`（同一版本，只补文件；当前文件优先主流程不产生，保留后续/兼容）/ `duplicate`（同一版本且文件已在库，丢弃）/ `needs_review`（同名但判不出，留档待人工）/ `incomplete_metadata`（元数据未通过校验，待人工）/ `failed`（执行失败，重试）｜判重步骤回写 |
| `dedup_by` | 命中的判重层：`by_file_hash`（文件哈希相同）/ `by_doi`（DOI 相同）/ `by_pmid`（PMID 相同）/ `by_arxiv_id`（arXiv 编号相同）/ `by_title`（标题族：`title_key`+年份+首作者姓）｜仅命中时填 |
| `paper_id` | 指向 `papers`｜建成新行时回填新行；未建行时回填命中的文献；无命中为 NULL |

**判重顺序**：文件哈希 → DOI → PMID → arXiv 编号 → 标题族；命中即停。

**门禁**：先尽力解析标识（DOI / PMID / arXiv）；`doi_status` 为 `found` 或 `not_found`，且 `metadata_status='ok'`，才做判重。`doi_status='failed'` 不建行，进 `failures` 重试。

**`kind` 的来源与映射**：`metadata_json.kind` 只取 `paper` / `preprint` / `patent` / `dataset`，按以下优先级确定：

1. 外部元数据类型（CrossRef `type`/`subtype`、DataCite `resourceTypeGeneral` 等）；
2. URL/订阅来源的类型或域名标记（如 arXiv、bioRxiv、medRxiv、专利来源）；
3. PDF 的 XMP/Info 元数据和首页类型线索；
4. 仍无法判断时不猜测，写入 `metadata_status='incomplete'`，不建 `papers`。

| 外部类型 / 线索 | 映射到 `kind` |
|---|---|
| CrossRef `journal-article`、`proceedings-article`、`book-chapter` | `paper` |
| CrossRef `posted-content` 且 `subtype=preprint`，或外部类型 `preprint` | `preprint` |
| `dataset` 或 DataCite `resourceTypeGeneral=Dataset` | `dataset` |
| `patent` 或专利来源元数据 | `patent` |
| 未识别类型 | 不映射，按 `incomplete_metadata` / `needs_review` 处理 |

映射结果写入 `intake.metadata_json.kind`；创建 `papers` 时原样写入 `papers.kind`。外部类型存在但无法映射时不回退猜测为 `paper`。

**文件优先不变量（本阶段）**：`intake` 只在原件已通过文件校验、完成暂存并得到 `file_sha256` 后创建；无文件或不带原件的 DOI/URL/订阅项只在 intake 之前做解析，不写 `intake`、不建 `papers`。`papers` 只能由已有原件的 `intake` 创建，不创建 metadata-only 文献。`attach_file` 保留给后续补文件/兼容分支，当前文件优先主流程不作为正常出口。

**处理顺序**：创建 `intake` 后先读取 PDF 轻量 evidence（XMP/Info/首页文本）并合并可选外部元数据，写 `metadata_json` / `kind`，过元数据门禁后再判重；`decision=create_paper` 或 `create_version` 后才归档并触发完整 MinerU 提取。完整提取失败写 `failures(module=extractions, ref_id=paper_id)`，不回滚已成立的 `papers` 和 `intake` 结论。

**作用**：四种入口（DOI / 链接 / 文件 / 订阅）的唯一入口，统一解析、校验与判重；未入库的也留档。有无 DOI 走同一套流程。
**调用**：模块 2 用 `file_sha256`、`doi`/`pmid`/`arxiv_id` 与 `title_key` 判重，用 `metadata_json` 建 `papers`；模块 11 以 `channel=by_subscription` 写入；按 `doi_source` 统计 DOI 提取率，按 `decision` 统计新增与版本比例，按 `metadata_status` 统计元数据合格率。

`needs_review` 不是失败、不进 `failures`：人工在 `intake` 上把 `decision` 改为 `create_paper` / `create_version` / `duplicate` 后，重跑单元仍是一次投递。

### 无 DOI 与版本判定

DOI 不是必填。有无 DOI 走同一套判重：标识能解析出来就先比标识，解析不出来再比标题族（`title_key` + 年份 + 首作者姓）。

**版本新旧不存字段**，按同族已有数据推导：`kind=paper` 的一版视为最新，其次比 `year`；同 `kind` 同年判不出，走 `needs_review`。`patent`/`dataset` 不进版本族：同标题且同 `kind` 走 `needs_review`，不同 `kind` 按新作品处理。

| 情况 | 处理 |
|---|---|
| 命中标题族、两侧版本不同 | `create_version`，`parent_id` 指向该作品根行（首次入库的行） |
| 非最新版（如正式版先到、预印本后到） | 建行归档，停在 `archived`，不提取、不建卡 |
| 最新版且同族没有其他版本的 `ok` 卡片 | 正常提取建卡 |
| 最新版且同族已有其他版本的 `ok` 卡片 | 停在 `archived`，开 `reviews(kind=version)`，人工「替代」后再建卡 |

**同族卡片规则**：同一文献族只在知识库中展示当前版本的一张知识卡片（页面提供中/英切换）；`cards` 仍按语言各存一行。只有当前版本可以持有 `ok` 卡片，同一版本每种语言至多一张 `ok`；同一版本其他语言的 `ok` 卡片不构成版本冲突。新版本替换通过时，旧版本所有语言卡片置 `superseded`。建卡完成准备写 `ok` 时再查一次同族：已有其他版本的 `ok` 卡片或已出现更新的当前版本，则不写 `ok`，改开版本工单。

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

---

## 2 识别与去重

<a id="data-papers"></a>

### 表 `papers`（文献主表）

| 字段 | 含义 |
|---|---|
| `paper_id` | 文献主键｜系统生成 ULID |
| `slug` | 短名，用于文件名与 URL，唯一；建行后冻结不随 `kind` 修正而变｜格式见模块 3 的「slug 后缀表」 |
| `title` | 标题｜取自 `intake.metadata_json.title` |
| `title_key` | 归一化标题：对 `title` 做 NFKC 规范化（全角转半角、连字符与破折号统一）、转小写、标点替换为空格、合并多余空白｜由 `title` 生成，供 `by_title` 判重用 |
| `kind` | 类型：paper（论文）/ preprint（预印本）/ patent（专利）/ dataset（数据集）｜取自 `intake.metadata_json.kind` |
| `doi` | DOI，唯一｜取自 `intake.metadata_json.doi` |
| `pmid` | PubMed ID，唯一｜取自 `intake.metadata_json.pmid`；无值时存 NULL |
| `arxiv_id` | arXiv 编号，唯一｜取自 `intake.metadata_json.arxiv_id`；无值时存 NULL |
| `journal` | 期刊或会议，可空｜取自 `intake.metadata_json.journal` |
| `year` | 发表年份｜取自 `intake.metadata_json.year` |
| `authors` | 作者 JSON `[{"name":"Harris CR","orcid":"","order":1}]`｜取自 `intake.metadata_json.authors` |
| `tags` | 标签 JSON 数组｜模块 5 写卡片时由模型根据摘要自由生成 3–5 个；同时按 `clb-config.yaml` 的 `domains` 匹配，命中时把配置中的领域词条作为第二类标签加入；两类合并去重，不限制为 `domains` 白名单。`tags` 为空时由成功卡片写入，后续成功卡片可补写；非空后不再覆盖。领域标签条数按实际命中，标签总数可超过 5 |
| `stage` | 进度：identified（已识别）/ archived（已归档）/ extracted（已提取）/ carded（已建卡）/ checked（已校验）/ reviewed（已复核）/ indexed（已索引）｜由各模块推进，只前进不后退；校验失败或卡片重写时保持原值。`reviewed` 只在该篇有复核工单时写入，无工单可跳过。全库唯一进度来源，失败查 `failures`，撤稿看 `retracted_at` |
| `parent_id` | 同作品根行｜新版本指向该作品首次入库的行（根行），命中行本身是版本时取它的根行；根行为 NULL。版本族查询＝`paper_id = 根 OR parent_id = 根` |
| `retracted_at` | 撤稿时间｜MVP 不做自动检测，字段预留，由人工置入；不删原行；撤稿后从检索结果和索引中排除 |
| `added_at` | 首次入库时间｜写入时刻 |
| `updated_at` | 最后变更时间｜任何字段变更时刷新 |

**作用**：一篇文献一行，其余模块全部指向它；同作品的多个版本按 `parent_id` 归族。本阶段 `papers` 只能由已持有原件的 `intake` 创建，不生成 metadata-only 文献。
**调用**：模块 3–9 以 `paper_id` 挂载；模块 10 按 `stage`、`tags` 与项目过滤，卡片再按可索引谓词过滤；模块 5 生成卡片后回写 `tags`；模块 2 按强标识与 `title_key` 判重并挂 `parent_id`。

**不支持删除**：文献只增不删。撤稿用 `retracted_at` 标记，退出项目只把 `project_papers.active` 置 0，检索时按撤稿与项目关联状态过滤。

---

## 3 归档原件

<a id="data-files"></a>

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
- 备份只处理原件；卡片正文存 `cards.body_json`，不落盘；`distilled_root` 本期保留、不生成流程图，均不进本表

**作用**：全库文件唯一登记处，`papers` 与 `extractions` 都只存 `file_id`，不存路径。
**调用**：模块 4 取 `role=pdf` 的行作输入、写入 `role=text`/`layout`/`figure`/`table` 的行；模块 5 按 `paper_id` 取正文与图表；模块 13 按原件角色备份。

### 存储路径规范

```
incoming_root/<intake_id>/                   上传暂存；归档成功后删除，不进 files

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

distilled_root/                             本期保留，不生成流程图；不进 files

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
| 卡片正文存库内 `cards.body_json` | 不落盘；`distilled_root` 本期不使用 |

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

<a id="data-extractions"></a>

### 表 `extractions`（提取结果）

| 字段 | 含义 |
|---|---|
| `id` | 提取编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `source_file_id` | 被提取的文件｜指向 `files` 中 `role=pdf`、`sha256` 非空的行 |
| `engine` | 主引擎：mineru（云端精准解析，MVP 默认）/ pymupdf（文本）/ pdfplumber（表格）/ grobid（结构化）/ ocr（扫描件）｜负责正文抽取，一次提取只记一个 |
| `table_engine` | 表格引擎｜MinerU 内部已处理时为空；本地单独抽取时通常为 pdfplumber；未单独抽取表格时为空 |
| `engine_version` | 引擎版本｜MinerU 写配置的 `model_version`（或响应中的版本）；本地引擎写安装版本 |
| `pages` | 页数｜从 PDF 结构读出，成功时写入 |
| `text_file_id` | 正文 Markdown｜指向 `files` 中 `role=text` 的行；成功时必填，进行中或失败为 NULL |
| `layout_file_id` | 版式坐标 JSON｜指向 `files` 中 `role=layout` 的行，保存每行文字的页码与 PDF 坐标；引擎能输出坐标时成功必填，否则为 NULL |
| `assets` | 图片与表格清单 JSON｜`[{"file_id":"01J...","kind":"figure","page":3,"caption":"..."}]`，`kind` 只取 `figure` 或 `table`，按原文阅读顺序排列；`kind` 必须与对应 `files.role` 一致，两处同一次事务写入 |
| `status` | 状态：running（进行中）/ ok（成功）/ failed（失败）｜开始时写 running，结束后改写 |
| `at` | 提取开始时间｜写入时刻；每次重试或换引擎都新建一行 |

**作用**：记录每一次提取尝试，同篇可保留多行用于比较引擎或版本；当前提取结果取同篇 `status='ok'` 且 `text_file_id` 非空、`at` 最新的一行。产物路径一律从 `files` 查，本表只存 `file_id`。输入只取同族最新版；非最新版、本文献有未结或已驳回的 `reviews(kind=version)` 的，都停在 `archived`，不提取（只有 `approved` 放行）。
**调用**：模块 5 按 `text_file_id`、`layout_file_id`、`assets` 取正文、坐标、图表作卡片素材与锚点依据；模块 9 不直接切正文，只以 `text_file_id` 对应文件的哈希判断卡片是否过期；模块 10 定位到具体页。

---

## 5 撰写卡片与翻译

<a id="data-cards"></a>

### 表 `cards`（卡片）

| 字段 | 含义 |
|---|---|
| `card_id` | 卡片编号｜系统生成 |
| `paper_id` | 所属文献｜指向 `papers` |
| `source_extraction_id` | 依据的提取｜指向 `extractions` 中 `status='ok'` 的行；卡片的正文、锚点与 `source_hash` 都以这次提取为准 |
| `lang` | 语言：en（英文）/ zh（中文）｜生成时指定 |
| `version` | 同语言重写时递增｜同一 `paper_id`+`lang` 已有行则取最大版本 +1，不同语言分别计数 |
| `title` | 卡片标题｜模型产出 |
| `tldr` | 一句话摘要｜模型产出 |
| `body_json` | 卡片正文 JSON｜含分节与段落，每段带 `refs` 锚点引用；存库内，不落盘 |
| `source_hash` | 生成时依据正文的哈希｜对 `source_extraction_id` 对应 `text_file_id` 的文件字节算 SHA-256，与 `files.sha256` 同算法、可直接比较；不一致即卡片过期 |
| `model` | 模型名与版本｜调用时记录 |
| `status` | 状态：generating（生成中）/ ok（成功）/ failed（失败）/ superseded（已被替代）｜开始时写 generating，结束后改写；superseded 不参与检索。同 `paper_id`+`lang` 重写产生新版本时，旧 `ok` 卡改此状态 |
| `created_at` | 生成时间｜写入时刻 |

**多语言**：en 与 zh 各自依据 `source_extraction_id` 生成，互不派生，以同一次提取关联；一种语言重写不影响另一种语言。生成成功即推进 `papers.stage` 到 `carded`（只前进）。

**展示规则**：对外的知识卡片按当前版本的 `paper_id` 显示一张，页面提供 en/zh 切换；旧版本及 `superseded` 卡片不显示。中英语言卡片独立生成、独立重试、独立索引；一种语言失败不影响另一种语言。

`body_json` 结构：

```json
{
  "schema": 1,
  "sections": [
    {"key": "background", "heading": "背景", "blocks": [
      {"id": "b1", "text": "段落正文……", "refs": ["01JANCHOR01"]}
    ]},
    {"key": "methods", "heading": "方法", "blocks": []},
    {"key": "results", "heading": "结果", "blocks": []},
    {"key": "conclusion", "heading": "结论", "blocks": []}
  ]
}
```

<a id="data-anchors"></a>

### 表 `anchors`（引用锚点）

卡片正文里的某一段，指回原文的具体位置。数字与文字共用一张表，靠 `kind` 区分，点击卡片里的文字或数字都能跳转到 PDF 对应页并高亮。

| 字段 | 含义 |
|---|---|
| `anchor_id` | 锚点编号｜系统生成 |
| `card_id` | 所属卡片｜指向 `cards` |
| `block_id` | 卡片里的段落编号｜指向 `body_json` 的 `blocks[].id` |
| `kind` | 类型：text（文字）/ number（数字）｜由被标注内容决定；图表锚点等有图像坐标后再加 |
| `value` | 数值｜仅 `kind=number` 时填，从原文抽取 |
| `unit` | 单位｜仅 `kind=number` 时填 |
| `source_file_id` | 原文文件｜指向 `files` 中 `role=pdf` 的行 |
| `source_page` | 原文页码｜跳转落点，从 `source_extraction_id` 的 `layout.json` 取得 |
| `source_rect` | PDF 坐标矩形 `[x0,y0,x1,y1]`｜跳转后高亮的范围，从 `layout.json` 取；无坐标时为 NULL |
| `quote` | 原文片段｜从 PDF 截取，供人工核对与漂移检测 |
| `state` | 状态：extracted（已抽取）/ verified（已核）/ disputed（存疑）｜模块 6 校验后改写：通过写 verified，不通过写 disputed，未校验保持 extracted |

**作用**：`body_json` 的 `refs` 指向本表，点击段落里的标记即跳到原文并高亮 `source_rect`；本表同时是数字的唯一来源（`kind=number`）。
**调用**：模块 6 取 `kind=number` 的行做数值校验；模块 7 复核时按 `block_id` 跳原文核对；模块 10 返回答案时给出页码与坐标。

> 不必给每句话都建锚点，只给**有出处价值**的建：具体数字、引用性结论、图表说明。
> 一段引用多处原文时写多行锚点，段落的 `refs` 里列出多个 `anchor_id`。

<a id="data-card_chunks"></a>

### 表 `card_chunks`（卡片分块）

把卡片正文切成可检索的片段，文本取自 `cards.body_json` 的段落，不涉及 PDF 原文。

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

**作用**：卡片是检索单位，分块让长卡片能被精确命中并回到具体段落。
**调用**：本表由模块 9 在构建索引时写入，模块 5 只写 `cards` 与 `anchors`；模块 10 检索命中后按 `block_id` 回到卡片段落并高亮；`content_hash` 供模块 9 判断是否需要重建向量。

<a id="data-card_vectors"></a>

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

<a id="data-checks"></a>

### 表 `checks`（校验结果）

| 字段 | 含义 |
|---|---|
| `id` | 校验编号｜系统生成 |
| `anchor_id` | 被校验的锚点｜指向 `anchors`；一次校验一个锚点 |
| `card_text` | 校验时的卡片原文｜从 `body_json` 对应段落截取，存快照；段落可综合多个原文块，判定只针对本锚点对应的陈述 |
| `source_text` | 校验时的 PDF 原文｜按锚点页码与坐标从 `layout.json` 取出，存快照 |
| `model` | 判定用模型｜LLM 校验时记录 |
| `verdict` | 结果：pass（一致）/ fail（不一致）/ uncertain（证据不足）｜模型或规则输出 |
| `source` | 判定来源：llm（模型判定）/ human（人工裁定）｜人工裁决 `uncertain` 时补写一行 `human` |
| `reason` | 判定理由｜写清差在哪，如「卡片写 2.5 nM，原文为 2.3 nM」 |
| `at` | 校验时间｜写入时刻 |

**作用**：用 LLM 对卡片中已建锚点的内容（数字锚点与文字锚点）与对应的 PDF 原文逐条比对；两侧文本各存一份快照，卡片或原文日后改动仍能解释当时的结论。卡片段落可以综合多个原文块，校验只针对当前锚点对应的陈述；段落中属于其他锚点或未建锚点的内容不在本次判定范围内，未建锚点的卡片句子也不在自动校验范围内。
**调用**：`uncertain` 开 `reviews` 工单交模块 7；`fail` 回模块 5 重写；`papers.stage` 推进到 checked 依赖该卡全部锚点通过。

**校验流程**：取该卡片下 `kind=number` 与已建锚点的 `kind=text` 段落 → 逐条取卡片段落、锚点原文片段与 PDF 原文块 → 调 LLM 只核对与锚点对应的陈述 → 写一行 `checks` → 按下表回写锚点状态。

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

<a id="data-reviews"></a>

### 表 `reviews`（复核工单）

| 字段 | 含义 |
|---|---|
| `review_id` | 工单编号｜系统生成 |
| `kind` | 类型：card（卡片复核）/ version（版本替换待决）｜开单时指定 |
| `paper_id` | 所属文献｜指向 `papers`；`kind=version` 时为待决的新版本 |
| `card_id` | 送审卡片｜指向 `cards`；`kind=version` 时为旧版本的 `ok` 卡片，旧版本每张 `ok` 语言卡片各开一行 |
| `check_id` | 触发本工单的校验｜仅 `kind=card` 且由 `uncertain` 转来时填，指向 `checks.id`；其余为空。每个 `uncertain` 锚点开一张工单，同一卡片可能有多张 pending |
| `status` | 状态：pending（待处理）/ in_review（处理中）/ approved（通过）/ rejected（驳回）｜由人工操作改变；可先领取为 `in_review`；没有工单即无需复核 |
| `reviewer` | 复核人｜领取或提交结论时记录调用方传入的名字 |
| `opened_at` | 开单时间｜送审时刻 |
| `closed_at` | 结单时间｜`status` 变为 approved/rejected 时写入 |
| `comment` | 结论说明｜人工填写 |

**作用**：可选分支；没有工单即**无需**复核，不是未复核。两种来源：校验 `uncertain` 转人工、预印本被正式版替代的决策。
**调用**：模块 9 按可索引谓词过滤，未结单的卡片不索引（不要求卡片一定开过工单）；模块 10 结果中显示复核状态；`papers.stage` 只在该篇存在工单且全部结单后推进到 `reviewed`，无工单的篇目跳过本阶段。

**校验不确定转人工**（`kind=card`）：

```
checks.verdict = uncertain
  → 开 reviews(kind=card, check_id=该条 checks, card_id=卡片, status=pending)
  → 人工看 checks 里的 card_text 与 source_text 两个快照裁决
      approved → 该锚点改 verified，卡片可继续推进
      rejected → 该锚点保持 disputed，回模块 5 重写
```

人看到的是 `checks` 里已存的两个快照，不重新取文本，避免卡片又改过导致对不上。`fail` 不走工单，直接回模块 5 重写。

**版本替换流程**（`kind=version`）：

```
预印本已建卡（status=ok）
  → 正式版入库，判为 create_version，parent_id 指向该作品根行（此处即预印本行）
  → 对旧版本每张 ok 语言卡片各开一张 reviews(kind=version, paper_id=正式版, card_id=旧卡, status=pending)
  → 人工决定：
      替代    → 关闭该组工单，旧版本全部 ok 语言卡片 status=superseded，正式版继续提取/建卡
      不替代  → 关闭该组工单，正式版只做书目记录不建卡，不提取；理由写 comment
```

同一新版本 `paper_id` 下未结的 `kind=version` 工单为一组，由一次人工决定同时处理；工单待决期间新版本不提取，旧版本卡片按未结工单规则不可索引。

正式版先到、预印本后到时不需要人工：预印本判为非最新版，停在 `archived`，不建卡。

---

## 8 项目关联

<a id="data-projects"></a>

### 表 `projects`（项目）

| 字段 | 含义 |
|---|---|
| `project_id` | 项目编号｜系统生成 |
| `name` | 项目名｜人工建立 |
| `note` | 说明｜人工填写 |
| `active` | 1 有效 / 0 已停用｜人工开关；停用项目不参与检索筛选 |
| `created_at` | 建立时间｜写入时刻 |

<a id="data-project_papers"></a>

### 表 `project_papers`（项目↔文献）

| 字段 | 含义 |
|---|---|
| `project_id` | 项目｜指向 `projects` |
| `paper_id` | 文献｜指向 `papers` |
| `role` | 角色：core（核心）/ reference（参考）/ to_read（待读）｜人工设定 |
| `active` | 1 有效 / 0 已取消｜**取消关联时置 0，不删行，保住历史** |
| `added_at` | 关联时间｜写入时刻 |

**作用**：一篇可属多个项目，关系必须独立成表。
**调用**：模块 10 按项目过滤检索；模块 11 订阅绑定 `project_id`；卡片可带项目上下文。

---

## 9 建立检索索引

<a id="data-index_builds"></a>

### 表 `index_builds`（构建记录）

| 字段 | 含义 |
|---|---|
| `id` | 构建编号｜系统生成 |
| `target` | 构建对象｜MVP 固定 `cards`，只做卡片向量化 |
| `is_current` | 是否当前构建：1/0｜同一 target 至多一行 1；成功构建自动成为当前，人工可指定任一成功旧构建替代；查询固定按它取当前索引 |
| `scope` | 范围：full（全量）/ incremental（增量）/ paper（单篇）｜由触发方式决定；`incremental` 与 `paper` 只重算变化项，但产出的 `collection` 仍是完整快照（其余向量从当前构建复制） |
| `collection` | 向量集合名｜向量库中的 vec0 表名；每次构建用独立命名空间，换模型不覆盖旧集合 |
| `embed_model` | 模型名称｜构建时记录，如 `BAAI/bge-m3` |
| `embed_version` | 模型版本或权重版本｜构建时记录 |
| `embedding_dim` | 向量维度｜由模型输出确定 |
| `config_hash` | 配置哈希｜对切块参数、文本拼接方式、归一化等计算；相同才可复用旧向量 |
| `started_at` | 开始时间｜写入时刻 |
| `finished_at` | 结束时间｜成功结束才写；运行中或失败时为空 |
| `docs` | 写入条数｜本次实际写入的向量条数 |
| `ok` | 成功与否：1 成功 / 0 失败｜运行中为 NULL；失败记录保留，不切换当前 |
| `note` | 失败阶段或备注｜失败时记「读取分块 / 向量化 / 写入」中的哪一个 |

**作用**：只管索引的版本与重建，不产出内容。记录每次构建的模型配置与结果；模型名、维度、集合名只记在本表，`card_vectors` 不重复。
**调用**：只为满足可索引谓词的卡片建向量；模块 10 按 `is_current=1` 的当前构建选择集合；`card_vectors.index_build_id` 指向本表；是否需要重建按可索引谓词、卡片来源哈希和分块内容哈希变化判断。

**当前索引**：取 `target='cards'` 且 `is_current=1` 的唯一一行；查询/问答固定使用当前构建，并在 `chat_log.index_build_id` 记录所用构建。

- 新构建成功时自动成为当前，原当前改为 0；人工可把任一成功（`ok=1`、`finished_at` 非空）的旧构建设为当前，实现回退。
- 失败或未完成的构建不能设为当前；切换当前不重算向量。
- 换模型或 `config_hash` 变化时新建一行与一个新 `collection`，旧向量和旧记录保留，新构建须用 `full`，成功后才能切换。

**构建规则**：

- 每个 `collection` 都是完整快照，不能只含本次重算的向量；新集合写完前，旧构建仍是当前构建。
- `full`：全部重算。
- `incremental` / `paper`：先复制当前构建中仍有效的向量，只重算新增或变动的分块。
- `embed_model` 或 `config_hash` 变化只能用 `full`。
- 同一 target 同一时刻只允许一个运行中构建。

**可索引谓词**：一张卡片进入索引须同时满足 1–6：

1. `cards.status='ok'`
2. 该卡不存在 `anchors.state <> 'verified'` 的锚点（完全不建锚点不算不通过）
3. 该卡不存在 `reviews.status IN ('pending','in_review')` 的工单
4. `cards.source_hash` 等于该卡所用 `text` 文件的当前 `files.sha256`（未过期）
5. 卡片所属版本是同族当前版本
6. 卡片所属文献未撤稿（`retracted_at IS NULL`）

复核是可选分支：**没有工单的卡片满足 1、2、4、5、6 即可索引**；有工单的卡片结单后索引。`approved` 只是有工单时的放行路径，不是索引前提。当前版本由版本规则在上层判定，不存字段。

```sql
SELECT c.card_id
FROM cards c
JOIN papers p      ON p.paper_id = c.paper_id
JOIN extractions e ON e.id = c.source_extraction_id
JOIN files f       ON f.file_id = e.text_file_id
WHERE c.status = 'ok'
  AND p.retracted_at IS NULL
  AND f.sha256 = c.source_hash
  AND NOT EXISTS (SELECT 1 FROM anchors a
                  WHERE a.card_id = c.card_id AND a.state <> 'verified')
  AND NOT EXISTS (SELECT 1 FROM reviews r
                  WHERE r.card_id = c.card_id AND r.status IN ('pending','in_review'));
```

> 上面的 SQL 展开可索引字段条件；第 5 条“当前版本”由版本对应关系在上层查询/写入时保证。

`checked` 由模块 6 在全部锚点 verified 时写入；`reviewed` 只在存在工单时写入；`indexed` 由本模块在至少一张卡写入构建后写入。`stage` 不回退，也不等于检索开关。

---

## 10 检索、阅读与问答

<a id="data-chat_log"></a>

### 表 `chat_log`（问答记录）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `session_id` | 会话编号｜由会话建立时生成 |
| `question` | 提问｜用户输入 |
| `answer` | 回答｜模型产出；模型调用或引用校验失败时为 NULL；无命中时不调用模型，写固定提示 |
| `retrieval` | 命中结果 JSON｜`{"filters":{"project_id":"...","tags":["..."],"stage":"..."},"hits":[{"chunk_id":"...","card_id":"...","score":0.87}]}`；过滤条件与命中一并存快照 |
| `index_build_id` | 本次使用的索引｜指向 `index_builds.id`；换模型后可回溯当时用的哪套向量 |
| `model` | 生成答案的模型｜调用时记录；无命中未调用模型时为 NULL |
| `at` | 时间｜写入时刻 |

**作用**：带上检索快照，才能解释答案从哪来。
**调用**：回放、质量抽查、按命中率统计。

无命中时 `retrieval.hits=[]`、`answer` 为固定提示、`model=NULL`，仍记录 `chat_log`；模型调用或引用校验失败时 `answer=NULL`，同步问答失败不进入 `failures`，由用户重新提问，不自动重跑。

检索范围：只取满足模块 9「可索引谓词」的卡片，命中后按谓词二次过滤，索引滞后时不会返回已失效的卡片；再按项目、`tags`、`stage` 过滤。

---

## 11 订阅与增量发现

<a id="data-subscriptions"></a>

### 表 `subscriptions`（订阅源）

| 字段 | 含义 |
|---|---|
| `sub_id` | 订阅编号｜系统生成 |
| `kind` | 类型：author（作者）/ topic（主题）/ journal（期刊）｜人工配置 |
| `value` | 订阅值（作者名、主题词或刊名）｜人工填写 |
| `project_id` | 关联项目｜人工绑定，指向 `projects` |
| `active` | 是否启用｜人工开关 |
| `cursor` | 上次同步位置｜**本次轮询成功后才推进；失败保持原值以便重放** |
| `last_ok_at` | 最近成功时间｜**轮询成功时写入** |
| `last_error` | 最近错误｜**轮询失败时写入，成功后清空** |
| `created_at` | 建立时间｜写入时刻 |

**作用**：游标是订阅的属性，不单独建表；发现的新文献直接写 `intake`。
**调用**：模块 1 收件；模块 2 判重。

---

## 12 失败与重试处理

<a id="data-failures"></a>

### 表 `failures`（失败队列）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `module` | 出错模块｜用标识符而非编号，如 `intake` / `extractions` / `cards` / `checks` / `index_builds`，避免模块顺序调整后历史记录指错 |
| `ref_id` | 重跑对象编号｜按 `module` 取对应主键：`intake` 用 `intake.id`，`extractions` 用 `paper_id`（重跑单元为一篇），`cards` 用 `card_id`，`checks` 用 `anchor_id`，`index_builds` 用 `build.id` |
| `error` | 错误类别与前 2KB 摘要｜异常信息 |
| `first_seen_at` | 首次失败时间｜首次写入时记录，后续重跑不改 |
| `attempts` | 已尝试次数（含首次）｜首次失败写 1；每次重跑开始时 +1；达到 3 次且未解决即待人工；人工重试继续累计 |
| `next_retry_at` | 下次重跑时间｜自动失败后按退避计算：第 1 次失败 30 秒、第 2 次失败 2 分钟；第 3 次失败后置 NULL；人工重试置为当前时间 |
| `resolved_at` | 解决时间｜重跑成功后写入；为空表示未解决 |

**作用**：统一的重跑、巡检与转人工调度表。
**调用**：调度器扫 `next_retry_at` 重跑；巡检把卡住的步骤写入本表；报表取 `attempts>=3` 且 `resolved_at` 为空。

**统一规则**：所有后台处理模块自动重试上限 **3** 次总尝试；`attempts>=3` 且 `resolved_at` 为空＝待人工。人工可随时重试未解决项，继续累计 `attempts`，成功后写 `resolved_at`，失败后不再自动排期。一次重跑从最早未完成的步骤开始，已完成的步骤不重做。`reviews` 不重跑；同步问答失败不进本表。

**各模块重跑约定**：

| 模块 | 判据 | 重跑单元 | 特例 |
|---|---|---|---|
| intake | `decision IN ('failed','incomplete_metadata')`；`doi_status='failed'` | 一次投递 | `needs_review` 不进本表，人工改判后重跑；`doi_status='failed'` 即重查 DOI |
| papers | `intake.decision` | 一篇 | 唯一冲突按命中处理，不重复建行 |
| files | `sha256` 为空 | 一个文件 | 先删半成品 |
| extractions | `status='failed'` 或 `running` 超时 | 一篇 | 超限转 OCR 或人工 |
| cards | `status='failed'` 或 `generating` 超时 | 一张卡片（一种语言） | 重跑前比 `source_hash`，未变且已有 `ok` 则复用；旧 `ok` 卡转 `superseded` |
| checks | `verdict='fail'` 且已重写卡片 | 一个锚点 | 超限留 `disputed` 等人工 |
| project_papers | 联合主键冲突 | 一条关联 | 已存在即视为成功 |
| index_builds | `ok=false`，或运行中超过阈值 | 整批 | 本次 `collection` 作废，重跑用新构建 |
| chat_log | 同步问答 `answer` 为 NULL | 用户重新提问 | 不进本表，不自动重跑 |
| subscriptions | `last_error` 非空或 `cursor` 未推进 | 一个源 | 重放同一区间 |
| backups | `ok=false` | 一个目标 | 失败记录保留，不覆盖上次成功 |

`reviews` 不重跑：等待不是失败，只看 `status`。

**断点恢复约定**：

- **先落库再推进**：每一步先写完本模块的数据行，再推进下一步；重跑先查已有产物（`intake.paper_id` 已回填、`files.sha256` 非空、`extractions.text_file_id` 非空、`cards.status='ok'`），有就复用；唯一约束冲突按命中处理。
- **进行中有超时**：`extractions.status='running'`、`cards.status='generating'`、`index_builds.finished_at` 为空且超过阈值，由巡检判失败（`extractions`/`cards` 置 `failed`，`index_builds` 写 `ok=0` 并记 `note`）并写入本表；阈值与扫描周期见《[产品需求文档](../01-需求/product-requirements.md)》第 5 章和《[工程规范](../03-工程规范/engineering-standards.md)》。
- **落地前复查**：慢任务结束时若本行已被判失败或被新尝试替代，丢弃产物，不覆盖新结果。
- **卡住补扫**：按状态找“应继续但没有在跑”的投递与篇——`intake` 已判 `create_paper`/`create_version` 但 `paper_id` 为空；`archived` 有 PDF 且无 `running`/`ok` 的提取；`extracted` 无 `generating`/`ok` 的卡片；`carded` 有锚点但无 `checks`。只扫同族最新版，被版本规则或版本工单挡住的篇不算卡住；仅元数据、无 PDF 的文献不算卡住；提取重跑后正文哈希变化的旧卡（`source_hash` 失配）排队重写。已有未解决失败记录的同一任务由失败队列处理，补扫、索引协调和订阅调度不得重复发起。

---

## 13 备份与恢复

<a id="data-backups"></a>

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
| `intake` | `doi`、`file_sha256` |
| `papers` | 唯一：`slug`、`doi`、`pmid`、`arxiv_id`；索引：`title_key`、`stage`、`year`、`parent_id` |
| `files` | 唯一：`path`；索引：`sha256`、`paper_id`、`extraction_id` |
| `extractions` | 索引：`paper_id`、`status` |
| `cards` | 唯一：`(paper_id, lang, version)`；索引：`paper_id`、`status` |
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

判重路径必须走索引：`intake.file_sha256` → `files.sha256`，`intake.doi` → `papers.doi`。
