# CLB MVP 开发计划（边做边学）

> 这不是完整首期的缩略版，而是主链的一条纵向切片。目的：两个人按步骤弄懂每个环节的细节，每一步跑通、验收后再进入下一步。
>
> 业务规则以[产品需求文档](../01-需求/product-requirements.md)为准，字段以[数据与记录设计](../02-设计/data-design.md)为准，接口以[接口设计文档](../02-设计/interface-design.md)为准，工程约定以[工程规范](../03-工程规范/engineering-standards.md)为准。本文件只记录 MVP 的取舍和推进顺序；与主文档有意的差异写在这里，后续再回写主文档。
>
> 集群与部署约定见[集群使用规范](../05-运维参考/cluster-guide.md)。

## 1. 目标

上传一篇 PDF → 用 MinerU API 提取正文、页码与坐标 → 生成中文知识卡片和原文锚点 → 自动校验锚点 → 卡片向量化 → 检索并带出处问答。

完成标准：能用 1–2 篇真实论文从上传走到带出处的问答，每一步在数据库里都能查到产物。

实现约束：MVP 是主设计的**实现子集**——接口路径、请求/响应 DTO、表字段、状态枚举与约束沿用数据设计和接口设计；只减少实现范围，不为赶进度改契约或另起一套简化设计。

## 2. 范围

**做（主链）**

- 上传 PDF（`API-108`，写 `intake`）、按 `sha256` 判重、建 `papers`
- MinerU API 提取正文、页码坐标与图片（`main.md`、`layout.json`，图表图片登记到 `files` 与 `extractions.assets`）
- LLM 生成中文卡片（固定四节 + evidence 引文）
- 用 evidence 在原文定位，建 `anchors`
- LLM 逐锚点校验（`pass` / `fail`）
- 卡片切块 + Qwen3-Embedding-0.6B 向量化（每次全量重建）
- 向量检索 + 带引用问答
- 失败记录与人工重试

**先不做**

- 订阅、版本族与版本替换复核、人工复核工单、项目、标签过滤与项目关联
- 自动重试退避、超时巡检、复杂断点恢复（MVP 只做失败记录 + 人工重试）
- 增量构建、索引回退、备份恢复、撤稿、人工改判
- 英文卡片（表结构保留 `lang`）
- 自建 VLM / OCR 模型（PDF 解析统一交给 MinerU API，按需传 `is_ocr`）、图表/表格的锚点与展示
- 完整前端页面（先用 FastAPI `/docs` 联调，最后按需加最小只读页）

## 3. 技术选型

| 项        | 选择                                              | 说明                                                                                                                  |
| --------- | ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| 语言/框架 | Python 3.12、FastAPI、Pydantic v2                 | 与工程规范一致                                                                                                        |
| 数据库    | SQLite + SQLAlchemy 2 + Alembic                   | 单文件，直接看表调试                                                                                                  |
| PDF 解析  | MinerU 精准解析 API v4（`mineru.net`）          | 云端返回 Markdown + 带页码/坐标的 JSON；本地文件走预签名上传 → 轮询 → 下载 zip；Key 只放环境变量 `MINERU_API_KEY` |
| 向量库    | sqlite-vec（本地 `vector_root/vectors.sqlite`） | 向量不进远程集群                                                                                                      |
| 调度      | APScheduler + ThreadPoolExecutor                  | 进程内，扫描表状态推进                                                                                                |
| 外部调用  | httpx                                             | 显式超时，失败写 `failures`                                                                                         |
| 测试      | pytest + fake 适配器                              | 默认测试不访问网络                                                                                                    |
| 流程编排  | **纯 Python 步骤函数 + 业务表状态**         | 不用 LangGraph；以后问答需要循环/分支时再局部引入                                                                     |
| 前端      | 暂不做，FastAPI `/docs` 联调                    | 需要展示时再选 Streamlit 或单页 HTML                                                                                  |

**流程编排的取舍**：文档已规定 `papers.stage`、`extractions.status`、`cards.status`、`failures` 是状态来源。按环节拆成幂等的推进步骤，每步查表决定下一步：收件/提取链由 `advance_intake` 推进，卡片链由 `pipeline.advance_paper(paper_id)`（卡片生成 → 校验 → uncertain 修复）推进，人工重试按 `failures.module` 走同一步骤；重启或重试时从最早未完成步骤继续。这样不用维护两套状态，也方便理解每一步（不用 LangGraph 的原因见此前讨论）。

## 4. 模型分工

| 步骤                           | 模型                                            | 位置                                          |
| ------------------------------ | ----------------------------------------------- | --------------------------------------------- |
| 卡片生成 / 自动校验 / 问答     | DeepSeek V4.1 Flash 1214（阿里 Token Plan API） | 外部 HTTPS API                                |
| 索引与查询向量化               | Qwen3-Embedding-0.6B（1024 维）                 | 集群单张 4090（vLLM/TEI；也可先跑 CPU）       |
| PDF 解析（正文/版式/坐标/OCR） | MinerU 精准解析 API（v4，默认 `pipeline`）    | `mineru.net` 云端 API（`MINERU_API_KEY`） |

- LLM 走 OpenAI 兼容 `/chat/completions` 的适配器 `adapters/llm.py`；MinerU 走 `adapters/extractors/mineru.py`。Key 只放环境变量，`.env` 不入库（已在 `.gitignore`），提供 `.env.example`。
- MinerU 调用流程（本地文件）：`POST /api/v4/file-urls/batch` 申请上传链接 → `PUT` 原文件 → 轮询 `GET /api/v4/extract-results/batch/{batch_id}` 直到 `done` → 下载 `full_zip_url`。MVP 一次只提交一篇，失败/超时写 `failures`。
- 结果 zip：取 Markdown（如 `full.md`）存为 `main.md`；取含 `page_idx` 与 `bbox` 的 `*_content_list.json`（或 layout/middle JSON）归一化为 `layout.json`；图片可一并保存但不做图表锚点。**实际文件名、字段和 bbox 坐标系先用一篇样本跑出来确认**再定契约；`bbox` 原样记录并注明坐标系（content_list 常见为 0–1000 归一化）。
- MinerU 限制（以在线文档为准）：单文件约 200 MB / 200 页、有每日页数额度；`is_ocr`、`enable_formula`、`enable_table`、`language`、`model_version` 由配置传入。
- 模型名、`base_url`、超时都进 `clb-config.yaml`；实际模型名写入 `cards.model`、`checks.model`、`chat_log.model`。
- 卡片生成要求结构化 JSON：优先用接口的 `response_format`/JSON schema，拿到文本后一律过 Pydantic 校验；校验失败按失败处理。
- 换 Embedding 模型、维度、instruction 或切块参数必须全量重建索引；换 LLM 不需要。
- 原文会发送到外部 LLM API，使用前确认文献内容允许出本机。

