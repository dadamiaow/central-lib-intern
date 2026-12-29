---
hide:
  - toc
---

# 项目流转专题

!!! note "正式规则与待评审提案"
    本页静态 FSM 图与交互沙盘均按 `01cfc75` 合入后的 `01–04` 分层设计同步，节点说明和「待评审」标签明确区分**正式基线**与**待评审提案**。**沙盘演示与静图不等于正式规则**：存量零锚点拦截、`anchors.card_text` / `source_text` 快照、修复链计数持久化与人工接管、`ref_id=zh_card_id`、人工撤稿触发入口、`FR-106` 重跑起点，以及 `04` 拟增接口与默认参数等，在团队拍板前不覆盖 `docs/` 公共规范。

[汇报与评审版 FSM](#fsm-overview) · [核心对象状态机](#state-machines) · [工程对照版 FSM（27 节点）](#fsm-engineering) · [交互式架构沙盘（辅助回放）](#workbench) · [分阶段说明](#overview)

## 全链路业务拓扑 · FSM 视图（汇报与评审版） { #fsm-overview }

面向项目汇报与跨角色评审：按 `01–04` 主链展示关键状态、人工干预节点与三条独立跨阶段总线（异常重试 `failures`、局部修复 `03 → 02 → 03`、换版与全族撤稿 `01 → 04`），无需交互即可一眼看清全局流转与边界。

[![CLB 全链路业务拓扑 · 有限状态机视图（汇报与评审版）](assets/project-flow-fsm-overview.svg){ .clb-fsm-img }](assets/project-flow-fsm-overview.svg)

<p class="clb-fsm-links"><a href="assets/project-flow-fsm-overview.svg" target="_blank" rel="noopener">打开原尺寸 SVG</a> · <a href="assets/project-flow-fsm-overview.png" download>下载 2x 高清 PNG（3840×2280）</a> · 生成脚本：<code>tools/generate_fsm_diagrams.py</code></p>

## 核心对象状态机汇总 { #state-machines }

聚焦 `intake`、`papers`、`cards`、`anchors + reviews`、`index_builds` 五大核心对象的状态迁移、守卫条件与终态约束（如 `papers.stage` 单调不回退、`cards` 部分唯一 `ok`、`reviews` 原子裁决与 `index_builds` 早停/GC）。

[![CLB 核心对象状态机汇总（FSM）](assets/project-flow-state-machines.svg){ .clb-fsm-img }](assets/project-flow-state-machines.svg)

<p class="clb-fsm-links"><a href="assets/project-flow-state-machines.svg" target="_blank" rel="noopener">打开原尺寸 SVG</a> · <a href="assets/project-flow-state-machines.png" download>下载 2x 高清 PNG（3840×2520）</a> · 口径对齐 <code>docs/data-design.md</code> 与 <code>01–04</code> 结构梳理</p>

## 全链路业务拓扑 · FSM 视图（工程对照版 · 27 节点） { #fsm-engineering }

面向开发实现与接口联调：严格由 `tools/topology.py` 校验对齐全部 **27 个服务节点** 与 **43 条服务连线**（含 5 条写入 `failures` 总线、5 条 `retry` 回跳总线及 1 条 `ref_id` 联动），逐项标明 HTTP / 异步 / 人工边界与逻辑入口。

[![CLB 全链路业务拓扑 · 工程对照版（27 节点 / 43 连线）](assets/project-flow-fsm-engineering.svg){ .clb-fsm-img }](assets/project-flow-fsm-engineering.svg)

<p class="clb-fsm-links"><a href="assets/project-flow-fsm-engineering.svg" target="_blank" rel="noopener">打开原尺寸 SVG</a> · <a href="assets/project-flow-fsm-engineering.png" download>下载 2x 高清 PNG（4400×3080）</a> · 与 <code>tools/topology.py</code> 自动校验同步</p>

## 交互式架构沙盘（辅助回放） { #workbench }

需要逐步观察库表字段变化或模拟失败回放时，选择下方场景，用左右方向键逐步执行。可切换到**业务拓扑**查看服务交接和异常回路，或在**数据拓扑**中追踪 15 张表的引用关系。右上角可切换深浅模式，点击「？」查看文献来源和模拟范围。

[在新窗口打开沙盘](assets/mission-control.html){ target="_blank" rel="noopener" } · [团队评审](#design-review) · [修改拓扑与 Agent 协作](#edit-topology) · [静态全景图](#overview)

<iframe class="clb-workbench" src="assets/mission-control.html" title="CLB 文献流转、拓扑与方案评审" allowfullscreen></iframe>

## 方案评审与协作 { #design-review }

1. **定位问题。** 例如，选择“校验失败与局部修复”，跳到判定为 `fail` 的步骤，核对 `anchors` 与 `reviews` 是否同时更新。在节点或表的详情中点击“讨论或提议修改”，写明问题和署名。
2. **比较方案。** 可在当前方案副本上修改节点职责或字段清单。讨论页保留原方案、最新提案和每次修订。用“回到评审位置”重现该场景和步骤。
3. **异步讨论。** 在“方案评审”中导出 JSON，交给同事合并、回复并导回。相同记录只合并一次，双方的回复都会保留。并行修订按记录时间排列，采纳前请核对各版差异。
4. **形成结论。** 采纳或结束讨论后，导出 Markdown 评审纪要，随文档变更提交审阅。变更正式生效前，请同步更新对应的需求、数据或接口文档和沙盘示例，并重新构建文档站。

评审记录只保存在当前浏览器中。更换设备、浏览器或打开地址时，用 JSON 迁移。记录不实时同步，导出文件包含署名、意见与修订内容。设计讨论与论文校验的 `reviews` 工单相互独立，采纳提案不会改写业务数据或正式文档。

### 修改拓扑与 Agent 协作 { #edit-topology }

选中节点或表，点击**编辑拓扑**，可增删从该节点发出的连线、修改目标与说明、切换虚实线，或勾选“关键节点”。预览图突出显示该节点发出的连线，加减记录列出改动。点击**发起修改提案**，补充原因和署名后保存。讨论里的“预览拓扑”可以逐版核对，也可以继续修订。

| 交接内容 | 导出入口 | 接收方式 |
| --- | --- | --- |
| 单个节点及其全部出向连线 | 编辑拓扑 → 导出节点 JSON | 方案评审 → 载入节点 JSON，预览后发起提案 |
| 团队意见、修订和采纳记录 | 方案评审 → 导出 JSON | 方案评审 → 合并 JSON |

**给 Agent 的任务示例**

> 读取附件中的 gate 节点 JSON，对照收件流程和数据设计核对分支。保留 node、未改动的连线和现有目标 ID，返回完整的节点 JSON 文件。另附修改理由、影响的场景和待确认事项。暂不改写正式文档。

节点 JSON 中的 `node` 是稳定 ID，`key` 控制关键节点标记。`links` 每项依次给出目标 ID、说明，末尾可加数字 `1` 表示虚线。同一目标只出现一次，多列外键用 ` · ` 合并。修改入向连线时，请编辑它的起点。

```json
{"node":"gate","key":false,"links":[["archive","ok"],["failure","intake",1]]}
```

**维护仓库**时，在项目根目录运行以下命令。第一条会检查拓扑并列出可用 ID。导出命令会在当前目录创建新文件，已有同名文件时保留原文件。

```shell
python tools/topology.py
python tools/topology.py --export gate
python tools/topology.py --check clb-node-gate.json
```

采纳后，从对应修订稿的预览中导出节点文件，核对当前版本与提案的差异。运行 `python tools/topology.py --apply clb-node-gate.json` 更新 `design-demos/01-spacex-mission-control.html` 内的节点，再运行 `python -m mkdocs build --strict`。文档站会复制同一份沙盘。工具只校验节点格式和目标关系，业务规则、数据库字段、分阶段流程图的走线以及六种场景的回放逻辑仍需分别核对。

## 1 全景图 { #overview }

本专题按文献从收件到被使用的生命周期展开。下图展示主链、关键交接与回路；字段、接口、状态以及失败分支由后续分节展开。

[![CLB 项目全景图：从文献收件、识别入库、提炼成卡、校验复核到索引与使用的主流程](assets/project-flow-overview.svg)](assets/project-flow-overview.svg)

*点击图片可查看原尺寸。*

读图时抓住三个点：

- **主线只有四段**：收件与入库 → 提炼与成卡 → 校验与复核 → 索引与使用。项目只是可选的关联与检索过滤上下文，异常重试和人工改判不占据主链位置。
- **同一能力可能在不同阶段出现**：PDF 投递中若调用 MinerU，只对前几页做 OCR，不写 `extractions`、不推进 `stage`；文献建立后的 MinerU 才做全文提取并写入 `extractions`。
- **业务记录和文件、向量分开存**：图中 `intake`、`papers`、`files` 等业务表在主库 SQLite；原件和派生文件内容在文件存储，`files` 只登记路径和元数据；向量写入独立的 SQLite + sqlite-vec 向量库，由 `card_vectors` 映射。

## 2 收件

[![CLB 项目流转专题第 2 节分节拓扑图：PDF 投递、收件登记、异步预解析与判重归档](assets/project-flow-02-intake.svg)](assets/project-flow-02-intake.svg)

*点击图片可查看原尺寸。*

本节把一次投递从入口送到 `intake`，再异步完成 PDF 轻量解析、元数据门禁和判重，最后交接给文献入库、归档与全文提取。

- **前置准备不写库。** 本期直接 HTTP 投递只有一个 PDF 文件入口 `POST /api/v1/intakes`。服务端先同步完成类型、大小、魔数、文件名、临时暂存和 `sha256` 校验；通过后原子移入 `incoming_root/<intake_id>/` 并创建 `intake`，入队后返回 `202`。准备失败直接拒绝，不产生 `intake`。`channel` 保留来源口径：本期直接上传记 `by_file`；后续 DOI、链接和订阅由独立 acquisition 取得 PDF 后，复用同一条 intake 管线并保留 `by_doi` / `by_link` / `by_subscription`。
- **创建后异步解析与回写。** `intake` 创建后由后台 worker 串联处理，读取 PDF 的 XMP、Info 和前若干页文本，提取 DOI、标题、作者、年份、期刊、arXiv/PMID 与 `kind` 线索；可选的外部元数据补全靠 resolver seam，默认离线。随后映射 `kind`，回写 `metadata_json`、`metadata_status`、`doi_status` 和 `doi_source`。预解析和元数据补全没有独立 HTTP 入口。
- **门禁后判重并落库。** `title`、`kind`、`year` 三项通过元数据门禁后才进入判重；判重按强标识优先，结论只允许 `duplicate`、`create_version`、`create_paper`、`needs_review`（执行前可为空）。随后按结论写 `papers` / `files`、归档 PDF，再向完整提取交接。元数据门禁不通过或后台执行失败时，回写对应的 `metadata_status` / `doi_status` 并进入 `failures`，不以 `decision` 表示失败，也不能绕过门禁创建 `papers`。具体判重规则见第 3 节，归档与提取见第 4 节。
- **失败回到同一次投递。** `intake` 创建后，若后台解析、元数据校验、判重或落库失败，保留同一条 `intake` 和已完成的准备结果，写入 `failures(module='intake', ref_id=intake.id)`；统一重试以本次投递为单位，从最早未完成步骤继续，不重复创建 `intake` 或文献。重试退避、超时补扫和迟到结果保护见第 9 节。

## 3 识别、元数据与判重

先检查文件哈希和强标识，再检查显式版本关系。仅有弱线索时保留 `needs_review`，等待人工确认。缺少年份等门禁失败项进入失败队列。对照[收件接口](interface-design.md)与沙盘的“元数据门禁拦截”场景，可检查门禁失败后的恢复方式。

换版和人工撤稿共用 `paper_service.apply_paper_lifecycle_change()`。仅当前版本改变时才停用旧版本，撤稿则整族失效且不回退。01 在同一事务更新文献，协调 02 停用失效的双语卡、03 停止旧卡校验并调用幂等 `reviews.cancel_pending_for_card(card_id)` 取消未结工单。提交后只对未撤稿、已归档的新当前版本投递全文提取，索引通知见第 9 节。人工撤稿触发入口（HTTP 接口或运维命令）与 `FR-106` 人工改判重跑起点对齐（直接 `persist_and_archive()` 还是重跑判重）均**待评审**。

## 4 归档与全文提取

归档后，只有未撤稿、原件完整的当前版本进入 MinerU 全文提取。一次尝试对应一条 `extractions` 记录，正文、版式和图表登记在 `files` 中。作者关键词按原文顺序保存。

## 5 英文主卡片、锚点与中文译本

02 先检查[五节规范](card-content-standard.md)及证据覆盖。零锚点、结果或结论非空段落缺少证据、必需引文无法唯一定位都会使本次成卡 `failed`，禁止写 `ok`。英文卡和锚点提交后并行启动 `checks.reconcile_card(card_id)` 与翻译。

中文沿用英文锚点和正文哈希。保存成功后，02 调用 `indexing.request_rebuild(reason='card_update', ref_id=中文卡编号)`。英文通过前，译本没有索引资格。英文通过后 03 再通知，译本晚到由 02 补通知。通知失败只需补发。

自动 `fail` 或人工 `rejected` 后，02 拟通过 `cards.repair_card(card_id, check_id)` 接收失败记录。模型读整节，只返回目标段，纯定位错误只修引文。新版本重建全部锚点并交 03 整卡复校，中文独立重译。每条修复链最多自动修两轮，V3 仍失败则保留争议、停止索引并转人工，不自动生成 V4。技术重试和重复投递不重复扣次。

## 6 校验与人工复核 { #verification }

自动校验比较完整陈述与原文。存疑时，在同一事务内写入 `checks(verdict='uncertain')`、更新 `anchors.state='uncertain'` 并创建 `reviews(status='pending')` 工单。`GET /api/v1/reviews` 按卡片分组，每张工单返回不可变的 `checks[]`、完整段落 `card_block_text` 和 `anchor`。复核者可按 `block_id` 查看段落，打开来源 PDF 核对（拟对齐 04 的 `GET /api/v1/files/{file_id}/content`，**待评审**）。若 `source_rect` 为空，按 `source_file_id + source_page + source_quote` 定位。

`POST /api/v1/reviews/{id}/decision` 仅允许对当前卡的 `pending` 工单原子提交一次。通过后追加人工校验并重新协调。驳回时追加人工 `fail` 并在同一事务调用幂等 `reviews.cancel_pending_for_card(card_id)` 取消该卡其余待办，提交后用这条人工记录的编号发起局部修复。自动 `fail`、02 替换旧卡及 01 换版/撤稿同样调用 `reviews.cancel_pending_for_card(card_id)`。

**03 → 04 完整交接**：唯一协调入口 `services/verification/checks.py → reconcile_card(card_id)` 在全部锚点 `verified` 且无 `pending` 工单后，单向推进历史里程碑 `papers.stage='checked'`，调用 `services/indexing/indexing.py → is_indexable(card_id)`；通过后调用 `indexing.request_rebuild(reason='card_update', ref_id=card_id)` 交接 04。

**跨模块建议（待评审）**：02 拟在 `anchors` 增加不可变的 `card_text` 和 `source_text`，03 拟优先读取。存量零锚点英文卡建议不标 `checked`、不进入索引，沙盘按此演示。公共规范仍保留旧口径。修复链持久化、超限人工接管和 04 接收中文卡编号的约定仍需确认。

## 7 项目、索引、检索与问答

项目关联指向文献族根行。每次更新由 `workers/indexing_worker.py` 消费持久化待重建脏标记，经短窗口防抖后单飞全量重建（同一时刻至多一个 `building`）；批次边界若发现更新触发则提前中止并置 `superseded`（不写 `failures`），切换事务内再次复查脏标记。全部成功且无更新触发时，原子切换唯一 `status='active'` 构建、推进纳入文献的 `papers.stage='indexed'` 并自动收敛此前未解决的 `failures(module='indexing')`；提交后异步调用 `cleanup_obsolete_builds()` 成对清理旧构建的 `card_embeddings`（`vec0`，无外键级联）、`card_vectors` 与 `card_chunks`。

`POST /api/v1/search` 在无查询文本时走独立筛选分支返回当前未撤稿文献列表（不调 embedding、不查索引）；有文本时按 `active` 构建模型检索或问答。双语去重保留同一语言内同一 `block_id` 拆出的全部 `seq` 分块，仅对同一 `paper_id + block_id` 的跨语言重复保留高分代表语言并标出 `available_langs`。问答（`mode='qa'`）按 `card_chunks.tokens` 执行 `qa_context_max_tokens` 上下文预算，答案只能引用本次有效命中。

**04 优化提案（待评审）**：拟增阅读页聚合视图 `GET /api/v1/papers/{paper_id}/card`（保留单卡详情 `GET /api/v1/cards/{card_id}`）、原件 PDF Range 流 `GET /api/v1/files/{file_id}/content` 与历史问答回放 `GET /api/v1/chat-logs`；检索侧拟增加内部过采样召回 `min(top_k * 2, max_candidates)` 与空 `query` 分页参数 `cursor`/`limit`；另待确认是否拆分 `GET /api/v1/papers`、`filters.keywords` 与 `domains` 重叠、`top_k` 默认值（8 vs 20）、`session_id` 多轮上下文，以及直访已撤稿卡片旧链接行为（带 `retracted_at` 提示 vs `404`/`410`）。详见 `流程梳理/04-索引与使用-结构梳理.md` §8。

## 8 后续方向

自动获取 PDF、订阅轮询和图表坐标锚点属于后续方向，当前沙盘只演示[本期范围](product-requirements.md)。

## 9 异常与运维

换版或撤稿提交后，01 调用 `indexing.request_rebuild(reason, ref_id)`，传触发变更的 `paper_id`，写入持久化待重建脏标记。查询和阅读立即排除失效内容。01 和 03 均不删除 `active` 分块或向量；04 经短窗口防抖、单飞合并请求并在批次边界早停过时构建，成功切换至完整新构建后自动收敛此前未解决的 `indexing` 失败记录，并异步成对清理旧构建的 `card_embeddings`（`vec0`）、`card_vectors` 与 `card_chunks`。通知丢失由巡检比对差异补登。

按 `module + ref_id` 合并未解决失败。重试复用已完成产物，写入前复查轮次和有效状态。可通过“迟到结果保护”与“文献族撤稿”核对当前指针、索引快照和历史记录的边界，字段与约束见[数据与记录设计](data-design.md)。
