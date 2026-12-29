# CLB 产品需求文档

> 本文定义第一版 CLB 要做什么、规则和验收重点；字段与数据约束见《CLB 数据与记录设计》，流程图见 `流程梳理/01~04` 的流程框架。
>
> 第一版只保留“可核验知识卡片”的主链：PDF 投递 → 提取 → 英文主卡片和中文译本 → 自动校验与人工复核 → 当前索引 → 检索、问答和阅读。

## 1 文档说明

### 1.1 目的与读者

- 开发：按本文实现第一版的业务流程和页面行为。
- 测试：按验收重点和端到端场景验证。
- 评审：通过第 2 章了解目标与范围。

### 1.2 术语

| 术语 | 含义 |
|---|---|
| 文献 | 一篇作品的一个版本，`papers` 一行 |
| 文献族 | 同一作品的所有版本；根行为首次入库行，版本通过 `parent_id` 关联 |
| 当前版本 | 同一文献族中正式版（`kind='paper'`）优先于预印本（`kind='preprint'`），同优先级取最新入库；旧版本不展示、不索引 |
| 知识卡片 | 产品层展示单位：当前版本的一张卡片，带中/英切换 |
| 英文主卡片 | `cards.lang='en'` 的行，由 LLM 读取提取内容生成，持有锚点、校验和复核关系 |
| 中文译本 | `cards.lang='zh'` 的行，由英文主卡片翻译，不单独读 PDF、不建锚点、不单独校验 |
| 锚点 | 卡片段落与原文 PDF 页码/坐标之间的引用 |
| 校验 | 用 LLM 对锚点陈述与原文进行自动核对，写 `checks` |
| 复核 | 对校验存疑项的人工工单，写 `reviews` |
| 当前索引 | 唯一 `status='active'` 的 `index_builds` 构建及其 `card_chunks` + `card_vectors`，不保留可查询的历史快照 |
| 投递 | 上传 PDF 后进入 `intake` 的一次收件 |

## 2 产品概述

### 2.1 产品定位

CLB 是一个以**可核验的知识卡片**为中心的中央文献库。它把 PDF 提炼成固定结构的英文主卡片，再由英文翻译中文译本；卡片中的数字和可引用结论通过锚点回到 PDF 原文；检索单位是卡片段落，不是把全文切块后直接问答。

### 2.2 目标

1. 接收 PDF，经过元数据门禁和判重得到一篇文献。
2. 提取全文，生成固定五节的英文主卡片；在有可用提取文本时生成中文译本。
3. 为重要数字和引用性结论建立锚点，能跳到 PDF 对应页。
4. 用 LLM 自动校验锚点；存疑项交人工复核；失败或驳回时局部修复并整卡复校。
5. 维护一份可重建的当前向量索引，提供带出处的检索和问答。
6. 每篇文献对外只展示当前版本的一张卡片，中英文在同一张卡内切换。

### 2.3 本期范围

- 投递入口只有 PDF 上传：`POST /api/v1/intakes`（逻辑命名）。
- 主链：投递 → 判重和归档 → 提取 → 英文主卡片/中文译本 → 自动校验/人工复核 → 建索引 → 检索、问答、阅读。
- 项目可选：带项目投递时，判重得到 `paper_id` 后按文献族根行自动建立或恢复项目关联；也支持后续人工关联。
- 只维护一份当前索引；索引以完整构建切换，每次索引更新全量重建，可重建。

### 2.4 本期不做

- 登录、账号、权限和个人设置。
- 文献行合并；错判时只人工改判，不合并已有行。
- 通用流程事件日志和统计报表页面。
- 自动撤稿检测；撤稿只由人工标记。
- 图表/图片的坐标锚点；第一期锚点只支持文字和数字。
- 对 PDF 全文做检索；检索只针对卡片分块。
- DOI / 链接 / 订阅自动获取 PDF。
- 订阅轮询和自动收件。
- 应用层备份与恢复；第一版由部署环境负责数据库和原件备份。
- 版本替换人工复核；第一版按“正式版优先于预印本成为当前版本，旧版本卡片置 `superseded`”处理。
- 应用内元数据人工编辑和统计报表。

### 2.5 成功标准

