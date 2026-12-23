# CLB 工程规范

> 适用范围：CLB 后端 API、后台任务、SQLite / 向量库、文件存储、AI 与外部服务适配、测试、CI 和运维。业务规则以[产品需求文档](product-requirements.md)（PRD）为准，接口契约以[接口设计文档](interface-design.md)为准，字段与约束以[数据与记录设计](data-design.md)为准；后文分别简称 PRD、接口设计、数据设计。
>
> 本规范说明怎么实现、怎么验证、怎么运行；与源文档冲突时，以源文档为准，先回写源文档，再同步本规范。本期是单机、内部、受信任网络使用的系统，不做登录和权限。前端技术栈见第 2 节，接口契约以接口设计为准，卡片展示以卡片内容规范为准。
>
> 规范用语：**必须 / 不得**为强制要求；**应 / 不应**为默认要求，偏离需在评审中说明；**可**为允许选项。
>
> 阅读顺序：工程拓扑 → 第 1–3 节（原则、基线、运行形态）→ 第 4–12 节（实现与测试）→ 第 13–15 节（发布、运维与安全）→ 第 16 节（文档与交付检查）→ 第 17 节（后续版本）。

## 工程拓扑 {: #engineering-topology }

```mermaid
flowchart LR
    U[浏览器 / 调用方] --> F[FastAPI 单进程]
    subgraph P[进程内]
        F --> R[路由 / DTO]
        R --> S[域服务]
        SCH[APScheduler] --> EX[后台线程池]
        EX --> S
    end
    S --> DB[(主库 SQLite)]
    S --> VDB[(向量库 SQLite + sqlite-vec)]
    S --> FS[(原件 / 派生文件)]
    S --> ADP[外部适配器<br/>元数据 / LLM / 嵌入 / 订阅源 / 全文获取（后续）]
```

*服务在一个进程内运行 HTTP、调度器和后台线程池，HTTP 线程与后台线程分离；主库、向量库和文件根目录分开存储，外部能力统一经适配器接入。*

## 1 原则

1. 业务规则以 PRD 为准，字段/约束以数据设计为准，协议以接口设计为准；冲突时先确认再同步修改文档。
2. 先写库再推进；任务失败要落失败记录；不静默丢数据。
3. 数据库、文件、外部模型调用要可复现、可追溯、可重试；向量和派生文件是可重建产物。
4. 单机、单进程、可理解优先于过度抽象；不引入外部消息队列、Redis 或分布式锁。
5. 密钥不进仓库；不把业务内容、原文和密钥写进日志。

## 2 技术基线

| 项目 | 选择 |
|---|---|
| 运行时 | Python 3.12+（CI 固定 3.12） |
| 包管理 | `pyproject.toml` + 锁文件；基线使用 `uv`，CI 安装锁定依赖 |
| Web | FastAPI + Uvicorn |
| 校验/配置 | Pydantic v2、pydantic-settings |
| 主数据库 | SQLite + SQLAlchemy 2.x + Alembic |
| 向量 | sqlite-vec，独立向量 SQLite 文件，位于 `vector_root` |
| 调度 | APScheduler，进程内调度；不接外部队列 |
| 后台执行 | `concurrent.futures.ThreadPoolExecutor`，与 HTTP 线程池分开 |
| 外部 HTTP | httpx，显式超时 |
| PDF | MinerU `4.4.6`（精确锁定），独立环境无状态调用；正式提取 `standard` 档并显式 `--pages all`；无文本层时预解析 `flash` 档并限 `--pages 1-N` |
| 模型 | DeepSeek 官方 API：`deepseek-v4-pro` 用于英文主卡片和问答，`deepseek-flash` 用于中文翻译和自动校验 |
| 嵌入 | 本机 `Qwen/Qwen3-Embedding-0.6B`（revision `97b0c614`），1024 维、归一化，中英文共用 |
| 订阅源 | Crossref REST API（polite pool），统一支持 author / topic / journal |
| 前端 | React 19 + TypeScript + Vite 8 单页应用；构建产物由 FastAPI 同源托管，生产不运行 Node |
| 测试 | 后端 pytest + FastAPI TestClient/ASGI transport；前端 Vitest、Testing Library、Playwright |
| 质量工具 | Ruff、mypy |
| 文档 | Markdown + MkDocs Material 文档站；接口由 FastAPI 导出 OpenAPI 3.1 |

依赖版本在锁文件中固定；升级按 PR 评审，不能只在一台机器上“跑得起来”。

