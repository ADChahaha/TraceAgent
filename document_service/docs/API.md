# Document Service API

服务名为 `traceagent.v1.DocumentResourceService`，共享协议见 [agent.proto](../../agent_proto/agent.proto)。

## PrepareResources

```text
PrepareResources(files, session_id, remove_raw)
  -> 校验批次和文件类型
  -> 解析新增/替换的 PDF/DOCX
  -> 构建本批次 Markdown 目录树与 embedding 向量
  -> 单事务增量写入 storage 知识库（notebook.sqlite）并同步 raw/
  -> 返回 repeated ResourceRef（documents?rev=... / index?rev=... / raw/...）
```

默认 gRPC 地址为 `127.0.0.1:8002`。标准 Health 服务名为
`traceagent.v1.DocumentResourceService`。

资源准备失败不会返回部分可用引用；问答 agent 与 backend 直接通过第 1 层 `storage` 知识库按需读取文档与检索向量（历史 `ReadBlocks` gRPC 接口已移除）。
