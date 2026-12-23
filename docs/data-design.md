# CLB 数据与记录设计

> 本文档是 CLB 的数据字典正文。业务规则见《产品需求文档》，协议见《接口设计文档》，实现约定见《工程规范》。
>
> 本文只保留字段与数据约束；业务行为见产品需求文档。

> 主键 `paper_id` 贯穿全库。共 **17 张表**。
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
- **边界**：不做文献合并（错判的重复行不建卡、不索引；错判可人工改 `intake.decision`，但不合并行）；不建用户表，`actor`/`reviewer` 记调用方传入的名字，不校验身份；本期不做登录与权限；本期不实现自动获取全文，缺 PDF 时等用户补传；流程事件与日志本期不设计；图表锚点等有图像坐标后再加。

## 总览

| 模块 | 表 | 主键 | 主要外键 | 用途 |
|---|---|---|---|---|
| 1 获取文献 | `intake` | `id` | `project_id` → `projects`；`paper_id` → `papers` | 四种来源的收件流水；未入库的投递也留档；项目可选 |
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

> 仅画主要外键关系；完整约束见各表字段。`papers.parent_id` 为版本族自关联；`failures`、`backups` 没有数据库外键，单独列出。

---

## 1 获取文献

### 表 `intake`（收件流水）

| 字段 | 含义 |
|---|---|
| `id` | 收件编号｜系统生成 |
| `project_id` | 所属项目｜用户投递和订阅投递均可选；提供时必须存在且 `active=1`；订阅带项目时继承 `subscriptions.project_id` |
| `channel` | 途径：`by_doi`（只给 DOI）/ `by_link`（只给链接）/ `by_file`（上传文件）/ `by_subscription`（订阅发现）｜由投递来源决定；用户提交 DOI 与链接共用入口，按输入形式分别记 `by_doi`/`by_link` |
| `actor` | 提交者：用户名 / `admin` / `ai:<sub_id>`｜订阅场景记 `ai:<sub_id>` |
| `input_value` | 投递值，形态随 `channel`：DOI / URL / 文件投递时为上传时的原始文件名（不是服务器路径）/ 订阅条目 ID｜投递方提供 |
| `at` | 收件时间｜写入时刻 |
| `file_sha256` | 文件哈希｜**拿到文件时才计算；命中 `files` 即同一文件** |
| `doi` | 归一化后的 DOI｜**由输入、链接、PDF 元数据、PDF 文本、PDF 内 URL、arXiv 号或 CrossRef 反查取得；确实没有则留空** |
| `doi_status` | `pending`（待查）/ `found`（已拿到）/ `not_found`（查不到）/ `failed`（查询失败）｜`found` 才可用于判重；`not_found` 走无 DOI 流程；`failed` 进 `failures` 重试。DOI 提取率按本列统计 |
| `doi_source` | DOI 从哪来：`from_input` / `from_link` / `from_pdf_metadata` / `from_pdf_text` / `from_pdf_url` / `from_arxiv_id` / `from_crossref`｜解析步骤回写；`from_pdf_url` 表示从 PDF 内识别到的 URL 再解析出 DOI |
| `raw_metadata_crossref` | CrossRef 返回的 `message` 原文（JSON 文本）｜写入前删除 `reference` 数组（参考文献列表，单条可达数 MB），其余不改动；未调用时为空 |
| `raw_metadata_pubmed` | PubMed 返回的 `result.<uid>` 原文（JSON 文本）｜仅 CrossRef 无记录时回退写入，正常流程为空 |
| `metadata_json` | 规范化元数据，固定 8 键 `title`、`kind`、`doi`、`year`、`authors`、`journal`、`pmid`、`arxiv_id`｜由上面两列之一解析而来；无 DOI 时可从 PDF 元数据/正文抽取；`papers` 只读这一列 |
| `metadata_status` | `ok`（校验通过）/ `incomplete`（已取得内容，但必填缺失或格式非法）/ `conflict`（校验结果自相矛盾）/ `failed`（读取或获取失败，未能得到可校验结果）｜`ok` 才允许建 `papers`；必填 `title`、`kind`、`year`，作者缺失仍可按 `title`+`year` 判重 |
| `metadata_conflict` | 校验不通过的证据，如 `{"doi":"期望 x，返回 y"}`｜仅 `conflict` 时填 |
| `decision` | 判重结论：`create_paper`（新作品，建新文献）/ `create_version`（同作品的新版本，建行并设 `parent_id`）/ `attach_file`（同一版本，只补文件）/ `duplicate`（同一版本且文件已在库，丢弃）/ `needs_review`（同名但判不出，留档待人工）/ `incomplete_metadata`（元数据未通过校验，待人工）/ `failed`（执行失败，重试）｜判重步骤回写 |
| `dedup_by` | 命中的判重层：`by_file_hash`（文件哈希相同）/ `by_doi`（DOI 相同）/ `by_pmid`（PMID 相同）/ `by_arxiv_id`（arXiv 编号相同）/ `by_title`（标题族：`title_key`+年份+首作者姓）｜仅命中时填 |
| `paper_id` | 指向 `papers`｜建成新行时回填新行；未建行时回填命中的文献；无命中为 NULL |

