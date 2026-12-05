# test_loop.py

提示词中的数字引用使用工具返回的 `documents/...md` 对象 key；引用断言随路径契约同步。

执行链路：资源路径初始化工具上下文，运行参数绑定执行器；输入消息 → prompt/历史转换 → 绑定工具 → 正式 LangGraph agent/tools 循环 → 原样 yield AIMessage/ToolMessage；运行异常向外抛出，图内无事件或取消缓冲。

messages.py 的 build_qa_messages 直接接收消息列表；独立 graph.py 的 build_qa_graph 接收 RunOptions 以及 model_invocation.py 与 executor.py 的执行函数；工具执行器不接收状态容器。工具并行提交并共享超时期限；按原始调用 ID 返回消息。超时失败先返回，被取消的工具协程不会修改已返回消息。model_invocation 测试覆盖 单次固定调用、失败对象和响应终止信号校验；gRPC 路由负责 protobuf 事件格式与最终回答标记。

## 测试函数

- `test_qa_stream_yields_only_original_messages`：同一正式循环返回完整模型消息、增量和匹配的工具回复，没有 outcome 包装或重复最终消息。
- `test_tool_context_has_no_event_or_runtime_buffers`：工具测试上下文不保存事件、action、序号、事件锁及取消批次状态。
- `test_qa_requires_tool_binding_before_invoking_model`：缺少 `bind_tools` 的模型在调用前报错，不能通过旧字典协议执行备用循环。
- `test_tool_timeout_emits_one_matching_result_and_discards_late_success`：验证超时只返回一个带调用 ID 的失败 ToolMessage，迟到成功不改写消息。
- `test_tool_exception_is_reported_consistently_without_timeout`：普通异常保留真实错误，并与模型收到的结果一致。
- `test_qa_messages_describe_qa_investigation_not_field_extraction`：验证 prompt 说明 QA 调查流程和 evidence 规则（工具返回的 documents/...md 对象 key 链接），要求过程消息用可读 label、最终回答用数字 label、citation 紧跟被支撑句子，不汇总成一个总 `Sources` 区；同时验证不再出现 `task_spec/write_field/submit_result` 字段抽取语义，system prompt 不再接收 memory context。
- `test_qa_prompt_allows_direct_answers_without_forced_document_search`：验证 prompt 明确允许身份、能力和已有上下文可回答的问题直接回答，只有用户询问文档内容、要求证据或上下文不清楚时才使用文档工具；同时确认 prompt 使用 `ls / grep / read` 命名，避免把结构浏览工具描述成递归 `tree`，并避免用 `Show your thought process` 诱导隐藏推理。
- `test_qa_messages_preserve_openai_tool_history`：验证历史 assistant tool_calls 和 tool 结果会保留为真实 chat/tool message；最新用户消息仍是模型看到的最后一条 human 消息。
- `test_qa_graph_preserves_parallel_tool_calls`：验证 provider 同轮返回多个 tool call 时，qa graph 会保留完整 tool_calls 摘要，并行执行这些工具，按原调用顺序返回结果。
- `test_parallel_tool_executor_runs_all_calls_concurrently`：直接验证 `_execute_tools_parallel` 会把同一批多个 tool_calls 并发执行（用一个 gate 证明两个工具同时进入执行而非串行等待），且各自返回带匹配 `tool_call_id` 的 `ToolMessage`。
- `test_parallel_tool_executor_times_out_slow_call`：验证慢工具在超过 `tool_execution_timeout` 后返回带 `tool execution timeout` 结果的 `ToolMessage`，不会无限阻塞整个批次。
- `test_qa_uses_responses_api_stream_and_merges_content_with_tool_calls`：确认 stream 调用能把 text chunk 和 tool call chunk 合并成带 content 和 tool_calls 的 `AIMessage`。
- `test_qa_accepts_terminal_stop_message_without_tool_calls`：验证 `finish_reason=stop` 这类 terminal stop signal 仍会作为自然文本终态处理。
- `test_qa_rejects_plan_only_message_without_terminal_stop_signal`：验证只有计划性文本、没有工具调用、也没有 terminal stop signal 的模型响应不能被当成完成结果。

执行输入使用 `KnowledgeContext` 与注入的 `knowledge_store`；`test_qa_stream_yields_only_original_messages` 验证模型消息和逐个工具结果。核心图与 prompt 测试直接构造 `KnowledgeContext`，不依赖 manager 初始化状态。

测试使用协程与异步迭代器驱动实际 Agent 链路；模型替身提供 astream/ainvoke，取消等待使用事件循环。
工具执行超时与异常测试直接构造 `SlowTool`/`BrokenTool` 传入 `executor._execute_tools_parallel` 验证失败消息归一化与迟到结果隔离。

- `test_qa_uses_explicit_non_streaming_model`：显式 BoundModel(use_stream=False) 只调用 ainvoke 并返回完整消息。
- `test_qa_returns_incomplete_response_failure`：缺失工具调用的响应返回明确的 without tool calls 失败说明，不在单次调用内重试。
- 五次固定配置和指数退避的图验证见 test_streaming_retry.md。

模型装配对象重命名为 ConfiguredChatModel，明确只保存一个固定调用配置。

`test_qa_stream_yields_only_original_messages` 现在验证逐个 ToolMessage 输出，而非整批列表；完整工具历史仍按调用顺序保存。

模型替身直接保存单个 provider 与 use_stream，构建测试通过延迟加载工厂注入模型类。
