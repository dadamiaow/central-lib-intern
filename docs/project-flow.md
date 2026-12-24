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

本节把一次投递从入口送到 `intake`，再异步完成 PDF 轻量解析、元数据门禁和判重，最后交接给文献入库、归档与全文提取。

- **前置准备不写库。** 本期直接 HTTP 投递只有一个 PDF 文件入口 `POST /api/v1/intakes`。服务端先同步完成类型、大小、魔数、文件名、临时暂存和 `sha256` 校验；通过后原子移入 `incoming_root/<intake_id>/` 并创建 `intake`，入队后返回 `202`。准备失败直接拒绝，不产生 `intake`。`channel` 保留来源口径：本期直接上传记 `by_file`；后续 DOI、链接和订阅由独立 acquisition 取得 PDF 后，复用同一条 intake 管线并保留 `by_doi` / `by_link` / `by_subscription`。
- **创建后异步解析与回写。** `intake` 创建后由后台 worker 串联处理，读取 PDF 的 XMP、Info 和前若干页文本，提取 DOI、标题、作者、年份、期刊、arXiv/PMID 与 `kind` 线索；可选的外部元数据补全靠 resolver seam，默认离线。随后映射 `kind`，回写 `metadata_json`、`metadata_status`、`doi_status` 和 `doi_source`。预解析和元数据补全没有独立 HTTP 入口。
- **门禁后判重并落库。** `title`、`kind`、`year` 三项通过元数据门禁后才进入判重；判重按强标识优先，结论只允许 `duplicate`、`create_version`、`create_paper`、`needs_review`（执行前可为空）。随后按结论写 `papers` / `files`、归档 PDF，再向完整提取交接。元数据门禁不通过或后台执行失败时，回写对应的 `metadata_status` / `doi_status` 并进入 `failures`，不以 `decision` 表示失败，也不能绕过门禁创建 `papers`。具体判重规则见第 3 节，归档与提取见第 4 节。
- **失败回到同一次投递。** `intake` 创建后，若后台解析、元数据校验、判重或落库失败，保留同一条 `intake` 和已完成的准备结果，写入 `failures(module='intake', ref_id=intake.id)`；统一重试以本次投递为单位，从最早未完成步骤继续，不重复创建 `intake` 或文献。重试退避、超时补扫和迟到结果保护见第 9 节。

## 3 识别、元数据与判重

## 4 归档与全文提取

## 5 英文主卡片、锚点与中文译本

## 6 校验与人工复核

## 7 项目、索引、检索与问答

## 8 订阅与增量发现

## 9 异常与运维
