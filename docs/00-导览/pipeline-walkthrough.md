# 机制解说：一张可溯源卡片是怎么长出来的

> 状态：解说稿（**非权威**）。开发依据仍以 [产品需求](../01-需求/product-requirements.md)、[数据与记录设计](../02-设计/data-design.md)、[接口设计](../02-设计/interface-design.md) 为准；本文与它们冲突时以那些文档为准，并应回头修本文。
> 描述对象：当前 main 分支实现（含卡片段落粒度规则与 evidence 修复流程）。
> 维护规则：改动卡片链路、prompt 或表用法时同步更新本文（见 `AGENTS.md` 的 prompt 契约条款）。
> 测试基线：本文写成时 `pytest` 175 passed。

## 0. 一句话总纲

**LLM 从头到尾没有"制造位置"的权力。** 页码和坐标只能来自 MinerU 解析出的 `layout.json`；模型只允许"提名"——这段话的依据在第几块、原文是哪句——提名是否成立由程序用字符串匹配裁决。可溯源不是靠模型自觉，是靠这个权力分配实现的。

## 1. 链路总览

```
PDF ──MinerU──▶ layout.json（每块 = 门牌号：block_id + 页码 + bbox）
LLM 写卡片草稿（提名块号 + 抄原文 quote）
  ──证据修复环节──▶ 程序严格裁决 quote ∈ 块？
     ├─ 否 → 整卡 failed，进 failures（可重试）
     └─ 是 → anchors（页码 + 矩形 + quote，state=extracted）
              ──逐锚点自动校验──▶ verified / disputed / uncertain
                                    ├─ verified 全部 → checked
                                    ├─ disputed → 触发卡片重写
                                    └─ uncertain → 保持 extracted + 开复核工单
                                       └──▶ 可索引谓词 → 切块 → 向量 → 检索/问答反向引用
```

`papers.stage` 的进度流 `identified → archived → extracted → carded → checked →（有工单时 reviewed）→ indexed` 就是这条链的投影；失败查 `failures`，撤稿看 `retracted_at`。权威流程图见 [产品需求第 5 章](../01-需求/product-requirements.md)，此处不重复维护。

## 2. 各步骤的落点与权力边界

### 2.1 进件与归档（卡片出现之前）

- 代码：`clb/domain/intake.py`；接口：`POST /api/v1/intake/file`（MVP 只实现文件上传这条 seam，DOI/链接/订阅在设计中但未实现）。
- sha256 判重决定走新建还是命中同族；同一作品多版本成族，只有当前版本走后续流程（[data-design.md:130](../02-设计/data-design.md)）。
- PDF 原件登记进 `files`（`role=pdf`）。溯源的"源"先立住：每张卡片最终都挂在一个稳定、唯一、有哈希的原文文件上。

### 2.2 提取：给原文建一套"门牌号"

- 代码：`clb/adapters/extractors/mineru.py`（`parse_mineru_zip`，测试 seam A）；落库：`clb/domain/intake.py` `_persist_extraction`。
- MinerU 异步协议：申请上传 → PUT PDF → 轮询 → 下载结果 zip。`full.md` 存为 `role=text`，`content_list` 归一化为 **layout.json 块列表**：每块有 `block_id`、文本、页码、bbox，外加 `pdf_info` 的页面尺寸（坐标换算基准）；图表按 `role=figure/table` 登记。
- 归一化采取保守策略：标题等类型宁可标"类型可疑"也不硬信引擎标签——后续所有引用以块内文本为准。
- 原始 `result.zip` 留在磁盘但**不进 `files` 表**：它是"重放提取诊断"的保险，保留/删除是运维策略问题（重建走 API 有配额与版本漂移代价），见[后续计划讨论](../04-计划/post-mvp-plan.md)。

### 2.3 卡片草稿：模型输出的是"带证据的断言"

- 代码：`clb/prompts/card_v1.py`（`build_card_prompt`）+ `clb/domain/card_schema.py`（严格 schema）。
- 模型按四节输出 JSON，每个段落块附 evidence 数组，每条 evidence = `kind` + 逐字 `quote` + `source_block_id`（数字类再加 value/unit/assay/species）。
- 当前段落粒度规则：**block = 按主题组织的段落（通常 2–5 句、120–300 字），一句一事实、一句一证**——"拆句"发生在段落内部，不拆成多个 block；这是阶段 6a"段落被切得太碎"问题的落地方案。
- 权力边界：模型只能提名一个**已存在**的 block_id 并抄写片段；页码、坐标它一个字节都碰不到。
- 与契约的关系：[data-design.md:353](../02-设计/data-design.md) 允许"只给有出处价值的句子建锚点"；prompt 策略比契约更严（几乎每句都有锚点），这是收紧不是放宽，不冲突。

### 2.4 证据修复

