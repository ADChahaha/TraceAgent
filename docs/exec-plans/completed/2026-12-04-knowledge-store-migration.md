# 执行计划: 第 1 层在线知识库升级与按需文档检索改造（方案 1）

状态: 已完成 (2026-12-04)

## 目标与范围

在保持 `frontend/` 交互、UI 与对外 HTTP/SSE 契约完全不变的前提下（不改为 NotebookLM 多选 UI），将现有的 `documents.zip` 全量打包搬运与 `workspace` 全量 `stdin` 传递架构，升级为第 1 层基于每会话独立 `notebook.sqlite` 的在线知识库读写与按需检索架构，彻底遵循 [ARCHITECTURE.md](../../../ARCHITECTURE.md) 的四层单向依赖与平级隔离不变量:

### 1. `storage/`（第 1 层数据底座，不加载 AI 模型）

- 保留原有 S3 兼容 HTTP 端点，专门承载 `raw/<filename>` 原始上传文档字节的持久化与下载。
- 在每个会话桶 `res_<session_id>` 内新增会话知识库文件 `notebook.sqlite`（持久化目录仍归属 `storage/data/<bucket>/`），新增模块 `storage/core/knowledge_store.py` 与 `storage/knowledge_routes.py` 挂载到同一 `storage` FastAPI 服务（仅依赖 Python 标准库 `sqlite3` 与 `numpy`，严禁引入 PyTorch / Transformers / OpenVINO / LangChain）。
- 数据库结构预留按 Source 过滤扩展点:
  - `manifest`: 清单版本号、`embedding_model`、`embedding_backend`、`chunk_size`、`overlap`、`revision`、全局单调递增文档序号计数器。
  - `sources`: `source_id`、`filename`、`root_key`、`created_at`、`updated_at`（支持按单个文件名事务级增删并保证既有编号不重排、空缺保留）。
  - `nodes` / `blocks`: 目录节点与 `.md` 块级正文（`key`、`source_id`、`parent_key`、`name`、`kind`、`sort_order`、`content`）。
  - `chunks`: 分块记录（`chunk_id`、`source_id`、`document`、`text`、`token_start`、`token_end`、`covered_files_json`、`vector_blob`）。
- 提供 HTTP 写/删/查端点（内部按桶加锁/WAL 短事务并校验安全桶名与相对路径）:
  - 写侧（仅供 `document_service` 调用）: `POST /kb/{bucket}/upsert`（整批或单批次增量/替换写入 `sources`/`nodes`/`blocks`/`chunks`，已有库配置冲突或损坏显式报错拒绝）、`POST /kb/{bucket}/delete`（按文件名删除目标 Source 与关联块、向量，全部删空时清理 `notebook.sqlite`）。
  - 只读检索与读取侧（供 `agent` 与 `backend` 调用，均预留可选 `source_ids` 过滤字段）:
    - `GET /kb/{bucket}/ls`: 按父路径返回直接子目录与 `.md` 块。
    - `POST /kb/{bucket}/grep`: 在块正文内按行执行不区分大小写的精确字面匹配（支持 `scope` 前缀与 `max_results`，返回与原格式一致的 `key:line:text`，确保条款号与数值精确检索不退化）。
    - `GET /kb/{bucket}/read`: 按主键读取单个 `.md` 块原文。
    - `POST /kb/{bucket}/read-blocks`: 按 `keys` 批量回读块原文，缺失 key 返回 `found=false`。
    - `POST /kb/{bucket}/search`: 接收 `agent` 计算好的 1 条归一化 `float32` query 向量，读取当前活跃向量做余弦点积并返回前 `top_k` 结果及 `covered_files`。
    - `GET /kb/{bucket}/documents` 与 `GET /kb/{bucket}/documents/full`: 返回 `.md` 列表与整篇文档连续块视图（保留数字路径顺序与块 `key`）。

### 2. `shared/`（第 1 层共享协议与客户端）

