"""问答业务入口：校验参数 -> 预检在线知识库元信息 -> 装配模型 -> core 执行 -> 类型化事件。

初始化失败直接抛 ValueError/其他异常；执行失败输出 completion.failed。
取消与 GeneratorExit 原样传播，aclosing 逐层释放执行流。
"""

from __future__ import annotations

import json
import re
from contextlib import aclosing
from typing import AsyncIterator, Iterator

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ConfigDict, JsonValue, TypeAdapter
from traceagent_shared.object_store import parse_resource_path

from service.file_extraction_agent.core.contracts import (
    AgentOutput,
    KnowledgeContext,
    KnowledgeReader,
    MessageDelta,
    MessageStarted,
    ModelFailed,
    ModelRetry,
    QaModel,
)
from service.file_extraction_agent.core.loop import run_qa_stream
from service.file_extraction_agent.core.messages import (
    _message_stop_signal,
    _terminal_stop_signals,
    visible_text,
)
from service.file_extraction_agent.core.model import build_qa_model
from service.file_extraction_agent.schemas import (
    CompletionEvent,
    CompletionToolCall,
    DocumentQaMessage,
    ModelConfig,
    ResourceRefs,
    RunOptions,
)

_JSON_VALUE = TypeAdapter(JsonValue, config=ConfigDict(allow_inf_nan=False))


def _json_value(value: object) -> JsonValue:
    return _JSON_VALUE.validate_python(value)


def _location_by_type(resource_refs: ResourceRefs, resource_type: str) -> str | None:
    for ref in resource_refs:
        if getattr(ref, "type", None) == resource_type and getattr(ref, "location", None):
            return ref.location
    return None


async def resolve_knowledge_context(
    resource_refs: ResourceRefs, *, knowledge_store: KnowledgeReader | None
) -> KnowledgeContext:
    """校验资源引用并向第 1 层存储预检会话知识库清单，不拉取正文与向量矩阵。"""
    if knowledge_store is None:
        raise RuntimeError("knowledge_store is required")
    documents_location = _location_by_type(resource_refs, "documents")
    index_location = _location_by_type(resource_refs, "index")
    if not documents_location or not index_location:
        raise ValueError("resource_path must include documents and index locations")
    doc_bucket, _ = parse_resource_path(documents_location)
    idx_bucket, _ = parse_resource_path(index_location)
    if doc_bucket != idx_bucket:
        raise ValueError("documents and index must belong to the same resource")
    manifest = await knowledge_store.get_manifest(doc_bucket)
    if manifest is None:
        raise ValueError(f"missing knowledge base for bucket: {doc_bucket}")
    if manifest.get("version") != 1:
        raise ValueError("unsupported knowledge base version")
    model_id = manifest.get("embedding_model")
    backend = manifest.get("embedding_backend")
    if not isinstance(model_id, str) or not model_id or backend not in {"openvino", "torch"}:
        raise ValueError("invalid embedding configuration in knowledge base")
    return KnowledgeContext(
        bucket=doc_bucket,
        model_id=model_id,
        embedding_backend=backend,
        dimension=int(manifest.get("dimension") or 0),
    )


def _model_message_event(message: AIMessage) -> CompletionEvent:
    stop_signal = _message_stop_signal(message)
    event = CompletionEvent(
        type="model_message.done",
        message_id=message.id or "",
        content=visible_text(message.content),
        tool_call_count=len(message.tool_calls),
        tool_calls=[
            CompletionToolCall(id=call["id"], name=call["name"], args=_json_value(call["args"]))
            for call in message.tool_calls
        ],
        is_final=not message.tool_calls and stop_signal in _terminal_stop_signals(),
    )
    if stop_signal:
        event.stop_signal = stop_signal
    return event


def _tool_message_event(message: ToolMessage) -> CompletionEvent:
    result = message.artifact
    if result is None:
        try:
            result = json.loads(message.content)
        except (TypeError, json.JSONDecodeError):
            result = message.content
    failed = message.status == "error" or isinstance(result, dict) and result.get("ok") is False
    return CompletionEvent(
        type="tool_failed" if failed else "tool_completed",
        tool=message.name,
        tool_call_id=message.tool_call_id,
        args=_json_value(message.additional_kwargs["tool_args"]),
        result=_json_value(result),
    )


def _output_events(output: AgentOutput) -> Iterator[CompletionEvent]:
    if isinstance(output, MessageStarted):
        yield CompletionEvent(type="model_message.started", message_id=output.message_id)
    elif isinstance(output, MessageDelta):
        yield CompletionEvent(type="model_message.delta", message_id=output.message_id, delta=output.delta)
    elif isinstance(output, ModelRetry):
        yield CompletionEvent(
            type="model_request.retrying",
            message_id=output.message_id,
            attempt=output.attempt,
            max_attempts=output.max_attempts,
            retry_delay_ms=output.retry_delay_ms,
            error=output.error,
        )
    elif isinstance(output, ModelFailed):
        raise RuntimeError(output.error)
    elif isinstance(output, AIMessage):
        yield _model_message_event(output)
        for call in output.tool_calls:
            yield CompletionEvent(
                type="tool_started",
                tool=call["name"],
                tool_call_id=call["id"],
                args=_json_value(call["args"]),
            )
    elif isinstance(output, ToolMessage):
        yield _tool_message_event(output)
    else:
        raise TypeError(f"unexpected agent output: {type(output).__name__}")


async def stream_execution(
    context: KnowledgeContext,
    qa_model: QaModel,
    messages: list[DocumentQaMessage],
    run_options: RunOptions | None = None,
    *,
    knowledge_store: KnowledgeReader,
) -> AsyncIterator[CompletionEvent]:
    """core 流 -> 归一化并编号业务事件 -> 唯一终态；取消传播并关闭内层流。"""
    seq = 1
    yield CompletionEvent(type="completion.created", status="in_progress", seq=seq)
    try:
        seq += 1
        yield CompletionEvent(type="source_indexed", tool="source_index", result=_json_value({"ok": True}), seq=seq)
        async with aclosing(
            run_qa_stream(
                context=context,
                knowledge_store=knowledge_store,
                qa_model=qa_model,
                messages=messages,
                run_options=run_options,
            )
        ) as outputs:
            async for output in outputs:
                for event in _output_events(output):
                    seq += 1
                    event.seq = seq
                    try:
                        yield event
                    except Exception:
                        seq -= 1
                        raise
    except Exception as exc:
        yield CompletionEvent(type="completion.failed", status="failed", error_message=str(exc), seq=seq + 1)
    else:
        yield CompletionEvent(type="completion.completed", status="completed", seq=seq + 1)


async def stream_completion(
    *,
    completion_id: str,
    resource_refs: ResourceRefs,
    messages: list[DocumentQaMessage],
    knowledge_store: KnowledgeReader | None = None,
    model_config: ModelConfig | None = None,
    run_options: RunOptions | None = None,
) -> AsyncIterator[CompletionEvent]:
    """校验 ID/消息 -> 预检在线知识库 -> build_qa_model -> stream_execution。"""
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", completion_id) is None:
        raise ValueError("completion_id must be a safe non-empty identifier")
    if not messages:
        raise ValueError("messages must be a non-empty list")
    context = await resolve_knowledge_context(resource_refs, knowledge_store=knowledge_store)
    qa_model = build_qa_model(model_config)
    async with aclosing(
        stream_execution(context, qa_model, messages, run_options, knowledge_store=knowledge_store)
    ) as events:
        async for event in events:
            try:
                yield event
            except Exception as exc:
                yield await events.athrow(exc)
