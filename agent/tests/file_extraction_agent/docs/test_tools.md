# test_tools.py

这份测试覆盖 QA completion 的模型工具集合、按需异步知识库查询及结构化错误/取消处理。

`build_tools(context, knowledge_store)` 返回四个 async LangChain 工具：`ls`、`grep`、`read` 直接调用注入 `KnowledgeReader` 异步检索第 1 层知识库，只有 `search_embedding` 在向量维度 `> 0` 时启动一次性子进程编码单条 query 后再调 `knowledge_store.search_vectors`。

## 实现链路

```text
build_tools(context, knowledge_store, query_encoder=...)
  -> ls / grep / read：直接 await knowledge_store.ls / grep / read(context.bucket, ...)
  -> search_embedding：dimension<=0 跳过编码直接空返；否则调 query_encoder 后再调 search_vectors
  -> run_async_tool：普通异常/404/400 映射结构化 ok=false，asyncio.CancelledError 原样传播
```

## 测试函数

- `test_build_tools_exposes_qa_navigation_tools_only`：`build_tools` 只暴露 `ls / grep / read / search_embedding` 四个协程工具。
- `test_embedding_tool_does_not_advertise_unused_scope`：语义检索只向模型暴露实际使用的 `query`、`top_k`。
- `test_ls_grep_read_call_knowledge_store_without_subprocesses`：`ls` / `grep` / `read` 直接调用异步知识库客户端且绝不触发查询编码器。
- `test_read_rejects_missing_or_empty_path`：`read` 对空路径、缺失块与越界路径均返回 `BAD_PATH`。
- `test_search_embedding_encodes_short_query_and_searches_remote_vectors`：空 query 返回 `BAD_QUERY` 不编码；正常 query 经短文本编码后再按向量调用远程知识库检索。
- `test_search_embedding_skips_encoder_when_kb_has_no_vectors`：当 `KnowledgeContext.dimension <= 0` 时直接返回空结果，不启动编码子进程。
- `test_model_path_examples_can_be_read_from_knowledge_store`：模型提示中的 Markdown 引用示例能由知识库正确读取，且 `ls`/`read` 描述不要求本机绝对路径。
- `test_run_async_tool_normalizes_errors_and_propagates_cancellation`：`run_async_tool` 将 `ValueError` 转成 `BAD_PATH`，同时确保 `asyncio.CancelledError` 原样向上传播不被吞掉。
