# 共享对象存储与配置设计

`traceagent_shared` 负责三类无业务语义的共享基础设施：对象存储封装（`object_store.py`）、会话知识库 HTTP 客户端封装（`knowledge_store.py`、`knowledge_store_http.py`）与全仓统一配置加载器（`config.py`、`config_values.py`、`config_exports.py`）。

## 统一配置（`config.toml`）

- 配置文件以仓库根目录 `config.toml` 为单一入口（模板见根目录 `config.example.toml`），使用 Python 3.11 标准库 `tomllib` 解析，不引入额外第三方依赖。
- 优先级固定为：显式进程环境变量 > `config.toml` > 代码默认值。支持通过 `TRACEAGENT_CONFIG` 指定路径（空串表示禁用文件加载），未指定时依次检查当前工作目录与仓库根目录的 `config.toml`。
- 入口 `python -m traceagent_shared.config --shell-exports <path>` 为 `scripts/start.sh` 输出安全转义的环境变量导出语句；`apply_runtime_env()` 负责按不覆盖原则注入影响第三方 SDK 的运行期环境变量（如 `HF_HUB_DISABLE_IMPLICIT_TOKEN`）。

## 对象存储

业务层通过 ObjectStore 的 bucket/key 接口读写 S3 对象（如会话原始文件 `raw/`），S3ObjectStore 使用独立 boto3 客户端，按 `config.toml` 与环境变量配置 endpoint、凭据和桶名前缀。资源 URL 由 parse_resource_path 校验并拆分；具体文档及索引语义由调用方管理。

写入接收已经准备好的 bytes，直接发送完整请求体。客户端取消 botocore 默认的 add_expect_header 事件处理器，避免兼容端点或代理未及时返回 100 Continue 时，每次 PUT 固定等待 1 秒。该调整只作用于当前 S3ObjectStore 的客户端，不改全局 boto3 行为；签名、重试、校验和及 HTTP 状态处理仍由 SDK 执行。代价是服务器拒绝请求时，客户端可能已经发送正文。

get_object 返回完整 bytes，NoSuchKey 返回 None；head_object 返回大小或 None。

## 会话知识库客户端

- [knowledge_store.py](../traceagent_shared/knowledge_store.py) 定义同步与异步抽象协议 `KnowledgeStore` / `AsyncKnowledgeStore` 及工厂类型、统一异常体系（`KnowledgeBaseNotFoundError`、`InvalidKnowledgePathError`、`KnowledgeBaseCorruptError`、`KnowledgeStoreError`），供 `document_service`、`agent` 与 `backend` 在装配根之外保持依赖倒置。
- [knowledge_store_http.py](../traceagent_shared/knowledge_store_http.py) 提供基于 `httpx` 的 `HttpKnowledgeStore` 与 `AsyncHttpKnowledgeStore`（以及 `build_knowledge_store` / `build_async_knowledge_store`），自动与 `S3ObjectStore` 共享 `bucket_prefix` 与端点定位逻辑；访问本地回环地址（`127.0.0.1`、`localhost`、`::1`）时显式关闭环境代理（`trust_env=False`），`AsyncHttpKnowledgeStore` 按当前事件循环惰性复用连接并在 `aclose()` 时关闭。

相关：[traceagent_shared/DECISIONS.md](../traceagent_shared/DECISIONS.md) · [test_knowledge_store_client.md](../tests/docs/test_knowledge_store_client.md)
