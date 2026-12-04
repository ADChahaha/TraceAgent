# Storage 设计

## 目标

`storage` 是一个本地、纯 Python 的 S3 兼容对象存储 HTTP 服务，与 `agent`、`backend`
平级。它让 agent（以及将来 backend）用统一的 S3 语义（bucket + key）存取文件，
底层实际落在本地目录。将来切换到真 S3/MinIO 时，调用方只改 endpoint，业务代码不变。

## 工作原理

```text
HTTP 请求
  -> FastAPI 路由（storage/main.py）
  -> S3 路由：DirectoryObjectStore（storage/core/object_store.py） -> bucket/key 本地对象目录
  -> /kb 知识库路由（storage/knowledge_routes.py）：KnowledgeStoreEngine（storage/core/knowledge_store.py）
     -> 同桶根目录下 notebook.sqlite（manifest / sources / nodes / blocks / chunks）
```

### S3 兼容对象存储端点

端点与 S3 语义对应（响应遵循 S3 wire 协议，boto3 可直接访问）：

```text
PUT    /{bucket}/{key}            -> put_object（写入/覆盖，返回 ETag）
PUT    /{bucket}                  -> create_bucket（建桶）
GET    /{bucket}/{key}            -> get_object（读取 bytes）
HEAD   /{bucket}/{key}            -> head_object（Content-Length 元信息）
DELETE /{bucket}/{key}            -> delete_object（删除）
GET    /{bucket}?list-type=2&prefix= -> list_objects_v2（XML 列表）
GET    /healthz                   -> 探活
```

### 会话知识库端点（`/kb/{bucket}/...`）

在 S3 通配路由 `/{bucket:path}` 之前挂载固定前缀 `/kb`，按会话桶承载结构化解析树与向量索引（同桶 SQLite WAL 模式，按桶 `RLock` 串行写事务，最后一份源文件删除时自动清理 `notebook.sqlite` 与 `-wal`/`-shm`）：

```text
GET  /kb/{bucket}/manifest        -> 读取清单（version / embedding_model / dimension / revision / sources）
POST /kb/{bucket}/upsert          -> 单事务增量写入/替换源文件目录树、正文块与 float32 向量
POST /kb/{bucket}/delete          -> 单事务按 filenames 删除源文件关联目录树、块与向量（无残留自动删库）
GET  /kb/{bucket}/ls              -> 列目录直接子项（参数 path / 可选 source_ids + filter_sources）
POST /kb/{bucket}/grep            -> 按行不区分大小写精确子串匹配（参数 query / scope / max_results / 可选 source_ids）
GET  /kb/{bucket}/read            -> 按虚拟文档路径读取单块原文（参数 key / 可选 source_ids + filter_sources）
POST /kb/{bucket}/read-blocks     -> 按 block key 列表批量读正文块（校验 documents/ 子路径）
POST /kb/{bucket}/search          -> float32 向量余弦相似度检索（numpy 矩阵点积，支持 top_k / source_ids）
GET  /kb/{bucket}/documents       -> 列出全部节点键与 UTF-8 字节长度 byte_size（按自然序排序）
GET  /kb/{bucket}/documents/full  -> 读取整篇文档自然排序的正文块列表（参数 key / 可选 source_ids + filter_sources）
```

注意：原始 PDF/DOCX 二进制仍存入 `raw/` 对象键，不写入 `notebook.sqlite`。损坏或非 SQLite 格式的 `notebook.sqlite` 在建表/打开阶段统一映射为 HTTP `409 Conflict`（`KnowledgeBaseCorruptError`），不回退为空库。

安全边界：

- bucket 名走白名单（小写字母/数字/下划线/连字符，1-63 字符，不含点号），由
  `DirectoryObjectStore._bucket_dir` 统一校验；拼接后还校验解析结果必须是数据根
  的直接子级，`"."`、`".."`、空名、带分隔符的名字全部拒绝，桶不可能解析到数据根。
- key 通过 `DirectoryObjectStore._obj_path` 校验：拒绝空串、`.`、绝对路径和
  `..` 逃逸（空 key 与 `.` 的 `Path.parts` 为空，会指向桶目录本身，同样拒绝）。
- 错误响应是 S3 XML Error 结构（`<Error><Code>...</Code></Error>`），boto3 按
  Code 分支：缺失对象抛 `NoSuchKey`，非法桶名抛 `InvalidBucketName`，非法 key
  抛 `InvalidKey`，读侧 `get_object` 的 None 语义由此成立。
- 本地开发不做签名鉴权；接入生产时再补 S3 Signature v4。

## 数据目录

- 默认数据根：`storage/data`（可由 `STORAGE_DATA_ROOT` 环境变量覆盖）。
- 独立启动：`python -m uvicorn storage.main:create_app --factory --host 127.0.0.1 --port 9000`。模块提供应用工厂，不提供全局 `app` 或命令行入口。
- 仓库 `scripts/start.sh` 默认先启动 storage，监听 `STORAGE_HOST` / `STORAGE_PORT`（默认 `127.0.0.1:9000`），再启动 agent、document service、backend 和 frontend。脚本将生成的 `S3_ENDPOINT_URL` 导出给子进程，使所有资源读写指向同一个服务。
- 已显式配置非空 `S3_ENDPOINT_URL` 时，脚本使用该外部服务，不启动本地 storage；外部服务由部署者管理。
- 脚本以 `exec` 启动服务，记录的 PID 就是服务进程，退出时统一终止并等待它们，不停止外部 storage。

## 与上层服务的关系

- `document_service`、`agent`、`backend` 通过 `shared` 的 `S3ObjectStore` 访问 `raw/` 等二进制对象，通过 `HttpKnowledgeStore` / `AsyncHttpKnowledgeStore` 访问 `/kb/{bucket}/...` 知识库端点；`storage` 保持第 1 层隔离，不 import 任何业务代码。
- 进程内按职责拆分为：模式定义与校验（[knowledge_schema.py](../core/knowledge_schema.py)）、只读检索查询（[knowledge_queries.py](../core/knowledge_queries.py)）、增量写入事务（[knowledge_writer.py](../core/knowledge_writer.py)）、引擎生命周期与桶锁（[knowledge_store.py](../core/knowledge_store.py)）与 HTTP 路由（[knowledge_routes.py](../knowledge_routes.py)）。
- 资源定位数组 `[{type, location}]` 中的 `location` 形如 `s3://<bucket>/documents?rev=<n>` 与 `s3://<bucket>/index?rev=<n>`，上层解析出 bucket 与修订标记后分别读写。

## 边界与限制

- 首版对象存储只实现基础 S3 端点，不做版本、副本、配额、加密；知识库默认以单机 `notebook.sqlite` + `numpy` 内存点积检索承载，后续迁移多节点或更大规模索引时再在 `/kb` 协议后替换底层引擎。
- 单机本地目录，无跨节点共享。

相关：[core/DECISIONS.md](../core/DECISIONS.md) · [tests/docs/test_knowledge_store.md](../tests/docs/test_knowledge_store.md)
