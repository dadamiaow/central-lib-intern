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

## 后端开发（阶段 0）

需要 Python 3.12+ 和 uv：

```powershell
uv sync --dev
uv run alembic upgrade head
uv run uvicorn clb.main:app --host 127.0.0.1 --port 8000 --workers 1
```

服务启动时会检查数据库迁移版本是否为最新；未迁移会拒绝启动并提示执行 `alembic upgrade head`。配置默认读取仓库根目录的 `clb-config.yaml`（可用环境变量 `CLB_CONFIG` 指定其他路径）；密钥只放 `.env`，参考 `.env.example`。

常用检查：

```powershell
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy clb
```
