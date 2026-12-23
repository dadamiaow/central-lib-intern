# 项目流转专题

## 1 全景图

本专题按文献从收件到被使用的生命周期展开。下面只画正常主链、主要产物和外部调用；字段、接口、状态以及失败分支由后续分节展开。

[![CLB 项目全景图：从文献收件、识别入库、提炼成卡、校验复核到索引与使用的主流程](assets/project-flow-overview.svg)](assets/project-flow-overview.svg)

*点击图片可查看原尺寸。*

读图时抓住三个点：

- **主线只有四段**：接入 → 收件识别入库 → 提炼与校验 → 索引与使用。订阅只是入口之一，项目只是可选的关联与检索过滤上下文，异常重试和人工改判不占据主链位置。
- **同一能力可能在不同阶段出现**：PDF 投递中若调用 MinerU，只对前几页做 OCR，不写 `extractions`、不推进 `stage`；文献建立后的 MinerU 才做全文提取并写入 `extractions`。
- **业务记录和文件、向量分开存**：图中 `intake`、`papers`、`files` 等业务表在主库 SQLite；原件和派生文件内容在文件存储，`files` 只登记路径和元数据；向量写入独立的 SQLite + sqlite-vec 向量库，由 `card_vectors` 映射。

## 2 收件

[![CLB 项目流转专题第 2 节分节拓扑图：受理、写 intake、PDF 限页预解析与失败回路](assets/project-flow-02-intake.svg)](assets/project-flow-02-intake.svg)

*点击图片可查看原尺寸。*

本节只负责把投递接住、留下可追的 `intake`，并完成 PDF 限页预解析；DOI/链接的标识解析、元数据补全与校验、判重留给第 3 节。

- **先校验，再留行。** DOI 与链接共用 API-101，文件走 API-102，第 8 节的订阅发现则直接写入 `by_subscription`。有效投递写一条 `intake` 初始行并异步处理：`channel` 按来源记为 `by_doi`、`by_link`、`by_file` 或 `by_subscription`；`project_id` 可空，非空时必须存在且 `active=1`。每次有效投递都新增一条记录，重复调用不去重；写前校验不通过的请求不产生 `intake`。文件先暂存在 `incoming_root/<intake_id>/`，`input_value` 只记上传时的原始文件名，文件投递另写并返回 `file_sha256`。
- **只有 PDF 文件投递先做预解析。** 条件是 `channel=by_file` 且上传请求的 `role=pdf`（`role` 只是请求字段，不写回 `intake`）。后台读取 PDF 信息字典/XMP 和前 N 页文本层（配置 `intake.pdf_preparse_pages`，默认 2）；前 N 页没有可用文本层时，才由 MinerU 适配器对 1–N 页做 `flash` OCR。按元数据、正文、URL 的顺序取得候选 DOI，并把 `doi`、`doi_source`、`doi_status`、`metadata_json`、`metadata_status` 回写到同一 `intake` 行。取不到 DOI 时记 `not_found`，不拦截，继续走无 DOI 流程。预解析是后台步骤，没有单独的 HTTP 接口。
- **失败回到同一次投递。** 读取失败或超过默认 120 秒超时，写 `failures(module='intake', ref_id=intake.id)`，将 `intake` 的 `doi_status`、`metadata_status`、`decision` 置为 `failed`，由第 9 节的统一调度接手。重试的最小单元仍是本次投递（同一条 `intake`），从最早未完成步骤继续：预解析失败从预解析重跑，已完成的接收步骤复用，不重复建文献。`needs_review` 不进失败队列，其人工改判由第 3 节的 API-104 处理。
- **不越界。** 本节不写 `papers`、`files`、`extractions`、`anchors`，不推进 `papers.stage`。识别、元数据补全与判重交第 3 节；归档与正式全文提取交第 4 节。图里的灰色虚线只表示异步转交或只读查询，预解析、自动重试和调度均不是 HTTP 接口。

## 3 识别、元数据与判重

## 4 归档与全文提取

## 5 英文主卡片、锚点与中文译本

## 6 校验与人工复核

## 7 项目、索引、检索与问答

## 8 订阅与增量发现

## 9 异常与运维