配置示意（具体地址和模型 ID 以 Token Plan 控制台为准）：

```yaml
models:
  card:
    provider: openai-compatible
    base_url: "${LLM_BASE_URL}"
    api_key_env: LLM_API_KEY
    name: deepseekv4.1-flash1214
    version: "1214"
  check:
    provider: openai-compatible
    base_url: "${LLM_BASE_URL}"
    api_key_env: LLM_API_KEY
    name: deepseekv4.1-flash1214
    version: "1214"
  qa:
    provider: openai-compatible
    base_url: "${LLM_BASE_URL}"
    api_key_env: LLM_API_KEY
    name: deepseekv4.1-flash1214
    version: "1214"
  embed:
    provider: vllm
    base_url: "${EMBED_BASE_URL}"
    api_key_env: null
    name: Qwen3-Embedding-0.6B
    version: "0.6B"
    dim: 1024
    batch_size: 16
    timeout_seconds: 60

search:
  chunk_max_tokens: 512
  chunk_overlap_tokens: 64
  top_k_default: 20
  top_k_max: 50
  qa_context_max_tokens: 12000

extraction:
  provider: mineru
  base_url: "https://mineru.net"
  api_key_env: MINERU_API_KEY
  model_version: "pipeline"   # 以 MinerU 文档为准
  is_ocr: false
  enable_formula: true
  enable_table: true
```

## 4.1 领域适配：抗体设计文献

`work/raw` 的 6 篇样本都是 TfR1/抗体相关（18–31 页，图表和补充材料很多），提前定好这些做法：

- **`layout.json` 存带类型的块**：每块至少含 `page`、`block_id`、`type`（text/title/table/image/equation/caption）、`text`、`bbox`、`caption`、`asset_ref`、`source_ref`；同时保留 MinerU 原始 `*_content_list.json`/middle JSON，不要只留归一化版本。块类型保留 MinerU 原始判断（`text_level` 记为 `title`，供 metadata 标题提取等使用），但只当作提示，不能当作硬约束：若 `title` 块过长（>160 字符）或以句末标点（`.。;；!！?？…`，忽略末尾闭合引号/括号和 MinerU 行内标签）结尾，附加 `type_warning='title_looks_like_body'` 作为诊断，不直接失败也不改 `type`；卡片 prompt 显示“类型可疑”，以 quote 实际所在块为准。
- **按块引用**：卡片生成把带 `block_id` 的块交给模型，`evidence` 返回 `source_block_id + quote`；服务端在该块内核对引文，定位不到即失败。比“只给 quote 再全文搜索”更能扛连字符、上下标和同义词。卡片段落按主题或论证组织，可以综合多个原文块；同一段落引用多个原文块时给多条 evidence、每条各自生成锚点，不按原文块把段落拆碎。
- **图表资产先存后用**：MinerU 返回的 `image`/`chart`/`table` 图片按原文阅读顺序落到 `extracted_root/<slug>/<extraction_id>/figures/fig-NN.*`、`tables/table-NN.*`，并在同一次数据库事务中登记 `files`（`role=figure|table`）与 `extractions.assets`（`kind=figure|table`、`page`、`caption`、`file_id`，按阅读顺序）。`caption` 取 MinerU 返回的图注/表注，缺失留空；原始 zip/JSON（含表格 HTML、完整图注）与 images 仍留在 `mineru/` 子目录备查。MVP 不展示、不建图表锚点、不做图注配对；`anchors.kind` 以后扩 `table`/`figure`，指向 `asset_id + page + bbox`，`quote` 用图注/表头。
- **术语表**：新增 `glossary.yaml`（`canonical`、`display`、`aliases`、`kind`），先放 TfR1/TFRC/CD71、KD、EC50、SPR、BLI、FcRn、BBB、ADC/AOC 等；用于卡片 prompt 统一译名、tags 别名归并、查询扩展。`clb-config.yaml` 的 `domains` 扩到抗体设计相关词（antibody-design、blood-brain-barrier-delivery、transferrin-receptor、ferroptosis 等）。原文 `quote` 不改写。
- **抗体证据约定**：数字证据带 `value`、`unit`、`quote`，保留原文数值与单位，不做换算；不单独存 `assay`/`species`（原文未落库、没有消费方），检测方法与物种等条件由卡片正文保留、并由校验模型对照原文块核对；校验规则写明数值/单位/构念/物种不一致即 `fail`；`uncertain` 保持三态、按 FR-401 只校验锚点对应陈述；结果节应覆盖主要图表的定量结论，而不只是摘要。
- **分块与检索**：卡片保留原始英文术语/缩写并带中文说明；按段落/章节切块并记 `section`；查询前做别名扩展；hybrid 关键词/标签检索、图注分块后置。
- **小评测集**：从 6 篇中选 2–3 篇（机制类、抗体 PK/递送类、AOC 类各一），人工标注每篇 3–5 个关键数字/结论及页码/图号，后续每次改 prompt/切块都用它回归：锚点定位率、校验正确率、引用命中率。阶段 5 真实数据暴露的问题已固化为四类离线回归用例（`tests/fixtures/prompt_regression.json` + `tests/test_prompt_regressions.py`）：标题/正文混淆、真实正文加 `text_level=1` 模拟误标、段落多锚点、正文未写数字证据；其中误标用例明确是构造输入，其余布局块、卡片段落和证据取自真实提取/运行结果。
- **改 prompt 后的固定回归清单**：1）运行 `tests/test_prompts.py` 和 `tests/test_prompt_regressions.py`；2）不要覆盖 `data/`，在临时配置/数据库中用两篇已入库论文的布局重跑 card/check 样本；3）人工抽查标题/正文块引用、同段多锚点的校验范围、数字证据是否在卡片正文与原文中都出现；4）确认 anchors 全部 verified 且没有未解释的 `uncertain`/`fail`，并记录抽查结果。
- **数据与配额**：`work/` 原始 PDF 不进 Git（已加入 `.gitignore`）；MinerU 结果 zip、JSON、图片落盘复用；6 篇约 130 页，避免重复提交同一篇。
- **样本实测（2026-12-18，`03-2026-malecova-aoc1020-fshd.pdf`，17 页，`pipeline` + `is_ocr=true`）**：约 20 秒完成；zip 含 `full.md`、`*_content_list.json`（210 块：text 142、chart 26、image 3、header 18、page_number 16、list 3 等）、MinerU 原始 `layout.json`、`images/`。MinerU 原始 `layout.json` 的 `bbox` 是 PDF 点（page_size 612×792），`content_list` 的 `bbox` 是 0–1000 归一化（每轴独立）；MVP 输出的 `layout.json` 用页尺寸把 bbox 换算成 PDF 点。chart/image 的 caption 字段可能是空列表，需要按同页邻近 text 块回填。预签名上传 URL 的 PUT 必须显式带空 `Content-Type`，否则返回 403 `SignatureDoesNotMatch`。样例产物在 `work/mineru-sample/`（不入库）。
- **MVP 实现子集**：`layout.json` 块的字段保留完整契约（`type`/`caption`/`asset_ref` 等），实现时先只产出和使用 `type in {text, title, list}` 的块（跳过 header/footer/page_number/page_footnote、chart、image、table 和参考文献）；图表图片另外通过 `files` 与 `extractions.assets` 登记（见上条），但 MVP 不做图表锚点、不做图注配对，`layout.json` 暂不产出图表块和 bbox；原始 zip/JSON 与 images 放在 extraction 目录的 `mineru/` 子目录备查。术语表先放 10 个核心词或直接写进 prompt，不作为阶段 1 的阻塞项；离线 prompt 回归用例已在阶段 5 补齐，真实模型评测集后续再补。

