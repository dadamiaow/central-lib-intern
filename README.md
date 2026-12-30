# CLB

CLB 是一个以可核验知识卡片为中心的中央文献库。文档覆盖项目流转、产品需求、数据设计、接口设计、卡片内容规范和卡片生成提示词。

文档只描述当前生效的最终设计，不记录修改过程，不保留已合并、移除或更名的接口编号、路径和旧描述。

## 仓库目录结构

| 路径 | 说明 |
|---|---|
| `docs/` | MkDocs 文档中心源码（首页、项目流转专题、产品需求、数据设计、接口设计、卡片规范、提示词说明及静态图/交互沙盘资产） |
| `流程梳理/` | 分阶段设计文档：`00-目录与分层约定.md` 及 `01–04` 各阶段成对的 `流程框架.md` / `结构梳理.md` |
| `clb/prompts/` | 英文主卡片生成与单段局部修复的提示词模板（由 `docs/card-generation-prompt.md` 直接引用） |
| `tools/` | 静态 FSM 与数据血缘图生成（`generate_fsm_diagrams.py`）、沙盘拓扑校验与编辑（`topology.py`）、MkDocs 离线搜索钩子（`mkdocs_hooks.py`） |
| `变更方案/` | 跨模块方案变更分工与发起人验收清单 |
| `mkdocs.yml` | MkDocs Material 站点构建配置（离线内置 `docs/javascripts/mermaid.min.js`，MIT 许可） |

## 本地预览

最简单的方式是双击 `打开文档.cmd`：若本地尚未生成 `site/`，它会先自动执行构建，再启动本地 HTTP 服务并打开浏览器。

也可以手动执行（在仓库根目录）：

```powershell
py -m http.server 8010 --directory site
```

然后访问 `http://127.0.0.1:8010/`。

也可以直接打开 `site/index.html` 浏览正文；浏览器在 `file://` 下通常无法加载默认 JSON 搜索索引（构建钩子已额外生成离线脚本），完整搜索体验建议通过本地 HTTP 服务打开。

## 重新生成文档站

需要 Python 3.12+（虚拟环境可使用 `.venv` 或 `.venv-docs`）：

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
