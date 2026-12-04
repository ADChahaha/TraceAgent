"""核心边界类型：消息、知识库上下文与异步模型/工具协议。

这里只声明调用契约，不装配依赖或执行流程；严禁依赖传输层实现。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypeAlias, runtime_checkable

from langchain_core.messages import AIMessage, BaseMessage, BaseMessageChunk, ToolCall, ToolMessage
from pydantic import JsonValue

JsonObject: TypeAlias = dict[str, JsonValue]


@dataclass(frozen=True)
class KnowledgeContext:
    """无状态问答单轮知识库上下文（不含文档正文与向量矩阵）。"""

    bucket: str
    model_id: str
    embedding_backend: str = "openvino"
    dimension: int = 0


@runtime_checkable
class KnowledgeReader(Protocol):
    """异步在线知识库只读接口（与 traceagent_shared.AsyncKnowledgeStore 结构化兼容）。"""

    async def get_manifest(self, bucket: str) -> dict[str, Any] | None: ...

    async def ls(self, bucket: str, path: str = "", *, source_ids: list[int] | None = None) -> dict[str, Any]: ...

    async def grep(
        self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...

    async def read(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]: ...

    async def search_vectors(
        self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ModelCallFailure:
    """单次请求失败；不进入消息历史，取消异常不转换为此类型。"""

    error: str
    retry_after_seconds: float | None = None


@dataclass(frozen=True)
class MessageStarted:
    message_id: str


@dataclass(frozen=True)
class MessageDelta:
    message_id: str
    delta: str


@dataclass(frozen=True)
class ModelRetry:
    message_id: str
    attempt: int
    max_attempts: int
    retry_delay_ms: int
    error: str


@dataclass(frozen=True)
class ModelFailed:
    message_id: str
    error: str


AgentOutput: TypeAlias = AIMessage | ToolMessage | MessageStarted | MessageDelta | ModelRetry | ModelFailed


@runtime_checkable
class AsyncTool(Protocol):
    @property
    def name(self) -> str: ...

    def ainvoke(self, input: dict[str, object]) -> Awaitable[object]: ...


Tool: TypeAlias = AsyncTool


class ChatModel(Protocol):
    def astream(self, input: Sequence[BaseMessage]) -> AsyncIterator[BaseMessageChunk]: ...

    def ainvoke(self, input: Sequence[BaseMessage]) -> Awaitable[BaseMessage]: ...


@dataclass(frozen=True)
class BoundModel:
    """单一模型和调用方式；不表示重试候选，重试次数由图管理。"""

    model: ChatModel
    use_stream: bool = True


class QaModel(Protocol):
    def bind_tools(self, tools: Sequence[Tool]) -> ChatModel | BoundModel: ...


ModelInvoker: TypeAlias = Callable[[ChatModel | BoundModel, Sequence[BaseMessage]], Awaitable[AIMessage | ModelCallFailure]]


class ToolExecutor(Protocol):
    def __call__(
        self, tool_calls: list[ToolCall], tools: Sequence[Tool], timeout: float = 60.0,
        *, on_result: Callable[[ToolMessage], None] | None = None,
    ) -> Awaitable[list[ToolMessage]]: ...