## 5. MVP 数据表与实现边界

**契约原则**：MVP 是主设计的实现子集，不是另一套简化设计。表、字段、约束、状态枚举、接口路径和响应结构都沿用数据设计与接口设计；只实现主链需要的部分，没做的功能按原设计后续补齐，不先改瘦字段或另写一套接口。

- 阶段 0 直接按数据设计建全 17 张表（字段、唯一约束、索引按附录；包括暂不使用的 `reviews`、`projects`、`project_papers`、`subscriptions`、`backups`），后续开发补服务和接口，不返工表结构。
- MVP 实现服务的表：`intake`、`papers`、`files`、`extractions`、`cards`、`anchors`、`checks`、`card_chunks`、`card_vectors`、`index_builds`、`chat_log`、`failures`；其余表先空着。

MVP 实现边界（只限定范围，不改契约）：

- **入口**：唯一文件投递入口为 `API-108 POST /intakes`（原 `API-103 POST /intake/file` 与临时路径 `/intakes/file` 已移除，不保留兼容别名）；查询用 `API-104 GET /intakes/{intake_id}` 与 `API-105 GET /intakes`。所有入口必须先取得并校验 PDF/本体文件；文件落盘并算好 `file_sha256` 后才写 `intake`，后台统一流程再建 `papers`。无文件的 DOI/URL/订阅项只做前置解析或提示补传，不写 `intake`；`by_doi`/`by_link`/`by_subscription` 的 `prepare` 入口（API-107）与 API-106 后置。不新增 `/papers/upload` 这类替代接口。
- **元数据与判重**：`intake` 创建后先读取 PDF 轻量 evidence（XMP/Info/首页文本，可选外部元数据），写 `metadata_json`、`metadata_status`、`doi_status`、`doi_source`；`kind` 无法判断时不默认写 `paper`，按 `incomplete_metadata` 处理。判重先实现 `file_sha256 + DOI`，PMID/arXiv/标题族后补（`dedup_by` 字段保留）。完整 MinerU 提取在 `decision=create_paper` / `create_version` 后执行；完整提取失败写 `failures(module=extractions)`，保留已成立的 paper。
- **卡片语言**：生成任务按 `(paper_id, lang)` 组织；MVP 先只提交 `zh`，`en` 后补只需多提交一种语言，不改表与接口。
- **校验**：`checks.verdict` 保留 `pass / fail / uncertain` 三态；`uncertain` 不伪装成 `fail`，锚点保持 `extracted`、卡片不可索引；MVP 不做复核 UI，`reviews` 表已建，人工复核接口（API-403–406）后补。
- **可索引条件**：按 PRD 3.5 六条实现（卡片 `ok`、无未 verified 锚点、无未结工单、`source_hash` 一致、同族当前版本、未撤稿）；MVP 数据下后几条通常自然成立，但不写成三条简化查询，避免后续加版本/撤稿时到处改。
- **索引构建**：`index_builds` 每次构建独立 `collection`，写入 `card_vectors`，成功后切 `is_current`；MVP 只开放 `scope=full`（API-603），增量/单篇/回退（API-605）后续补。
- **提取产物**：`engine='mineru'`；`text_file_id` 指向 `main.md`，`layout_file_id` 指向按数据设计命名的 `layout.json`（由 MinerU `content_list` 归一化，便于以后补图表块）；`assets` 登记 `figures/`、`tables/` 下的图表图片（与 `files` 同一次事务写入）；原始 zip/JSON 与 `images/` 放在 extraction 目录的 `mineru/` 子目录备查。
- **失败与重试**：`failures` 按数据设计写全字段（`attempts`、`next_retry_at`、`resolved_at` 等）；MVP 只实现人工重试（API-903），自动扫描/退避后补，字段和语义不变。
- **标签**：卡片生成保留接口 4.2 的 `tags`/`domain_tags` 字段；MVP 不用于过滤，但字段不删，后续按 FR-302 直接启用。

