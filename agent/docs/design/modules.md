# Agent 模块边界

返回 [Agent Service Design](../DESIGN.md)。

## 核心模块表

| 模块 | 职责 |
| --- | --- |
| `../agent_proto/agent.proto` | 仓库根目录的共享契约；独立发布 `traceagent-protocol`，agent/backend 均可依赖 |
| `main.py` | agent service 的 `grpc.aio` 启停、`AsyncHttpKnowledgeStore` 装配注入与销毁、消息大小配置、异步 Health 与 CLI 探活 |
| `document_service/main.py` | document service 的 `grpc.aio` 启停、`S3ObjectStore` / `HttpKnowledgeStore` 装配注入、异步 Health 与 CLI 探活 |
| `routes/__init__.py` | 注册异步业务方法，将注入的 `knowledge_store` 传入问答编排并转发流 |
| `document_service/routes.py` | `DocumentResourceService` protobuf 转 `UploadedFile`，在线程中调用上传入口，编码响应并映射 RPC 错误 |
| `../document_service/document_resources/application.py` | 校验上传与移除批次，列 `raw/` 驱动增量解析，调用 `resources` 增量写入知识库并更新 `raw/` |
| `../document_service/document_processor` | PDF 调 MinerU、DOCX 调 python-docx，输出带 CSS 的 HTML |
| `../document_service/document_resources` | HTML 转文档树、文档分块与 embedding 编码，通过 `KnowledgeStore` 增量写入知识库 |
| `routes/file_extraction_agent.py` | protobuf 转普通参数，透传 `knowledge_store` 调用 application，编码输出并映射 RPC 错误、传播取消 |
| `service/file_extraction_agent/application.py` | 校验、读取轻量知识库清单构建 `KnowledgeContext`、模型装配、core 输出归一化、事件编号与唯一终态 |
| `service/file_extraction_agent/core/loop.py` | Agent 接口：校验输入、组装 `build_tools(context, knowledge_store)` 与历史消息、执行图并转换原生流输出 |
| `service/file_extraction_agent/core/contracts.py` | 模型与工具调用协议、`KnowledgeContext`、`KnowledgeReader` Protocol、单一 `BoundModel` 与类型定义 |
| `service/file_extraction_agent/core/messages.py` | 提示词、历史转换、响应校验、终止信号与消息 JSON 归一化 |
| `service/file_extraction_agent/core/model_invocation.py` | 单次模型调用、流式聚合和失败结果 |
| `service/file_extraction_agent/core/title.py` | 会话标题轻量模型流式生成、回退 `[model]` 配置与成对符号清洗 |
| `service/file_extraction_agent/core/executor.py` | 工具并行执行、共享超时、逐项结果回调与取消清理 |
| `service/file_extraction_agent/core/graph.py` | LangGraph 状态、单次请求/指数退避/工具节点、路由及节点停止检查 |
| `service/file_extraction_agent/core/tools/ls.py`、`grep.py`、`read.py` | 直接经注入 `KnowledgeReader` 异步调用第 1 层知识库检索接口 |
| `service/file_extraction_agent/core/tools/worker_client.py` | 父进程侧编码子进程客户端：下发 `encode_query`、等待向量返回、`finally` kill |
| `service/file_extraction_agent/core/tools/embedding.py` | 调用子进程编码单条 query（dimension<=0 时跳过）并转发 `knowledge_store.search_vectors` |
| `service/file_extraction_agent/core/tools/worker.py` | 一次性编码子进程入口（仅支持 `encode_query`） |
| `service/file_extraction_agent/core/tools/ov_embedder.py` | 纯 OpenVINO 查询编码器（tokenizer + IR + mean pooling + L2） |
| `traceagent_shared`（`shared/`） | `object_store`（`ObjectStore`/`S3ObjectStore`）、`knowledge_store`（`KnowledgeStore`/`AsyncKnowledgeStore` 与 HTTP 实现）及 `config` |

## 服务交接

- 两个业务服务通过第 1 层 `storage` 交接，互不通过 Python import 交接。
- document service 将原始文件写入 `raw/`、结构化文档树与向量增量写入 `notebook.sqlite`；agent service 仅通过 `AsyncKnowledgeStore` 只读查询知识库，不接触 `raw/`，不拉取整包与全量向量。
