# test_embedding_worker.py

验证轻量查询编码子进程（`tools/worker.py`）的请求分派、参数校验与真实模型编码入口。

## 实现链路

```text
worker.handle({"operation": "encode_query", "args": {"model_id", "query"}})
  -> operation 非 encode_query -> ok:false + unknown operation
  -> 校验 model_id 与非空 query
  -> OpenVinoQueryEmbedder(model_id).encode([query]) -> L2 归一化返回单条向量

python -m service.file_extraction_agent.core.tools.worker
  -> 读 stdin JSON -> handle -> 以 UTF-8 写 stdout JSON；异常转 {"ok": false, ...}
```

## 测试函数

- `test_handle_rejects_unknown_operation`：未知 operation 返回 `unknown operation` 错误，不加载模型。
- `test_encode_query_returns_unit_vector`：替身编码器下返回 L2 单位化向量。
- `test_encode_query_rejects_missing_model_or_empty_query`：缺少 `model_id` 或空 `query` 返回 `ok:false`。
- `test_worker_subprocess_entry_with_real_model`：本地模型缓存存在时以真实子进程编码单条中文 query，返回 384 维向量（缺模型时跳过）。