## 6. 主流程：每一步做什么、学什么、怎么验收

| # | 步骤     | 做什么                                                                                                                                        | 要弄懂的点                                           | 验收                                                                                      |
| - | -------- | --------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| 1 | 上传     | 保存 PDF、算 `sha256`；已存在则返回已有文献，否则建 `paper`                                                                               | 原子写文件（临时文件 → rename）、幂等               | 同一文件传两次只有一行 paper                                                              |
| 2 | 提取     | 调 MinerU API（申请上传链接 → PUT → 轮询任务 → 下载并解压 zip），保存 `main.md`、`layout.json`（页码 + bbox）和图片，写一条 extraction | 异步任务 API、预签名上传、轮询状态、zip 字段、坐标系 | 成功产出 `main.md` + `layout.json`；MinerU 返回失败/超时写 `failures`，不产生假结果 |
| 3 | 卡片     | 调 LLM 生成固定结构 JSON：标题、一句话摘要、四节、每段 evidence                                                                               | 提示词契约、JSON 校验、模型记录                      | 输出通过 Pydantic，四节齐全                                                               |
| 4 | 锚点     | 用 `evidence.quote` 在 `layout.json` 定位页码与 bbox，写 `anchors`                                                                      | 文本归一化与匹配、“先证据后结论”                   | 定位不到即本次生成失败，不静默丢 evidence                                                 |
| 5 | 校验     | 逐锚点让 LLM 只核对与锚点对应的卡片陈述与原文片段（段落可综合多个原文块），写 `checks`，更新锚点状态                                        | 判定范围与失败区分                                   | `fail` 的卡片不可索引；调用失败写 `failures`                                          |
| 6 | 索引     | 卡片段落切块 → 写 `card_chunks` → 调 Embedding → 写 sqlite-vec                                                                           | 向量相似度、维度与归一化                             | 不满足可索引条件的卡片不进索引                                                            |
| 7 | 检索问答 | 问题向量化 → top-k → 二次过滤 → LLM 只基于命中块作答并给引用 → 写 `chat_log`                                                            | 检索与生成分工、引用约束                             | 无命中固定回复；引用只落在命中块                                                          |

## 7. 分工（2 人）

| 人 | 负责                                                                    | 交付                        |
| -- | ----------------------------------------------------------------------- | --------------------------- |
| A  | 基础骨架、数据库、文件存储、上传与提取（MinerU 适配器）、向量索引与检索 | 可运行的 API 与可查的数据表 |
| B  | LLM 适配器、卡片生成、锚点定位、自动校验、问答与 `chat_log`           | 可运行的卡片链路            |

约定：

- 先一起定好三份数据契约再写代码：`layout.json`、卡片 JSON、命中 JSON。
- 对方写的模块，主写人讲 10 分钟，另一人一起看表和看结果。
- 每阶段结束用同一篇真实 PDF 共同验收，通过后再进入下一阶段。
- 两人都可对代码提异议；解释不清的代码不合并。

## 8. 推进节奏

- **阶段 0**：骨架 + 配置 + 数据库迁移（17 张表按数据设计）+ `/healthz`；能启动、能建表。
- **阶段 1**：上传（API-108 写 `intake`）与提取（MinerU API）；重复上传不产生重复 paper，`layout.json` 的页码和 bbox 与 PDF 对应。
- **阶段 2**：卡片 + 锚点；先用 fake LLM 调通结构，再接真实 API，锚点能对上 PDF 页。
- **阶段 3**：校验 + 失败记录 + 人工重试；`fail` 的卡片不可索引。
- **阶段 4**：切块 + Embedding + sqlite-vec + 检索 + 问答；带引用、无命中不编造。
- **阶段 5**：用 2 篇不同论文走完整链路，整理最小展示（如需要）并冻结 MVP。

进展（2026-12-21）：阶段 0–5 全部完成，MVP 已冻结。两篇真实论文（`03-2026-malecova-aoc1020-fshd.pdf`、`05-2026-noguchi-tfr-mog-brain-retention.pdf`）已完成上传、提取、卡片、校验、全量索引、检索和带引用问答验收；图表资产登记与既有两篇的离线回填已完成；README 已更新并通过干净环境启动/迁移复核。后续从扩样验证和人工复核闭环开始；阶段 6a 已入库论文 01（2026-12-21），并于 2026-12-22 完成论文 01/02/04/06 主库重生成与六篇全量索引重建，见下方阶段 6a 记录。

### 阶段 5 验收记录（2026-12-21）

验收对象：`03-2026-malecova-aoc1020-fshd.pdf`、`05-2026-noguchi-tfr-mog-brain-retention.pdf`。

- **提取**：两篇均 `status=ok`、`engine=mineru`、`engine_version=pipeline`、17 页；`main.md`、`layout.json`、`mineru/` 原始 zip/JSON/images 已落盘。图表资产已登记并回填：论文 1 为 29 张 figure，论文 2 为 16 张 figure + 2 张 table，共 47 条，与 `files` 行及磁盘文件一一对应。
- **卡片与锚点**：论文 1 当前卡片 v2 `ok`（v1 因引文不在对应块失败），39 个锚点全部 `verified`；论文 2 当前卡片 v3 `ok`（v1 锚点定位失败，v2 部分 `uncertain` 后 `superseded`），36 个锚点全部 `verified`。失败/被替代卡片保留作历史记录。
- **索引与检索问答**：当前构建 `01MAB7VDQ2Y7VFAQK2KXQ1E90G`，`scope=full`，`Qwen3-Embedding-0.6B`（1024 维），19 docs（两篇分别为 9、10 块）；已验证单篇/跨篇检索、过滤、带引用问答、无命中固定回复与 `chat_log`（4 条，其中 1 条无命中）。
- **工程回归**：`pytest` 159 passed，`ruff check`、`ruff format --check`、`mypy clb` 通过；真实数据 prompt 回归 fixture 与图表资产解析/入库测试已纳入；按 README 完成干净环境安装、迁移与启动复核。
- **冻结时的已知遗留（不阻塞 MVP）**：人工复核闭环（`reviews` / API-403–406）、增量/单篇索引构建与回退（API-605）、`layout.json` 图表块与 bbox、图注配对、图表锚点/VLM、CI/验收 helper，以及新论文扩样与真实模型评测集。

