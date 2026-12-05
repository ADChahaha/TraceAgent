# 语义检索工具（`search_embedding`）

返回 [问答工具](../tools.md)。

## 执行流程与参数

```text
校验非空 query（若 KnowledgeContext.dimension <= 0 直接返回空 results，不起子进程）
  -> worker_client.encode_query 启动一次性纯 OpenVINO 子进程加载查询模型并编码单条 query（L2 归一化 float32 向量）
  -> finally 清理/强杀子进程
  -> 调用 knowledge_store.search_vectors (/kb/{bucket}/search)，由第 1 层对 chunks 向量矩阵执行余弦点积排序
  -> 返回前 top_k 候选片段与 covered_files
```

- 不重建文档向量，不支持 `scope` 参数。
- `top_k` 默认 5，范围限制为 1-50；传 0 使用默认值。

## 结果结构示例

调用 `search_embedding("付款期限", top_k=1)` 的返回结构（分数与 token 范围为示意值）：

```json
{
  "ok": true,
  "query": "付款期限",
  "results": [
    {
      "score": 0.9,
      "document": "0001-contract",
      "chunk_id": "0001-contract#c1",
      "text": "付款期限为30天。",
      "token_range": [0, 8],
      "covered_files": ["documents/0001-contract/0001-section/0001-block.md"]
    }
  ]
}
```

## 错误处理与引用

- 空 `query` 返回与 `grep` 相同的 `BAD_QUERY` 错误结构。
- 索引损坏、模型加载失败或向量维度不符时返回 `ok:false` 与 `errors`。
- 单个 chunk 可能跨越多个 Markdown 文件，模型通过 `read` 核实对应 `covered_files` 正文后再引用。
