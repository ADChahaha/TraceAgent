# document_resources 关键决策

归属 [文档资源设计](DESIGN.md)，记录会话文档归档、索引与发布模块的长期取舍。

## 1. 增删文件增量更新知识库并保留未变文档路径与编号空缺

- 决定：会话原始文件落在 `res_<session_id>/raw/`，结构化树与向量写入同桶在线知识库 `notebook.sqlite`（不再生成 `documents.zip`、`index/` 或 `manifest.json`）；增量上传只解析、分块并编码新/替换文件后通过 `KnowledgeStore.upsert_sources` 单事务写入（顶层目录前缀从当前最大编号之后递增分配），纯删除直接调用 `KnowledgeStore.delete_sources` 按 `source_id` 删行；连续删除保留编号空缺，未变文档的路径、`chunk_id` 与向量行保持不变，并沿用旧清单模型与分块配置；`ResourceRef` 改传 `s3://<bucket>/documents?rev=<n>` 与 `s3://<bucket>/index?rev=<n>`。
- 原因：消除整桶 `documents.zip` 与全量 `vectors.npy` 的反复下载、拼接、压缩与重传开销，同时保留历史引用锚点不变与修订号变化检测能力，确保 `frontend` 文档抽屉及时刷新。
- 排除：每次增删文件后全量重新编号、全量重跑解析与向量构建，或继续打包 `documents.zip`。

## 2. 损坏知识库直接拒绝，不在资源层静默重建或加分布式锁

- 决定：先在内存中完成解析、编码与本地校验，再调用知识库单事务提交并随后更新 `raw/`；已有知识库文件损坏（409）或向量配置不匹配时直接拒绝写入，不静默回退全量重建；同桶并发调用依赖 `backend` 串行化。
- 原因：静默重建会悄无声息破坏历史引用编号；单桶写串行化已由会话协调层保证。
- 排除：损坏时静默回退全量重算，或在资源发布层额外引入分布式锁。

## 3. 生产 CLI 预热默认模型，嵌入式测试入口默认不预热

- 决定：`main.run` 在后台线程加载默认 embedding 模型并跑通短文本编码后才监听 SERVING（预热失败阻止就绪）；`create_server` 嵌入式测试入口默认不预热。
- 原因：消除生产首个上传请求的冷启动延迟，同时避免本地测试被大模型加载拖慢。
- 排除：生产首次请求再懒加载，或测试入口强制加载真实大模型。

## 4. HTML 按 `h1`-`h6` 线性标题栈建树，块级节点统一数字前缀单 `.md` 落盘

- 决定：HTML 转 Markdown 文档树时线性扫描 `h1`-`h6` 与块级标签（`p`/`ul`/`ol`/`table`），通过维护 `section_stack` 重建嵌套目录，不依赖输入 HTML 的 `<section>` DOM 嵌套；不跳过正文 `h1`（文档内多个 `h1` 各自生成一级章节目录，首个 `h1`/`title` 仍用作文档顶层目录名后缀）；`p`、`ul`/`ol`、`table` 各自收敛为单个 `.md` 文件，段落与列表文件名截取前 24 个可见字符（`DEFAULT_SNIPPET_CHARS = 24`），同级统一使用三位数字前缀（`001-`）保证原文顺序并消除重名。
- 原因：PDF/OCR 产出的 HTML 常因分页打断 `<section>` 标签，线性标题栈更稳定；保留多 `h1` 建目录可防止多章节文档丢失一级结构；块级单 `.md` 落盘避免列表与表格节点爆炸。
- 排除：要求上游重写跨页 `<section>` 标签或建树时依赖 `<section>` 嵌套；跳过正文 `h1`；将列表或表格拆为多层子目录/逐项文件；省略数字前缀或使用 `...` / `--summary` 工程后缀。

## 5. 资源构建、知识库读写与 gRPC 路由遵循依赖倒置，客户端工厂统一由 `document_service/main.py` 注入

- 决定：在 [protocols.py](../protocols.py) 中声明 `ObjectStoreFactory`、`KnowledgeStoreFactory`、`TextEmbedder` 与 `DocumentParser` 抽象协议；移除此前仅服务 `ReadBlocks` 的 `reader.py` 与 `ReadBlocks` gRPC 处理器；`application.py`、`resources.py` 与 `routes.py` 只依赖抽象 Protocol 与注入工厂，不再直接导入具体 `S3ObjectStore` 或 `HttpKnowledgeStore`；具体客户端构造统一收口于装配根 [document_service/main.py](../../main.py)，并由 [check_architecture.py](../../../scripts/check_architecture.py) 机械校验。
- 原因：贯彻依赖倒置原则（DIP），确保核心文档构建逻辑完全不耦合具体传输实现，同时消除 `backend` 经 `document_service` 读块的冗余跳转。
- 排除：保留 `reader.py` 与 `ReadBlocks`，或在 `application.py` 内部隐式构造具体对象存储/知识库客户端。
