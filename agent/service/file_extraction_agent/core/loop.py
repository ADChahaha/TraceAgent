"""Agent 入口：知识库上下文与历史 -> 绑定按需工具和消息 -> 执行图 -> 输出类型化通知。

本模块消费 LangGraph messages/updates/custom，管理消息 ID 并转换增量、完整结果和失败通知。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from typing import cast
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage

from service.file_extraction_agent.core.contracts import (
    AgentOutput,
    KnowledgeContext,
    KnowledgeReader,
    MessageDelta,
    MessageStarted,
    ModelFailed,
    ModelRetry,
    QaModel,
    Tool,
)
from service.file_extraction_agent.core.graph import MODEL_MAX_ATTEMPTS, build_qa_graph
from service.file_extraction_agent.core.messages import build_qa_messages, visible_text
from service.file_extraction_agent.core.tools import build_tools
from service.file_extraction_agent.schemas import DocumentQaMessage, RunOptions

QA_RECURSION_LIMIT = 10000


async def run_qa_stream(
    *,
    context: KnowledgeContext,
    knowledge_store: KnowledgeReader,
    messages: list[DocumentQaMessage],
    qa_model: QaModel,
    run_options: RunOptions | None = None,
) -> AsyncGenerator[AgentOutput, None]:
    """校验输入 -> 绑定按需知识库工具 -> 执行并消费图流 -> 输出模型消息或单个工具结果。"""
    if not messages:
        raise ValueError("messages must be a non-empty list")
    if context is None or not context.bucket:
        raise ValueError("knowledge context is required")
    if knowledge_store is None:
        raise ValueError("knowledge_store is required")
    async with aclosing(
        stream_qa_graph(
            qa_model=qa_model,
            tools=build_tools(context, knowledge_store),
            messages=build_qa_messages(messages),
            run_options=run_options,
        )
    ) as outputs:
        async for output in outputs:
            yield output


async def stream_qa_graph(
    *,
    qa_model: QaModel,
    tools: Sequence[Tool],
    messages: list[AnyMessage],
    run_options: RunOptions | None = None,
) -> AsyncGenerator[AgentOutput, None]:
    """messages 通道输出可见增量 -> updates 输出完整结果/重试 -> 取消传播 -> 关闭图流。"""
    graph = build_qa_graph(qa_model, tools, run_options)
    updates = graph.astream(
        {"messages": messages},
        stream_mode=["messages", "updates", "custom"],
        config={"recursion_limit": QA_RECURSION_LIMIT},
    )
    message_id = None
    emitted_text = False
    try:
        async for mode, output in updates:
            if mode == "custom":
                if isinstance(output, ToolMessage):
                    yield output
                continue
            if mode == "messages":
                chunk, metadata = output
                if metadata.get("langgraph_node") != "agent":
                    continue
                if message_id is None:
                    message_id = str(uuid4())
                    yield MessageStarted(message_id)
                text = visible_text(chunk.content)
                if text:
                    emitted_text = True
                    yield MessageDelta(message_id, text)
                continue
            for node, update in output.items():
                if node == "agent":
                    failure = update.get("model_failure")
                    batch = update.get("messages", [])
                    if not failure and not batch:
                        continue
                    if message_id is None:
                        message_id = str(uuid4())
                        yield MessageStarted(message_id)
                    if failure:
                        attempt = update["model_attempt"]
                        if attempt < MODEL_MAX_ATTEMPTS:
                            yield ModelRetry(
                                message_id,
                                attempt + 1,
                                MODEL_MAX_ATTEMPTS,
                                round(update["retry_delay_seconds"] * 1000),
                                failure,
                            )
                        else:
                            yield ModelFailed(message_id, failure)
                    else:
                        message = cast(AIMessage, batch[0]).model_copy(update={"id": message_id})
                        text = visible_text(message.content)
                        if text and not emitted_text:
                            yield MessageDelta(message_id, text)
                        yield message
                    message_id = None
                    emitted_text = False
    finally:
        await updates.aclose()


__all__ = ["run_qa_stream"]