- 任意文献从投递到可检索的每个阶段都能查到产物与状态。
- 卡片中的具体数字和引用性结论能通过锚点回到原文页，有坐标时高亮。
- 同族只展示当前版本的一张卡；中文译本与英文保持相同的节、`block_id`、引用和锚点。
- 英文主卡片和中文译本都能被检索；中文查询可以命中中文卡片分块。
- 检索和问答带出处；回答的引用必须来自本次有效命中。
- 索引每次从头完整重建，不破坏卡片正文、锚点和校验历史。
- 失败可见并进入失败队列；成功重试后能继续主链。
- 带项目投递不丢失项目上下文；项目只做关联与检索过滤，不复制卡片正文。

## 3 业务对象、状态与全局规则

### 3.1 核心对象与主链

```text
PDF 投递 → intake → 判重/decision → papers + files → extractions
  → cards + anchors（英文主卡片，中文译本）→ checks
  → reviews（可选）→ card_chunks + card_vectors → 检索 / 问答 / 阅读
```

- 一篇作品可以有多个版本，`papers` 一行对应一个版本；其余表用 `paper_id`、`card_id`、`file_id` 等引用关联。
- 项目只做关联和检索过滤；同一文献在不同项目中共享同一张知识卡片。
- 投递时的文件校验、暂存和 `file_sha256` 计算在写库前同步完成；通过后才创建 `intake`。

### 3.2 文献进度

`papers.stage` 是**历史最高里程碑**，只前进、不后退；它不表示当前卡此刻的校验或索引状态，不用于补扫条件，也不代替检索资格。重写、换版或撤稿后 `stage` 可以保留旧的高位，当前实际状态由当前有效英文卡、锚点、未结工单和 active 索引构建重新推导；补扫和 `reconcile_card()` 只按这些当前对象判断。

| 历史最高阶段 | 曾达到该里程碑的条件 |
|---|---|
| `identified` | 文献行已创建 |
| `archived` | 至少一个 PDF 原件已落盘 |
| `extracted` | 存在成功的提取结果和正文文件 |
| `carded` | 当前版本的英文主卡片 `ok` |
| `checked` | 英文主卡片全部锚点 `verified`；存量零锚点沿用通过口径，拦截建议待评审 |
| `indexed` | 至少一张有效语言卡片写入 active 索引构建 |

### 3.3 判重与版本

- `decision` 取值为：`create_paper`、`create_version`、`duplicate`、`needs_review`；元数据门禁完成前为空。
- 判重顺序：
  1. `file_sha256` 相同 → `duplicate`，复用已有 `paper_id`。
  2. DOI、PMID、arXiv_id 任一规范值命中 → `duplicate`。
  3. 标注了显式版本关系且目标文献已入库 → `create_version`，新版本通过 `parent_id` 归入同一文献族。
  4. 无强标识，但标题、第一作者姓、年份高度一致 → `needs_review`，交人工确认。
  5. 以上都未命中 → `create_paper`。
- `kind` 不参与判重；不能凭 `kind`、年份或标题相似度自动建版本。
- `attach_file` 不是 `decision`：同一文献缺 PDF 时仍判 `duplicate`，随后补挂文件。
- 第一版不做版本替换人工复核：正式版（`kind='paper'`）优先于预印本（`kind='preprint'`）成为当前版本，同优先级取最新入库；旧版本卡片及中文译本置 `superseded`，不再展示和索引。

### 3.4 检索索引资格

英文主卡片进入索引必须同时满足：

1. `cards.status='ok'`；
2. 该卡片不存在 `anchors.state <> 'verified'` 的锚点（存量零锚点沿用通过口径，拦截建议待评审）；
3. 该卡片不存在 `status='pending'` 的复核工单；
4. `cards.source_extraction_id` 等于该篇当前提取（最新 `ok` 且正文非空），且 `cards.source_hash` 等于该提取 `text_file_id` 对应 `files.sha256`；不能用 PDF 的哈希代替正文哈希；
5. 是当前版本的卡片；
6. 所属文献未撤稿（`retracted_at IS NULL`）。