**判重顺序**：文件哈希 → DOI → PMID → arXiv 编号 → 标题族；命中即停。

**门禁**：先尽力解析标识（DOI / PMID / arXiv）；`doi_status` 为 `found` 或 `not_found`，且 `metadata_status='ok'`，才做判重。`doi_status='failed'` 不建行，进 `failures` 重试。

**项目关联**：投递带 `project_id` 时，项目须存在且有效；不提供时仍可收件，不自动建立项目关联，之后可人工关联。判重得到 `paper_id` 后（`create_paper`/`create_version`/`duplicate`/`attach_file`），由模块 8 按非空的 `intake.project_id` 自动建立或恢复 `project_papers` 关联；新建关联的 `role` 默认 `to_read`，已存在且有效的关联不覆盖角色，已取消的关联恢复同一行并置 `active=1`。关联唯一约束冲突按已存在处理；关联失败按统一失败处理，不重复建关联。

**PDF 投递预解析（FR-107）**：仅 `channel=by_file` 且上传文件角色为 `pdf` 的投递执行。文件此时只存在于 `incoming_root/<intake_id>/` 暂存区，还没有 `files` 行和 `paper_id`。预解析读取 PDF 信息字典/XMP 元数据、前 `intake.pdf_preparse_pages` 页（默认 2）的文本层；无文本层时由 MinerU 只对这些页做 OCR/文本提取。结果只写 `intake` 的 `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status` 等既有字段，不建新表，不写 `extractions`/`files`/`anchors`，也不建 `papers`。`input_value` 保存原始文件名，暂存路径由 `intake_id` 与服务端生成的安全文件名确定，不通过 API 暴露。

**预解析来源**：PDF 元数据中的 DOI 记 `from_pdf_metadata`；前若干页正文中的 DOI 记 `from_pdf_text`；前若干页 URL 中直接识别或经配置的标识解析适配器得到的 DOI 记 `from_pdf_url`；都取不到时 `doi_status='not_found'` 并走无 DOI 流程。PDF 加密/损坏、OCR 失败或超时属于读取失败，`doi_status`/`metadata_status` 记 `failed`、结论 `failed` 并写 `failures(module='intake', ref_id=intake.id)`；可读但题录缺必填项则记 `incomplete`/`incomplete_metadata`。`failures` 的重试单元是一次投递，从预解析步骤重跑。

**作用**：四个来源（DOI / 链接 / 文件 / 订阅）的唯一入口，统一解析、校验与判重；未入库的也留档。有无 DOI 走同一套流程。DOI 与链接共用用户投递入口，但 `channel` 和 `doi_source` 仍分别记录；文件投递在建文献前按 FR-107 做 PDF 预解析。
**调用**：模块 2 用 `file_sha256`、`doi`/`pmid`/`arxiv_id` 与 `title_key` 判重，用 `metadata_json` 建 `papers`；模块 8 在 `intake.project_id` 非空时按该项目与 `paper_id` 建立或恢复项目关联；模块 11 以 `channel=by_subscription` 写入，带项目时继承订阅的 `project_id`；按 `doi_source` 统计 DOI 提取率，按 `decision` 统计新增/版本数量及新增占比，按 `metadata_status` 统计元数据合格率。

`needs_review` 不是失败、不进 `failures`：人工在 `intake` 上把 `decision` 改为 `create_paper` / `create_version` / `duplicate` / `attach_file` 后，重跑单元仍是一次投递。

