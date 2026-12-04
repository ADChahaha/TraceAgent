# 文档问答 Agent

本包接收已准备的资源定位数组与完整历史消息，执行一轮模型/工具循环。`document_resources` 负责将 HTML 目录树与向量增量写入第 1 层 `storage` 知识库（`notebook.sqlite`）；本包在 `application` 层读取轻量 `manifest` 构建 `KnowledgeContext`，随后工具 `ls`/`grep`/`read` 按需异步查询知识库，只有 `search_embedding` 通过轻量一次性子进程编码单条 query 后请求知识库向量检索。

```text
completion_id + resource_refs + messages + 模型/运行配置
  -> application 读取知识库 manifest 预检，构造 KnowledgeContext
  -> application 装配问答模型，stream_execution 消费 core 输出
  -> build_tools(context, knowledge_store) 绑定四个工具（ls/grep/read 直查知识库，search_embedding 先 encode_query 再 /search）
  -> build_qa_graph 绑定 RunOptions；图内 MessagesState 仅保存消息
  -> 模型返回 AIMessage；有工具调用则并行执行并返回完整 ToolMessage 批次
  -> application 将 core 输出转换为业务 CompletionEvent，按消费顺序加 seq；路由编码函数编码 protobuf
  -> 完成、失败或取消后关闭本轮生成器，保留知识库资源
```

## 文件与职责

- `../../routes/file_extraction_agent.py`：适配 gRPC 输入、透传 `knowledge_store`、调用业务入口与输出适配器，映射 RPC 错误并传播取消。
- `application.py`：校验、知识库清单预检（`resolve_knowledge_context`）、模型装配、业务事件语义、编号、唯一终态及执行流关闭。
- `core/loop.py`：校验输入、组装工具（`build_tools(context, knowledge_store)`）与消息，委托 graph 执行，转发输出并关闭内层流。
- `core/contracts.py`：抽象协议定义，包含 `KnowledgeContext` 与 `KnowledgeReader` Protocol。
- `core/messages.py`：提示词、历史消息转换、响应校验与终止信号解析。
- `core/model_invocation.py`：单次模型调用、流式消息聚合与响应校验；重试和退避由 graph 控制。
- `core/executor.py`：并行执行工具、处理超时并封装结果。
- `core/graph.py`：绑定模型与工具执行器，构建并执行仅含消息的图，负责节点路由与重试；取消沿 await 传播，图流由 loop 关闭。
- `core/tools/ls.py`、`grep.py`、`read.py`：直接经注入 `KnowledgeReader` 异步查询知识库节点与行内容。
- `core/tools/worker_client.py`：父进程侧编码子进程客户端，组装 `encode_query` 请求、等待向量响应并在 `finally` kill。
- `core/tools/embedding.py`：维度校验（`<=0` 跳过编码）、调编码子进程与 `knowledge_store.search_vectors` 检索工厂。
- `core/tools/worker.py`：一次性查询编码子进程入口（仅响应 `encode_query`）。
- `core/tools/ov_embedder.py`：纯 OpenVINO 查询编码器（tokenizer + IR + mean pooling + L2）。

工具只检索知识库已入库节点，内部 `sources` 与原始 `raw/` 不对模型暴露。`grep` 由第 1 层知识库做大小写不敏感逐行匹配；模型应 `read` 后为具体事实添加句尾数字引用。

## 调用入口

```python
import asyncio
from contextlib import aclosing

from service.file_extraction_agent.application import stream_completion
from service.file_extraction_agent.schemas import DocumentQaMessage, ResourceRef
from traceagent_shared.knowledge_store_http import build_async_knowledge_store


async def main():
    # 替换成 PrepareResources 返回的实际定位，并预先配置问答模型与 storage 端点。
    refs = [
        ResourceRef(type="documents", location="s3://res_example/documents?rev=1"),
        ResourceRef(type="index", location="s3://res_example/index?rev=1"),
    ]
    kb_store = build_async_knowledge_store()
    try:
        stream = stream_completion(
            completion_id="example",
            resource_refs=refs,
            messages=[DocumentQaMessage(role="user", content="付款期限是多少？")],
            knowledge_store=kb_store,
        )
        async with aclosing(stream) as events:
            async for frame in events:
                print(frame)
    finally:
        await kb_store.aclose()


if __name__ == "__main__":
    asyncio.run(main())
```

从 agent 目录、已激活的 agent-gate 环境运行此脚本。`resolve_knowledge_context` 预检只请求轻量知识库清单；
stream_completion 返回类型化业务事件并负责编号和终态；aclosing 确保提前退出也关闭内层流。gRPC 路由通过 路由编码函数编码输出。
模型配置和服务启动见 [服务 README](../../README.md)。

gRPC 入口是 ChatCompletion。无效资源在首事件前返回 INVALID_ARGUMENT；执行失败输出 completion.failed。取消原 call 时由 grpc.aio 取消 handler，沿 await 传播并清理模型、工具子任务和子进程，不输出取消终态。没有活动 ID 注册表，也没有单独取消接口。

详见 [设计](docs/DESIGN.md)、[循环](docs/agent_loop.md)、[工具](docs/tools.md) 和 [API](../../docs/API.md)。

模型由标准 ChatOpenAI 延迟装配，直接保存单个 provider 和调用方式；已移除 DeepSeek 专用适配及 thinking 参数注入。增量与完整正文统一使用 messages.visible_text，工具仅支持异步执行。