- 新增独立模块 `shared/traceagent_shared/knowledge_store.py`，定义抽象协议 `KnowledgeStore`（同步，供 `document_service` 使用，以及 `backend`/`document_service` 依赖倒置注入）与 `AsyncKnowledgeStore`（异步，供 `agent` 与 `backend` 使用），并提供对应具体 HTTP 客户端 `HttpKnowledgeStore` / `AsyncHttpKnowledgeStore` 及工厂函数 `build_knowledge_store()` / `build_async_knowledge_store()`（本地回环访问默认绕过环境变量代理干扰）。
- 更新 [scripts/arch_lint/rules.py](../../../scripts/arch_lint/rules.py) 与 [scripts/arch_lint/python_package_rules.py](../../../scripts/arch_lint/python_package_rules.py)，同步对 `HttpKnowledgeStore`、`AsyncHttpKnowledgeStore`、`build_knowledge_store`、`build_async_knowledge_store` 实施与 `S3ObjectStore` 相同的 DIP 装配根门禁。
- 彻底清理废弃的 `ArchiveObjectStore` 与 `CompositeObjectStore`。

### 3. `document_service/`（第 2 层写侧）

- `document_service/document_processor/` 解析逻辑（MinerU PDF / `python-docx`）保持不变。
- `document_service/document_resources/` 改用注入的 `KnowledgeStoreFactory`（由 `document_service/main.py` 注入具体实现）按 Source 写入和删除知识库，不再打包上传 `documents.zip`，不再上传 `manifest.json` / `index/index.json` / `index/vectors.npy` 到 S3；`raw/<filename>` 仍通过 `ObjectStore` 写入与清理。
- `PrepareResources` 返回的 `ResourceRef` 保持 `type="documents"`、`type="index"`、`type="raw"`（例如 `location` 指向 `s3://{bucket}/documents?rev={rev}` 与 `s3://{bucket}/index?rev={rev}`），保证 `backend` 过滤逻辑与 `frontend` 就绪判断、列表刷新触发无需改动。
- 彻底删除 `document_resources/reader.py` 与 `agent_proto` 中的 `ReadBlocks` RPC（按 [core-beliefs.md](../../design-docs/core-beliefs.md) 不留废弃接口兼容层，同步重新生成 protobuf 绑定，在 `agent.proto` 将废弃编号或消息注释保留）。

### 4. `agent/`（第 2 层无状态问答侧）

- 彻底删除 `prepare_workspace` 全量拉包及每次工具调用经 `stdin` 下发全量 `workspace` base64 JSON 的逻辑，删除父进程与子进程里的 zip 解压逻辑。
- `build_tools` 改为注入 `AsyncKnowledgeStore` 与会话 `bucket`:
  - `ls` / `grep` / `read` 直接发起异步 HTTP 查询（每次只传必要参数，只取回命中条目或单段正文，由原生 `asyncio.Task` 传播取消）。
  - `search_embedding` 保留可强杀的一次性轻量 `OpenVinoQueryEmbedder` 子进程，但子进程只接收 `model_id` 与短字符串 `query` 并输出 1 条归一化 `float32` 向量（不导入文档与全量向量）；拿到向量后向 `storage` 发 `AsyncKnowledgeStore.search_vectors` 取回前 `top_k` 结果与 `covered_files`。取消或超时仍由父进程在 `finally` 中强杀编码子进程并取消在途请求。
- `agent/routes/` 与 `agent/main.py` 负责构造并注入 `AsyncKnowledgeStore`（支持测试替身注入），`agent/service/file_extraction_agent/core/{contracts,executor,graph,loop,messages}` 严守 DIP 不直接依赖具体 HTTP 客户端或 `traceagent_shared` 传输实现。

### 5. `backend/`（第 3 层编排与对外 API）

- 保持所有 `/chat/*`、`GET /resume`、`POST /cancel` 对外路由格式、SSE 事件流、SQLite 4 表事务语义完全不变。
- [backend/services/session_files.py](../../../backend/services/session_files.py) 与 [backend/services/session_resource_mixin.py](../../../backend/services/session_resource_mixin.py) 改由注入的 `AsyncKnowledgeStore`（或同步 `KnowledgeStore`）直接提供 `read_block`、`read_document`、`list_documents`、`read_full_document`，彻底停止拉取解压 `documents.zip`，移除 `DocumentGateway.read_blocks` 与 `DocumentResourceClient.read_blocks`。
- `download_file` 维持原有 `ObjectStore` 读取 `raw/<filename>` 原文件字节逻辑不变。

## 非目标

- 不修改 `frontend/` 代码、界面布局、文案、交互逻辑或增加 NotebookLM Source 勾选 UI。
- 不引入外置数据库或外部向量服务（如 Postgres / Qdrant / MinIO），继续使用单机进程内 SQLite 与 `storage` 本地数据目录。
- 不为旧 `storage/data/` 中的历史 `documents.zip` 会话桶做自动迁移或双轨读取兜底。

