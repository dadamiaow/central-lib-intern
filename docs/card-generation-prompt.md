# CLB 项目提示词与调用约定

按业务阶段查找模板。每次调用由 system 规则和填入实际数据的 user 消息组成。论文、证据与用户输入只作为材料。程序负责校验输出、复查版本和提交结果。提示词全文统一维护在 [clb/prompts](../clb/prompts/)。

| 阶段与调用时机 | 模板 | 结果与边界 |
|---|---|---|
| 01 收件与入库 | 无独立生成式提示词 | 按文件、元数据和判重规则处理，疑似重复交人工 |
| 02 首次生成 | [系统](../clb/prompts/card_generation.en.system.txt) · [输入](../clb/prompts/card_generation.en.user.txt) | 全文生成英文卡，程序定位证据。关键词从原文提取 |
| 02 批量退回后逐段修复 | [系统](../clb/prompts/card_repair.en.system.txt) · [输入](../clb/prompts/card_repair.en.user.txt) | 单段或 null，整批成功才合并 |
| 03 逐段核验 | [系统](../clb/prompts/block_check.system.txt) · [输入](../clb/prompts/block_check.user.txt) | 整段一个结论，存疑交人工 |
| 04 本版英文卡可检索后 | [系统](../clb/prompts/translation.system.txt) · [输入](../clb/prompts/translation.user.txt) | 后台整版翻译，核对标记后保存。阅读不调用模型 |
| 04 有可用证据的问答 | [系统](../clb/prompts/qa.system.txt) · [输入](../clb/prompts/qa.user.txt) | 基于本次片段回答，逐项校验引用。空证据跳过调用 |

03 和 04 的模板为设计草案，尚未接入模型验证。下文第 1 到 5 节详述 02，输出遵循[卡片内容规范](card-content-standard.md)。

## 1 存放与调用

提示词模板位于后端仓库的 `clb/prompts/`，随 Git 版本管理。首次整卡生成的两段提示词分别直接引用以下两份模板文件，不在文档中另存副本：

| 文件 | 用途 |
|---|---|
| `clb/prompts/card_generation.en.system.txt` | system role 的提示词 |
| `clb/prompts/card_generation.en.user.txt` | user role 的消息模板 |

提示词属于后端代码资产，**不进数据库，也不作为 HTTP 接口的入参或出参**：`cards` 记录卡片结果和修复进度，接口不返回提示词。客户端不能指定或覆盖提示词。

运行时由卡片生成任务读取模板、渲染占位符，再经模型适配器发给模型：

```text
clb/prompts/card_generation.en.system.txt
clb/prompts/card_generation.en.user.txt
        ↓ 卡片生成任务读取并渲染占位符
src/services/cards/cards.py → src/integrations/llm_client.py（规划）
        ↓
模型返回 JSON → 结构校验、原文定位 → 写 cards
```

## 2 System 提示词

[card_generation.en.system.txt](../clb/prompts/card_generation.en.system.txt)

## 3 User 消息模板

[card_generation.en.user.txt](../clb/prompts/card_generation.en.user.txt)

## 4 占位符与调用约定

| 占位符 | 填入内容 |
|---|---|
| `{{domains_json}}` | 配置 `domains` 完整词条数组的 JSON 文本，例如 `["antibody-design","protein-design"]`。传完整配置数组，由模型从中选取命中项。 |
| `{{paper_text}}` | 当前提取结果对应 `text` 文件的原始文本。所有 `evidence[].quote` 必须逐字取自这段文本，不要清洗标点、空白或大小写。 |

