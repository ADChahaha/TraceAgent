# 资源职责边界测试

真实 HTML 经生成端写入在线知识库 -> `application.resolve_knowledge_context` 预检轻量清单 -> 工具直查第 1 层 `storage` 知识库 -> 验证问答包无反向依赖且拒绝缺失或损坏清单。

- `test_qa_package_does_not_import_resource_builder`：扫描 Agent 导入，禁止依赖 `document_service.document_resources`。
- `test_graph_keeps_retry_state_with_options_bound_outside`：从 `graph.py` 构图，`messages.py` 转换历史，图输入与输出只保存消息与重试状态，上下文与运行配置留在图外。
- `test_tools_read_prepared_knowledge_base_without_builder`：禁用生成端写入入口后，直接通过 `AsyncKnowledgeStore` 完成 `resolve_knowledge_context` 与 `ls`/`read`，并验证 `manifest.json` 越界访问被拒绝。
- `test_tool_preflight_rejects_damaged_resource`：知识库缺失、版本号错误或无效后端配置均使 `resolve_knowledge_context` 抛 `ValueError` 拒绝启动问答。
