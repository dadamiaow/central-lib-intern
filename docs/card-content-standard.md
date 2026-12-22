# CLB 卡片内容规范

> 本文规定知识卡片的展示结构、英文主卡片交给 LLM 生成的内容，以及生成输出转成入库正文的规则。
>
> 产品规则见 [FR-301](product-requirements.md#fr-301)、[FR-302](product-requirements.md#fr-302)、[FR-303](product-requirements.md#fr-303) 和 [FR-506](product-requirements.md#fr-506)；字段定义见[数据与记录设计](data-design.md#cards)；接口模型见[接口设计](interface-design.md#32)。

## 1 展示结构

卡片详情按以下固定顺序展示：

1. **文献题名**：`papers.title`，即 `KnowledgeCard.title`。中英文视图都直接使用这个题名。
2. **元数据区**：文献类型、版本/状态、研究领域、标签、作者、年份、期刊/会议、DOI。
3. **一句话摘要**：`languages[].tldr`。
4. **五节正文**：`background`、`conclusions`、`results`、`methods`、`limits`；正文内带有可点击的引用锚点标记。
5. **引用锚点标记**：位于第 4 项正文中，按 `citations[]` 位置渲染为句末链接。点击后打开原文页；有坐标时高亮原文范围。

结构参考现有文献研读页的“研究背景与核心问题 → 核心结论 → 结果与证据 → 研究设计与方法 → 适用范围与局限”阅读顺序。知识卡片是文献的提炼层。

## 2 元数据区

元数据区固定展示以下八项，按此顺序排列；中英文视图共用同一元数据区。字段来自文献和卡片记录；除 `tags`、`domains` 来自英文主卡片生成并校验外，其余不由 LLM 生成。无值时显示 `—`，不得补造。

| 展示项 | 来源字段 | 显示规则 |
|---|---|---|
| 文献类型 | `KnowledgeCard.kind` | 按界面语言显示：`paper` 论文 / paper，`preprint` 预印本 / preprint，`patent` 专利 / patent，`dataset` 数据集 / dataset |
| 版本/状态 | `KnowledgeCard.stage`、`KnowledgeCardDetail.retracted_at` | `KnowledgeCard` 只返回当前版本，显示“当前版本 · 状态”；状态按 `stage` 的展示名显示。若 `retracted_at` 非空，状态显示“已撤稿” |
| 研究领域 | `KnowledgeCard.domains` | 只显示配置 `domains` 命中的领域词条；按 `domains` 数组顺序全部展示；空数组显示 `—` |
| 标签 | `KnowledgeCard.tags` | 只显示 LLM 生成的自由标签，独立于 `domains`；两个字段分别展示、各自去重；空数组显示 `—` |
| 作者 | `KnowledgeCard.authors[].name` | 按 `order` 升序显示全名，用“、”或“·”分隔；不缩写、不重排、不删改姓名；空数组显示 `—` |
| 年份 | `KnowledgeCard.year` | 显示四位年份 |
| 期刊/会议 | `KnowledgeCard.journal` | 显示登记值（期刊、会议或 arXiv 等）；为 `null` 时显示 `—` |
| DOI | `KnowledgeCard.doi` | 显示 DOI 文本，可链接到 `https://doi.org/<doi>`；为 `null` 时显示 `—`，不得用 arXiv 号或 PMID 冒充 |

`stage` 的展示名沿用数据设计：

| `stage` | 中文 | English |
|---|---|---|
| `identified` | 已识别 | Identified |
| `archived` | 已归档 | Archived |
| `extracted` | 已提取 | Extracted |
| `carded` | 已建卡 | Carded |
| `checked` | 已校验 | Checked |
| `reviewed` | 已复核 | Reviewed |
| `indexed` | 已索引 | Indexed |

`tags` 与 `domains` 在存储、接口和展示上都分开：`tags` 是模型自由标签，`domains` 是配置命中的领域词条。现有的标签过滤入口同时匹配这两个字段，不改变请求参数名。

## 3 LLM 生成内容

英文主卡片由 LLM 读取当前提取内容生成；中文译本只翻译英文主卡片，不重新读取 PDF、不生成标签、不生成证据。模型输出必须是一个 JSON 对象，顶层字段如下：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `tldr` | string | 是 | 一句英文摘要；直接给出核心问题的主要结论（含必要的对象或限定），不写成“本文研究了……”式的主题说明；不超过 60 个英文词 |
| `sections` | array<Section> | 是 | 固定五节，按 §3.2 的 key 和顺序；每节含 `key`、`heading`、`blocks` |
| `tags` | array<string> | 是 | 1–5 个英文自由标签，使用小写 kebab-case；不含重复值；只存自由标签 |
| `domains` | array<string> | 是 | 从输入中给定的配置 `domains` 中原样选取，可为空数组；不得创造配置中没有的词条；只存领域命中项 |

模型顶层输出只包含上表字段；`kind`、`stage`、`authors`、`year`、`journal`、`doi` 等文献元数据由系统填入，`refs`、`anchor_id`、页码和坐标由系统定位后写入，中文正文由翻译任务生成。

### 3.1 顶层输出示例

```json
{
  "tldr": "<一句英文摘要>",
  "sections": [
    {
      "key": "background",
      "heading": "Background and research question",
      "blocks": [
        {
          "id": "b1",
          "text": "<英文段落>",
          "citations": [
            {
              "after": "<正文中唯一出现的文本>",
              "evidence": [
                {"kind": "text", "quote": "<原文中的连续摘录>"}
              ]
            }
          ]
        }
      ]
    },
    {"key": "conclusions", "heading": "Main conclusions", "blocks": []},
    {"key": "results", "heading": "Results and evidence", "blocks": []},
    {"key": "methods", "heading": "Study design and methods", "blocks": []},
    {"key": "limits", "heading": "Scope and limitations", "blocks": []}
  ],
  "tags": ["affinity-maturation", "influenza"],
  "domains": ["antibody-design", "protein-design"]
}
```

占位内容仅用于展示字段形状；实际生成值必须符合 §3.2 的内容规则和 §4 的证据规则。

### 3.2 五节固定结构

五节的 `key`、显示标题和顺序如下。英文主卡片使用英文 `heading`；中文译本使用对应的中文标题。不得增删节、换序、改名或在节内再建子节。

| `key` | 中文标题 | English heading | 写什么 | 不写什么 |
|---|---|---|---|---|
| `background` | 研究背景与核心问题 | Background and research question | 已知背景、知识缺口、本文的研究对象与核心问题或目的 | 本文的结果或结论、与本篇无关的领域综述 |
| `conclusions` | 核心结论 | Main conclusions | 直接回答研究问题的 1–3 条结论；保留比较对象、方向和适用条件 | 没有结果支撑的新结论；把作者解释写成观察；`tldr` 的逐字重复 |
| `results` | 结果与证据 | Results and evidence | 主要结果、对照、样本量或分母、指标、单位、不确定性和有意义的阴性结果；按研究问题组织 | 方法步骤的完整复述、与方法无关的讨论、超出数据的泛化 |
| `methods` | 研究设计与方法 | Study design and methods | 研究设计、样本或数据来源、分组与对照、处理或测量、分析方法 | 研究结果或结论、完整实验流程、与解读无关的细节 |
| `limits` | 适用范围与局限 | Scope and limitations | 研究范围、外推边界、作者报告的局限、证据不足或未解决的问题 | 新结果、没有原文依据的批评、把推断写成作者陈述 |

- 每节 1–4 个 block；某节没有原文支持的内容时 `blocks` 为空数组，不写空话占位；展示层隐藏空节。
- 一个 block 是一个自然段，只表达一个中心内容；建议 1–3 句。`text` 为纯文本自然语言，不写 Markdown 标题、列表或 HTML。
- `id` 在卡片内唯一，按阅读顺序取 `b1`、`b2`……；中文译本必须保留英文的 block id。
- 各节按自己的阅读任务分工：`results` 给证据和读数，`conclusions` 做综合判断，`methods` 不混入结果，`limits` 不复述结果。
- 保持原文献的比较、单位、分母、否定、不确定性和推断强度；不把相关写成因果，不把单组观察写成普遍结论。

### 3.3 标签与领域

- `tags` 是 1–5 个**英文自由标签**，统一使用小写 kebab-case（如 `antibody-design`）；标签可来自研究对象、方法、机制或主题，不要求出现在配置 `domains` 中。
- `domains` 只能从输入提供的 `clb-config.yaml` `domains` 中原样选取；没有命中时返回空数组。
- `tags` 与 `domains` 在输出、存储、接口与展示中分别独立、各自去重。中文译本不重新生成标签或领域。

## 4 内嵌引用与入库结构

### 4.1 内嵌引用位置

LLM 在每个 block 的 `citations` 数组中给出引用位置，每个元素结构如下：

| 字段 | 说明 |
|---|---|
| `after` | 本 block 的 `text` 中一处唯一的连续文本；在它之后插入该条引用标记。应包含完整句子的结尾标点，且在该 block 中只出现一次 |
| `evidence` | 支撑该处判断的原文证据候选数组；至少一个候选，结构见 §4.2 |

- `citations` 按正文中的出现顺序排列；不得指向 `text` 中不存在的文本，也不得用同一 `after` 重复定位。
- 含具体数字、比较结果、结论或局限的句子必须有可定位的 `evidence`；纯过渡性文字不得承载具体事实或结论。
- 一个引用位置可以包含多个证据候选，用于分别支撑多个判断。系统按 [FR-303](product-requirements.md#fr-303) 在原文定位后建立锚点，并在最终 `body_json` 的该元素中写入 `refs`；`after` 不变。
- 页面在 `after` 之后显示可点击的引用锚点标记。点击后打开原文页；有坐标时高亮 `source_rect`。
- 无法定位的证据候选不得写入 `refs`。如果某个引用位置的必需证据候选全部无法定位，本次英文主卡片生成失败并进入失败重试，不得静默删掉证据后写成 `ok`。

### 4.2 证据候选

| 字段 | 适用 `kind` | 说明 |
|---|---|---|
| `kind` | 全部 | `text`（文字依据）或 `number`（数字依据） |
| `quote` | 全部 | 原文中的连续摘录，必须逐字匹配；不得用省略号拼接、同义改写或自己总结 |
| `value` | `number` | 数字的原文表达（字符串），保留比较号、范围、分母和有效数字，如 `0.87`、`< 0.05`、`7/10` |
| `unit` | `number` | 原文单位（字符串）；无单位时为 `null` |

`number` 候选的 `quote` 必须包含对应数字表达；`text` 候选不填 `value`、`unit`。

### 4.3 入库结构

`cards.body_json` 的 `schema` 为 `2`，只保存最终正文，不保存 `evidence` 候选：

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

- `body_json` 的节 key、顺序和 block id 与生成输出一致。
- 锚点引用放在 `citations[].refs` 中，且只能引用同一英文主卡片的锚点。
- 中文译本的 `body_json` 保留英文的节 key、block id、`citations` 数量与顺序、`refs`、数字和单位；把 `after` 换成中文正文中同样唯一的对应文本，并翻译摘要、节标题和正文。中文不新增证据或标签。

## 5 校验与常见错误

生成或翻译任务写 `ok` 前至少校验：

- 顶层字段为 `tldr`、`sections`、`tags`、`domains`；`tags` 为 1–5 个不重复的 lowercase-kebab-case，`domains` 只含输入 `domains` 的精确值。
- `sections` 恰好包含五个固定 key，顺序正确；`heading` 与语言对应；每个 block 的 `id` 唯一，`text` 非空。
- 每个 `citations[].after` 在所属 block 的 `text` 中恰好出现一次；`citations` 按出现顺序排列；每个 `citations[].evidence` 结构合法。
- 每个引用位置定位成功后，`citations[].refs` 才写入；`number` 候选有 `value`/`unit`（无单位为 `null`）。
- 中文译本保留英文的节 key、`heading` 的语义、block id、`citations` 数量与顺序、`refs`、数字和单位；`after` 为中文正文中的唯一文本。
- 输出不符合上述要求时不得写 `ok`；按失败处理并重试，仍失败则进入失败队列。不得通过静默删节、删证据或补造元数据使校验通过。
