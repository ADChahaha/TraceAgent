# test_full_document.py

- `test_full_document_returns_ordered_blocks_of_only_selected_document`：通过 HTTP 和 `FakeKnowledgeStore` 验证引用块或文档目录均返回同一整份文档，Markdown 原样保留、按数字顺序排列且不混入其他文档；缺失文档与跨会话访问返回 404，越界路径返回 422。
- `test_backend_reads_from_real_storage_knowledge_store_over_http`：通过 `httpx.ASGITransport` 挂载真实 `storage` ASGI 应用与 `notebook.sqlite`，端到端验证 backend `/documents`、`/blocks` 与 `/documents/full` 读取路径。