### 阶段 6a 扩样记录：论文 01（2026-12-21）

对象：`01-he-tfr1-dimer-ferroptosis.pdf`（30 页，206 条图表资产，`paper_id=01MABNH5T33VRF0PSNR4QX26ZQ`）。三轮真实卡片结果：

| 卡片版本 | Prompt 变化 | 段落/证据结构 | 锚点结果 | 耗时（卡片+校验） | 状态 |
| --- | --- | --- | --- | --- | --- |
| v2 | 旧版 `card_v1` | 19 个多句段落 | 60：53 pass / 2 fail / 5 uncertain | — | superseded |
| v3 | 第一版：一句一事实、一句一证、关系保真、quote 原样复制 | 53 段，每段 1 句 1 证据 | 53：52 pass / 0 fail / 1 uncertain | 515 秒 | superseded |
| v4 | 再收紧规则 7：quote 必须覆盖动作/方法/结论 | 10 个多句段落，最多 10 条证据/段 | 66：65 pass / 0 fail / 1 uncertain | 679 秒 | 当前 `ok`，不可索引 |

- 结论：两轮 prompt 改后从 7 个非 pass 降到 1 个，条件对比、比值措辞、同句多证据、正文未提及 evidence 等问题已解决；v4 额外修掉了“用样本引文支撑 EVs 分析”，但残留在 b10 的“血浆 EVs”限定词没有引文直接支持。
- **待改进问题**：prompt 只写了“一句一事实、一句一证”，没有约束“一个 block/段落只放一句话”。v3 的模型自发每句一段（结构清晰、校验快）；v4 把 6–10 句话塞进一个段落并挂多条证据，校验器每次拿到整段 + 单条 quote 时要自行定位对应句子，更易产生 `uncertain`、耗时更长、人工追溯更难。v3/v4 也受模型输出随机性影响，不能把结构差异全归因于 prompt。
- 后续方向：若需要稳定结构，评估在 card prompt 中明确“一个 block 只写一句话”（或把句子与锚点绑定到更细粒度）；否则接受多句段落并继续完善校验范围；单个 `uncertain` 不再靠微调 prompt 追逐，交给阶段 6b 人工复核。

### 阶段 6a 扩样记录：段落粒度与 evidence 修复（2026-12-22）

对象：论文 01（30 页）、02（21 页）、04（21 页）、06（20 页），使用临时数据库副本，不改主库。`check_v1` 保持不变，不改表结构与接口。

- **结构方案**：明确“block = 按主题组织的段落（通常 2–5 句、约 120–300 字符），sentence = 事实/证据最小单位”；每个承载事实、数字、条件或结论的句子恰好对应一条 evidence；evidence 按句序排列；无证据句子仅限不含事实信息的纯语篇衔接句。`card_v1` 同步收紧 quote 逐字复制、限定词覆盖、半句截断与修饰语范围规则；prompt 契约测试与真实回归夹具同步更新。
- **修复方案**：卡片解析阶段先做确定性唯一块修正（quote 在当前归一化下唯一出现在另一个 block 时改挂并记录 WARNING 日志），仍失败的 evidence 再走 `repair_v1` 定向修复（最多 2 轮，只返回 quote 与 source_block_id，修复项仍须通过严格 `locate_evidence`）；全部失败仍按原流程 `AnchorResolutionError` 判卡失败。
- **结果（临时库）**：

| 论文 | 旧卡片 block / 单句块 | 新卡片 block / 单句块 | 新块长度中位数（估算 token） | 新锚点结果 | 临时库可索引 |
| --- | --- | --- | --- | --- | --- |
| 01 | 10 / 0 | 15 / 0 | 139 字（约 107） | 63 / 63 pass | 是 |
| 02 | 71 / 70 | 13 / 0 | 197 字（约 100） | 51 / 51 pass | 是 |
| 04 | 41 / 41 | 20 / 0 | 178.5 字（约 75.5） | 58 / 58 pass | 是 |
| 06 | 66 / 66 | 16 / 0 | 143.5 字（约 89） | 62 / 62 pass | 是 |

- **随机性与修复价值**：论文 02 在 prompt/quote 逐步收紧后仍多次因 quote 规范化（漏 `<sup>`、改写断词/连字符、补全半句、相邻块误挂）失败；保存的 13 份失败尝试共 32 条定位失败 evidence，离线分类为唯一其他块 13、同一块大小写/连字符/空格差异 9、漏上标内容 1、改写/补全 9。仅确定性唯一块修正可救 2/13 次尝试；叠加受控宽松归一化可救 7/13；剩余 9 条需定向修复。真实模型对 `paper02_r9` 的定向修复验证 1 次调用 32.9 秒修复唯一失败项，严格锚点定位生成 65 个锚点。
- **配置与回归**：`clb-config.yaml` 的 `models.card.max_tokens` 由 8192 调整为 16384、`timeout_seconds` 由 600 调整为 1200；实验阶段使用临时覆盖 `max_tokens=16384`、`timeout_seconds=1800`。`pytest` 175 passed，`ruff check`/`ruff format --check`、`mypy clb` 通过。
- **落库与索引**：以上为临时库实验；主库卡片重生成、版本保留清理、不确定修复与全量索引重建已在同一天完成，见下一节。

