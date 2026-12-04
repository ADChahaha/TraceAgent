"""第 1 层在线知识库（notebook.sqlite）共享协议、异常与入口重导出。

业务代码只依赖 KnowledgeStore / AsyncKnowledgeStore 抽象协议，具体 HTTP 客户端与
工厂函数仅在各服务装配根（main.py）导入并注入。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol


class KnowledgeStoreError(RuntimeError):
    """知识库 HTTP 调用或服务端错误。"""


class KnowledgeBaseNotFoundError(KnowledgeStoreError):
    """目标会话知识库、文档或块不存在（HTTP 404）。"""

    def __init__(self, message: str, *, code: str = "KBNotFound") -> None:
        super().__init__(message)
        self.code = code


class InvalidKnowledgePathError(KnowledgeStoreError, ValueError):
    """桶名、文档路径或请求参数不合法（HTTP 400）。"""


class KnowledgeBaseCorruptError(KnowledgeStoreError):
    """知识库损坏或配置冲突（HTTP 409）。"""


class KnowledgeStore(Protocol):
    """同步在线知识库接口（供 document_service 写入与删除）。"""

    def get_manifest(self, bucket: str) -> dict[str, Any] | None: ...
    def upsert(self, bucket: str, payload: dict[str, Any]) -> dict[str, Any]: ...
    def delete_sources(self, bucket: str, filenames: list[str]) -> dict[str, Any]: ...
    def ls(self, bucket: str, path: str = "", *, source_ids: list[int] | None = None) -> dict[str, Any]: ...
    def grep(
        self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...
    def read(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]: ...
    def read_blocks(
        self, bucket: str, keys: list[str], *, source_ids: list[int] | None = None
    ) -> list[dict[str, Any]]: ...
    def search_vectors(
        self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...
    def list_documents(self, bucket: str, *, source_ids: list[int] | None = None) -> list[dict[str, Any]]: ...
    def read_full_document(
        self, bucket: str, key: str, *, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...


class AsyncKnowledgeStore(Protocol):
    """异步在线知识库接口（供 agent 与 backend 按需查询与回读）。"""

    async def get_manifest(self, bucket: str) -> dict[str, Any] | None: ...
    async def ls(self, bucket: str, path: str = "", *, source_ids: list[int] | None = None) -> dict[str, Any]: ...
    async def grep(
        self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...
    async def read(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]: ...
    async def read_blocks(
        self, bucket: str, keys: list[str], *, source_ids: list[int] | None = None
    ) -> list[dict[str, Any]]: ...
    async def search_vectors(
        self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...
    async def list_documents(self, bucket: str, *, source_ids: list[int] | None = None) -> list[dict[str, Any]]: ...
    async def read_full_document(
        self, bucket: str, key: str, *, source_ids: list[int] | None = None
    ) -> dict[str, Any]: ...
    async def aclose(self) -> None: ...


KnowledgeStoreFactory = Callable[[], KnowledgeStore]
AsyncKnowledgeStoreFactory = Callable[[], AsyncKnowledgeStore]

from traceagent_shared.knowledge_store_http import (  # noqa: E402
    AsyncHttpKnowledgeStore,
    HttpKnowledgeStore,
    build_async_knowledge_store,
    build_knowledge_store,
)

__all__ = [
    "AsyncHttpKnowledgeStore",
    "AsyncKnowledgeStore",
    "AsyncKnowledgeStoreFactory",
    "HttpKnowledgeStore",
    "InvalidKnowledgePathError",
    "KnowledgeBaseCorruptError",
    "KnowledgeBaseNotFoundError",
    "KnowledgeStore",
    "KnowledgeStoreError",
    "KnowledgeStoreFactory",
    "build_async_knowledge_store",
    "build_knowledge_store",
]
