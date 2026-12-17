# CLB MVP 开发计划（边做边学）

> 这不是完整首期的缩略版，而是主链的一条纵向切片。目的：两个人按步骤弄懂每个环节的细节，每一步跑通、验收后再进入下一步。
>
> 业务规则以[产品需求文档](../01-需求/product-requirements.md)为准，字段以[数据与记录设计](../02-设计/data-design.md)为准，接口以[接口设计文档](../02-设计/interface-design.md)为准，工程约定以[工程规范](../03-工程规范/engineering-standards.md)为准。本文件只记录 MVP 的取舍和推进顺序；与主文档有意的差异写在这里，后续再回写主文档。
>
> 集群与部署约定见[集群使用规范](../05-运维参考/cluster-guide.md)。

## 1. 目标

上传一篇有文本层的 PDF → 提取正文与页码坐标 → 生成中文知识卡片和原文锚点 → 自动校验锚点 → 卡片向量化 → 检索并带出处问答。

完成标准：能用 1–2 篇真实论文从上传走到带出处的问答，每一步在数据库里都能查到产物。

## 2. 范围

**做（主链）**

- 上传 PDF、按 `sha256` 判重、建 `papers`
- PyMuPDF 提取正文、每页文字与坐标
- LLM 生成中文卡片（固定四节 + evidence 引文）
- 用 evidence 在原文定位，建 `anchors`
- LLM 逐锚点校验（`pass` / `fail`）
- 卡片切块 + Qwen3-Embedding-0.6B 向量化（每次全量重建）
- 向量检索 + 带引用问答
- 失败记录与人工重试

**先不做**

- 订阅、版本族与版本替换复核、人工复核工单、项目/标签过滤
- 自动重试退避、超时巡检、复杂断点恢复（MVP 只做失败记录 + 人工重试）
- 增量构建、索引回退、备份恢复、撤稿、人工改判
- 英文卡片（表结构保留 `lang`）
- VLM / OCR（扫描件直接提示不支持）、图表/表格抽取
- 完整前端页面（先用 FastAPI `/docs` 联调，最后按需加最小只读页）

## 3. 技术选型

| 项 | 选择 | 说明 |
|---|---|---|
| 语言/框架 | Python 3.12、FastAPI、Pydantic v2 | 与工程规范一致 |
| 数据库 | SQLite + SQLAlchemy 2 + Alembic | 单文件，直接看表调试 |
| PDF | PyMuPDF | 一次拿到正文与坐标；不接 GROBID/OCR |
| 向量库 | sqlite-vec（本地 `vector_root/vectors.sqlite`） | 向量不进远程集群 |
| 调度 | APScheduler + ThreadPoolExecutor | 进程内，扫描表状态推进 |
| 外部调用 | httpx | 显式超时，失败写 `failures` |
| 测试 | pytest + fake 适配器 | 默认测试不访问网络 |
| 流程编排 | **纯 Python 步骤函数 + 业务表状态** | 不用 LangGraph；以后问答需要循环/分支时再局部引入 |
| 前端 | 暂不做，FastAPI `/docs` 联调 | 需要展示时再选 Streamlit 或单页 HTML |

**流程编排的取舍**：文档已规定 `papers.stage`、`extractions.status`、`cards.status`、`failures` 是状态来源。写一个 `advance_paper(paper_id)` 推进函数，查表决定下一步，每步幂等；重启或重试时从最早未完成步骤继续。这样不用维护两套状态，也方便理解每一步（不用 LangGraph 的原因见此前讨论）。

## 4. 模型分工

| 步骤 | 模型 | 位置 |
|---|---|---|
| 卡片生成 / 自动校验 / 问答 | DeepSeek V4.1 Flash 1214（阿里 Token Plan API） | 外部 HTTPS API |
| 索引与查询向量化 | Qwen3-Embedding-0.6B（1024 维） | 集群单张 4090（vLLM/TEI；也可先跑 CPU） |
| 扫描件 / 图表 | 不做 | — |

- LLM 走 OpenAI 兼容 `/chat/completions` 的适配器 `adapters/llm.py`；Key 只放环境变量，`.env` 不入库，提供 `.env.example`。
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
    name: Qwen3-Embedding-0.6B
    version: "..."
    dim: 1024