**字段写入时序**（同一张 `intake` 的字段按阶段写入/更新，未列字段不在该阶段提前写入）：

| 阶段 | 写入或更新字段 |
|---|---|
| 投递接收 | `id`、`project_id`、`channel`、`actor`、`input_value`、`at`、`doi_status='pending'`；`channel='by_file'` 时另写 `file_sha256` |
| PDF 预解析（仅 `channel='by_file'` 且 `role='pdf'`） | `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status` |
| 标识解析与元数据补全/校验 | 非 PDF 标识解析写 `doi`、`doi_source`、`doi_status`；写 `raw_metadata_crossref`、`raw_metadata_pubmed`、`metadata_json`、`metadata_status`、`metadata_conflict` |
| 判重 | `decision`、`dedup_by`、`paper_id` |

`raw_metadata_*` 按实际调用写，`metadata_conflict` 仅冲突时写；`dedup_by` 仅命中时写，`paper_id` 在无命中或待人工判定时为 NULL。

### 无 DOI 与版本判定

DOI 不是必填。有无 DOI 走同一套判重：标识能解析出来就先比标识，解析不出来再比标题族（`title_key` + 年份 + 首作者姓）。

**版本新旧不存字段**，按同族已有数据推导：`kind=paper` 的一版视为最新，其次比 `year`；同 `kind` 同年判不出，走 `needs_review`。`patent`/`dataset` 不进版本族：同标题且同 `kind` 走 `needs_review`，不同 `kind` 按新作品处理。

| 情况 | 处理 |
|---|---|
| 命中标题族、两侧版本不同 | `create_version`，`parent_id` 指向该作品根行（首次入库的行） |
| 非最新版（如正式版先到、预印本后到） | 建行归档，停在 `archived`，不提取、不建卡 |
| 最新版且同族没有其他版本的 `ok` 卡片 | 正常提取建卡 |
| 最新版且同族已有其他版本的 `ok` 卡片 | 停在 `archived`，开 `reviews(kind=version)`，人工「替换」后再建卡 |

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

---

## 2 识别与去重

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
| `keywords` | 作者关键词 JSON 数组｜来自文章自身，不由 LLM 生成。模块 4 提取成功时从当前提取正文的作者关键词段识别，写入 `extractions.keywords` 并同步回写本字段；保留原文语言、大小写、写法和顺序，只去首尾空白及列表分隔符，去重只去掉完全相同的重复项，不翻译、不改写、不转 kebab-case、不扩充。文章没有作者关键词时为空数组 `[]`，不得用模型补词。以最新成功提取的关键词为准；中文翻译不涉及关键词 |
| `domains` | 研究领域 JSON 数组｜模块 5 写英文主卡片时按 `clb-config.yaml` 的 `domains` 匹配，保存服务端校验后的命中词条，单独存入本字段。中文翻译不重新生成领域。`domains` 为空时由成功的英文主卡片写入，后续成功英文主卡片可补写；非空后不再覆盖 |
| `stage` | 进度：identified（已识别）/ archived（已归档）/ extracted（已提取）/ carded（已建卡）/ checked（已校验）/ reviewed（已复核）/ indexed（已索引）｜由各模块推进，只前进不后退；校验失败或卡片重写时保持原值。`reviewed` 只在该篇有复核工单时写入，无工单可跳过。全库唯一进度来源，失败查 `failures`，撤稿看 `retracted_at` |
| `parent_id` | 同作品根行｜新版本指向该作品首次入库的行（根行），命中行本身是版本时取它的根行；根行为 NULL。版本族查询＝`paper_id = 根 OR parent_id = 根` |
| `retracted_at` | 撤稿时间｜本期不做自动检测，字段预留，由人工置入；不删原行；撤稿后从检索结果和索引中排除 |
| `added_at` | 首次入库时间｜写入时刻 |
| `updated_at` | 最后变更时间｜任何字段变更时刷新 |

**作用**：一篇文献一行，其余模块全部指向它；同作品的多个版本按 `parent_id` 归族。
**调用**：模块 3–9 以 `paper_id` 挂载；模块 10 按 `stage`、`keywords`/`domains` 与项目过滤（关键词过滤同时匹配两者），支持按 `authors` JSON 中的作者姓名、`journal` 和 `year` 做元数据精确检索，卡片再按可索引谓词过滤；模块 4 提取成功后回写 `keywords`，模块 5 生成卡片后回写 `domains`；模块 2 按强标识与 `title_key` 判重并挂 `parent_id`。

