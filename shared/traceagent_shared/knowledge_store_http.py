"""在线知识库（notebook.sqlite）HTTP 客户端实现与装配工厂。"""

from __future__ import annotations

import asyncio
import threading
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from traceagent_shared.config import get_optional_str, load_config, resolve_storage_endpoint
from traceagent_shared.knowledge_store import (
    InvalidKnowledgePathError,
    KnowledgeBaseCorruptError,
    KnowledgeBaseNotFoundError,
    KnowledgeStoreError,
)


def _should_trust_env(endpoint_url: str) -> bool:
    host = (urlsplit(endpoint_url).hostname or "").strip().lower()
    return host not in {"127.0.0.1", "localhost", "::1"}


def _query_params(base: list[tuple[str, str]], source_ids: list[int] | None) -> list[tuple[str, str]]:
    params = list(base)
    if source_ids is not None:
        params.append(("filter_sources", "1"))
        params.extend(("source_ids", str(int(sid))) for sid in source_ids)
    return params


def _raise_for_response(response: httpx.Response) -> Any:
    if response.is_success:
        try:
            return response.json()
        except ValueError as exc:
            raise KnowledgeStoreError(f"invalid knowledge store JSON response: {exc}") from exc
    code, detail = "InvalidRequest", response.text
    try:
        body = response.json()
        if isinstance(body, dict):
            code = str(body.get("code") or code)
            detail = str(body.get("detail") or detail)
    except ValueError:
        pass
    if response.status_code == 404:
        raise KnowledgeBaseNotFoundError(detail, code=code)
    if response.status_code == 409:
        raise KnowledgeBaseCorruptError(detail)
    if response.status_code == 400:
        raise InvalidKnowledgePathError(detail)
    raise KnowledgeStoreError(f"storage kb HTTP {response.status_code}: {detail}")


class _KnowledgeClientBase:
    def __init__(
        self,
        *,
        endpoint_url: str | None = None,
        bucket_prefix: str = "",
        timeout: float = 30.0,
        trust_env: bool | None = None,
        transport: Any = None,
    ) -> None:
        base = (endpoint_url or resolve_storage_endpoint(load_config())).rstrip("/")
        self._base_url = base
        self.bucket_prefix = bucket_prefix
        self._timeout = timeout
        self._trust_env = _should_trust_env(base) if trust_env is None else trust_env
        self._transport = transport

    def _bucket_path(self, bucket: str, suffix: str) -> str:
        full_bucket = f"{self.bucket_prefix}{bucket}" if self.bucket_prefix else bucket
        return f"/kb/{quote(full_bucket, safe='')}/{suffix.lstrip('/')}"


