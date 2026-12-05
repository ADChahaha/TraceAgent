# 问答工具

`ls`、`grep`、`read` 直接通过注入的 `KnowledgeReader`（`AsyncKnowledgeStore`）在协程内异步检索第 1 层 `storage` 在线知识库（`/kb/{bucket}/...`），不启动子进程；仅 `search_embedding`（在 `dimension > 0` 时）经 `worker_client.encode_query` 启动一次性纯 OpenVINO 子进程编码单条 query，再请求知识库 `/search` 接口。

```text
模型 tool_calls
  -> executor 并发 await tool.ainvoke
  -> ls / grep / read 直接发起异步知识库 HTTP 查询
  -> search_embedding 经 worker_client.encode_query 在一次性子进程编码单条 query，再调 knowledge_store.search_vectors
  -> 返回 JSON 对象，由 executor 封装为 ToolMessage
  -> 模型 read 核实候选内容后，使用返回的 key 引用
```

普通异常、`ValueError` 与 404 未找到错误由 `run_async_tool` 转为 `{"ok":false,"errors":[...]}`；工具共享超时由 executor 处理。`asyncio.CancelledError` 原样传播以取消在途任务并在 `finally` 强杀正在运行的编码子进程，不等待其自然结束。

## 主题文档

- [路径与文件工具](tools/file-tools.md)：`documents/...` key 格式及 `ls` / `grep` / `read` 示例与错误码
- [语义检索](tools/embedding-search.md)：`search_embedding` 流程、`top_k` 范围、结果结构与 `covered_files` 说明

相关：[DESIGN.md](DESIGN.md) / [子进程与基准](design/tools-and-deployment.md)