- **MinerU**：版本精确锁定 `4.4.6`，装在独立虚拟环境；适配器通过 `mineru-kit` CLI 或 Python SDK 无状态调用，不使用 MinerU 的 Doclib 文档库。设置 `MINERU_MODEL_SOURCE=local`，模型预下载并校验，关闭更新检查与 LLM 辅助后处理。正式提取用 `--tier standard --pages all`（4.x CLI 默认只读前 10 页，不能省略页范围）；PDF 投递预解析只在无可用文本层时用 `--tier flash --pages 1-N`，N 取 `intake.pdf_preparse_pages`。OCR 使用该版本自带的中英模型，不另装语言包；实际版本写入 `extractions.engine_version`。
- **大模型**：统一走 DeepSeek 官方 OpenAI 兼容 API：`models.card`、`models.qa` 用 `deepseek-v4-pro`（DeepSeek-V4-Pro-0813），`models.translate`、`models.check` 用 `deepseek-flash`（DeepSeek-V4.1-Flash-1214）；凭据只从环境变量读取，记录实际返回的模型版本。
- **嵌入**：本机加载 `Qwen/Qwen3-Embedding-0.6B`（revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`），1024 维、归一化，中英文共用同一向量空间，不调用外部嵌入 API。查询加该模型规定的查询指令前缀，文本不加；前缀随嵌入配置计入 `config_hash`。
- **订阅源**：只接 Crossref REST API。author 用 `query.author`（有 ORCID 时用 `orcid` 过滤），topic 用 `query.bibliographic`，journal 先把刊名解析为 ISSN 再用 `issn` 过滤。增量轮询用 `from-created-date` 时间窗，相邻窗口保留 10 分钟重叠，重复条目由现有判重吸收；整轮所有页成功后推进游标。请求带 polite pool 的 `mailto` 和 User-Agent，遵守 3 请求/秒的限额。
- **前端**：`web/` 是 React 19 + TypeScript + Vite 8 的 SPA；React Router 管路由，TanStack Query 管服务端状态，Tailwind CSS v4 + shadcn/ui 做组件，react-hook-form + zod 做表单，pdfjs-dist 做 PDF 预览与锚点坐标高亮。Node 24 LTS + pnpm 只用于构建与测试，`pnpm build` 的产物由 FastAPI 同源托管（开发期 Vite 把 `/api` 代理到 FastAPI），不引入 SSR，也不在生产运行 Node 进程。Vitest + Testing Library 做组件测试，Playwright 做端到端测试。

## 3 运行形态与任务模型

### 3.1 单实例

进程和线程边界见[工程拓扑](#engineering-topology)。

- **只运行一个服务实例、一个 Uvicorn worker**：`uvicorn clb.main:app --host ... --port ... --workers 1`。生产环境禁止 `--reload`。
- API、调度器和后台任务执行器在同一个进程内，通过 FastAPI lifespan 启动和关闭。多个 Uvicorn worker 会重复调度，必须禁止。
- 单实例下不需要跨进程任务队列；所有待处理状态都在 SQLite。应用崩溃重启后，必须能从数据库状态恢复。
- 本期不支持横向扩容。若需要多实例，必须另行设计任务认领、调度互斥和 SQLite 替换方案，不能在现有设计上直接多开进程。

### 3.2 调度器与执行器

- APScheduler 只负责按周期调用“扫描函数”；扫描函数在数据库里发现可执行工作，再提交给执行器线程。
- 执行器默认 4 个线程，可通过 `worker.max_concurrent_tasks` 配置。HTTP 请求线程与后台任务线程分开。
- 扫描器不做耗时工作（不调模型、不做 PDF 解析）；耗时工作全部进入执行器。
- 进程内维护 in-flight 注册表（按任务类型 + 业务主键），避免同一任务被扫描器重复提交；手工重试和自动调度共用同一注册表。
- 调度任务必须设置单实例、不可重入：同一类扫描上一轮未结束时，本轮跳过，不堆积。
- 应用启动后立即触发一轮失败/补扫恢复，不等第一个周期。

### 3.3 调度与恢复

- 调度周期、超时和订阅轮询的默认值来自 [PRD 4.8.2 节](product-requirements.md#482)，统一放配置；实现不得把数值散落在各模块。
- 启动恢复：单实例假设下，上次进程遗留的 `extractions.status='running'`、`cards.status='generating'`、未完成的 `index_builds` 视为已中断，按失败队列规则处理；`files.sha256` 为空的半成品文件按文件模块清理/重跑规则处理。此恢复不能覆盖 PRD 的进程内超时巡检。
- 每个任务在开始时写“正在执行”的业务状态（如提取 `running`、卡片 `generating`），完成后更新为结果；在调用外部服务前提交状态，便于崩溃恢复。
- 慢任务在最终落库前必须重新检查本行状态和版本/替代关系；如已被判失败、被新尝试替代或文献被替代，则丢弃旧结果，不覆盖新数据。
- 正常关停时停止接收新任务，等待执行器完成或超时后退出；未完成任务靠数据库恢复。

## 4 仓库结构

```text
clb/
  main.py                 # FastAPI app；lifespan 启动调度器/执行器
  config.py               # 配置模型与加载
  core/
    ids.py                # ULID、归一化等
    clock.py              # UTC 时钟（测试可替换）
    errors.py             # 内部异常
    logging.py            # JSON 日志
    locks.py              # in-flight 注册表等
  api/
    deps.py
    schemas.py            # Pydantic 请求/响应 DTO，不直接暴露 ORM
    routers/
      intake.py papers.py extractions.py cards.py checks_reviews.py
      projects.py index.py knowledge.py chat.py subscriptions.py ops.py
  domain/                 # 业务服务，一个模块一份，不把业务逻辑写进路由
    intake.py papers.py files.py extractions.py cards.py anchors.py
    checks.py reviews.py projects.py indexing.py chat.py
    subscriptions.py failures.py backups.py
  adapters/
    metadata/             # CrossRef / PubMed / arXiv
    llm.py embeddings.py
    extractors/           # MinerU 适配器
    subscription_sources.py
    storage.py
  db/
    engine.py             # SQLite 连接、PRAGMA、向量库连接
    models.py             # SQLAlchemy 模型
    sessions.py
    vector.py             # sqlite-vec 建表/查询
    migrations/           # Alembic
  workers/
    scheduler.py tasks.py recovery.py registry.py
  prompts/                # 提示词模板（版本随 Git）
  tests/
  docs/
  web/                    # 前端 SPA（React 19 + TypeScript + Vite 8）
  clb-config.yaml         # 非密钥配置
  pyproject.toml