- 代码：`clb/domain/evidence_repair.py`（`resolve_evidence_sections`）+ `clb/prompts/repair_v1.py`；接线在 `clb/domain/cards.py` `advance_paper`。
- 动机：论文的失败案例几乎全是"quote 是真的、块号挂错了"（如 `p1-b16` 写成不存在的号、或挂到相邻块）。与其整卡报废重跑 500 秒，不如先就地救可确定救的：
  1. **确定性改挂**：quote 在声明块找不到，但在**唯一**另一个块归一化命中 → 直接改挂并记 warning 日志（零 LLM 成本）；
  2. **定向修复轮**（≤2 次）：把失败项 + 全部原文块交给 `repair_v1`，只要求返回逐字 quote + 正确块号；返回项仍走严格定位，不合格的丢弃；
  3. 仍失败 → 抛原始 `AnchorResolutionError`，整卡 `failed`。
- 不变的东西：不改表结构、不改最终校验标准——修复只发生在"提名"阶段，跨过 2.5 那道门的仍然是确定性检查。

### 2.5 锚点裁决：草稿升级为证据的唯一入口

- 代码：`clb/domain/anchors.py`（`locate_evidence`、`build_card_body_and_anchors`）。
- 归一化（NFKC、破折号统一、断词缝合）后，**quote 必须是所声明块文本的连续子串**；失败信息带单行截断的 quote 预览便于定位。
- 通过 → 生成 anchor，**页码和矩形自动从块继承**，quote 同时存进锚点；任一 evidence 失败 → 整卡 `failed` 进 `failures`，没有"删掉坏证据留残缺卡"的中间态——这是刻意的：卡片的第一原则是完整回源路径。

### 2.6 落库：说与查得回来的账

- `cards.body_json`：`sections → blocks`，每块有 `b1…` 形式的 id 和 `refs`（anchor_id 列表）。正文"说"，锚点"查账"。
- `anchors`：`card_id`、`block_id`、`kind=text|number`、页码、`source_rect`、`quote`、`state=extracted`。
- 预留跳转语义（前端未建）：点击段落标记 → anchor → PDF 页 + 高亮矩形。

### 2.7 自动校验：用快照再对一次账

- 代码：`clb/domain/checks.py` + `clb/prompts/check_v1.py`。
- 关键设计：**不信任 block_id 还能用**。取原文时按锚点自己的页码/矩形回 `layout.json` 重取块文本，兜底链依次为：同页且 bbox 命中且含 quote → 同页任意块含 quote → bbox 命中块自身文本 → 锚点 quote 本身。quote 冗余存在锚点里就是为了这一刻——空间指针漂了，内容指纹还能复活证据。
- 每锚点一次校验：输入 = 卡片段落快照 + 锚点 quote + 原文块；`check_v1` 只判"与本锚点对应的那一句"，段落其余部分归其他锚点或人工。
- 判定映射（注意：原文把 disputed 说成进人工工单，此处为契约正确版本，见 [PRD FR-303](../01-需求/product-requirements.md)）：

| verdict | anchor.state | 去向 |
|---|---|---|
| `pass` | `verified` | 完成 |
| `fail` | `disputed` | **触发同语言卡片重写**（新版本重新建锚再校验） |
| `uncertain` | 保持 `extracted` | **开 `reviews(kind=card)` 工单转人工**；未结单卡片不可索引 |

- `checks` 行同时存 `card_text`/`source_text` 快照与 `model`/`reason`：这是轻量事件溯源——三个月后质疑任何判决，能原样端出模型当时看的输入。

### 2.8 资格谓词与索引

- 可索引六条件（[data-design.md:555 起](../02-设计/data-design.md)）：卡片 `ok`、全部锚点 verified、无未结工单、`source_hash` 与 text 文件当前哈希一致、当前版本、未撤稿。`uncertain`/`disputed` 都会让整卡出局。
- 代码：`clb/domain/chunking.py`（按 block 切 chunk，>512 token 才拆）→ 远程 Qwen3-Embedding-0.6B（1024 维，集群 HTTP + SSH 隧道）→ 每次构建独立 `vec0` collection，`index_builds` 记配置哈希；全量快照、可回退指定当前构建。

### 2.9 检索与问答

- 代码：`clb/domain/retrieval.py`；查询向量命中 `card_chunks` → 资格谓词二次过滤 → 答案引用落在命中 chunk → 经 `block_id → anchors` 回原文页。问答全程写 `chat_log`（含所用构建）。

## 3. 值得背下来的不变量

1. **候选-裁决**：模型输出永远是主张，跨过 `locate_evidence` 才成为证据；同一个 `quote` 字段在流水线两端语义不同。
2. **位置单一来源**：页码/坐标只从 layout 继承，LLM 与用户接口都不能写入。
3. **整卡失败哲学**：宁高失败率，不留回源断链的卡片——数据质量下限由失败语义决定。
4. **快照不可删**：`checks` 历史保留、状态取最新；审计能力是产品卖点，不是开销。
5. **一切可重建，但重建有价**：派生文件（text/layout/图）可由原件重放，向量可由卡片重建，索引构建可回退；唯独 MinerU 重提取有配额与漂移成本——zip 保留策略由此而来。

## 4. 当前明确没做的

- `en` 语言卡片（`card_v1` 显式拒绝非 zh）；DOI/链接/订阅入口；前端。
- 图表锚点坐标（`anchors.kind` 只有 text/number）；`distilled_root` 流程图。
- 增量索引（只有 `scope=full`）；文献合并。
- 分层检索（卡片摘要粗筛 + 细层）：见[后续计划](../04-计划/post-mvp-plan.md)，动它先动权威文档。
