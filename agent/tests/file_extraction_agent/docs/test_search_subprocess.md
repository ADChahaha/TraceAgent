# test_search_subprocess.py

验证 `worker_client.encode_query` 轻量编码子进程路径：取消强杀、非零退出错误映射、`search_embedding` 取消不发检索 HTTP，以及真实 OpenVINO query 编码。

## 实现链路

```text
worker_client.encode_query(model_id, query)
  -> asyncio.create_subprocess_exec(python -m ...tools.worker)
  -> stdin 写 {"operation": "encode_query", "args": {model_id, query}}
  -> 等待 stdout 返回单条归一化向量（finally kill 子进程）
```

## 测试函数

- `test_encode_query_cancellation_kills_worker`：慢 worker 记录自身 pid；任务取消后断言进程已被强杀。
- `test_run_operation_failure_returns_error`：worker 非 0 退出且无 stdout 时返回 `ok:false`，错误含 stderr。
- `test_search_embedding_tool_cancellation_kills_worker_and_skips_http`：`search_embedding` 在查询编码期间被取消时立即 kill 子进程且不会向知识库发 HTTP 请求。
- `test_real_worker_encode_query_returns_normalized_vector`：本地模型缓存存在时跑真实 OpenVINO 编码子进程并返回 384 维单位向量；缺模型时跳过。