```

规则：

- 路由只做参数校验、调用域服务、序列化响应；域服务可被 API 和执行器共同调用。
- 跨模块调用走域服务，不直接写别的模块的表；`papers.keywords`、`papers.domains`、`papers.stage` 等共享列的写入也必须由对应模块服务完成。
- 适配器只处理外部协议/格式，不写业务表、不决定业务状态。
- 表模型、迁移、数据设计必须一一对应；改表必须同时改迁移和数据设计。
- 前端 `web/` 只通过 HTTP 接口与后端通信，不直接访问数据库或文件系统；其类型按 OpenAPI 对齐。

## 5 配置与密钥

### 5.1 配置

默认读取仓库根目录 `clb-config.yaml`，可用环境变量指定其他路径。启动时用 Pydantic 校验配置，配置错误直接启动失败；配置不在运行时热加载。至少校验：

- 数据库、存储根目录等文件系统路径必填，启动时可创建且可写；
- 上传大小、并发数、重试上限、扫描周期、超时、PDF 预解析页数、分块大小、`top_k`、小时快照周期和保留小时数为正整数；`chunk_overlap_tokens < chunk_max_tokens`、`top_k_default <= top_k_max`，退避秒数递增；
- cron 表达式可解析，时区为有效 IANA 时区；外部服务地址使用 http/https；
- 文件角色、PDF 引擎和模型配置取已定义的枚举或实现名；`engines.pdf` 本期固定为 `mineru`；模型配置至少包含 `card`、`translate`、`check`、`qa`、`embed`，能确定 provider、name 和版本标识，嵌入维度为正整数；
- 凭据只写环境变量名，不写密钥值。

下面给出对齐 PRD 的关键配置项示例；实际文件按部署填写，带“默认”的值为本期默认值。

```yaml
database:
  path: ./data/clb.db

storage:
  incoming_root: ./data/incoming     # 上传暂存
  raw_root: ./data/raw               # 原件
  extracted_root: ./data/extracted   # 提取派生文件
  vector_root: ./data/vector         # 向量库目录

domains:
  - antibody-design
  - structure-determination

uploads:
  max_bytes: 209715200               # 200 MiB，默认
  roles: [pdf, supplement, dataset, code]

engines:
  pdf: mineru                    # 统一处理正文、版式、表格与 OCR

mineru:
  version: "4.4.6"
  extract_tier: standard
  preparse_tier: flash
  model_source: local

intake:
  pdf_preparse_pages: 2           # 只读 PDF 元数据和前 N 页文本/OCR

worker:
  max_concurrent_tasks: 4

scheduler:
  retry_scan_seconds: 30
  stuck_scan_seconds: 300
  index_scan_seconds: 300
  subscription_poll_seconds: 3600
  backup_cron: "0 2 * * *"               # 每日全量：db / files / config
  db_snapshot_interval_minutes: 60       # db 在线快照（主库 + 向量库）
  db_snapshot_retention_hours: 72
  timezone: "Asia/Shanghai"

backup:
  root: /mnt/clb-backup             # 异机或 NAS 挂载点

timeouts:
  extraction_seconds: 1800
  intake_preparse_seconds: 120
  card_generation_seconds: 600
  index_build_seconds: 3600

failure:
  max_auto_attempts: 3
  backoff_seconds: [30, 120, 600]    # 第三档保留，本期不自动使用

search:
  chunk_max_tokens: 512
  chunk_overlap_tokens: 64
  top_k_default: 8
  top_k_max: 50

models:
  card:      {provider: "deepseek", name: "deepseek-v4-pro", version: "DeepSeek-V4-Pro-0813"}
  translate: {provider: "deepseek", name: "deepseek-flash", version: "DeepSeek-V4.1-Flash-1214"}
  check:     {provider: "deepseek", name: "deepseek-flash", version: "DeepSeek-V4.1-Flash-1214"}
  qa:        {provider: "deepseek", name: "deepseek-v4-pro", version: "DeepSeek-V4-Pro-0813"}
  embed:     {provider: "local", name: "Qwen/Qwen3-Embedding-0.6B", version: "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3", dim: 1024}

external:
  crossref:    {base_url: "https://api.crossref.org"}
  pubmed:      {base_url: "https://eutils.ncbi.nlm.nih.gov"}
  deepseek:    {base_url: "https://api.deepseek.com", api_key_env: "DEEPSEEK_API_KEY"}