中文译本还须自身 `status='ok'`、`source_hash` 一致，且 `source_card_id` 指向同篇、同提取的当前有效英文卡。`papers.stage` 只是进度，不代替索引资格；检索命中后仍做二次资格校验。

### 3.5 全局规则

- **操作者**：不做登录和权限控制；`actor`、`reviewer` 只记录调用方传入的名字。
- **只增不删**：业务行不物理删除；撤稿用 `retracted_at`，取消项目关联用 `active=0`，旧版本卡片用 `superseded`；仅失败的派生文件可按 `extraction_id` 清理。
- **产物权威**：卡片正文、锚点和校验历史是权威；向量是可删除、可重建的投影。
- **进度含义**：`papers.stage` 只记录历史最高里程碑；当前状态由当前有效对象推导，检索资格不使用 `stage` 代替。
- **项目不复制内容**：卡片正文不写项目上下文；项目只作为关联与检索过滤条件。
- **无事件日志**：第一版不建通用业务事件日志；失败、校验、问答保留各自的业务记录。

## 4 功能需求

### 4.1 收件与入库

#### FR-101 投递入口

- **规则**：唯一直接写入口是 `POST /api/v1/intakes`（逻辑命名），上传 PDF、提交者和可选 `project_id`。服务端先同步完成文件类型、大小、`%PDF-` 魔数、文件名、临时暂存和 `file_sha256` 校验；全部通过才创建 `intake` 并入队，失败直接拒绝且不写库。
- **边界**：未提供 `project_id` 允许入库，不自动关联项目；提供时必须指向有效项目。`input_value` 记录原始文件名，不信任客户端路径；`channel` 第一版只写 `by_file`。

#### FR-102 DOI 解析

- **规则**：创建 `intake` 后，从 PDF 元数据、首页文本或首页 URL 尽力提取 DOI、PMID、arXiv 等强标识；没有 DOI 不拦截收件，继续走无 DOI 路径。`doi_status` 写 `pending` / `found` / `not_found` / `failed`。
- **边界**：外部元数据补全可选，默认离线，不访问任意用户网页；解析或外部查询失败写 `failures(module='intake')`，不写 `decision`。

#### FR-103 元数据获取与校验

- **规则**：把解析结果写成固定 8 键的 `metadata_json`（`title`、`kind`、`doi`、`year`、`authors`、`journal`、`pmid`、`arxiv_id`），写 `metadata_status`、`doi_status`、`doi_source`。
- **门禁**：只有 `title`、`kind`、`year` 三项齐备且 `metadata_status='ok'` 时，才允许进入判重并创建文献；缺失为 `incomplete`，证据冲突为 `conflict`（写入 `metadata_conflict`），读取失败为 `failed`；非 `ok` 都保持 `decision` 为空并写 `failures(module='intake')`。
- **版本关系**：只记录元数据中明确声明的版本关系，不从 `kind`、年份或标题推断。

#### FR-104 判重

- **规则**：元数据门禁通过后，按 3.3 的顺序判重；强标识或显式版本关系命中即停，无强标识且标题/第一作者姓/年份高度一致时只产生 `needs_review`。
- **动作**：`duplicate` 复用已有 `paper_id`；已有 PDF 不重复落盘，缺 PDF 时补挂本次文件。`create_version` 写入新版本并挂到同族根行；`create_paper` 新建文献；`needs_review` 保留 `intake` 等待人工确认。若命中的是已 `superseded` 的历史版本，只记录 `duplicate` 和 `paper_id`，不向旧版本补挂 PDF；目标为当前版本且缺 PDF 时才补挂。
- **项目**：得到 `paper_id` 且 `intake.project_id` 非空时，解析到该文献族根行，再按 `(project_id, root_paper_id)` 建立或恢复项目关联；新版本入库不复制关联，也不另建指向版本行的行。未带项目不自动关联。

#### FR-105 版本归族

- **规则**：`create_version` 仅由显式版本关系命中且目标文献已在库时产生；新版本以 `parent_id` 指向同族根行，根行为 NULL。
- **当前版本**：同一文献族中正式版（`kind='paper'`）优先于预印本（`kind='preprint'`），同优先级取最新入库；正式版入库后成为当前版本，旧版本不提取、不建卡，旧版本已有卡片置 `superseded`，其未结复核工单置 `cancelled`。新版本切换不迁移或复制 `project_papers`，项目过滤通过族根解析到当前版本。不按年份或标题相似度自动判断新旧。

