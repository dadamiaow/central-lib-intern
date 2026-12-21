# AGENTS.md

## 文档入口

- 先看 `docs/index.md`：文档分级、导航和未决问题。
- 当前阶段范围与验收以 `docs/04-计划/mvp.md` 为准；`docs/01-需求/`、`docs/02-设计/`、`docs/03-工程规范/` 是权威契约。
- 集群操作前先读 `docs/05-运维参考/cluster-agent-guide.md`；本地启动与常用命令在 `README.md` 的“后端快速开始（MVP）”。

## 约束

- MVP 是主设计契约的实现子集：接口路径、DTO、表字段、枚举与约束沿用设计文档；只减少范围，不另起简化契约。
- 代码注释和 docstring 用中文；标识符、文件名和路径保持英文。
- `.env`、`data/`、`work/`、`backups/` 不提交；不打印、不复制任何密钥。
- prompt 契约改动同步更新 `tests/test_prompts.py`；card/check 真实数据回归用例（`tests/fixtures/prompt_regression.json`）同步更新 `tests/test_prompt_regressions.py`；qa prompt 目前只有 `tests/test_prompts.py` 的契约测试。
- Git 按 `docs/03-工程规范/engineering-standards.md` §13：功能用短分支 + PR 合回 `main`；提交/推送前确认 `git branch --show-current` 和上游分支，验收后及时合并回 `main`，不要长期停留在旧分支。
- 改动后按工程规范 §13 执行检查：`uv sync --frozen`、`ruff check .`、`ruff format --check .`、`mypy clb`、临时库 `alembic upgrade head`、`pytest`；文档变更执行 `mkdocs build --strict`（依赖见 `requirements-docs.txt`）。
- 提交说明写清“改什么、为什么、如何验证”。
