# 资源生命周期、问答运行时与对外契约

返回 [Agent Service Design](../DESIGN.md)。

## 资源生命周期

- 原始上传文件与在线知识库均托管在独立的 `storage` 服务（仓库顶层 `storage/`）：`raw/<filename>` 经 S3 端点保存，结构化树与向量写入同桶 `notebook.sqlite`（`/kb/{bucket}/...`）。
- 同一会话共享固定桶 `res_<session_id>`。解析、分块或编码失败不写入知识库与 `raw/`；已有知识库损坏时直接拒收，不静默重算。
- 资源定位含 `documents?rev=...`、`index?rev=...` 与 `raw/<filename>`；agent 只解析 bucket 并通过知识库 `manifest` 获取 `model_id`、`backend` 与 `dimension`，不下载原始文件也不整包拉取文档或向量矩阵。
- `manifest` 固定 embedding 模型、后端和分块配置。问答检索仅对用户 query 做单条编码，再由 `storage` 执行余弦点积返回 Top-K，不在 agent 侧重建文档向量。
- 问答完成、失败、取消都不删除资源。资源增删统一通过 `backend` 调度 `PrepareResources` 完成。
- `agent` 装配根（`agent/main.py`）通过 `traceagent_shared.knowledge_store_http.build_async_knowledge_store()` 创建只读客户端，endpoint 与 `S3_ENDPOINT_URL` 一致（默认 `http://localhost:9000`）。

## 问答运行时

`service/file_extraction_agent/application.stream_completion` 接收普通请求参数与注入的 `knowledge_store`，负责业务校验、读取轻量 `manifest` 构建 `KnowledgeContext` 和装配模型；内部 `stream_execution(context, qa_model, messages, run_options, knowledge_store=...)` 消费 `core.loop.run_qa_stream` 并生成类型化业务事件。路由只做协议适配，application/core 不依赖 protobuf、gRPC 或具体 HTTP 客户端。

- 图使用 `QaState` 保存消息与重试状态，工具按需绑定 `KnowledgeContext` 与 `KnowledgeReader`；多轮之间完全无状态。
- 不同 RPC 不共享可变执行状态；`completion_id` 保留格式校验，但不用于注册、去重或取消。

```text
模型节点返回 AIMessage
  -> application 输出 model_message.started/delta/done、重试通知和 tool_started
  -> 工具节点并行执行，按共享 deadline 逐项经 custom 输出 ToolMessage，完整历史供下一轮模型使用
  -> 每项携带调用 ID、名称、参数和成功/失败结果
  -> application 输出 tool_completed / tool_failed，不维护 pending 配对字典
```

- 正常完成输出 `completion.completed`；普通执行异常输出 `completion.failed`；`CancelledError` / `GeneratorExit` 直接传播，不补发终态。
- 生成器逐层关闭，工具 `finally` 清理子进程。资源参数错误在首事件前返回 `INVALID_ARGUMENT`。

## 对外接口与迁移

- 文档服务接口：`DocumentResourceService.PrepareResources`（上传/删除并增量更新知识库与 `raw/`），默认监听 `127.0.0.1:8002`；历史 `ReadBlocks` RPC 已下沉至第 1 层 `storage` HTTP 端点并从协议移除。
- agent 服务接口：`AgentService.ChatCompletion`（`resource_refs` + `messages` 输出 `CompletionEvent` 服务端流）与 `AgentService.GenerateTitle`（无状态异步生成会话标题），默认监听 `127.0.0.1:8001`。
- 采用标准 gRPC Health 探活，两服务各自注册 Health 名称；不提供问答查询或能力查询 RPC。
- 不再提供 FastAPI、HTTP 路由和 SSE；旧问答 `documents` 输入不保留。
- backend 分别通过两个 gRPC client 连接两服务；取消通过原 gRPC call 定位执行，无需按 completion ID 路由。
- 模型装配保存单一 provider 和调用方式，工具采用异步调用；取消沿 Task 传播，可见文本统一由 `messages.visible_text` 提取；已移除 DeepSeek 专用适配，统一使用标准 `ChatOpenAI`。