#### FR-106 人工改判

- **规则**：`needs_review` 改判为 `create_paper`、`create_version` 或 `duplicate` 后，重跑本次投递的判重和落库步骤，不重复创建行。改判 `duplicate` 时必须指定目标文献；目标缺 PDF 时补挂。
- **边界**：`needs_review` 不是失败，不进入 `failures`；不能绕过元数据门禁；不合并文献行，不提供元数据人工编辑。

#### FR-107 PDF 投递预解析

- **规则**：创建 `intake` 后，读取 PDF 元数据和前几页文本（无文本层时可由 MinerU 对有限页做 OCR），提取题录线索与标识，推进到元数据门禁。读取失败或超时写 `failures(module='intake')`，`decision` 保持为空。
- **边界**：预解析只读少量证据，不写 `extractions`、派生文件、`anchors` 或 `papers`，不推进 `papers.stage`；完整提取在文献建立后另做。

### 4.2 归档与提取

#### FR-201 文献主档与标识

- **规则**：每篇文献一个 `paper_id`，保存标题、类型、DOI/PMID/arXiv、作者、年份、期刊、`stage`、`parent_id`、`retracted_at` 等字段；`slug` 建行后冻结。文献只增不删；无 PDF 的文献不进入提取和卡片生成。

#### FR-202 原件与派生文件归档

- **规则**：`files` 统一登记原件 PDF 和派生文件（`text`、`layout`、`figure`、`table`）。派生文件必须带 `extraction_id`；文件完整写入后才写 `sha256` 和 `bytes`；不覆盖旧文件。
- **边界**：只有 `sha256` 非空的 PDF 可作为提取输入；失败提取的派生文件可按 `extraction_id` 清理；卡片正文存 `cards.body_json`，不落盘。

#### FR-203 提取全文与图表

- **规则**：对当前版本且有完整 PDF 的文献调用 MinerU，一次尝试写一条 `extractions`：成功写正文 `text_file_id`、版式 `layout_file_id`（有坐标时）、图表 `assets`，并记录 `status`；当前提取取最新一条 `ok` 且正文非空的结果。
- **关键词**：提取成功时从正文的作者关键词段识别 `keywords`，保留原文、大小写和顺序；没有则为 `[]`，不调用模型生成或改写。回写 `papers.keywords`。提取成功推进 `papers.stage='extracted'`；失败进入 `failures` 可重试。

#### FR-204 提取资格

- **规则**：只对当前版本且有完整 PDF 的文献提取；非当前版本和没有 PDF 的文献不提取，也不视为异常。提取成功后进入英文主卡片生成。

#### FR-205 撤稿

- **规则**：由人工标记 `retracted_at`，对该文献族所有版本生效：所有版本从知识库展示、检索和索引中移除，卡片置 `superseded`，查询立即过滤；新索引成功切换后再清理旧构建的分块和向量；`papers` 行和 `retracted_at` 保留作为记录，不物理删除。查询侧按 `retracted_at IS NULL` 过滤。撤稿不自动检测。

### 4.3 卡片与锚点

#### FR-301 英文主卡片生成与中文翻译

- **英文主卡片**：读取当前提取结果生成 `lang='en'` 的五节卡片（结构见[卡片内容规范](card-content-standard.md)），包含 `tldr`、正文和 `domains`；模型在 `citations[]` 中给出 `after` 和证据候选，系统定位原文并建立锚点。结构校验和锚点建立完成后写 `ok`，推进 `papers.stage='carded'`。
- **中文译本**：英文主卡片 `ok` 后，以其 `tldr` 和 `body_json` 为输入翻译 `lang='zh'` 的卡片；保留相同的节 key、`block_id`、`citations`、`refs`、数字和单位，只把文本换成中文；不重新读 PDF、不新建锚点、不重新生成领域。中文失败只重试中文，不阻塞英文主卡片。

#### FR-302 卡片版本、过期与关键词