```

## 5. MVP 数据表

只建主链用到的 11 张表，表名和字段名沿用数据设计（可只建主链需要的列，迁移里注明）：

`papers`、`files`、`extractions`、`cards`、`anchors`、`checks`、`card_chunks`、`card_vectors`、`index_builds`、`chat_log`、`failures`

暂不建：`intake`、`reviews`、`projects`、`project_papers`、`subscriptions`、`backups`。

MVP 简化点（与主文档的差异）：

- 上传直接产生 `papers` 行，不单独记 `intake`。
- 校验结论只有 `pass` / `fail`；模型返回 `uncertain` 时按 `fail` 处理并写明 reason。
- `index_builds` 只做 `full` 全量重建；字段保留，回退与增量后补。
- 可索引条件简化为：`cards.status='ok'`、所有锚点 `verified`（无锚点视为通过）、`source_hash` 与正文文件一致。版本、撤稿、复核工单条件等做对应功能时再加。

## 6. 主流程：每一步做什么、学什么、怎么验收

| # | 步骤 | 做什么 | 要弄懂的点 | 验收 |
|---|---|---|---|---|
| 1 | 上传 | 保存 PDF、算 `sha256`；已存在则返回已有文献，否则建 `paper` | 原子写文件（临时文件 → rename）、幂等 | 同一文件传两次只有一行 paper |
| 2 | 提取 | PyMuPDF 逐页取文字与 bbox，写 `main.md`、`pages.json` 和一条 extraction | PDF 文本层、坐标、扫描件判断 | 无文字层的 PDF 明确失败，不产生假结果 |
| 3 | 卡片 | 调 LLM 生成固定结构 JSON：标题、一句话摘要、四节、每段 evidence | 提示词契约、JSON 校验、模型记录 | 输出通过 Pydantic，四节齐全 |
| 4 | 锚点 | 用 `evidence.quote` 在 `pages.json` 定位页码与 bbox，写 `anchors` | 文本归一化与匹配、“先证据后结论” | 定位不到即本次生成失败，不静默丢 evidence |
| 5 | 校验 | 逐锚点让 LLM 比较卡片段落与原文片段，写 `checks`，更新锚点状态 | 判定失败 ≠ 调用失败 | `fail` 的卡片不可索引；调用失败写 `failures` |
| 6 | 索引 | 卡片段落切块 → 写 `card_chunks` → 调 Embedding → 写 sqlite-vec | 向量相似度、维度与归一化 | 不满足可索引条件的卡片不进索引 |
| 7 | 检索问答 | 问题向量化 → top-k → 二次过滤 → LLM 只基于命中块作答并给引用 → 写 `chat_log` | 检索与生成分工、引用约束 | 无命中固定回复；引用只落在命中块 |

## 7. 分工（2 人）

| 人 | 负责 | 交付 |
|---|---|---|
| A | 基础骨架、数据库、文件存储、上传与提取、向量索引与检索 | 可运行的 API 与可查的数据表 |
| B | LLM 适配器、卡片生成、锚点定位、自动校验、问答与 `chat_log` | 可运行的卡片链路 |

约定：

- 先一起定好三份数据契约再写代码：`pages.json`、卡片 JSON、命中 JSON。
- 对方写的模块，主写人讲 10 分钟，另一人一起看表和看结果。
- 每阶段结束用同一篇真实 PDF 共同验收，通过后再进入下一阶段。
- 两人都可对代码提异议；解释不清的代码不合并。

## 8. 推进节奏

- **阶段 0**：骨架 + 配置 + 数据库迁移 + `/healthz`；能启动、能建表。
- **阶段 1**：上传与提取；重复上传不产生重复 paper，`pages.json` 坐标正确。
- **阶段 2**：卡片 + 锚点；先用 fake LLM 调通结构，再接真实 API，锚点能对上 PDF 页。
- **阶段 3**：校验 + 失败记录 + 人工重试；`fail` 的卡片不可索引。
- **阶段 4**：切块 + Embedding + sqlite-vec + 检索 + 问答；带引用、无命中不编造。
- **阶段 5**：用 2 篇不同论文走完整链路，整理最小展示（如需要）并冻结 MVP。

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

- Token Plan 的 `LLM_BASE_URL`、确切模型 ID，以及是否支持 JSON schema / `response_format`。
- 集群 4090 上 Embedding 服务的启动方式与访问地址（SSH 隧道或内网地址）。
- 最小展示页是否要做、用 Streamlit 还是单页 HTML（不影响主链）。

## 11. 排期（8 周示例，可整体平移）

以周为单位，不绑死日期；每周留 1–2 天缓冲用来弄懂卡住的地方，不压缩学习时间。若从 12 月下旬开始，第 7–8 周会碰到春节，整体顺延即可。

| 周 | 阶段 | A（工程与数据） | B（模型与质量） | 周验收 |
|---|---|---|---|---|
| 1 | 阶段 0：骨架与契约 | 仓库骨架、配置、SQLAlchemy 模型与迁移、`/healthz` | 三份数据契约样例（`pages.json`、卡片 JSON、命中 JSON）与 DTO | 服务能启动；11 张表建好；契约样例过评审 |
| 2 | 阶段 1：上传与提取 | 上传、判重、文件流接口 | PyMuPDF 提取、`pages.json`、失败记录 | 同文件传两次只有一行 paper；bbox 正确；扫描件明确失败 |
| 3 | 阶段 2a：卡片（fake → 真实 API） | `advance_paper` 推进、卡片查询、failures | LLM 适配器、prompt、卡片 schema、fake LLM | 真实论文产出合法四节卡片；坏 JSON 写失败 |
| 4 | 阶段 2b：锚点 | 卡片详情/锚点/PDF 文件接口 | evidence 定位算法、`anchors` 写入 | 锚点定位到正确页与 bbox；定位失败即生成失败 |
| 5 | 阶段 3：校验与重试 | 人工重试接口、可索引条件 | 逐锚点校验 prompt、`checks`、锚点状态 | pass/fail 正确；fail 卡不可索引；调用失败可重试 |
| 6 | 阶段 4a：索引 | Embedding 服务（4090 或先 CPU）、sqlite-vec、全量构建 | 切块规则、可索引查询、索引测试 | 只有合格卡片进索引；重建结果可重复 |
| 7 | 阶段 4b：检索与问答 | search/qa API、`chat_log` | 检索过滤、问答 prompt、引用校验 | 带出处回答；无命中固定回复 |
| 8 | 阶段 5：端到端验收 | README、启动与部署说明、修 bug | 两篇论文回归、整理 backlog | 干净环境按 README 跑通 2 篇论文 |
| 9–10（可选） | 学习试点 | 选一个环节用 LangGraph 重写（见第 12 节） | 同一个问题换一种实现，对比调试体验 | 能讲清两种方式的差别，不阻塞 MVP |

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
