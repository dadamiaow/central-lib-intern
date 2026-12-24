# CLB

CLB 是一个以可核验知识卡片为中心的中央文献库。文档覆盖产品需求、数据设计、HTTP 接口和工程规范。

## 文档入口

- [文档首页](docs/index.md)
- 生成后的文档站在 `site/index.html`。
- 原根目录的 `CLB-数据与记录设计.md` 已迁入 [docs/02-设计/data-design.md](docs/02-设计/data-design.md)。
- Mermaid 11.17.2 浏览器脚本随文档站本地提供（`docs/javascripts/mermaid.min.js`，MIT 许可），用于离线渲染图。

## 本地预览

最简单的方式是双击 [打开文档.cmd](打开文档.cmd)：它会启动本地服务并打开浏览器。

也可以手动执行（在仓库根目录）：

```powershell
py -m http.server 8010 --directory site
```

然后访问 `http://127.0.0.1:8010/`。

也可以直接打开 `site/index.html` 浏览正文；浏览器在 `file://` 下通常无法加载搜索索引，使用搜索时请通过本地 HTTP 服务打开。

## 重新生成文档站

需要 Python 3.12+：

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-docs.txt
mkdocs serve
```

发布前执行严格构建：

```powershell
mkdocs build --strict
```

文档源在 `docs/`，`mkdocs.yml` 是站点配置，`site/` 是生成结果，不手工编辑。

## 后端快速开始（MVP）

需要 Python 3.12+ 和 uv。MVP 已跑通：上传 PDF → MinerU 提取 → 卡片与锚点 → 自动校验 → 向量索引 → 检索与带引用问答。

### 1. 安装与配置

```powershell
uv sync --dev
Copy-Item .env.example .env
# 编辑 .env，填入 MINERU_API_KEY、LLM_API_KEY 等密钥（不要提交 .env）
```

配置默认读取仓库根目录的 `clb-config.yaml`（可用环境变量 `CLB_CONFIG` 指定其他路径）；密钥只从环境变量或 `.env` 读取。关键外部服务：

- **MinerU**：`extraction` 段，密钥环境变量 `MINERU_API_KEY`；
- **LLM**：`models.card` 段，密钥环境变量 `LLM_API_KEY`；
- **Embedding**：`models.embed` 段，默认 `http://127.0.0.1:8001/v1`，调用 OpenAI 兼容的 `/v1/embeddings`。启动一个 Qwen3-Embedding-0.6B 服务并把 `EMBED_BASE_URL` 指向它即可；集群部署与 Slurm 作业规则见 `docs/05-运维参考/cluster-agent-guide.md`（不要把推理服务直接跑在登录节点）。

### 2. 迁移与启动

```powershell
uv run alembic upgrade head
uv run uvicorn clb.main:app --host 127.0.0.1 --port 8000 --workers 1
```

服务启动时会检查数据库迁移版本是否为最新；未迁移会拒绝启动并提示执行 `alembic upgrade head`。启动后打开 `http://127.0.0.1:8000/docs` 联调。

### 3. 最小调用流程

1. `POST /api/v1/intakes/file`：上传 PDF（multipart `file` 必填、`actor` 必填，`role` 可选）；文件先校验并暂存、计算 `file_sha256`，通过后才写 `intake`，返回 `202`、`Location: /api/v1/intakes/{id}` 和初始 Intake 对象（初始 `state=processing`）。没有 PDF 的请求不创建 `intake` 或 `papers`；旧的 `POST /api/v1/intake/file` 保留为兼容别名（已废弃）。
2. 轮询 `GET /api/v1/intakes/{intake_id}`，直到 `state` 不是 `processing`：`state=completed` 时查看 `decision`（`create_paper` / `create_version` / `duplicate`；`attach_file` 仅保留兼容）并按需取 `paper_id`；`state=failed` 时查看 `decision` 与 `GET /api/v1/failures`。`decision=create_paper` 表示判重已确定为新建文献，后台随后才执行完整 MinerU 提取、卡片生成和自动校验；完整提取状态可继续查看 paper / extraction / failures。`GET /api/v1/intakes` 可列出和过滤投递记录。
3. `GET /api/v1/papers/{paper_id}/cards`：确认卡片 `status=ok` 且 `indexable=true`；必要时查看 `GET /api/v1/failures` 并调用 `POST /api/v1/failures/{failure_id}/retry`。
4. 确认 Embedding 服务可用后调用 `POST /api/v1/index-builds`，请求体 `{"scope": "full"}`；轮询 `GET /api/v1/index-builds/{index_build_id}` 直到 `state` 为 `succeeded` 或 `failed`（失败时查看 `failures`），成功后再用 `GET /api/v1/index-builds/current` 确认当前构建。
5. `POST /api/v1/search` 做向量检索；`POST /api/v1/qa` 做带引用问答；`GET /api/v1/chat-logs` 查看问答记录和会话历史。

MVP 只开放 `scope=full` 的全量索引构建；增量构建和索引回退在后续批次实现。

### 4. 常用检查

```powershell
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy clb
```