- **规则**：同一 `paper_id` + `lang` 重写时 `version` 递增；新卡完成结构校验和证据定位后（内容核验在提交后进行），在同一事务中先把旧 `ok` 卡置 `superseded`，再把新卡写 `ok`，保证同一 `paper_id + lang` 始终最多一张 `ok` 卡。英文主卡片重写或过期时，旧中文译本置 `superseded`，待新英文主卡片 `ok` 后重新翻译；`source_extraction_id` 不再是当前提取、`source_hash` 不等于当前提取正文哈希即卡片过期，不可索引；中文译本沿用英文卡的正文哈希，不用译文内容计算。
- **关键词与领域**：`papers.keywords` 始终来自最新成功提取的作者关键词，中文翻译不改写；`papers.domains` 由英文主卡片生成时按配置命中写入，中文不重新生成；两字段分别存储、分别去重、分别返回。

#### FR-303 引用锚点

- **规则**：对具体数字和引用性结论建立 `kind='text'` 或 `kind='number'` 的锚点，记录 `block_id`、来源 PDF、页码、原文证据 `source_quote`、坐标（有则记）、数字 `value`/`unit` 和 `state`。模型只输出 `citations[].after` 和证据候选，系统定位后写 `anchor_id` 到 `refs`；一个引用位置可以指向多个锚点。
- **边界**：锚点只建在英文主卡片上；中文译本共享相同的 `anchor_id`、`block_id` 和 `citations` 顺序。`source_quote` 必须保存；`source_rect` 可空，无坐标时仍凭 `source_file_id + source_page + source_quote` 定位原文片段。未定位成功的候选不进入 `refs`。`state` 初始为 `extracted`，校验后写 `verified`、`disputed`，或有待人工工单时写 `uncertain`。

### 4.4 校验与复核

#### FR-401 自动校验

