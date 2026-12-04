# test_resource_incremental.md

对应测试文件：`document_service/tests/test_resource_incremental.py`

## 验证内容

验证会话资源在知识库上的增量上传、按 `source_id` 裁剪、未变文档编号与向量保留、损坏知识库拒绝以及空正文文档兼容边界。

## 测试函数

| 函数 | 验证内容 |
| --- | --- |
| `test_remove_preserves_paths_and_vectors_across_repeated_deletes` | 连续删除多文档时不重新解析或编码，未删文档节点路径、分块与检索结果原样保留，最后清空库。 |
| `test_remove_corrupt_knowledge_base_leaves_raw_unchanged` | 知识库损坏（`KnowledgeBaseCorruptError`）时删除失败且保持 `raw/` 原样不动。 |
| `test_remove_multiple_and_unknown_targets_without_rebuilding` | 批量删除含未知目标时幂等跳过；重复删除同一目标保持剩余资源不变。 |
| `test_remove_preserves_empty_document_without_vectors` | 无正文的空文档删除其他文档后仍正常保留且不报错。 |
| `test_upload_only_encodes_new_documents_and_preserves_existing_artifacts` | 补传与替换删除混用时只解析并编码新增/替换批次，保留旧文档路径编号、正文及分数。 |
| `test_failed_incremental_embedding_keeps_all_objects_unchanged` | 补传编码失败时不写 `raw/` 也不改动知识库 manifest。 |
| `test_incremental_upload_handles_documents_without_chunks` | 空正文与正常文档按不同顺序增量上传均正确推断维度并支持后续删除。 |
