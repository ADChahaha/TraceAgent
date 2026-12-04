# Agent Service

agent 仓库提供与 `document_service` 平级但独立部署的 gRPC 问答服务。`document_service` 负责将 PDF/DOCX 转为结构化目录树与向量并写入第 1 层 `storage` 在线知识库（`notebook.sqlite`）及 `raw/`；本服务只读取知识库执行按需检索与问答，通过服务端流逐条返回 protobuf 事件。

```text
DocumentResourceService.PrepareResources(files, session_id, remove_raw)
  -> document_processor.process -> document_resources -> storage (raw/ + notebook.sqlite)
  -> resource_path([{type, location}])（带 ?rev=... 版本标记的定位引用）

AgentService.ChatCompletion(completion_id + resource_path + messages)
  -> 路由适配输入 -> application 预检知识库 manifest、执行问答并生成带 seq 的业务事件 -> 路由编码函数编码 protobuf
  -> gRPC CompletionEvent 流 -> 关闭本轮执行流，保留知识库资源
```

backend 已通过两个独立 gRPC client 分别连接 document service 和 agent service。

## 启动与探活

从 agent 目录分别运行：

```bash
conda activate agent-gate
pip install -e ../agent_proto -e ../shared -e ".[dev,embeddings]" -e "../document_service[dev,embeddings]"
python -m document_service.main --host 127.0.0.1 --port 8002

python main.py --host 127.0.0.1 --port 8001
```

另一个终端可执行：

```bash
conda activate agent-gate
python -m document_service.main --check-health 127.0.0.1:8002 --timeout 5
python main.py --check-health 127.0.0.1:8001 --timeout 5
```

探活使用标准 `grpc.health.v1.Health/Check`，成功输出 SERVING、退出码为 0，失败为 1。不再提供 HTTP 路由或 OpenAPI 页面。仓库根目录的 `scripts/start.sh` 会分别启动两个 gRPC 进程和 backend。

服务默认读取仓库根目录 `config.toml`（模板见 [config.example.toml](../config.example.toml)，不再读取 `.env`），下表 CLI 参数与同名进程环境变量均可用于覆盖配置文件值：

| 参数 / 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `--host` / `AGENT_HOST` | 127.0.0.1 | 监听地址 |
| `--port` / `AGENT_PORT` | 8001 | agent service gRPC 端口 |
| `--workers` / `AGENT_GRPC_WORKERS` | 16 | 文档处理、初始化及同步 I/O/计算的线程数，至少 1；不限制活动 RPC 流数 |
| `--max-message-bytes` / `AGENT_GRPC_MAX_MESSAGE_BYTES` | 67108864 | 单条请求和响应的 64 MiB 上限 |

document service 使用 `DOCUMENT_HOST`、`DOCUMENT_PORT`（默认 8002）、`DOCUMENT_GRPC_WORKERS` 和
`DOCUMENT_GRPC_MAX_MESSAGE_BYTES`，参数语义与 agent service 相同。

服务使用 `grpc.aio`：RPC 方法与事件等待运行在事件循环中，文档处理通过 `asyncio.to_thread` 执行；`ls`/`grep`/`read` 直接经注入的异步知识库客户端检索第 1 层 `notebook.sqlite`，只有语义检索 `search_embedding` 通过 `python -m service.file_extraction_agent.core.tools.worker` 一次性子进程执行单条 query 编码后，再调知识库 `/search` 接口。问答流等待事件不占工作线程，也没有 workers-2 的活动流限制；模型 astream/ainvoke、图执行、工具调度和事件生产都运行在协程中。编码子进程会在调用结束、超时或取消时被 kill。客户端也须配置足够的消息收发上限，尤其是多文件 bytes 上传。当前使用明文 gRPC，与原本机服务部署边界一致。

document service 的准备阶段需要 embedding 依赖；PDF 使用 MinerU，DOCX 使用 python-docx。默认 embedding 后端为 OpenVINO。问答模型默认读取 `config.toml` 的 `[model]`（标题总结可选 `[title_model]`，同名环境变量 `BASE_URL`、`OPENAI_API_KEY`、`MODEL`、`MODEL_API_TRANSPORT=responses|chat_completions` 可覆盖）。PDF 语言由 `[document_service].mineru_lang`（或 `DOCUMENT_PROCESSOR_MINERU_LANG`）指定，默认 japan。

资源发布到独立的 storage 服务（仓库顶层 `storage/`，含 S3 兼容端点与 `/kb` 在线知识库接口）。agent 在装配根通过 `AsyncHttpKnowledgeStore`（端点配置与 `S3_ENDPOINT_URL` 一致，默认 `http://localhost:9000`）访问知识库；先启动 storage 服务再启动 agent。
资源不会随问答完成、失败或取消而删除。backend 使用 `AGENT_SERVICE_TARGET`（默认
`127.0.0.1:8001`）连接 agent，使用 `DOCUMENT_SERVICE_TARGET`（默认
`127.0.0.1:8002`）连接 document service；两个服务通过 storage 共享资源。

## 协议与验证

共享协议位于与 agent、backend 同级的 [agent_proto](../agent_proto/README.md)，协议源为 [agent.proto](../agent_proto/agent.proto)。源码和绑定由独立的 traceagent-protocol wheel 发布，agent wheel 只声明依赖。后端可独立安装共享包。修改协议后，从仓库根目录重新生成：

```bash
conda activate agent-gate
python -m grpc_tools.protoc -I. --python_out=. --pyi_out=. --grpc_python_out=. agent_proto/agent.proto
cd agent
NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python -m pytest agent/tests document_service/tests shared/tests -q
```

dev 依赖固定代码生成器版本，测试会重新生成并比对绑定；不要手工修改生成文件。

- [gRPC API](docs/API.md)：客户端示例、事件和错误。
- [服务设计](docs/DESIGN.md)：通信、线程与生命周期边界。
- [资源设计](../document_service/document_resources/docs/DESIGN.md)：资源构建和发布。
- [问答设计](service/file_extraction_agent/docs/DESIGN.md)：模型、工具批次与取消。

测试使用真实 RPC 和 DOCX，模型与 embedding 使用替身；不要求下载模型或访问真实 provider。

### 问答流式事件

模型由文件/环境配置选定，单次请求失败通过图的 retry_wait 节点采用以 0.5 秒起步、8 秒封顶并乘 0.75–1 随机系数的指数间隔退避，总共最多五次，配置保持不变。LangGraph messages 通道实时提供可见文本，updates 通道提供完整结果和重试通知。SDK 内层重试关闭。

事件为 model_message.started / delta / done 和 model_request.retrying；按 message_id 区分尝试，done 正文不能重复追加。handler 直接消费 stream_completion 异步生成器，无运行时类、producer 或队列；取消原 gRPC call 沿 await 传播并清理模型或退避流。工具结果经 custom 通道逐项输出；取消会取消未完成工具 Task 并 kill 对应子进程，不补造中断结果，也不输出取消终态；backend 自己记录取消。子进程计算的迟到结果不输出。消费端需按新协议适配，详见 docs/API.md。

重试优先采用有效 retry-after-ms / Retry-After（秒数或 HTTP 日期，大于 0 且不超过 120 秒）；无效值回退到随机指数退避。retry_delay_ms 是本次实际等待时间的毫秒表示。
