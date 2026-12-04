# Document Service 设计

document service 是独立的文档资源生产服务，不导入 agent 的问答业务包。它接收会话级资源准备请求，完成解析、结构化、分块、embedding 和对象存储发布；backend 保存返回的 `ResourceRef`，agent 只消费这些引用。

## 资源流程

会话原始文件保存在桶 `res_<session_id>` 的 `raw/` 前缀下，解析后的 Markdown 目录树、正文块、FTS5 与向量索引直接增量写入同桶在线知识库 `notebook.sqlite`（由 `storage` 第 1 层提供 `/kb/{bucket}/...` HTTP 接口）。上传只处理新批次，纯删除只按 `source_id` 删库，问答与前端阅读均从同知识库按需检索。

```text
PrepareResources(session_id, files, remove_raw)
  -> 校验会话、文件名和删除引用，只列 raw 名称
  -> 上传：只解析新增或替换文件，再构建该批次的 Markdown 节点、正文块与 embedding
  -> 读取知识库 manifest（若有），校验并沿用既有模型和分块配置；新文档继续从现有最大编号后分配目录前缀
  -> 通过 KnowledgeStore.upsert_sources 单事务写入新批次（替换同名源先删旧块再插新块），manifest.revision 递增
  -> 删除：通过 KnowledgeStore.delete_sources 按 source_id 原子移除目标源关联行（若全空则自动清除 notebook.sqlite）
  -> 知识库提交成功后写新 raw、删目标 raw，返回带修订版本标记的全量 ResourceRef（s3://<bucket>/documents?rev=... 与 index?rev=...）
  -> backend 更新 DB；每轮问答从 DB 取本 session 全部资源引用交给 agent
```

纯删除直接按目标文件名剔除知识库记录，不解析或调用模型；最后一个文件删除后清空知识库与产物。`main.run` 启动服务时在线程中加载默认 embedding 模型并执行一次短文本编码，完成后才监听并报告 SERVING；请求复用该进程缓存。模型预热失败会阻止服务就绪。`create_server` 的嵌入式测试入口默认不预热，生产 CLI 显式启用。

上传与移除都返回更新后的全量引用；未变化的 raw 位置不变，documents/index 引用携带最新 `?rev=<revision>` 以触发前端自动刷新列表。

服务入口为 [main.py](../main.py)，RPC 适配为 [routes.py](../routes.py)，共享协议位于仓库顶层 `agent_proto`。服务默认监听 `127.0.0.1:8002`，问答 agent 默认监听 `127.0.0.1:8001`；两者通过 `storage` 的 S3 `raw/` 与 `/kb` 在线知识库交接，不通过 Python import 交接。

## 边界

- `document_processor` 只负责单文件 PDF/DOCX -> HTML，不拥有资源发布。
- `document_resources.resources` 负责文档树构建、向量构建，并通过注入的 `KnowledgeStore` 执行单批次 `upsert_sources` / `delete_sources`，不管理 `raw/` 增删。
- `document_resources.application` 是会话层入口：维护桶内 raw 事实来源、应用上传与移除、驱动增量写入或纯删除裁剪。
- `traceagent_shared` 只提供 `ObjectStore` 与 `KnowledgeStore` 客户端封装，不理解 document 或 agent 业务。
- backend 负责 session、权限和资源引用；document service 不直接暴露用户 HTTP API，也不再承担代理读块职能（历史 `ReadBlocks` RPC 已移除）。
- agent 只通过第 1 层只读检索接口读取已发布知识库，不重新解析或构建文档向量。

## 已知限制

- 同一会话桶并发调用（先上传/删除再写 `raw/`）仍依赖 backend 侧按会话串行化。
- 解析、embedding 和本地校验失败不写入知识库与 `raw/`；知识库提交成功后的 `raw/` 写入若发生极端 I/O 故障仍依赖下次重传覆盖修正。已有 `notebook.sqlite` 损坏或格式非法时显式返回冲突错误，不静默重算。

## 删除复用与兼容

知识库 `sources` 表以源文件名称为主键维护 `doc_root` 映射，新文档目录编号始终在 `manifest.documents` 现有最大编号基础上递增分配；连续删除保留编号空缺，未修改源文件的节点路径、`chunk_id` 与向量行原样保持不变。

相关：[document_processor 决策](../document_processor/docs/DECISIONS.md) / [document_resources 决策](../document_resources/docs/DECISIONS.md)
