# 存储访问、请求内执行与取消边界

返回 [文档问答执行设计](../DESIGN.md)。

## 事件结构与校验

- `schemas.CompletionEvent` 使用普通 dataclass，动态 `args`/`result` 保留原值；`Unset` 区分字段缺省与 JSON `null`，编码器保留显式零值和 `false`。
- `application` 使用 Pydantic `JsonValue` 校验嵌套动态值并拒绝非有限数值，不提前生成 JSON 字符串；路由在输出时只序列化一次。
- 请求级校验由 `application` 完成，`schemas` 只保留正在使用的消息、配置、资源引用与事件类型。

## 存储访问与 KnowledgeContext 预检

- `agent/main.py` 装配根构建 `traceagent_shared.knowledge_store_http.AsyncHttpKnowledgeStore`（endpoint 与 `S3_ENDPOINT_URL` 一致，默认 `http://localhost:9000`），服务关闭时调用 `aclose()`；`application` 与 `core` 仅依赖 `core/contracts.py` 中的 `KnowledgeReader` Protocol，符合依赖倒置原则（DIP）。
- `resolve_knowledge_context(resource_refs, knowledge_store)` 按 `type` 解析 `documents` 与 `index` 的 `s3://<bucket>/...` 定位并请求 `/kb/{bucket}/manifest`，校验同桶、`version` 及非空 `model_id` 后返回轻量 `KnowledgeContext(bucket, model_id, backend, dimension)`，全程不拉取 `documents.zip`、文档正文或向量矩阵。
- `ls`、`grep`、`read` 在协程内直接经 `KnowledgeReader` 异步检索；`grep` 的行级大小写不敏感字面匹配在第 1 层 `storage` 完成，`covered_files` 在 `storage` 写入阶段已规范为 `documents/...` 路径。

## 请求内执行流

`application.stream_completion` 校验 `completion_id` 格式、非空 `messages` 与资源，解析 `KnowledgeContext` 并调用 `build_qa_model` 后消费 `stream_execution`。路由只负责输入转换、输出编码、RPC 错误映射和取消传播；无 manager、运行时类、独立 producer、锁或队列，相同 `completion_id` 的 RPC 互不影响。

```text
handler 使用 aclosing 消费 application.stream_completion(...)
  -> application 预检 manifest 获取 KnowledgeContext、装配模型，调用 stream_execution(...)
  -> 输出 completion.created 与 source_indexed（仅 ok=true，不遍历文档）
  -> 直接 async for 消费 core.run_qa_stream，逐条分配 seq 并由路由编码 protobuf
  -> 正常结束输出 completion.completed；普通异常输出 completion.failed
```

- 暂停消费时外层不主动生产，由 gRPC 负责网络流控；图内部仍可并行运行工具，由 executor 清理未完成子任务。
- 首事件前参数错误映射 `INVALID_ARGUMENT`，其他初始化错误映射 `INTERNAL`。标准库与内部依赖顶部导入，重型 embedding 依赖仅按需在 `encode_query` 子进程加载。

## 取消与进程边界

```text
客户端取消原 ChatCompletion call / deadline / 断连
  -> grpc.aio 取消 handler -> 当前 await 收到 CancelledError 并沿模型/图传播
  -> aclosing 逐层关闭 stream_completion 与内层生成器
  -> executor 清理未完成工具 Task；worker_client finally kill 正在运行的 encode_query 子进程
  -> 执行退出，不交付取消终态
```

- 取消不撤回已交付事件或副作用，不强制中断同步代码，清理时间无固定保证；持久化状态与迟到写入拒绝由 backend 管理。