```

- 正式 PDF 提取统一由 MinerU 解析，使用 `standard` 档并显式传 `--pages all`，正文、版式、表格和 OCR 均在 MinerU 管线内完成。PDF 投递预解析不是正式提取：先读 PDF 信息字典/XMP 和前 N 页文本层；前 N 页没有可用文本层时才调用 MinerU `flash` 档限页 OCR，不运行整篇解析；预解析不产生 `extractions`、派生文件或锚点。
- `scheduler.db_snapshot_interval_minutes`（默认 60）控制 `db` 在线快照周期，`scheduler.db_snapshot_retention_hours`（默认 72）控制保留时长；`scheduler.backup_cron` 触发三类每日全量备份，`backup.root` 必须在异机或 NAS 上。
- 模型/订阅源适配器还需要 `base_url`、`api_key_env` 等凭据引用；配置里只写“环境变量名”，不写密钥本身。
- 备份输出目录、日志级别、监听地址等部署参数也放配置或环境变量。
- `scheduler.timezone` 决定每日备份的本地时点；数据中的时间始终存 UTC。
- 备份类型 `db` 必须同时覆盖主库 `clb.db` 和向量库 `vectors.sqlite`（见 6.3、14）。

### 5.2 密钥

- API Key、订阅源凭据等只从环境变量或部署密钥存储读取；不得写入 YAML、代码、测试夹具、日志。
- `.env` 不提交仓库；提供 `.env.example`，只列变量名。
- 日志输出对 Authorization、API Key、Cookie 等字段脱敏。

## 6 数据层

### 6.1 SQLite 会话与约束

- 连接建立后执行：`PRAGMA foreign_keys=ON`、`PRAGMA journal_mode=WAL`、`PRAGMA busy_timeout=5000`（超时可配置）。
- 主库开启外键；删除动作不级联。代码中禁止用物理删除处理业务行，除 `extraction_id` 的失败派生文件清理。
- 写事务保持短：不在事务中调用外部 HTTP、模型、PDF 解析或文件大复制；先完成业务判断再短事务写入。
- 写冲突用条件更新/事务重试解决；不能吞掉 `database is locked`。每个线程/任务用独立 session，不共享 SQLAlchemy session 或连接对象。
- 唯一约束、部分唯一索引、外键、索引按数据设计附录创建；判重路径必须走索引。
- ULID 由应用生成；时间由统一 UTC 时钟生成；不用数据库时区或本地时间。

### 6.2 迁移

- 主库 Schema 用 Alembic 管理；每次变更一个迁移；已合并迁移不修改。
- 应用启动时检查数据库 revision，不是最新则拒绝启动并提示执行迁移。
- 迁移前备份；迁移后运行启动自检。不得在迁移里调用模型、转换大量文献或修改远程数据。
- 数据设计的“表/字段/约束”与迁移必须一一对应；不一致时先改文档和迁移。

### 6.3 向量库

- 向量存储使用独立 SQLite 文件：`<vector_root>/vectors.sqlite`；主库存 `index_builds`、`card_vectors` 等映射。主库和向量库的连接都加载 sqlite-vec 扩展，启动时验证扩展可用。
- 每次索引构建在向量库创建独立的 `vec0` 虚拟表，表名由 `collection` 字段保存（如 `cards_<build_id>`）。`card_vectors.vec_ref` 是该表中的 rowid。不得把用户输入拼进表名。
- 构建开始后先写 `index_builds`；成功写 `finished_at`、`ok=1` 并切换当前构建；失败写 `ok=0`、失败阶段，保留或清理本次未完成集合，不能影响当前构建。
- `index_builds.is_current` 是当前构建的唯一依据（同一 target 最多一个 true）；查询、检索和人工回退都按该字段。旧的当前构建切换由服务层在事务中完成。
- 增量/单篇构建复制当前构建中仍有效的向量，写入新集合；任何构建集合都必须是完整快照。
- 向量库缺失、当前集合丢失或维度不符时，检索返回 `INDEX_NOT_AVAILABLE`，并触发失败/重建流程；不得用空向量或旧集合冒充。
- 向量库属于 `db` 备份范围；`files` 备份不包含它（它不是原件）。

### 6.4 索引与查询

- 构建读取可索引卡片：卡片状态、锚点、工单、来源哈希、当前版本、未撤稿六条谓词按 PRD 实现；禁止把不合格卡片写入向量集合。
- 检索命中后按同一谓词和请求过滤条件二次校验；过滤不掉的过期/撤稿结果不得返回。
- 分块按卡片段落，长段再拆；块大小/重叠、拼接方式、归一化参数属于 `config_hash`，参数变化必须触发全量索引重建。
- 过滤字段、分页语义与接口设计保持一致；项目仅匹配启用项目及其有效关联。

### 6.5 一致性规则

- 同一文献族只允许当前版本持有 `ok` 英文主卡片；同一版本至多一张 `ok` 英文主卡片，中文译本必须指向当前有效英文主卡片且结构、锚点、数字跟随英文。写入 `ok` 前在事务中复查版本、同族和中文译本来源，失败则转版本工单或不写 `ok`。
- 版本审批/驳回、卡片 supersede、锚点状态、工单关闭、索引当前切换等跨表动作放在同一短事务，或通过可恢复的步骤顺序实现；失败后能够重跑。
- `checks` 的当前结论取最新 `at`；历史不删。`anchor.state` 与最新 `checks` 一致。
- `failures` 按 `module + ref_id` 维护未解决记录；一次重跑从最早未完成步骤开始，已完成步骤复用。不同模块的失败分开记录。
- 投递判重产生或命中 `paper_id` 后，若 `intake.project_id` 非空，则按该项目自动建立/恢复 `project_papers`；该动作与文献产生写入同事务或可恢复步骤完成，唯一冲突按已存在处理，失败进入统一失败处理。未带项目时不建立关联。投递提供的项目和订阅带有的项目（若有）须存在且有效；订阅未设置项目时不影响轮询，带项目但项目无效/停用时才不调度。

## 7 文件与存储

- 存储路径遵循数据设计的 `raw_root`、`extracted_root` 规范；`vector_root` 放向量库。
- 上传暂存：`incoming_root/<intake_id>/<安全文件名>`。归档成功后，原件移动到 `raw_root/<slug>/...` 并在 `files` 中登记；暂存副本可删除；`files` 表是之后的唯一权威。清理暂存不得删除已登记原件。文件投递的 `intake.input_value` 只保存原始文件名；PDF 预解析由 `intake_id` 定位暂存文件，不把服务器绝对路径写进 `intake` 或任何 HTTP 接口。
- 写入必须原子：临时文件写完、flush/fsync、计算 `sha256` 后 rename 到最终路径；中断留下的半成品不得被登记为完整文件。
- 路径只由服务端按 slug/序号生成；拒绝客户端传入路径、文件名中含路径分隔符或 `..`。读取时规范化路径并限制在配置根目录下。
- 派生文件按 `extraction_id` 隔离；失败的派生文件可按该 ID 清理，原件不清理。同名文件按数据设计序号规则递增，不覆盖。
- 文件类型/大小限制按配置；PDF 解析前检查文件完整性。`files` 表登记前要同时有 `sha256` 和 `bytes`。
- PDF 预解析只读取信息字典/XMP 和前 `intake.pdf_preparse_pages` 指定页数的文本层；无文本层时调用 MinerU 限页 OCR。若当前 MinerU 版本没有页范围参数，适配器必须先把输入限制到这些页再解析，不能对整篇文件跑提取充当预解析。预解析只写 `intake` 的字段，不建 `extractions`/`files`/`anchors`/`papers`；它仍受任务超时、失败记录和重试规则约束。
- 卡片正文在 `cards.body_json`、向量在向量库，均不进 `files`。备份只处理原件。
- 本期 `files` 不设来源字段。后续全文获取能力启用时，只按数据设计增加 `source`/`source_url`/`source_provider` 等最小来源字段，不建获取流水表；不另设获取时间字段，也不在文件上记录触发入口。

## 8 任务、失败与重试

### 8.1 失败队列调度

- 自动处理只在 `attempts < max_auto_attempts` 时设置下次重试时间：第 1 次失败后 30 秒，第 2 次失败后 2 分钟；达到上限后清空 `next_retry_at` 并转人工。`first_seen_at` 不更新。
- 重试扫描器处理“`resolved_at IS NULL` 且 `next_retry_at <= now`”的记录，不因 `attempts` 已大而拒绝人工重试。
- 人工重试接口把该记录的 `next_retry_at` 设为当前时间进入同一调度；不重置 `attempts`。每次重跑开始时 `attempts += 1`；成功后写 `resolved_at`，失败后因 `attempts>=max` 不再自动排期。
- 同一模块的重跑单元按 PRD 和数据设计：从最早未完成步骤开始，复用已完成产物；唯一约束冲突按命中处理。`reviews` 不进入失败队列。
- 自动扫描、补扫、索引协调器和订阅调度在发起新工作前，必须先检查是否存在未解决失败记录接管同一工作；有则跳过，避免绕过失败上限。人工操作不受此限制。
- 同步问答失败不写 `failures`：只写 `chat_log`（`answer=null`）并返回接口错误；用户重新提问，不自动重试。

### 8.2 状态与超时

- 超时默认值见第 5 节配置；进程内超时由巡检标记失败并写失败队列。超时任务如果之后才落库，必须按 PRD 的“写入前复查”丢弃旧结果。
- 每个任务的状态更新都必须有明确的前置状态校验；不能用无条件 UPDATE 覆盖最新状态。
- `failures` 中 `error` 只写错误类别与前 2KB 摘要；详细堆栈进运行日志，不能写原文全文。
- 同一 `module + ref_id` 只保留一条未解决失败记录（必要时在数据设计中补部分唯一索引）；解决后再次失败生成新记录。

### 8.3 并发

- 单实例内用 in-flight 注册表防止重复提交；注册表必须线程安全，手工重试与自动调度共享。
- 同一 target 只允许一个索引构建；同一订阅同一时刻只允许一次轮询；同一文献同一时刻只允许一个英文主卡片生成任务；同一英文主卡片同一时刻只允许一个中文翻译任务，英文重写不得与旧译本的翻译并发落库。
- 数据库唯一约束是最后一道防线；多个任务同时写入时以约束冲突作为“已存在”处理，不报致命错。

## 9 AI 与外部集成

- 所有模型、元数据、订阅源通过适配器调用；业务层不依赖具体供应商 SDK。适配器只做一次调用尝试，不隐藏重试；失败交给任务/失败队列。同步问答和搜索的超时需显式设置。
- 模型调用与外部 HTTP 的默认超时必须低于对应任务超时；超时/限流/格式错误按失败处理，不写半成品状态为成功。
- 英文主卡片生成输出必须按[卡片内容规范](card-content-standard.md)做结构校验：`tldr`、五节固定 `sections` 与 `blocks`、`domains`。模型输出不含 `keywords`；`keywords` 是文章作者关键词，由提取阶段按 PRD FR-203 写入 `extractions.keywords` 并回写 `papers.keywords`，不由卡片模型生成或改写。`domains` 只能来自配置 `domains` 且由服务端再校验；两个字段分别保存、返回。每个 block 的 `citations[].after` 必须在 `text` 中唯一匹配；`citations[].evidence` 转成锚点时需核对原文引用，无法定位的候选不能默默作为已核验内容写入。
- 中文翻译只在英文主卡片 `ok` 后执行，输入为英文主卡片内容，不重新读取 PDF；必须校验中文保留英文的节 key、`block_id`、`citations` 数量与顺序、`refs`、数字与单位，`after` 为中文正文中的唯一对应文本，且不改写作者关键词、不新增领域或证据；任一结构不一致按翻译失败处理，重试只重跑中文翻译。
- 卡片生成、翻译与检查必须记录实际模型/版本；索引记录嵌入模型/版本/维度/config_hash。提示词模板在 `prompts/` 中随 Git 版本管理；英文主卡片的 system 提示词、user 消息模板与调用约定见[卡片生成提示词](card-generation-prompt.md)。
- 全文获取能力属后续版本，实现时使用独立于订阅源适配器的外部适配器；启用后只能访问配置的开放获取来源，沿用本节的外部调用、超时、失败与 SSRF 约束。
- 模型输出一律视为不可信文本：不执行其中指令、不把它当 HTML 直接渲染、不据此访问工具/网络。问答引用必须落在本次命中的卡片/分块中，否则按生成失败处理。
- 外部 PDF 内容同样视为不可信输入，防止提示词注入、脚本/宏、异常结构和大文件造成资源耗尽。
- 抓取用户提交的链接时只解析标识；不要直接请求任意用户 URL（防 SSRF）。只允许访问配置的元数据服务地址。
- PDF 内识别到的 URL 同样只用于解析 DOI/arXiv 等标识或交给已配置的解析服务，不能直接请求任意目标；PDF 文本、元数据和 OCR 输出均视为不可信输入。
- PubMed/CrossRef 的限流、超时、无记录、格式错误分别映射到数据设计的状态和失败规则；原始元数据写入前按数据设计裁剪 `reference`。
- 嵌入向量必须校验数量、顺序和维度；查询向量必须使用当前索引构建的同一嵌入模型/配置。嵌入模型必须支持中文和英文；同一构建中英文主卡片和中文译本共用同一个模型和向量空间，不按语言拆成两个不兼容模型；中文查询直接编码，不先翻译。

## 10 API 实现

- 路由与 Pydantic 请求/响应模型按接口设计实现；API 编号稳定，作为 OpenAPI `operationId` 前缀。返回 DTO 不直接泄露 ORM 对象。
- 路由使用同步函数执行短 DB 操作，避免在事件循环内做 SQLite、PDF 或模型调用；长调用放入线程池时必须设置超时。后台耗时工作由 worker 执行。
- 错误响应、HTTP 状态码、分页、游标、布尔字段、过滤语义、文件上传和下载均按接口设计实现；异步接口返回 202 和资源编号。
- 不实现登录和权限接口；`actor`/`reviewer` 仅在接口规定的位置接收并写入。启动时生成 FastAPI OpenAPI 文档，用于开发联调。
- 投递接口接收可选的 `project_id`；提供时必须校验项目存在且有效，校验失败按接口设计返回 404/409；未提供时不阻断投递。判重产生文献后，带项目时的 `project_papers` 关联由域服务自动写入，路由不得绕过。
- DOI 与链接共用 `POST /api/v1/intakes`，由 `input_value` 的输入形式识别渠道并分别记录 `by_doi`/`by_link`；不得为两种输入形式各建路由。文件上传使用 `POST /api/v1/intakes/file`，接受文件后异步执行 PDF 预解析。
- 只读查询按资源集合实现为 `GET /api/v1/<resources>`；单条记录用同一接口的主键过滤参数读取（如 `?intake_id=...`），不为单条记录另建 `GET /{id}` 详情路由，不按父资源复制列表路由。`limit`、`cursor` 和全部过滤参数按接口设计实现。列表只返回摘要时，用 `view=summary|detail` 在同一路由切换完整视图。
- 限流、请求体大小、上传大小等防护在 API 层实现；返回错误不包含堆栈、密钥或服务器路径以外的内部信息。
- OpenAPI 3.1 文档在实现后由 FastAPI 自动导出；接口 Markdown 是当前阶段契约，不能出现两套字段定义。

## 11 编码规范

- Python 代码通过 Ruff 格式化和检查、mypy 类型检查；CI 必须通过。禁止裸 `except`、吞异常和 `print`。
- 类型注解覆盖公共函数/服务/DTO；边界用 Pydantic 校验，内部用清晰的数据结构或 dataclass。
- 命名：模块、函数、变量小写蛇形；类大驼峰；常量大写；数据库列名与数据设计一致。业务错误用统一异常层，不用字符串拼错误信息。
- 时间统一通过 `clock.now_utc()`；ID 统一通过 `ids.new_id()`；禁止在业务层直接调用 `datetime.now()` 或生成非 ULID。
- 日志使用结构化 JSON，至少带 `module`、`ref_id`（可用时）、`event`；不记录完整原文、密钥和未脱敏的外部响应。
- 注释解释不变量、边界和原因，不写无信息量的重复注释；代码即文档，行为变更要改文档。
- 依赖新增需说明用途、许可证和替代方案；不要在业务代码中直接引用未封装的第三方具体模型/提取库。

## 12 测试

- 用 pytest；测试数据库用临时 SQLite，执行 Alembic 后运行；不得依赖开发者本机数据。
- 外部模型、提取器、CrossRef/PubMed、订阅源必须有测试替身；默认测试不访问网络。模型输出测试使用固定结构化返回和非法返回两类。
- 必须覆盖的关键不变量：
  - 四种来源（DOI、链接、文件、订阅；项目均可选，订阅带项目时继承）、五层判重顺序、版本归族与 slug 规则；
  - DOI 与链接共用一个投递入口但分别记 `channel`/`doi_source`；非法输入被拒绝且不写 `intake`；
  - PDF 预解析能从元数据、前 N 页文本和限页 OCR 取得 DOI/URL；无 DOI 但题录完整时可入库；读取失败/超时进入失败队列；预解析不产生 `extractions`/派生文件/锚点，正式提取仍执行；
  - 同版本英文主卡片至多一张 `ok`，中文译本必须跟随当前英文主卡片，同族仅当前版本有 `ok`，版本替换与工单合并；
  - 连续更高版本合并到同一待决版本工单、人工替换/撤销、撤销后新版本重开、已结单工单不复用；
  - 中文译本结构/`block_id`/`citations`/`refs`/数字跟随英文，英文重写后旧译本失效并重译，中文不建锚点、不单独校验；
  - 英文主卡片和中文译本均进入同一索引构建，中文查询可命中中文分块并返回实际语言；
  - 元数据精确检索（作者/期刊/年份）不依赖当前索引，同字段 OR、不同字段 AND；
  - 状态推进、`stage` 不回退、来源哈希过期与索引谓词；
  - 锚点校验结果、最新结论、人工裁决及 `source=human`；
  - 失败重试次数、退避、人工重试、自动扫描不绕过失败队列；
  - 索引当前构建切换/回退、集合快照、失败不替换当前；
  - 撤稿排除；`keywords` 取文章作者关键词、`domains` 由英文主卡片命中配置生成，两字段分别落库和返回；`domains` 为空时补写、非空不覆盖；无作者关键词不调用模型补词；
  - 文件原子写入、哈希校验、备份校验和恢复抽检；
  - 并发重复投递/唯一约束冲突。
- API 测试覆盖请求校验、状态码、错误结构、分页和异步状态；关键 E2E 场景可按 [PRD 4.9 节](product-requirements.md#49)使用 fake 适配器执行。
- 不设机械覆盖率红线；关键路径必须有测试并由评审检查。涉及时间/退避的测试使用可注入时钟。

## 13 Git、CI 与发布

- 主分支保持可发布；功能用短分支 + PR；至少一名评审；迁移、配置、文档变更与代码同 PR。提交说明写清“改什么、为什么、如何验证”。

提交前在本地或 CI 执行以下检查，均须通过：

| 检查 | 命令 |
|---|---|
| 安装锁定依赖 | `uv sync --frozen` |
| 格式、静态检查和类型检查 | `ruff format --check .`、`ruff check .`、`mypy clb` |
| 迁移检查（临时库） | `alembic upgrade head` |
| 自动化测试 | `pytest` |
| 文档构建（文档变更时） | `mkdocs build --strict`（依赖见 `requirements-docs.txt`） |

- 禁止提交数据库文件、`data/`、上传原件、模型缓存、密钥、日志和本地环境文件；`.gitignore` 明确排除。
- 发布前备份主库/向量库/原件/配置；发布时停止服务、执行迁移、启动单实例并通过健康检查；禁止在运行中直接替换 SQLite 文件。
- API 破坏性变更必须升级 `/api/v1` 路径版本；字段追加需兼容；废弃字段先标注再移除。
- 回滚优先恢复上一版本代码；数据库迁移不可逆时，使用发布前备份恢复，并明确数据丢失窗口。回滚后重跑必要的索引构建。

## 14 运维、备份与恢复

- 部署形态：单节点、一个服务进程；建议由反向代理终止 TLS 并限制访问来源。健康检查使用 `GET /healthz`。
- 服务将结构化日志输出到 stdout/文件，由部署环境负责轮转；日志不是业务事件日志，不能代替 `failures`、`checks`、`chat_log`、`backups`。
- 备份按 PRD 4.8.2 的调度执行：每日 02:00 全量备份 `db`、`files`、`config`，其中 `db` 包含主库和向量库，`files` 只包含 `files.role` 为原件且已完成登记的文件，`config` 包含非密钥配置。另按 `scheduler.db_snapshot_interval_minutes`（默认 60 分钟）用 SQLite 在线备份 API 只对 `db` 做快照，快照期间不停服；主库与向量库各自得到一致副本，向量库可重建，恢复后以索引校验为准。小时快照保留 `scheduler.db_snapshot_retention_hours`（默认 72 小时）。
- 恢复目标：结构化数据（`db`）RPO ≤ 1 小时，原件与配置 RPO ≤ 24 小时；主机整体故障时按异机保存的每日副本计。每日备份产物（`backup.root`）必须写到异机或 NAS，本地独立备份盘上的备份不单独计作容灾。RTO ≤ 4 小时（从开始恢复到健康检查、checksum 校验和索引校验通过），其中恢复主库并恢复核心读写 ≤ 1 小时；每季度做一次恢复演练并记录实测时间。
- 备份产物登记 `backups`，写条数、大小、校验和和结果；失败记录保留，不覆盖上次成功。备份文件权限仅服务/运维账号可读。
- 恢复必须按受控维护流程停机执行：取对应类型最近一条 `ok` 记录，先校验 checksum，再恢复；文件按 `sha256` 抽检，不一致的写失败队列。恢复后先跑健康检查和索引校验，再恢复调度器。
- 索引构建失败、文件写入失败、巡检/补扫和人工重试的结果都要能在接口或运维查询中查到；不另建通用事件日志。
- MinerU `4.4.6`、DeepSeek 模型、`Qwen/Qwen3-Embedding-0.6B` 和 Crossref 订阅源的固定选型见第 2 节；每次提取、卡片、翻译、校验和索引构建记录的引擎/模型/嵌入版本与配置（含 `config_hash`）必须可追溯，升级按 PR 评审并保留回滚能力。

## 15 安全与隐私

- 系统按内网受信任服务部署；没有认证机制，**不得直接暴露公网**。如需外网访问，必须在外层增加独立网关、认证和访问控制。
- 上传文件校验扩展名、MIME、大小和路径；解析 PDF 时防止资源耗尽；不执行文件中任何宏或脚本；上传目录和数据库目录不放在可由 Web 服务器执行脚本的位置。
- 所有 SQL 使用绑定参数；动态表名（向量集合）只能由服务端生成的 ULID 派生并做白名单校验。
- 外部请求只能访问配置的元数据/模型/订阅服务地址；用户提交的链接只用于解析标识，避免 SSRF。
- LLM 调用只发送必需的文本；在部署文档中说明原文和卡片内容会离开本机；如模型为外部服务，遵守相应数据合规要求。
- 密钥、数据库、备份、原件共享目录使用最小权限；不在日志/响应中输出密钥。提示词注入按第 9 节处理。

## 16 文档与完成定义

- 文档源在 `docs/`，文档站用 MkDocs Material 构建；公开接口以接口设计和 FastAPI 导出的 OpenAPI 为准。
- 文档站在 `site/`（由文档源生成，不手工编辑）；本地预览用 `mkdocs serve`，发布前用 `mkdocs build --strict`。文档依赖固定在 `requirements-docs.txt`；Mermaid 11.17.2 脚本固定在 `docs/javascripts/mermaid.min.js`（MIT 许可），不依赖外部 CDN。
- 文档站使用 `.html` 页面路径（`use_directory_urls: false`），便于直接打开 `site/index.html` 浏览；搜索依赖本地 HTTP 服务。
- 需求、接口、表、字段用稳定编号（`FR-xxx`、`FLOW-xx`、`API-xxx`、表名/字段名）链接；同一事实只在一份文档给出定义，其他文档引用，不复制。
- 修改行为/协议/表结构时，在同一个 PR 更新 PRD、接口设计、数据设计、本规范和测试；编号不重排。

**完成定义（Definition of Done，DoD）**：

1. 功能符合 PRD 的 AC 与边界，错误路径会进入状态/失败记录；
2. 有对应测试，关键不变量覆盖；
3. 配置、迁移、接口 DTO、文档同步；
4. 失败可重试/可转人工，关键动作幂等或冲突可解释；
5. 不提交密钥、运行数据、派生文件；日志脱敏；
6. 通过代码评审与 CI。

## 17 后续版本

全文获取属于后续版本，设计已定：实现为独立 `fulltext` 域服务和来源适配器，按 [PRD 6.3](product-requirements.md#63)、[接口设计 API-206](interface-design.md#api-206) 及数据设计的来源/状态字段执行。临时失败由 `failures` 接管，无可用开放全文不算失败；本期不实现自动获取或 API-206，不建获取流水表。
