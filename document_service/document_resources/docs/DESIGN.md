# 文档资源设计

本包负责会话文档资源的生产与删除裁剪，RPC 入口调用 `application.prepare_session_resources`，桶固定为 `res_<session_id>`。`backend` 保存返回的全量 `ResourceRef`；`agent` 与 `backend` 直接通过第 1 层 `storage` 在线知识库（`notebook.sqlite`）只读检索，不重新解析文档。

## 上传构建

输入文件名与 bytes，以及可选 remove_raw。application 校验会话、文件名与引用归属，只列举桶内 raw 名称确定剩余文件；仅上传且未被删除的批次交给 document_processor 解析成 HTML。

首次上传直接构造数据源并调用 `knowledge_store.upsert_sources`；补传时先读取知识库 `manifest`，校验模型 ID、embedding 后端、分块参数与维度一致后，仅对新增或替换批次执行 HTML 转树、分块与 embedding 编码，再单事务增量写入知识库并递增 `revision`。新文档顶层目录在已有最大数字前缀之后顺延分配；未变化源文件的路径、正文、`chunk_id` 与向量行不受影响。空正文或零维边界由共享校验处理。

知识库写入成功后才写新 raw、删除目标 raw，并返回包含修订版本的全量资源引用（`s3://<bucket>/documents?rev=<n>`、`s3://<bucket>/index?rev=<n>` 与 `raw/<filename>`）。`backend` 在处理完成后更新 DB；解析、embedding 或本地校验失败不写入知识库与 `raw/`；已有知识库损坏时拒绝写入，不静默重建。

`documents.py`（协同 `html_tree.py`）负责 HTML 到编号目录与 Markdown；`index.py` 负责 tokenizer 分块及向量构建；`model.py` 按 model_id/backend 缓存模型，分块与编码复用同一个模型实例；`protocols.py` 定义依赖倒置抽象协议（`ObjectStoreFactory`/`KnowledgeStoreFactory`/`TextEmbedder`/`DocumentParser`），具体客户端装配统一收口于 `document_service/main.py`。生成包不导入 agent。

## 纯删除

只有 `remove_raw` 时，application 只列举 raw 名称，不下载原文件。若剩余非空且目标存在，`resources.remove_published_documents` 读取知识库清单，按源文件名称调用 `knowledge_store.delete_sources` 单事务移除目标源及其节点、正文块与向量，不调用解析、tokenizer 或 embedding。连续删除保留目录编号空缺，未删文档的目录前缀、`chunk_id` 与向量原样保留。未知目标幂等跳过；最后一个文件删除时知识库自动清理 `notebook.sqlite` 并返回 `[]`。

删除提交后 application 才删除目标 `raw/`，返回带最新 `?rev=<n>` 的全量引用。同桶操作依赖 backend 串行化。

## 存储与引用布局

原始二进制通过 `ObjectStore` 写入 `storage` 的 `raw/<filename>`；结构化树与向量通过 `KnowledgeStore` 写入同桶 `notebook.sqlite`。返回的 `ResourceRef` 约定：

- `documents`：`s3://<bucket>/documents?rev=<revision>`，用于会话就绪检查与版本变更通知。
- `index`：`s3://<bucket>/index?rev=<revision>`，记录知识库修订号。
- `raw`：`s3://<bucket>/raw/<filename>`，保留原始上传文件字节流。

相关：[DECISIONS.md](DECISIONS.md) / [document_service 设计](../../docs/DESIGN.md)
