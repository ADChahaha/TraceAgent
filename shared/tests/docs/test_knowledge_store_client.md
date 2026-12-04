# test_knowledge_store_client.md

对应测试文件：`shared/tests/test_knowledge_store_client.py`

## 验证内容

验证 `HttpKnowledgeStore` 与 `AsyncHttpKnowledgeStore` 共用 `S3_BUCKET_PREFIX` 与 `storage` 端点、在宿主机失效代理环境变量存在时自动忽略环境代理（`trust_env=False`），正确传输空集 `source_ids=[]`，并准确将 HTTP 404/400/409 状态码映射为 `KnowledgeBaseNotFoundError`、`InvalidKnowledgePathError` 与 `KnowledgeBaseCorruptError`。

## 实现思路

- 复用 `shared/tests/conftest.py` 拉起的真实 `storage_server` 与 `s3_store`，注入失效 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` 验证同步与异步客户端全套 `/kb` 往返与异常映射。

## 测试函数

| 函数 | 验证内容 |
| --- | --- |
| `test_sync_and_async_knowledge_store_roundtrip_bypassing_proxy` | 验证失效代理环境下 `HttpKnowledgeStore` 与 `AsyncHttpKnowledgeStore` 完成 `manifest`/`upsert`/`ls`/`grep`/`read`/`read_blocks`/`search_vectors`/`list_documents`/`read_full_document`/`delete_sources`、`source_ids=[]` 空集保留，以及 404/400/409 异常映射。 |
