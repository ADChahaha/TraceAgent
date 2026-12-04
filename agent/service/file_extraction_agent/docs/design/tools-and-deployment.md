# 工具子进程、文档树引用与跨轮部署

返回 [文档问答执行设计](../DESIGN.md)。

## 工具模块与子进程分工

工具对模型暴露 async coroutine，executor 仅 `await tool.ainvoke`。轻量结构化工具（`ls`、`grep`、`read`）直接通过注入的 `KnowledgeReader`（第 1 层 `/kb/{bucket}/...` HTTP 端点）异步检索；只有 `search_embedding` 在向量维度 `> 0` 时调用 `worker_client.encode_query` 启动一次性子进程编码单条 query（经 stdin 传入 `{operation: "encode_query", model_id, query}`），拿到向量后再请求知识库 `/search` 接口。

- 模块分工：`tools/ls.py`、`grep.py`、`read.py`、`embedding.py` 各自单文件；编码子进程入口为 `tools/worker.py`，父进程客户端为 `tools/worker_client.py`，纯 OpenVINO 查询编码器为 `tools/ov_embedder.py`，`KnowledgeContext`/`KnowledgeReader` Protocol 定义在 `core/contracts.py`，异常归一化在 `base.py`（注意 `run_async_tool` 显式透传 `asyncio.CancelledError` 保证任务取消及时触发子进程 kill）。
- 工具工厂直接使用 LangChain `@tool` 返回 `BaseTool`，不保留缺依赖降级分支。

```text
resolve_knowledge_context(resource_refs, knowledge_store)
  -> 校验 documents/index 的 bucket 一致且非空
  -> 调用 knowledge_store.get_manifest(bucket) 校验 version / model_id / dimension
  -> 返回 KnowledgeContext(bucket, model_id, backend, dimension)
  -> 参数/定位/清单错误映射 ValueError（INVALID_ARGUMENT）；存储传输错误映射 RuntimeError（INTERNAL）

ls / grep / read
  -> await knowledge_store.ls / grep / read(context.bucket, ...)
  -> 直接将第 1 层返回包装为规范 ToolPayload；知识库错误由 run_async_tool 转为 ok:false

search_embedding
  -> dimension <= 0（仅空文档库）直接返回空结果，不起子进程
  -> dimension > 0：await worker_client.encode_query(model_id, query) 获取单条 float 向量
  -> 取消、超时或异常在 finally kill 编码子进程
  -> await knowledge_store.search_vectors(context.bucket, vector, top_k=top_k) 返回候选与 covered_files
```

## OpenVINO 编码器与实测基准

- 查询模型不在父进程加载；预检阶段只读取 JSON `manifest`，检索阶段仅编码子进程按需加载 OpenVINO 编码器。
- 查询编码只依赖 `openvino` + `tokenizers`，不导入 `torch`/`transformers`；文档索引构建仍在 document service 使用 `sentence-transformers`，问答不重建文档向量。
- 本机实测基准（OpenVINO CPU、默认模型）：检索子进程每次启动约 2.3s、峰值内存约 420MB、稳态编码约 3ms/条（对比 `sentence-transformers` 包装启动约 21s）。当前仅单条 query 编码使用一次性子进程，其余轻量读工具均已收敛为异步 HTTP 查询，无额外进程开销。

## 四类工具与引用格式

- `ls(path="")`：调用 `/kb/{bucket}/ls` 逐层浏览知识库目录。
- `grep(query, scope="", max_results=20)`：调用 `/kb/{bucket}/grep` 在引擎内按行做忽略大小写字面匹配。
- `read(path)`：调用 `/kb/{bucket}/read` 读取规范化路径下的文档块正文，拒绝 `documents/` 之外及 `..` 路径。
- `search_embedding(query, top_k=5)`：子进程 OpenVINO 编码单条 query 后调用 `/kb/{bucket}/search` 返回文本与 `covered_files`，无 `scope` 参数。
- 完整输入输出与错误码示例见 [tools.md](../tools.md)。
- Markdown 文件树由资源模块创建：文档标题作顶层目录后缀，h1-h6 按层级建目录，paragraph/list/table 分别落文件并使用数字前缀排序，合并表格展开为 Markdown；内部 `index`/`manifest` 不对浏览工具暴露。
- 检索只提供候选，模型通过 `read` 核实正文后再引用。过程消息用可读标签链接，最终回答用句尾数字引用如 `[1](documents/0001-contract/0001-section/0001-block.md)`，直接复用工具返回的 key，不在末尾汇总 Sources 区；非文档问题可直接回答。
- 资源定位与工具路径分两层：RPC `resource_path` 保存 `s3://res_example/documents` 与 `index`；工具内使用相对 `documents/...` key，不传本机绝对路径或完整 S3 URL，展示端结合资源定位解析。

## 跨轮与部署边界

- 每轮历史完全来自调用方 append-only `messages`，保留 assistant `tool_calls` 与 tool 结果，不摘要或裁剪。
- 资源定位数组跨轮稳定，任务与定位关联由 backend 管理；agent 每个 RPC 直接持有执行流，不维护活动 completion 注册表，不接收任务 metadata。
