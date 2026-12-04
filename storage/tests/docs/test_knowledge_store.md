# test_knowledge_store.md

对应测试文件：`storage/tests/test_knowledge_store.py`

## 验证内容

验证第 1 层会话知识库引擎（`KnowledgeStoreEngine`）与 FastAPI `/kb/{bucket}/...` HTTP 端点：增量建库、清单版本号递增、路径与桶名安全校验、`ls` / `POST grep` / `read` / `read-blocks` / `search` / `documents/full` 检索与 `source_ids` 过滤、删除清理与并发读写，以及损坏或配置冲突时显式 HTTP 409 拒绝。

## 实现思路

- 使用 `TestClient(create_app(data_root=tmp_path))` 对 `/kb/{bucket}/...` HTTP 路由做真实请求与磁盘 `notebook.sqlite` 文件落盘验证。
- 用多线程并发发起读与向量检索，确认按桶 `RLock` 与 WAL 短事务行为稳定。

## 测试函数

| 函数 | 验证内容 |
| --- | --- |
| `test_upsert_query_incremental_delete_and_cleanup` | 覆盖 `manifest`、`upsert` 增量递增 `revision`、`ls`、`grep`、单块 `read`、`read-blocks`、余弦相似度 `search` 与 `source_ids` 过滤、自然排序 `documents/full`、局部删除保留 `002-` 编号与删空后自动清除 `notebook.sqlite`。 |
| `test_corrupt_kb_and_config_conflict_rejected_without_rebuild` | 验证模型配置冲突返回 409；将 `notebook.sqlite` 损坏后，`manifest`、`delete` 与 `upsert` 全部返回 409，绝不静默覆盖重建。 |
| `test_path_and_bucket_security_rejects_traversal` | 拒绝非法桶名、`../`、`manifest.json`、双斜杠、`read-blocks` 反斜杠逃逸、`next_doc_number=0` 与非法 `parent_key`（均返回 400）。 |
| `test_concurrent_reads_and_writes_on_same_bucket` | 12 线程并发请求同桶 `ls` 与 `search`，确认线程安全无异常。 |
