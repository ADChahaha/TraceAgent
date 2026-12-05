# 技术债与已知限制台账（Tech Debt Tracker）

本页集中跟踪全仓已知待修缺陷、刻意保留的首版妥协与待清理项（单源指针，不在本页复抄详细排查流水）。

## 待修缺陷（中高优先级）

- `frontend` 尾随来源段截断风险：`splitTrailingSourcesSection`（[markdown-evidence.tsx](../../frontend/src/components/markdown-evidence.tsx) L167-L182）在 `citation` 模式下倒序命中 `Sources`/`References`/`来源`/`引用` 标题即无条件丢弃后续全部内容，未校验该节是否仅含引用链接列表，存在误删合法正文末尾小节风险。
- `frontend` / `document_service` PDF 来源行不可直接点击阅读：[html.py](../../document_service/document_processor/pdf/html.py) L56 为 PDF 生成 `<title>Processed Document</title>`，[html_tree.py](../../document_service/document_resources/html_tree.py) L71-L75 与 [documents.py](../../document_service/document_resources/documents.py) L49-L53 优先取 `<head><title>` 拼接 `-Processed Document` 目录后缀（DOCX 在 [docx_processor.py](../../document_service/document_processor/docx/docx_processor.py) L201 为 `<title>Processed DOCX</title>`），而 [source-reader.tsx](../../frontend/src/components/session/source-reader.tsx) L11-L13 的 `documentLabel` 仅剥离 `-Processed (?:DOCX|PDF)$`，导致 [documents.tsx](../../frontend/src/components/session/documents.tsx) L105-L111 匹配 `matchedRoot` 失败，PDF 在 `Sources` 列表渲染为不可点击 `<span>` 且阅读器标题与下拉框保留 `-Processed Document` 后缀（点击引用或下拉切换仍可阅读）。
- `document_service` / `backend` MinerU 代理透传与错误超时误判：[knowledge_store_http.py](../../shared/traceagent_shared/knowledge_store_http.py) L21-L88 对回环地址已设 `trust_env=False`，但 [converter.py](../../document_service/document_processor/pdf/converter.py) L100-L105 的 `build_mineru_env()` 原样继承宿主机代理环境变量；当存在 `ALL_PROXY=socks5://...` 且未装 `socksio` 时，`mineru` 内部 `httpx.AsyncClient(timeout=timeout, ...)` 直接抛 `ImportError` 阻断 PDF 解析（502），且 [user_errors.py](../../backend/services/user_errors.py) L69/L84 按 `"timeout"` 子串匹配会把堆栈文本中的 `timeout=timeout` 误映射为超时提示。

## 已知架构限制与待清理项（低优先级，按需立项）

| 领域 | 已知限制 / 待清理项 | 来源文档 / 源码 |
| --- | --- | --- |
| `document_service` | PDF MinerU 3.1.6 `pipeline` 标题层级偏粗、目录页降级散行；[html_blocks.py](../../document_service/document_processor/pdf/html_blocks.py) 中 `markdown_is_body_subheading` 留有少量日语简章轻量规则，且残留未消费的 `markdown_layout_features`（由 [html.py](../../document_service/document_processor/pdf/html.py) 再导出）；PDF/MinerU 端到端全链路实测待补 | [document_processor/docs/DECISIONS.md](../../document_service/document_processor/docs/DECISIONS.md) |
| `agent` | 每次 `search_embedding` 调用起一次性 OpenVINO 子进程（冷启约 2.3s、峰值约 420MB），暂未引入常驻 worker 池与并发上限；第三方中转偶发断流与缺失终态信号目前仅靠图内 5 次重试恢复 | [file_extraction_agent/docs/DECISIONS.md](../../agent/service/file_extraction_agent/docs/DECISIONS.md) |
| `agent` 遗留清理 | [messages.py](../../agent/service/file_extraction_agent/core/messages.py) L39-L40 列出 `ls / grep / read` 未列 `search_embedding`；[test_loop.py](../../agent/tests/file_extraction_agent/test_loop.py) L139-L173 残留英文 system prompt 原文子串快照断言 | [core-beliefs.md](../design-docs/core-beliefs.md) |
| `backend` / `agent` 运行期源隔离 | 前端在运行态禁用上传与删除，但后端 [session_resource_mixin.py](../../backend/services/session_resource_mixin.py) 的 `_handle_upload`/`_handle_remove` 未校验 `active_turn_id`，且 `agent` 工具（[tools/__init__.py](../../agent/service/file_extraction_agent/core/tools/__init__.py)）暂未按轮传入 `source_ids` 快照过滤，直接并发调用后端 API 时运行中轮次可见新增或被删文档块 | [resources-and-concurrency.md](../../backend/docs/session_manager/resources-and-concurrency.md) |
| `storage` | 单机本地目录实现，无 S3 Signature v4 鉴权、版本控制、副本、配额、加密与跨节点共享 | [storage/docs/DESIGN.md](../../storage/docs/DESIGN.md) / [storage/core/DECISIONS.md](../../storage/core/DECISIONS.md) |
| `backend` | 单进程单用户部署，无跨进程 manager owner 协调与多租户鉴权；旧 `qa_*` 表不自动迁移 | [backend/services/DECISIONS.md](../../backend/services/DECISIONS.md) / [backend/crud/DECISIONS.md](../../backend/crud/DECISIONS.md) |
| `scripts` | [scripts/start.sh](../../scripts/start.sh) 仅 `sleep 1` 检查 PID 存活，未做 gRPC Health / HTTP `/healthz` 就绪轮询 | [scripts/docs/DECISIONS.md](../../scripts/docs/DECISIONS.md) |
| 跨服务联调 | 日常单元测试较多依赖 Fake/Mock，跨服务协议或前端交互变更需在验收标准中补真实运行态端到端验证 | [core-beliefs.md](../design-docs/core-beliefs.md) |

## 维护规则

- 某次任务刻意留下的临时妥协或新发现的非本次范围缺陷，当轮登记到本台账或建入 `docs/exec-plans/active/`。
- 已解决的条目从本页移除，具体变更留存对应包 `DEVLOG.md` 与 `docs/exec-plans/completed/`。
