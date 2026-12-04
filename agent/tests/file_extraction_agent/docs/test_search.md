# 向量算法测试

对应测试文件：`agent/tests/file_extraction_agent/test_search.py`

## 验证内容

验证生成端 `document_service.document_resources.index` 的纯滑窗分块算法（`chunk_text`），以及将 `build_index` 产出的 chunks 与 float32 向量写入真实第 1 层知识库（`HttpKnowledgeStore.upsert`）后经 `/kb/{bucket}/search` 返回降序 Top-K 召回结果与 `covered_files` 的端到端衔接。

## 测试函数

- `test_chunk_text_slides_with_fixed_window_and_overlap`：验证 `chunk_text` 按 `chunk_size=8, overlap=2` 滑窗切分 token offsets。
- `test_build_index_and_remote_knowledge_store_search_top_k`：验证 `build_index` 编码产物通过 `build_knowledge_store().upsert` 入库并由 `search_vectors` 按相似度降序召回，结果包含 `covered_files` 与 `chunk_id`。