### 阶段 6a 主库重生成与全量索引验收（2026-12-22）

对象：主库 `data/clb.db` 的论文 01、02、04、06 重新生成卡片（03、05 保持原有卡片）。重生成与索引重建前的备份保存在 `backups/stage6a-regen-before-20261222T141846/`、`backups/stage6a-before-local-repair-paper01-20261222T143917/`、`backups/stage6a-before-uncertain-repair-paper02-20261222T152154/` 和 `backups/stage6b-before-index-20261222T154811/`（`clb.db` + `vectors.sqlite`），不入库。

- **当前卡片与锚点**：01 v5 `01MAE6HC9MKFN9HEP2K71PXKEK`（71 个锚点）、02 v7 `01MAE9DV718XM8DV68MJW43BBT`（57）、04 v2 `01MAE7RCCHCRM6D6RWC1BAWMEV`（34）、06 v5 `01MAE8EBD443BKSV9ZK9YCJH4C`（62）均为 `status=ok`、锚点全部 `verified`、`indexable=true`；03 v2（39）与 05 v3（36）未改动。论文 01 v5 在 `b4` 做了一次局部修复（“人血浆或血清”对应的 human 在标题块 `p14-b5`，拆句并新增 `p14-b5` 锚点，只重检受影响锚点）；论文 02 v7 是第 2 次尝试（前一次因 3 条 number evidence 缺 `unit` 失败），v7 的 2 个 `uncertain` 由不确定修复链路处理。
- **不确定自动修复（`repair_uncertain_v1`）**：卡片 `ok` 且存在 `state=extracted`、最新 check 为 `uncertain` 的文本锚点时，在自动校验之后触发。输入为卡片段落、当前锚点 quote、check reason 以及当前原文块与前后相邻块（每侧最多 2 块）；输出 `old_sentence`（必须是卡片段落中恰好出现一次的完整句子）→ `new_sentences`（每句 text + quote + source_block_id），可改写、拆句或补锚点。新 quote 必须通过严格 `locate_evidence`；复用或新建锚点并替换 block `refs`，再重检该 block 内全部锚点；全部 `verified` 才保留并记录 `uncertain evidence repaired` 日志，否则回滚正文与锚点/校验状态、删除新增锚点和临时 checks/failures 并记录 `uncertain repair rolled back`；最多 2 轮，number 类型 `uncertain` 跳过（留人工/后续）。真实验证论文 02 v7 两处 `uncertain`（`b1` 多“主要”、`b11` 写成“铁右旋糖酐处理”）：1 次修复模型调用 + 7 次锚点校验、74.7 秒，两处修复成功，最终 57/57 `verified`；单测见 `tests/test_uncertain_repair.py`，prompt 契约见 `tests/test_prompts.py`。修正记录目前只有应用 WARNING 日志（MVP 无通用事件日志表）。
- **版本保留策略**：每种语言保留当前版本 + 最近 3 个旧版本；更老卡片连同 anchors/checks/reviews/failures/chunks/vectors 删除。本轮删除论文 01 v1、论文 02 v1–v3、论文 06 v1；保留 01 v5–v2、02 v7–v4、03 v2–v1、04 v2–v1、05 v3–v1、06 v5–v2（清理脚本在临时目录 `work/stage6a/regen_main.py`）。
- **索引重建**：通过 node-a 的 Slurm 作业（`~/work/clb-embed/embed-server.sbatch`，debug 分区、1 GPU、8 核、32G、2 小时上限、端口 18080）运行 Qwen3-Embedding-0.6B，经本地 SSH 隧道 `127.0.0.1:8001 → node-a:18080` 访问；6 个 embedding 批次全部返回 200，构建结束后已 `scancel` 释放作业。`POST /api/v1/index-builds`（`scope=full`）生成新构建 `01MAEBPJRHXWEJM818AVSMMREP`：`Qwen3-Embedding-0.6B`（1024 维）、86 docs（01:19、02:13、03:9、04:15、05:10、06:20，每个 block 恰好 1 个 chunk，单块最大 151 token）、`ok=1`、`is_current=1`；六篇 `papers.stage=indexed`，299 个锚点全部 `verified`。旧构建 `01MAB7VDQ2Y7VFAQK2KXQ1E90G`（19 docs）与 `01MAB3E1J61N6AF4SYPG537BAN`（9 docs）的记录、向量集合和 `card_vectors` 均保留（03/05 的 19 个 chunk 被新旧构建复用）；API-605 回退未实现，数据层可回退。
- **检索验收**：见 `work/stage6b/search.json`。单篇主题查询 top_k=5 时，论文 02、05、06 的 5 条命中全部属于目标论文，01 命中 2/5、03 命中 4/5、04 命中 2/5（其余为相近的 TfR1/递送论文）；“TfR 抗体在疾病治疗和脑内递送中的应用”top_k=20 覆盖 03/05/01/04/06 五篇；`tags=["blood-brain-barrier-delivery"]` 仅命中 04/05；`stage="indexed"` top_k=50 覆盖全部 6 篇；不存在的 `project_id` 返回 0 命中；所有命中均来自新构建且锚点 `verified`。
- **问答验收**：见 `work/stage6b/qa.json`。论文 01 问题（“还原剂抵抗的 TfR1 二聚体在铁死亡中起什么作用？”）3 条引用均来自 01；“TfR 抗体在疾病治疗和脑内递送中的应用有哪些？”8 条引用来自 04/05；跨新入库三篇的问题 9 条引用来自 01/02/06；不存在的标签过滤下返回固定回复“未检索到可用卡片内容”、`citations=[]`、`model=null`。引用均落在本次命中集合内；`chat_log` 新增 4 条（共 8 条），新记录均关联新构建。
- **遗留**：number 类型 `uncertain` 仍跳过自动修复；修正历史只有应用日志，如需入库先做契约设计；API-605 索引回退与人工复核（API-403–406）仍待后续阶段。

### 迭代记录：检索 top_k 默认 20 与评测任务框架（2026-12-23）