- **规则**：对英文主卡片的每个锚点，取 `after` 所在 block 中包含该 `after` 的完整句子写入 `checks.card_text`，不能只截取句尾短语；用 `anchors.source_page` + `anchors.source_quote` 定位原文片段写入 `checks.source_text`（有 `source_rect` 时辅助定位），不能用可空坐标作为唯一依据。两者保存后调用 LLM 判定并记录 `verdict`、`reason`、`source`、`at`。中文译本共享锚点，不单独校验；02 拦截新生成的零锚点卡。存量零锚点卡原规则为跳过校验并通过，改为不放行的建议[待评审](project-flow.md#verification)。
- **失败与轮次**：模型调用超时、限流或返回格式不合法时不写 `checks`，写 `failures(module='checks')` 重试该锚点。锚点以 `round_no` 标识当前校验轮次，只有当前卡、当前锚点、本轮次仍有效才能写 checks 并更新 `anchors.current_check_id`/`state`；`state` 只取 `current_check_id` 指向的已接受结论，不能按 `at` 猜最新，迟到旧轮次不得覆盖新结论。

#### FR-402 校验结论处理

- `pass` → 锚点 `verified`，继续校验其他锚点。
- `fail` → 锚点 `disputed`，交 02 读整节、只修目标段，重建全部锚点后整卡复校。同一修复链最多两轮，仍失败转人工。
- `uncertain` → 锚点 `uncertain`，为每个存疑锚点开一张 `reviews` 工单，暂停该锚点的自动校验。
- 当前有效英文卡全部锚点 `verified` 且无未结工单后推进 `papers.stage='checked'` 并调用索引资格；不再设 `reviewed` 阶段。自动校验结束、人工裁决、失败重试和补扫都必须调用幂等的 `reconcile_card(card_id)`，由它判断当前卡、锚点和未结工单并继续流转；最后一笔人工通过不得停在只改 `anchors.state` 的步骤。

#### FR-403 人工复核工单

- **规则**：每个 `uncertain` 锚点开一张 `reviews` 工单（`status='pending'`、`card_id` 指向英文主卡片、`anchor_id` 指向锚点、`check_id` 指向校验记录）；同一锚点同时最多一张未结工单。复核者直接查看工单与 `checks` 快照，在提交决策时传入所选的 `reviewer`；系统不设登录用户，`reviewer` 原样记录、不校验身份。提交成功时 `status` 直接变为 `approved` 或 `rejected`，同时写入 `reviewer`、`closed_at`、`comment`。工单返回 `anchor` 定位及 `card_block_text` 完整段落，复核者可打开来源 PDF 核对，原 `checks` 快照保持不变。服务端以 `review_id + status='pending'` 为条件原子更新，并发提交只有一个成功，完成后 `reviewer`、结论和 `comment` 不能修改；不进入 `failures`。
- **裁决**：通过：补写 `source='human'`、`verdict='pass'`、`review_id=<工单>` 的 `checks`，锚点置 `verified`，事务提交后调用 `reconcile_card()`；驳回：补写 `source='human'`、`verdict='fail'`、`review_id=<工单>` 的 `checks`，锚点置 `disputed`，同一事务把该旧卡其他未结工单置 `cancelled`，提交后用新增人工失败记录触发局部修复。
- **边界**：卡片被重写替代、换版或撤稿时，其所有 `pending` 工单置 `cancelled`，已取消或旧卡工单不能再提交决策。自动 `fail` 直接交 02 局部修复；中文译本不单独开复核工单。工单 `pending` 期间卡片不能索引；没有工单不代表未复核；`reviews` 不进入失败队列。

### 4.5 项目、索引与问答

#### FR-501 项目

- **规则**：支持创建、修改名称/说明、停用项目；项目名唯一；停用项目不参与检索筛选，不物理删除。

#### FR-502 项目与文献关联

- **规则**：项目和**文献族**多对多；`project_papers.paper_id` 固定指向该族根行，同一项目+文献族一行。取消关联把 `active` 置 0，不删行，重新关联恢复原行。
- **自动关联**：投递带项目且判重得到 `paper_id` 后，解析到该族根行再按 `intake.project_id` 建立或恢复关联；未带项目不自动关联。新版本入库不复制关联，也不新增指向版本行的行。项目过滤从根行解析该族当前版本；自动关联不复制文献或卡片内容。

#### FR-503 索引更新与当前索引

- **规则**：第一版只保留一个可查询的 active 构建；每次索引更新创建 `index_builds` 的新完整快照，重新筛选当前全部可索引卡片，从零生成全部分块和向量，不复用旧 active 的分块或向量，不覆盖 active 的分块/向量。全部成功后在单事务内切换 active，旧 active 置 `superseded`；任一失败或超时保留旧 active，新构建置 `failed`，写 `failures(module='indexing', ref_id=build_id)` 重试整个构建。
- **双语与模型**：构建集合只包含当前可索引卡：已就绪的中文译本与英文主卡片一并重建，中文译本尚未就绪时不进入本次构建，不阻塞英文主卡片；旧版、被替代、撤稿或资格失效的卡不在新 active 保留。嵌入模型变化时同样全量重建，统一新 `embed_model/embed_version`；重建完成前继续用旧 active 及其模型查询，切换后只用新构建的新模型和向量。检索和问答只查询 active 构建。
- **查询**：不单独设置检索前的可用向量检查。没有 active 构建、没有可用向量或没有有效命中时统一按无结果处理；有候选后仍按 3.4 做可索引资格二次校验。

#### FR-504 可索引判定、分块与过期

- **规则**：按 3.4 判定资格。在 building 构建中为卡片正文生成 `card_chunks`（保留 `build_id`、`block_id`、`seq`、`tokens`、`text`、`content_hash`），再写同构建 `card_vectors`；分块文本只来自 `cards.body_json`。同一构建内 `(build_id, card_id, seq)` 唯一，不能直接往 active 冲突写或先删旧块。
- **双语**：英文主卡片和已就绪的中文译本分别切块、向量化，进入同一新构建和同一向量空间；中文译本尚未就绪时不进入本次构建，不阻塞英文主卡片进入索引，待其就绪后触发下一次全量重建。过期、被替代、撤稿或非当前版本在新构建中排除；旧构建数据不作为当前查询结果。

#### FR-505 检索与问答

- **过滤**：检索的筛选字段统一支持 `project_id`、`keywords`、`domains`、`stage`、`authors`、`journal`、`year`、`title`，统一放在 `POST /api/v1/search` 请求体的 `filters` 对象中。同字段多值 OR，不同字段 AND；`project_id` 通过 `project_papers.paper_id` 的族根行解析到该族当前版本，`keywords` 同时匹配 `papers.keywords` 和 `papers.domains`，`authors` 匹配任一作者姓名，`journal` 精确匹配，`year` 按整数匹配，`title` 按 `papers.title` 的文本包含匹配。`query` 为空或未传时走 FR-507 的 Paper 列表分支，不调用 `embedding`，不做向量检索。
- **检索**：`query` 非空时，先按 `filters` 限定范围，读取当前 active 构建及其模型，用该模型编码并做向量检索取 `top_k` 候选（默认 8），再用 `is_indexable` 逐条剔除失效卡片，不按相关性重筛，不改 `score`。`mode` 省略时默认为 `search`，返回 `hits`；`mode='qa'` 在有效命中后生成回答。没有 active 构建、没有可用向量或没有有效命中时统一按无结果处理：`mode='search'` 返回 `hits=[]` 并附 `note`，`mode='qa'` 返回固定提示、不调模型并写 `chat_log`；无 active 构建时 `chat_log.index_build_id` 为空。
- **返回**：`mode='search'` 返回 `hits[]`（卡片实际语言、分块、分数、可用锚点出处）；`mode='qa'` 在有效命中后由 `qa.py` 调用 DeepSeek 生成回答，并校验引用是否来自本次有效命中，失败时 `chat_log.answer=NULL`、`citations=[]` 并返回错误。`chat_log` 记录 `session_id`、`question`、`answer`、`index_build_id`、不可变 `retrieval`（filters + hits，含文本、语言、content_hash、score、anchors）、答案 `citations`、`model`、`at`，以便索引重建后仍可追溯。
- **双语命中**：同一段中英文都命中时按 `paper_id + block_id` 只回一条，`lang` 为实际命中语言，另一语言见 `available_langs`；问答只使用代表语言文本。

#### FR-506 阅读与出处定位

- **规则**：知识卡片列表每篇文献只展示当前版本的一张卡片；页面以英文主卡片为内容来源，有中文译本时在同一张卡内切换中英文。旧版本不展示；中文不可用时只显示英文，英文主卡片不可用时不得只显示中文。
- **引用**：点击卡片或答案中的引用，按 `body_json.citations.refs` → `anchors` → `source_file_id` / `source_page` / `source_rect` 打开 PDF 对应页，有坐标时高亮；中文译本复用英文卡片的锚点。

#### FR-507 filters 列表查询

- **规则**：`POST /api/v1/search` 的 `query` 为空或未传时，按 `filters` 返回 `Paper` 列表；不调用 `embedding`、不做向量检索，不依赖当前索引，没有卡片或 PDF 的文献也可返回。
- **元数据条件**：`authors` 匹配任一作者姓名，`journal` 精确匹配，`year` 按整数匹配，`title` 按 `papers.title` 的文本包含匹配；与其他 `filters` 同字段多值 OR，不同字段 AND。

### 4.6 失败与重试

#### FR-701 失败队列与重试

- **规则**：后台任务失败或超时写 `failures`，记录模块、重试对象、错误摘要、首次失败时间、尝试次数、下次重试时间和解决时间。默认自动重试两次（总尝试 3 次），之后待人工重试；成功写 `resolved_at`；同一 `module + ref_id` 同时最多一条未解决失败记录。重跑从该任务最早未完成步骤开始，已完成步骤复用。
- **边界**：`reviews`、同步问答和 `needs_review` 不进入 `failures`；已写 `decision` 且 `paper_id` 非空的投递不重复创建文献。

#### FR-702 超时与补扫

- **规则**：`extractions.status='running'`、`cards.status='generating'` 超时判失败并进入 `failures`；索引更新失败或超时写 `failures(module='indexing', ref_id=build_id)`，保留旧 active 构建。巡检补建缺失任务时，已有未解决失败记录的不重复发起；写入前复查当前状态，超时后的旧结果不得覆盖新结果。第一版不订阅、不定期备份，具体超时阈值由配置决定。

## 5 验收重点

| 场景 | 验收要点 |
|---|---|
| 正常链路 | PDF 投递 → 门禁与判重 → 提取 → 英文主卡片/中文译本和锚点 → 校验 → 索引 → 检索或问答并有出处 |
| 重复投递 | 文件哈希或强标识命中产生 `duplicate`；已有 PDF 不重复落盘，缺 PDF 补挂；不重复建行；命中已 `superseded` 的旧版时只记重复，不向旧版补挂 |
| 双语卡片 | 中文保留英文的节、`block_id`、`citations`、`refs`；中文失败只重试中文；中英文在同一张卡内切换 |
| 校验存疑 | `uncertain` 生成工单；提交通过/驳回时更新锚点和人工 `checks`；最后一张工单通过后调用协调并继续索引，不能停在状态更新；不再存在 `reviewed` 阶段 |
| 复核决策 | 提交决策时选择并记录 `reviewer`；只有 `pending` 可提交，并发仅一个成功；不设登录身份校验，不进入失败队列 |
| 卡片重写 | 旧卡被替代后，其未结复核工单全部 `cancelled`；旧卡工单不能提交决策，历史工单不计入当前卡状态 |
| 重写与进度 | `papers.stage` 保持历史最高值，不回退但也不再当作当前状态；补扫按当前卡、锚点和未结工单进行 |
| 锚点校验 | `source_rect` 为空时仍可用 `source_page + source_quote` 取原文并保存 `checks.source_text`；`card_text` 是完整句子，旧轮次迟到结果不能覆盖 |
| 索引更新 | 每次索引更新重新筛选全部当前可索引卡，全量重建分块和向量，不复用旧 active；全部成功后原子切 active；任一失败保留旧 active 并写 `failures(module='indexing', ref_id=build_id)` |
| 双语索引 | 已就绪的中文译本与英文主卡片一起进入全量构建；中文译本尚未就绪时不阻塞英文卡，待其就绪后触发下一次全量重建 |
| 模型切换 | 模型变更同样全量重建；切换前继续用旧 active 模型，切换后只用新 active 模型和向量 |
| 问答追溯 | 索引重建后仍可从 `chat_log` 不可变快照还原命中文本、语言、哈希和答案 citations |
| 撤稿 | 撤稿后立即从检索结果排除，索引移除该篇分块和向量 |
| 双语检索 | 中英文分块进入同一索引；中文查询可命中中文卡片分块；无中文时仍可跨语言检索英文 |
| 检索与过滤 | 同一 `POST /api/v1/search` 接口接收 `query` + `filters` + `mode`：`query` 为空时只按 filters 返回 `Paper` 列表，不调 embedding、不依赖索引，无卡片或无 PDF 也能查；`query` 非空时在 filters 限定范围内走向量检索或问答；authors/journal/year/title（标题包含匹配）等条件按 OR/AND 组合 |
| 项目上下文 | 项目关联固定挂在文献族根行；新版本成为当前后原项目仍能按族根解析并检索当前版本；项目停用不参与检索；同一文献族可在多个项目共享 |

## 6 非功能需求

- **可追溯**：卡片、锚点、校验结论、人工复核、检索命中和问答记录可相互追溯；答案只能引用本次命中内容。
- **可重建**：提取、卡片、嵌入的模型/版本可追溯；校验历史保留；向量是可删除、可重建的投影，不要求索引回退。
- **一致性**：`paper_id` 贯穿全库；版本、语言、卡片、索引和校验状态按第 3 章约束；失败或超时结果不得覆盖已完成结果。
- **运行环境**：单机内部使用，不做登录鉴权，不直接暴露公网；上传文件需校验类型/大小并防路径穿越；密钥放在环境变量或密钥存储。
- **可靠性与运维**：失败队列、待人工项和索引状态可查询；失败可重试、可转人工；第一版部署环境负责数据库与原件备份。
- **性能基线**：按单机小团队使用设计，`top_k` 默认 8；具体容量和超时阈值写入配置。

## 7 后续方向

- DOI / 链接 / 订阅自动获取 PDF，以及订阅轮询。
- 应用层备份与恢复。
- 版本替换人工复核。
- 统计报表和更多跨语言命中元数据。
- 图表坐标锚点和更多输出格式。