**不支持删除**：文献只增不删。撤稿用 `retracted_at` 标记，退出项目只把 `project_papers.active` 置 0，检索时按撤稿与项目关联状态过滤。

**后续扩展：全文获取状态（本期不实现）**

启用全文获取后，`papers` 增加 `fulltext_state`，按文献版本记录当前获取状态，不建获取流水表：

- `unchecked`：尚未自动检查（默认）；`searching`：获取中；`available`：已有完整 PDF；`unavailable`：已检查但无可用开放全文；`failed`：临时失败，存在 `failures` 记录。
- 自动获取只针对 `unchecked` 的当前版本；成功写 `available`，无可用写 `unavailable`，临时失败写 `failed` 并记录 `failures(module='fulltext', ref_id=paper_id)`。无可用不是失败，不自动重试；人工触发由 `unchecked`/`unavailable` 转 `searching`，临时失败的重试走 `failures`。
- 人工上传或已有完整 PDF 置 `available`；获取任务迟到时若已 `available`，不得覆盖。启用时已有完整 PDF 的文献置 `available`，其余置 `unchecked`。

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

**后续扩展：自动获取全文（本期不实现）**

后续版本启用自动获取时，只在 `files` 增加以下最小来源字段，不建获取流水表：

- `source`：`manual_upload`（人工上传）/ `auto_fetch`（系统自动获取）；
- `source_url`：自动获取的来源链接，人工上传为空；
- `source_provider`：来源提供方标识，取 `publisher_oa` / `pmc` / `arxiv` / `other_oa`；Unpaywall 只作为定位方式，不作为提供方。

`stored_at` 同时作为文件落盘/获取时间，不另设时间字段；触发入口不写入文件。自动获取的临时失败沿用 `failures`；无可用开放全文不进入自动重试，等待用户补传，其状态在 `papers.fulltext_state` 记录，不建获取流水表。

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

**自动关联规则**：投递得到 `paper_id` 且 `intake.project_id` 非空时（`create_paper`/`create_version`/`duplicate`/`attach_file`），系统按该项目建立或恢复本行；未带项目时不自动关联。新建行的 `role` 默认 `to_read`；已有 `active=1` 的行保持角色不变，已有 `active=0` 的行恢复为 `active=1` 且保留原角色。同一项目+文献始终一行；自动关联不复制文献或卡片内容。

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
| `cursor` | 上次同步位置｜**本次轮询成功后才推进；失败保持原值以便重放** |
| `last_ok_at` | 最近成功时间｜**轮询成功时写入** |
| `last_error` | 最近错误｜**轮询失败时写入，成功后清空** |
| `created_at` | 建立时间｜写入时刻 |

**作用**：游标是订阅的属性，不单独建表；发现的新文献直接写 `intake`。项目不是订阅的必填项，有项目时沿用其项目上下文。
**调用**：模块 1 收件时把非空的 `project_id` 写入 `intake`；模块 2 判重；得到 `paper_id` 后，只有带项目的订阅才由模块 8 自动关联到该项目。带项目且项目停用时该订阅不再产生新投递，恢复启用后从保留的游标继续；无项目订阅不受项目停用影响。

---

## 12 失败与重试处理

### 表 `failures`（失败队列）

| 字段 | 含义 |
|---|---|
| `id` | 记录编号｜系统生成 |
| `module` | 出错模块｜用标识符而非编号，如 `intake` / `extractions` / `cards` / `checks` / `index_builds`，避免模块顺序调整后历史记录指错 |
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
| intake | `decision IN ('failed','incomplete_metadata')`；`doi_status='failed'`；PDF 预解析超时 | 一次投递 | `needs_review` 不进本表，人工改判后重跑；`doi_status='failed'` 即重查 DOI；文件投递从 PDF 预解析步骤重跑，不重复创建文献 |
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

`reviews` 不重跑：等待不是失败，只看 `status`。同步问答失败不进本表。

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

判重路径必须走索引：`intake.file_sha256` → `files.sha256`，`intake.doi` → `papers.doi`。