class HttpKnowledgeStore(_KnowledgeClientBase):
    """同步 HTTP 知识库客户端（本地回环默认绕过系统代理）。"""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client = httpx.Client(
            base_url=self._base_url,
            timeout=self._timeout,
            trust_env=self._trust_env,
            transport=self._transport,
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise KnowledgeStoreError(f"knowledge store request failed: {exc}") from exc
        return _raise_for_response(response)

    def get_manifest(self, bucket: str) -> dict[str, Any] | None:
        try:
            return self._request("GET", self._bucket_path(bucket, "manifest"))
        except KnowledgeBaseNotFoundError:
            return None

    def upsert(self, bucket: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", self._bucket_path(bucket, "upsert"), json=payload)

    def delete_sources(self, bucket: str, filenames: list[str]) -> dict[str, Any]:
        return self._request("POST", self._bucket_path(bucket, "delete"), json={"filenames": filenames})

    def ls(self, bucket: str, path: str = "", *, source_ids: list[int] | None = None) -> dict[str, Any]:
        return self._request("GET", self._bucket_path(bucket, "ls"), params=_query_params([("path", path)], source_ids))

    def grep(
        self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "scope": scope, "max_results": max_results}
        if source_ids is not None:
            body["source_ids"] = source_ids
        return self._request("POST", self._bucket_path(bucket, "grep"), json=body)

    def read(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]:
        return self._request("GET", self._bucket_path(bucket, "read"), params=_query_params([("key", key)], source_ids))

    def read_blocks(
        self, bucket: str, keys: list[str], *, source_ids: list[int] | None = None
    ) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"keys": keys}
        if source_ids is not None:
            body["source_ids"] = source_ids
        data = self._request("POST", self._bucket_path(bucket, "read-blocks"), json=body)
        return list(data.get("blocks") or [])

    def search_vectors(
        self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"query_vector": query_vector, "top_k": top_k}
        if source_ids is not None:
            body["source_ids"] = source_ids
        return self._request("POST", self._bucket_path(bucket, "search"), json=body)

    def list_documents(self, bucket: str, *, source_ids: list[int] | None = None) -> list[dict[str, Any]]:
        data = self._request("GET", self._bucket_path(bucket, "documents"), params=_query_params([], source_ids))
        return list(data.get("documents") or [])

    def read_full_document(
        self, bucket: str, key: str, *, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        return self._request(
            "GET", self._bucket_path(bucket, "documents/full"), params=_query_params([("key", key)], source_ids)
        )

    def close(self) -> None:
        self._client.close()


class AsyncHttpKnowledgeStore(_KnowledgeClientBase):
    """异步 HTTP 知识库客户端（按当前运行事件循环按需复用连接池）。"""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._lock = threading.Lock()
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._client is not None and not self._client.is_closed and self._loop is loop:
                return self._client
            old_client = self._client
            old_loop = self._loop
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                trust_env=self._trust_env,
                transport=self._transport,
            )
            self._loop = loop
        if old_client is not None and not old_client.is_closed and old_loop is not None and old_loop is not loop:
            if not old_loop.is_closed() and old_loop.is_running():
                old_loop.call_soon_threadsafe(old_loop.create_task, old_client.aclose())
        return self._client

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._get_client().request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise KnowledgeStoreError(f"knowledge store request failed: {exc}") from exc
        return _raise_for_response(response)

    async def get_manifest(self, bucket: str) -> dict[str, Any] | None:
        try:
            return await self._request("GET", self._bucket_path(bucket, "manifest"))
        except KnowledgeBaseNotFoundError:
            return None

    async def ls(self, bucket: str, path: str = "", *, source_ids: list[int] | None = None) -> dict[str, Any]:
        return await self._request("GET", self._bucket_path(bucket, "ls"), params=_query_params([("path", path)], source_ids))

    async def grep(
        self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "scope": scope, "max_results": max_results}
        if source_ids is not None:
            body["source_ids"] = source_ids
        return await self._request("POST", self._bucket_path(bucket, "grep"), json=body)

    async def read(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]:
        return await self._request("GET", self._bucket_path(bucket, "read"), params=_query_params([("key", key)], source_ids))

    async def read_blocks(
        self, bucket: str, keys: list[str], *, source_ids: list[int] | None = None
    ) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"keys": keys}
        if source_ids is not None:
            body["source_ids"] = source_ids
        data = await self._request("POST", self._bucket_path(bucket, "read-blocks"), json=body)
        return list(data.get("blocks") or [])

    async def search_vectors(
        self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"query_vector": query_vector, "top_k": top_k}
        if source_ids is not None:
            body["source_ids"] = source_ids
        return await self._request("POST", self._bucket_path(bucket, "search"), json=body)

    async def list_documents(self, bucket: str, *, source_ids: list[int] | None = None) -> list[dict[str, Any]]:
        data = await self._request("GET", self._bucket_path(bucket, "documents"), params=_query_params([], source_ids))
        return list(data.get("documents") or [])

    async def read_full_document(
        self, bucket: str, key: str, *, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "GET", self._bucket_path(bucket, "documents/full"), params=_query_params([("key", key)], source_ids)
        )

    async def aclose(self) -> None:
        loop = asyncio.get_running_loop()
        with self._lock:
            client = self._client
            owner_loop = self._loop
            self._client = None
            self._loop = None
        if client is not None and not client.is_closed:
            if owner_loop is None or owner_loop is loop:
                await client.aclose()
            elif not owner_loop.is_closed() and owner_loop.is_running():
                owner_loop.call_soon_threadsafe(owner_loop.create_task, client.aclose())


def build_knowledge_store() -> HttpKnowledgeStore:
    """按 config.toml 与环境变量构造默认同步知识库客户端。"""
    config = load_config()
    return HttpKnowledgeStore(
        endpoint_url=resolve_storage_endpoint(config),
        bucket_prefix=get_optional_str(config, "storage", "bucket_prefix", "S3_BUCKET_PREFIX") or "",
    )


def build_async_knowledge_store() -> AsyncHttpKnowledgeStore:
    """按 config.toml 与环境变量构造默认异步知识库客户端。"""
    config = load_config()
    return AsyncHttpKnowledgeStore(
        endpoint_url=resolve_storage_endpoint(config),
        bucket_prefix=get_optional_str(config, "storage", "bucket_prefix", "S3_BUCKET_PREFIX") or "",
    )
