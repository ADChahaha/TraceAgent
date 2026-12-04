# 在线知识库问答图测试

`KnowledgeContext` 与注入的 `AsyncKnowledgeStore` -> 绑定按需工具与工具超时 -> 模型发起并行工具调用 -> custom 逐项工具结果 -> 取消后停止下一轮模型调用。

- `test_workspace_graph_streams_tool_results_and_stops_after_cancel`：验证 `run_qa_stream` 仅将 `(KnowledgeContext, knowledge_store)` 透传给 `build_tools`、超时传入 executor；逐项收到同名工具的成功和失败 `ToolMessage`，保留 ID、名称及参数，取消关闭流后不调用下一轮模型。

使用真实 `LangGraph` 和 `ConfiguredChatModel`，只替换工具绑定与模型 provider。