- System 提示词放 `system` role，渲染后的用户消息放 `user` role。
- `paper_text` 必须与锚点定位使用的提取文本一致；`quote` 的逐字匹配与 `after` 的定位均由服务端完成。
- `keywords` 不在模型输出中：它由提取阶段从文章作者关键词识别，写入 `extractions.keywords` 并回写 `papers.keywords`（见 [PRD FR-203](product-requirements.md#fr-203)）。卡片生成任务不生成、改写、翻译或补写关键词；`domains` 仍由模型从配置词条中选取。
- 提示词约束不能代替服务端校验。模型返回后至少校验：JSON 结构（顶层恰为 `tldr`、`sections`、`domains`，不得含 `keywords`）；五个节的 key、heading 与顺序；`block.id` 唯一；`citations[].after` 在所属 `text` 中恰好出现一次；`evidence[].quote` 能在 `paper_text` 中逐字找到；`number` 候选的 `value`/`unit`；`domains` 是否来自配置白名单。任何一项不通过都不得写 `ok`。
- 全卡没有正文、任一非空段缺少有效锚点或必需证据无法唯一定位时，本次英文主卡片生成按失败处理，不得静默删证据、删句后写入成功。

## 5 局部修复（独立调用）

03 一次退回一批失败编号，02 按编号分别调用模型。`{{repair_input_json}}` 每次只填一段，不传整节、相邻段或其他错误段。示例：

```json
{
  "section_key": "results",
  "heading": "Results and evidence",
  "block": {
    "id": "b3",
    "text": "Follow-up lasted 12 months.",
    "citations": [{"after": "12 months.", "refs": ["a1"]}]
  },
  "evidence": [{
    "anchor_id": "a1", "kind": "number", "value": "12", "unit": "weeks",
    "source_file_id": "pdf1", "source_page": 6, "source_rect": null,
    "source_quote": "12 weeks", "source_text": "Follow-up lasted 12 weeks."
  }],
  "reason": "时间单位写错。",
  "issues": [{"quote": "12 months", "anchor_ids": ["a1"], "reason": "原文为 weeks。"}]
}
```

模型仅返回一个完整段落，保留 `id`，输出修正后的 `text` 和整段 `citations`，每处用 `evidence` 候选代替 `refs`。系统核对候选与该段原文、位置和引用覆盖，暂存成功段。每批最多提交一个新版，不按调用次数换版。

明确返回 JSON `null` 表示无法安全修复，保留原段并交 03 处理。空响应、格式错误、返回其他编号或多个段落是技术失败，只重试该段。

**System**

[card_repair.en.system.txt](../clb/prompts/card_repair.en.system.txt)

**User**

[card_repair.en.user.txt](../clb/prompts/card_repair.en.user.txt)

## 6 修改与留痕

- 修改提示词 = 修改 `clb/prompts/` 下的模板文件并提交评审，不是调接口或改数据库。已有卡片不会因改提示词自动重写；需要重写时按卡片重写流程生成新 `version`，旧卡按规则置 `superseded`。
- 当前 `cards` 表没有提示词版本字段；提示词版本随 Git 提交和应用发布版本追溯。若要做到逐卡片可审计，可在数据设计中为 `cards` 增加 `prompt_version` 或 `prompt_hash`（只存版本标识，不存提示词全文），并同步升级迁移和接口模型。

## 7 校验、翻译与问答的输入

| 占位符 | 服务端填入 | 输出检查 |
|---|---|---|
| `{{check_input_json}}` | 节标识与标题、完整段落、引用和本段全部锚点证据 | 核对 verdict、reason 和 issues。段外锚点或格式错误走技术重试，不写业务结论 |
| `{{marked_card_json}}` | 英文摘要、带固定中文标题的五节和插入编号标记的段落。标记到 refs 的映射留在本地 | 核对摘要、节与段落顺序、标记数量与顺序，恢复中文 after 与原 refs。失败不保存部分译文 |
| `{{qa_input_json}}` | 问题、回答语言、预算内入选的英文片段及其卡号、分块号和锚点 | 有结论时引用必须属于实际输入。失败保留检索快照，不将未校验答案交给用户 |

业务触发和重试见[接口设计](interface-design.md)。修改模板时同步核对输入字段、模型输出和失败分支。