- **背景**：用户方向调整为「契约先行 + 任务框架 + 快速交付可运行版本，按优先级迭代」；frozen `clb-main-v1` 上的 top_k 扫描显示扩大 top_k 是当前最直接、唯一的明确召回收益。
- **生产改动**：`search.top_k_default` 8→20（`clb-config.yaml`、`SearchSettings`、API-703/704 文档同步；最大 50 不变）；新增 `search.qa_context_max_tokens`（默认 12000，按 `chunking.estimate_tokens` 口径估算），`clb/domain/qa.py` 的 `select_context_hits` 按排名前缀选取送入模型的片段，超预算的命中仍写入 `retrieval.hits` 但不送入模型、至少保留第 1 条；配置校验要求预算不小于 `chunk_max_tokens`。预算不进入 `config_hash`，不需要重建索引。
- **契约同步**：`docs/02-设计/interface-design.md` §2.3 补充命中排序/引用/`index_build_id` 与上下文预算规则，API-703/704 `top_k` 示例与默认值改为 20；`docs/03-工程规范/engineering-standards.md` 与本文配置示意同步；评测侧最小契约见 `work/eval/TASK_CONTRACT.md`（`case_set_version` / `corpus_snapshot` / `index_build_id` 绑定，任务配置 → `results.json`/`ranks.json`/`summary.md`）。
- **评测任务框架**：`work/eval/run_task.py`（唯一活跃入口）+ `work/eval/tasks/clb-main-v1-question-topk{10,20}.json`；阶段 1/2 实验脚本与测试归档到 `work/eval/archive/`（只读复现）。
- **对照结果**（`work/eval/runs/clb-main-v1-question-topk20/summary.md`）：基线 k=10 62/78（micro 0.7949 / macro 0.8420）；top_k=20 70/78（micro 0.8974 / macro 0.9253；dev 55/59 0.9322 / 0.9524；blind 15/19 0.7895 / 0.8542 不变）；`failure_counts` 仅 `ranking_loss` 16→8；配对 both 62 / a_only 0 / b_only 8 / neither 8，精确双侧 McNemar p=0.0078125；验收检查（micro 不降、无丢失项、p≤0.05）全部 PASS。代价是进入上下文/回答的 chunk 数约 2×（20 条，默认预算内全部可送入模型）。
- **验证**：`pytest` 全部通过（新增默认 top_k、QA 上下文预算与配置校验测试）；`ruff check` / `ruff format --check`、`mypy clb`、`mkdocs build --strict`；`work/eval/test_run_task.py` 6 项通过；`clb-main-v1` / `clb-main-v2` validate 仍 OK。
- **下一步（按优先级待定）**：语料扩样（`work/lit-candidates/` 7 篇候选未入库）→ 新题集/难题 → 其他（6b、前端）。

### 扩样记录：论文 01 与 03（2026-12-23）

- **对象**：`work/lit-candidates/01-trem2-atv-bbb-2023.pdf`（TREM2 ATV BBB，34 页）、`work/lit-candidates/03-ferritin-tfr1-cryoem-2019.pdf`（ferritin–TfR1 cryo-EM，9 页）；均通过主库 `POST /api/v1/intake/file` 直接入库（当时的兼容入口，现统一为 `POST /api/v1/intakes`），未建临时库或额外副本。
- **改动前备份**：`backups/expand-01-03-20261223-before/`（`clb.db` + `vectors.sqlite` + `SHA256SUMS`）。
- **入库结果**：
  - `paper-01magmzx`（`01MAGMZXQSMHTJ6M8R14B6NCRT`，Cryo-EM structure…）：卡片 `01MAGMZXVWR0EYHA3SZYRVMQCZ` v1 `ok`，13 blocks，49 个锚点全部 `verified`。
  - `paper-01magn10`（`01MAGN10KGWFFB0J41E2CNA6G0`，TREM2 ATV BBB）：卡片 `01MAGN118ER3VJ16DKFZKQZ5SR` v1 `ok`，17 blocks，76 个锚点全部 `verified`。
  - 每篇新论文仅 1 个卡片版本；无未解决失败。旧 6 篇的 ok 卡片/锚点状态与旧 3 个 index build 记录未变（仅旧当前构建的 `is_current` 变为 0）。
- **索引重建**：node-a GPU Embedding 作业（Qwen3-Embedding-0.6B）+ 本地隧道，`POST /api/v1/index-builds {"scope":"full"}` 生成构建 `01MAGNWQA7TR660927HD3SW0WD`（`ok=1`，116 docs = 86 + 30），自动成为当前构建；旧构建 `01MAEBPJRHXWEJM818AVSMMREP` 保留可回退。8 篇论文均 `stage=indexed`。作业与隧道已停止。
- **抽查**：两篇新论文相关查询 top-5 均命中对应新卡片块；当前构建检索返回的 `index_build_id` 与新构建一致；`data/clb.db` 已 checkpoint，无 `-wal`/`-shm` 残留；日志/ID 记录在 `work/ingest-20261223/`（不入库）。
- **兼容性（题集与语料/索引版本解耦）**：`clb-main-v1` / `clb-main-v2` 的 frozen manifest 保留出题依据（快照 `main-20261222` / 旧构建 `01MAEBPJRHXWEJM818AVSMMREP`）作为出处记录，不再限制可评哪些语料；本次评测的语料快照与索引构建由任务配置 `index` 指定。旧题集用 `replay` 仍可复现旧构建结果；也可新建任务（`index` 指向新构建 `01MAGNWQA7TR660927HD3SW0WD`、`source.kind=live`）评新语料（8 篇 / 116 docs），作为同题集跨语料的回归/鲁棒性对照，摘要会注明。`run_task.py` 新增 `evidence_coverage` 报告证据块在目标构建中的覆盖，缺失按 `corpus_gap` 计并在摘要列出，不阻止运行。题集版本只在题目/证据选择器变化时升级，语料扩样不升题集版本。

不设期限，每阶段验收通过再往下；卡住时先记录问题和现状，不绕过去堆代码。

