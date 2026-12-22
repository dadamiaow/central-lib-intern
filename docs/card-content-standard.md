# CLB 卡片内容规范

> 本文规定知识卡片的展示结构、英文主卡片交给 LLM 生成的内容，以及生成输出转成入库正文的规则。
>
> 产品规则见 [FR-301](product-requirements.md#fr-301)、[FR-302](product-requirements.md#fr-302)、[FR-303](product-requirements.md#fr-303) 和 [FR-506](product-requirements.md#fr-506)；字段定义见[数据与记录设计](data-design.md#cards)；接口模型见[接口设计](interface-design.md#32)。
>
> 模型调用使用的 system 提示词、user 消息模板和占位符约定见[卡片生成提示词](card-generation-prompt.md)。

## 1 展示结构

卡片详情按以下固定顺序展示；各区域的详细展示规则见 §6.2。

1. **文献题名**：`papers.title`，即 `KnowledgeCard.title`。中英文视图都直接使用这个题名。
2. **元数据区**：文献类型、版本/状态、研究领域、关键词、作者、年份、期刊/会议、DOI。
3. **一句话摘要**：`languages[].tldr`。
4. **五节正文**：`background`、`conclusions`、`results`、`methods`、`limits`；正文内带有可点击的引用锚点标记。
5. **引用锚点标记**：位于第 4 项正文中，按 `citations[]` 位置渲染为句末链接。点击后打开原文页；有坐标时高亮原文范围。

结构参考现有文献研读页的“研究背景与核心问题 → 核心结论 → 结果与证据 → 研究设计与方法 → 适用范围与局限”阅读顺序。知识卡片是文献的提炼层。

## 2 元数据区

元数据区固定展示以下八项，按此顺序排列；中英文视图共用同一元数据区。字段来自文献和卡片记录：`keywords` 是提取阶段从文章识别的作者关键词，`domains` 来自英文主卡片生成并校验，其余不由 LLM 生成。无值时显示 `—`，不得补造。

| 展示项 | 来源字段 | 显示规则 |
|---|---|---|
| 文献类型 | `KnowledgeCard.kind` | 按界面语言显示：`paper` 论文 / paper，`preprint` 预印本 / preprint，`patent` 专利 / patent，`dataset` 数据集 / dataset |
| 版本/状态 | `KnowledgeCard.stage`、`KnowledgeCardDetail.retracted_at` | `KnowledgeCard` 只返回当前版本，显示“当前版本 · 状态”；状态按 `stage` 的展示名显示。若 `retracted_at` 非空，状态显示“已撤稿” |
| 研究领域 | `KnowledgeCard.domains` | 只显示配置 `domains` 命中的领域词条；按 `domains` 数组顺序全部展示；空数组显示 `—` |
| 关键词 | `KnowledgeCard.keywords` | 显示文章自己的作者关键词，保留原文语言、大小写、写法和顺序，不翻译、不改写；独立于 `domains`；两个字段分别展示、各自去重；空数组显示 `—`，不得用模型补词 |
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

`keywords` 与 `domains` 在存储、接口和展示上都分开：`keywords` 是文章自己的作者关键词（不由模型生成），`domains` 是配置命中的领域词条。现有的关键词过滤入口同时匹配这两个字段，不改变请求参数名。

## 3 LLM 生成内容

英文主卡片由 LLM 读取当前提取内容生成；中文译本只翻译英文主卡片，不重新读取 PDF、不生成领域、不生成证据。文章作者关键词由系统另行保存，不在模型输出中。模型输出必须是一个 JSON 对象，顶层字段如下：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `tldr` | string | 是 | 一句英文摘要；直接给出核心问题的主要结论（含必要的对象或限定），不写成“本文研究了……”式的主题说明；不超过 60 个英文词 |
| `sections` | array<Section> | 是 | 固定五节，按 §3.2 的 key 和顺序；每节含 `key`、`heading`、`blocks` |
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

### 3.3 作者关键词与领域

- `keywords` 不由 LLM 生成，直接使用文章自己的作者关键词。提取阶段从文章正文的作者关键词段（如 `Keywords`、`Key words`、`Index terms`、`关键词`）识别，写入 `extractions.keywords`；提取成功时以最新成功提取为准回写 `papers.keywords`。保留原文的语言、大小写、词形和顺序，只去掉首尾空白和列表分隔符，去重只去掉完全相同的重复项；不翻译、不改写、不转 kebab-case、不扩充。文章没有作者关键词时为空数组 `[]`，不得用模型补词，也不设 1–5 个的数量限制。
- `domains` 由英文主卡片生成时从输入提供的配置 `domains` 中原样选取；没有命中时返回空数组。`keywords` 不要求在 `domains` 中，`domains` 也不从 `keywords` 推断。
- `keywords` 与 `domains` 在存储、接口与展示中分别独立、各自去重。中文译本不生成或翻译关键词，也不重新生成领域。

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
- 中文译本的 `body_json` 保留英文的节 key、block id、`citations` 数量与顺序、`refs`、数字和单位；把 `after` 换成中文正文中同样唯一的对应文本，并翻译摘要、节标题和正文。中文不新增证据或关键词。

## 5 校验与常见错误

生成或翻译任务写 `ok` 前至少校验：

- 顶层字段恰为 `tldr`、`sections`、`domains`，没有 `keywords`；`domains` 只含输入 `domains` 的精确值。`papers.keywords` 来自提取阶段识别的文章作者关键词，不由本任务生成或改写。
- `sections` 恰好包含五个固定 key，顺序正确；`heading` 与语言对应；每个 block 的 `id` 唯一，`text` 非空。
- 每个 `citations[].after` 在所属 block 的 `text` 中恰好出现一次；`citations` 按出现顺序排列；每个 `citations[].evidence` 结构合法。
- 每个引用位置定位成功后，`citations[].refs` 才写入；`number` 候选有 `value`/`unit`（无单位为 `null`）。
- 中文译本保留英文的节 key、`heading` 的语义、block id、`citations` 数量与顺序、`refs`、数字和单位；`after` 为中文正文中的唯一文本。
- 输出不符合上述要求时不得写 `ok`；按失败处理并重试，仍失败则进入失败队列。不得通过静默删节、删证据或补造元数据使校验通过。

## 6 分节内容与展示

### 6.1 分节内容标准

每节承担一个阅读任务。读者读完每节应能回答下表的问题；不满足“写什么”或出现“不应出现”的内容时，应改写或删除，不得靠校验放行。block 数、句数和证据规则见 §3.2、§4。

| key | 读者读完应知道 | 写什么 | 不应出现 |
|---|---|---|---|
| `background` | 为什么研究这个问题，作者具体要回答什么 | 研究对象；已有证据或方法能解释什么、还不能解释什么；尚未解决的具体缺口及其意义；作者采用的比较或分析。按“已知 → 缺口 → 本文问题”推进，明确既往工作的归属。 | 只堆术语；把研究目的写成向读者提问；提前写入本文结果或结论；把作者引用的既往发现写成本文结果；与本篇无关的领域综述。 |
| `conclusions` | 本文给出的主要答案，以及在什么条件下成立 | 直接回应 `background` 提出的问题；1–3 条主要发现，每条说明对象、比较条件、指标或定性发现、方向和关键读数及适用范围；关键阴性结果、效果消失或方向反转要写明。 | 只写“有效”或“表现更优”；把单组观察写成组间直接比较；把相关写成因果；把预测或单一条件的验证外推到其他对象；逐字重复 `tldr`；写没有结果支撑的新结论。 |
| `results` | 每个主要问题测了什么、和什么比、读数是什么、什么条件会改变解读 | 围绕研究问题组织内容，按最能清楚呈现比较与证据的顺序排列。每个关键比较说明比较双方、条件、指标、分母、单位、代表性读数和误差或不确定性；保留关键对照、有意义的阴性结果和例外；原文、图注、补表的读数或口径不一致时，写出差异及各自来源。 | 用方法名称代替结果；漏掉关键对照、面板、分母、阴性或例外；把参与人数当作观测次数；引文只指向相邻段落却无法支持当前结果；完整复述方法步骤；超出数据的泛化。 |
| `methods` | 证据是怎样产生的，哪些设计或分析决定如何解读结果 | 按数据集或实验分支组织；研究对象与样本或数据来源、纳入与排除、分组与对照、处理或测量、分析方式、输出指标及独立分析单位；影响解读的关键阈值、软件、参数或对照要说明用于哪一步；只在结果、图注或附件出现的方法细节要注明来源。 | 只罗列技术名词；把一组的处理、测量条件或样本量套用到其他组；把借用的数据或既往方法写成本文自行采集或验证；写结果或结论；与解读无关的完整实验流程。 |
| `limits` | 结论覆盖到哪里、哪些还不能说、现有证据仍支持什么 | 已覆盖的对象、材料、条件和终点；尚未验证的范围；每个实质性局限写清“受什么条件限制 → 影响哪条结论 → 现有证据仍支持什么”；区分作者自述、根据证据划定的范围、未测试、未报告和本次未取得的材料。 | 用“还需要更多研究”代替具体边界；把未测写成阴性；把附件未取得写成作者未报告；声称已排除研究设计无法排除的解释；写新结果或没有原文依据的批评；把推断写成作者陈述。 |

- **不跨节重复**：`background` 只铺垫，`conclusions` 只给综合结论，`results` 只报告比较和读数，`methods` 只说明产生证据的设计，`limits` 只说明边界；同一判断不在多节换说法重复陈述。
- **排序**：`conclusions` 按重要性排列；`results` 按研究问题或论证顺序推进；`methods` 的分支与结果对应；`limits` 按对结论影响的大小排列。
- **段首**：每个 block 的首句直接给出本段的判断或比较，不用“结果如图所示”“如下表所示”式空句开篇；一个 block 只讲一个中心内容，不用相邻句或相邻 block 的证据补足本句。
- **对照与口径**：按研究实际报告样本量、分母、单位、范围、误差或定性依据；区分直接观察、本文计算、作者解释、引用的既往发现和待验证的推断。
- **证据冲突**：原文、图注、补表等来源的读数、归属、单位或标签不一致时，在对应的 `results` 或 `limits` block 中保留各自说法及出处，不能合成一个读数或只选有利于结论的一侧。
- **本期形态**：分节正文只用 `text` 自然段，不增加子标题、表格、列表或图片 block；如需这些形式，须先升级 `body_json` schema、渲染和翻译规则。

### 6.2 展示形式

卡片详情是一页固定顺序的单卡片。区域顺序为：文献题名 → 元数据区 → 一句话摘要 → 五节正文；正文中的引用标记见下表。不得增删、换序或把 `tldr`、`conclusions` 合并进其他区域。视觉样式（字体、颜色、间距、响应式断点）由前端决定，但不得改变下列信息层级和可见内容。

| 区域 | 内容来源 | 展示规则 |
|---|---|---|
| 文献题名 | `KnowledgeCard.title` | 页面顶部一级标题；中英文视图共用同一题名，不在正文中重复。 |
| 元数据区 | `KnowledgeCard` 的八项元数据 | 按 §2 的顺序展示；中英文共用，`keywords` 按作者原文展示，不翻译；无值显示 `—`。 |
| 一句话摘要 | 当前语言视图的 `tldr` | 位于元数据区之后、五节正文之前，作为独立单段突出展示；不附加引用标记，不改写。 |
| 分节导航（可选） | 有内容的 `sections[].key`、`sections[].heading` | 只列有内容的节，按固定顺序链接到对应节；它是界面导航，不写入 `body_json`，不构成额外章节。 |
| 五节正文 | 当前语言 `body_json.sections` | 按固定顺序；只显示 `blocks` 非空的节，空节连同标题一起隐藏，不显示占位；标题用当前语言 `heading`，不显示 `key`、不加编号、不新增子标题；每个 block 渲染为一个正文自然段，默认展开，不渲染成列表、表格或折叠块。 |
| 引用标记 | `citations[].after`、`citations[].refs`、`anchors` | 在 `after` 文本之后显示一组可点击的引用标记（同一个 citation 的多个 `refs` 可对应多个标记）；正文 `text` 本身不写标记文字；点击后定位到对应锚点的 PDF 页，有 `source_rect` 时高亮原文范围；中文视图复用英文主卡片的 `refs` 和锚点。 |
| 语言切换 | `KnowledgeCard.languages` | 在同一张卡片内切换中/英文；只切换 `tldr`、节 `heading`、block `text` 和 `citations[].after`，题名、元数据、锚点和 `refs` 不变。中文译本不可用时只显示英文，不提供伪造的中文视图。 |

- 正文区域不显示 `key`、`block_id`（`b1` 等）、`evidence` 候选、锚点编号、`refs` 等内部字段；它们只用于跳转和校验。
- `sections` 内的 `blocks` 为空数组时整节隐藏，但 `sections` 数组和 `body_json` 仍保留五个固定 key，展示层不得改动数据。
- 引用标记不得插入或改写正文句子；一个句子的正文仍以 `after` 之后的标记为引用入口，中文视图的 `after` 必须与中文句子逐字对应。
