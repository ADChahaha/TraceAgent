# storage/core 关键决策

归属 [Storage 设计](../docs/DESIGN.md)，记录本地 S3 兼容存储核心模块的长期取舍。

## 1. 用纯 Python 本地 S3 兼容 HTTP 服务作为服务间文件交接层

- 决定：由 `DirectoryObjectStore` 将 `bucket/key` 映射到本地目录，通过 FastAPI 暴露 S3 wire 协议；首版不做签名鉴权、版本、副本、配额与加密。
- 原因：让 `document_service`、`agent`、`backend` 统一用 `boto3` 和 `s3://<bucket>/<key>` 语义存取文件，未来切换真实 S3 或 MinIO 只需替换 `S3_ENDPOINT_URL`，无需改业务代码。
- 排除：让多服务直接共享本机绝对文件路径，或在本地开发阶段强依赖外部容器化 MinIO。

## 2. 严格路径白名单与标准 S3 XML 错误码

- 决定：`_bucket_dir` 走小写字母/数字/下划线/连字符白名单并校验为数据根直接子目录，`_obj_path` 拒绝空串、`.`、绝对路径与 `..` 逃逸；缺失与非法访问返回标准 S3 XML Error（`NoSuchKey`、`InvalidBucketName`、`InvalidKey`）。
- 原因：防止目录逃逸并保证 `boto3` 客户端能够按标准错误码区分缺失对象（映射为 `None`）与系统异常。
- 排除：返回自定义 JSON 错误结构或跳过路径归一化校验。

## 3. 在第 1 层按会话桶托管 `notebook.sqlite` 在线知识库

- 决定：由 `storage` 在同会话桶目录下维护 `notebook.sqlite`（表结构 `manifest`、`sources`、`nodes`、`blocks`、`chunks`），经 `/kb/{bucket}/...` HTTP JSON 端点提供单文档 `upsert` / 按 `filenames` `delete` 增量事务与只读检索（`ls`、`POST grep`、`read`、`read-blocks`、`search`、`documents`、`documents/full`）；每个桶配备进程内可重入锁与 WAL 模式，`manifest.revision` 在写提交时递增，最后一个源文件删除时连同 `-wal`/`-shm` 自动清除；查询接口预留可选 `source_ids`（GET 接口配合 `filter_sources=1` 保留空集 `[]` 语义）过滤参数，现阶段各检索全量覆盖桶内活跃文档；`/kb` 路由挂载在 S3 通配符 `/{bucket:path}` 之前。
- 原因：消除 `document_service` 上传/删除时的整桶 `documents.zip` 解包重打包与向量全量重建开销，消除 `agent` 与 `backend` 对 `documents.zip` 及完整向量矩阵的内存拉取；在只暴露 `/kb` REST 协议后，未来如需切换外部向量库或托管对象存储也不必改上层业务。
- 排除：引入 PostgreSQL / Qdrant / MinIO 等外部中间件；把会话知识库放进第 3 层 `backend.sqlite3`（会迫使 `document_service` 与 `agent` 越层连主库）；或保留 `documents.zip` 与 S3 `index/` 兼容双写回退。

## 4. `grep` 行级大小写不敏感精确匹配与损坏知识库显式 409 拒绝

- 决定：知识库 `POST /kb/{bucket}/grep` 在引擎内对 `blocks` 表按 scope 范围逐行执行大小写不敏感的精确子串匹配并输出 `{key}:{line_num}:{line}`（受 `max_results` 上限控制），`read` 与 `read-blocks` 统一经 `safe_doc_subpath(..., require_file=True)` 校验 `documents/...` 路径并拒绝斜杠/反斜杠/`..` 逃逸；同时在 `KnowledgeStoreEngine._connect` 中捕获 `sqlite3.DatabaseError`，将损坏的 `notebook.sqlite` 统一映射为 HTTP `409 Conflict`（`KnowledgeBaseCorruptError`），不静默删库重建。
- 原因：相比分词索引（FTS），按行字面匹配能精确保留金额、条款编号（如 `$8,500`、`3.2`）与标点符号，与原纯 Python `grep` 行为完全对齐且避免英文/中文分词漏检；遇到磁盘损坏文件时不掩盖故障，明确暴露 409 供上层拒绝或重新构建。
- 排除：引入易漏检数字/标点条款的 FTS 分词匹配，或对损坏数据库静默删除重建。