## 9. 工作规矩（防止堆脚本和废话）

1. 每次只推进一个阶段；先讨论“输入/输出/表变化”，再写代码。
2. 改动前说明要动哪些文件、为什么；一个文件一个职责，不提前建空模块/空目录。
3. 不新增未经讨论的脚本和文档；临时脚本用完删除。
4. 不做 MVP 之外的抽象和顺手优化；不为了将来先建表、先写接口。
5. 每一步有最小测试或可复现命令，能直接看到数据库里的结果。
6. 模型输出一律视为不可信：校验不过就失败，不写假结论。
7. 文档只在行为或接口变化时同步更新。

## 10. 待确认

- MinerU 结果 zip 的实际文件名与字段（`full.md` / `*_content_list.json` / middle JSON）、bbox 坐标系与 `model_version`/`is_ocr` 取值；先用一篇样本确认，Key 已保存在本地 `.env` 的 `MINERU_API_KEY`（不提交）。
- Token Plan 的 `LLM_BASE_URL`、确切模型 ID，以及是否支持 JSON schema / `response_format`。
- 集群 4090 上 Embedding 服务的启动方式与访问地址（SSH 隧道或内网地址）。
- 最小展示页是否要做、用 Streamlit 还是单页 HTML（不影响主链）。

## 11. 排期（8 周示例，可整体平移）

以周为单位，不绑死日期；每周留 1–2 天缓冲用来弄懂卡住的地方，不压缩学习时间。若从 12 月下旬开始，第 7–8 周会碰到春节，整体顺延即可。

| 周            | 阶段                              | A（工程与数据）                                                          | B（模型与质量）                                                 | 周验收                                                      |
| ------------- | --------------------------------- | ------------------------------------------------------------------------ | --------------------------------------------------------------- | ----------------------------------------------------------- |
| 1             | 阶段 0：骨架与契约                | 仓库骨架、配置、SQLAlchemy 模型与迁移、`/healthz`                      | 三份数据契约样例（`layout.json`、卡片 JSON、命中 JSON）与 DTO | 服务能启动；17 张表建好；契约样例过评审                     |
| 2             | 阶段 1：上传与提取                | 上传、判重、文件流接口、MinerU 适配器（上传链接 → PUT → 轮询 → 解包） | `main.md`/`layout.json` 契约、MinerU 样本测试、失败记录     | 同文件传两次只有一行 paper；样本返回并能解析出正确页码/bbox |
| 3             | 阶段 2a：卡片（fake → 真实 API） | `advance_paper` 推进、卡片查询、failures                               | LLM 适配器、prompt、卡片 schema、fake LLM                       | 真实论文产出合法四节卡片；坏 JSON 写失败                    |
| 4             | 阶段 2b：锚点                     | 卡片详情/锚点/PDF 文件接口                                               | evidence 定位算法、`anchors` 写入                             | 锚点定位到正确页与 bbox；定位失败即生成失败                 |
| 5             | 阶段 3：校验与重试                | 人工重试接口、可索引条件                                                 | 逐锚点校验 prompt、`checks`、锚点状态                         | pass/fail 正确；fail 卡不可索引；调用失败可重试             |
| 6             | 阶段 4a：索引                     | Embedding 服务（4090 或先 CPU）、sqlite-vec、全量构建                    | 切块规则、可索引查询、索引测试                                  | 只有合格卡片进索引；重建结果可重复                          |
| 7             | 阶段 4b：检索与问答               | search/qa API、`chat_log`                                              | 检索过滤、问答 prompt、引用校验                                 | 带出处回答；无命中固定回复                                  |
| 8             | 阶段 5：端到端验收                | README、启动与部署说明、修 bug                                           | 两篇论文回归、整理 backlog                                      | 干净环境按 README 跑通 2 篇论文                             |
| 9–10（可选） | 学习试点                          | 选一个环节用 LangGraph 重写（见第 12 节）                                | 同一个问题换一种实现，对比调试体验                              | 能讲清两种方式的差别，不阻塞 MVP                            |

## 12. 如果以后一定要用 LangGraph

**结论：现在守住三条边界，后改的成本不大**——主要是加一层图定义、把已有步骤函数注册成节点，属于 1–2 天的包装工作，不是重写；真正贵的从来不是“换成 LangGraph”，而是前期把业务逻辑写散。

现在就守住的三条边界：

1. **每个步骤是普通函数**：输入是 `paper_id` / `card_id` 等主键或 DTO，输出是写入数据库后的结果；路由与调度器里不写业务逻辑。
2. **状态权威只在业务表**：`papers.stage`、`extractions.status`、`cards.status`、`failures` 照常写；LangGraph 只保存单次运行的临时 state（不启用 checkpointer，或只当缓存），不存业务真相。
3. **外部调用都在 adapter 里**：LLM、Embedding、PDF 提取各自封装；图节点只调用域服务和适配器，不直接拼 SDK。

迁移时要做的事：

- 定义一个小 state（`paper_id`、`stage`、`error`），把现有步骤函数注册为 node，写出边和条件。
- 可以先只把**有环的部分**做成图，线性主链继续用 `advance_paper`：
  - 卡片生成 → 定位引文失败 → 把错误反馈给模型重写 → 再校验（循环）；
  - 问答 Agent：改写问题 → 检索 → 回答 → 引用校验 → 不通过重试（循环）。
- 以后做人工复核时，可用 interrupt，但工单仍然存 `reviews` 表。

如果现在就想用 LangGraph：只在卡片生成这一个环节包一层没有 checkpointer 的 `StateGraph`（读取提取 → 组装 prompt → 调 LLM → 校验结构 → 定位证据 → 落库），流程仍由 `advance_paper` 触发，失败仍写 `failures`。这样能边做边学，也不会把整个 MVP 绑在图框架上。

会让后改成本变大的做法（工作规矩里已经避免）：业务逻辑塞进路由或调度器、状态存在多个地方、函数依赖全局变量、步骤不幂等。