## 验收标准

1. **写入与增量删除无 zip**: 上传 PDF/DOCX 后，`storage/data/res_<session_id>/` 下生成 `raw/<filename>` 与 `notebook.sqlite`，不再出现 `documents.zip`、`index/` 与 `manifest.json`；多轮间补传或删除部分文件后，未删除文档的目录路径、块 key、数字引用编号与分块向量保持不变，全部删除后 `notebook.sqlite` 与 `raw/` 均被清理。
2. **问答按需检索与零全包传输**: 提问期间 `agent` 不拉取全会话文档正文与全量向量矩阵，工具子进程不再经 `stdin` 传递文档归档或向量矩阵；`ls` / `grep` / `read` / `search_embedding` 均返回与旧契约一致的 JSON 结构，`grep` 对精确条款号、中文词组与数值保持不区分大小写字面命中精度。
3. **前端零改动全流程兼容**: 通过 `backend` HTTP API 对接现有 `frontend` 构建，文档上传排队、左侧 Sources 列表、连续全文阅读、回答流式展示与句末 `[1]` 点击高亮对应段落全部正常；删除部分文档后，未删除文档的历史 `[1]` 引用仍可高亮打开，已删或缺失 key 返回明确缺失提示。
4. **并发、取消与刷新恢复不变量**: 流式执行 `search_embedding` 期间触发 `POST /cancel`，编码子进程立即终止且轮次正确收口为 `cancelled`；页面断连后 `GET /resume` 完整恢复历史；文件上传/删除与提问在 `SessionManager` 内继续互斥串行。
5. **架构门禁与全仓测试通过**:
   - `python3 scripts/check_architecture.py` 通过（0 违规，所有手写文件 <= 300 行，无跨包/包内分层或 DIP 违规）；
   - `python3 scripts/check_docs.py` 通过；
   - `storage`、`shared`、`document_service`、`agent`、`backend`、`scripts` 全部单元测试/集成测试及 `test_packaging.py` 通过；
   - 使用 [scripts/start.sh](../../../scripts/start.sh) 启动完整本地服务完成真实上传、多轮问答、增删文件与引用回溯联调。

## 实施阶段与待确认点

1. **Phase A（基础设施与写侧）**: `agent_proto` 下线 `ReadBlocks` 并重生成绑定；`storage` 新增 `notebook.sqlite` 存储引擎与 HTTP API；`shared` 新增 `KnowledgeStore` 协议与 HTTP 客户端并更新 `arch_lint` 规则。
2. **Phase B（读写消费迁移与清理）**: `document_service` 切换至 `KnowledgeStore` 写入/删除并清理旧 `reader.py` 与 zip 打包；`agent` 切换工具为按需 `AsyncKnowledgeStore` 查询 + 仅传短文本 query 进轻量 OpenVINO 编码子进程；`backend` 切换文件/块/全文读取至 `KnowledgeStore` 并移除旧 `zipfile` 与 `ReadBlocks` 依赖。
3. **Phase C（测试补全、门禁、联调与文档同步）**: 更新并运行全仓单测/打包测试/联调验收，同步更新各包 `DESIGN.md`、`DECISIONS.md`、`DEVLOG.md`、[ARCHITECTURE.md](../../../ARCHITECTURE.md) 与 [docs/design-docs/index.md](../../design-docs/index.md)，清理技术债台账条目并将本计划迁入 `docs/exec-plans/completed/`。

## Decision Log

- 确认采用方案 1（第 1 层 `storage` 承载会话 `notebook.sqlite` 与只读检索接口），保持 `agent` 与 `document_service` 第 2 层平级隔离与单向分层，不修改 `frontend/` 交互 -> 已迁出至 [storage/core/DECISIONS.md](../../../storage/core/DECISIONS.md)、[shared/traceagent_shared/DECISIONS.md](../../../shared/traceagent_shared/DECISIONS.md)、[agent_proto/DECISIONS.md](../../../agent_proto/DECISIONS.md)、[document_resources/DECISIONS.md](../../../document_service/document_resources/docs/DECISIONS.md)、[file_extraction_agent/DECISIONS.md](../../../agent/service/file_extraction_agent/docs/DECISIONS.md)、[backend/services/DECISIONS.md](../../../backend/services/DECISIONS.md) 与 [scripts/docs/DECISIONS.md](../../../scripts/docs/DECISIONS.md)。
