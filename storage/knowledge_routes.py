"""storage 服务知识库 HTTP 路由（/kb/{bucket}/...）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from storage.core.knowledge_schema import KnowledgeBaseCorruptError, KnowledgeBaseNotFoundError
from storage.core.knowledge_store import KnowledgeStoreEngine
from storage.core.object_store import InvalidBucketName, InvalidKey


class DeleteSourcesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filenames: list[str]


class GrepBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    scope: str = ""
    max_results: int = 20
    source_ids: list[int] | None = None


class ReadBlocksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keys: list[str]
    source_ids: list[int] | None = None


class SearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query_vector: list[float]
    top_k: int = 5
    source_ids: list[int] | None = None


def _error_json(status_code: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"code": code, "detail": detail})


def _resolve_source_ids(source_ids: list[int] | None, filter_sources: bool) -> list[int] | None:
    if filter_sources and source_ids is None:
        return []
    return source_ids


def _map_exception(exc: Exception) -> JSONResponse:
    if isinstance(exc, InvalidBucketName):
        return _error_json(400, "InvalidBucketName", str(exc))
    if isinstance(exc, InvalidKey):
        return _error_json(400, "InvalidKey", str(exc))
    if isinstance(exc, KnowledgeBaseNotFoundError):
        return _error_json(404, exc.code, str(exc))
    if isinstance(exc, KnowledgeBaseCorruptError):
        return _error_json(409, "KBCorrupt", str(exc))
    return _error_json(400, "InvalidRequest", str(exc))


def create_knowledge_router(engine: KnowledgeStoreEngine) -> APIRouter:
    """构造挂载在 /kb/{bucket} 的知识库读写与检索路由。"""
    router = APIRouter(prefix="/kb/{bucket}", tags=["knowledge-base"])

    @router.get("/manifest")
    def get_manifest(bucket: str):
        try:
            manifest = engine.get_manifest(bucket)
        except Exception as exc:
            return _map_exception(exc)
        if manifest is None:
            return _error_json(404, "KBNotFound", f"knowledge base not found for bucket: {bucket}")
        return manifest

    @router.post("/upsert")
    def upsert(bucket: str, payload: dict[str, Any]):
        try:
            return engine.upsert(bucket, payload)
        except Exception as exc:
            return _map_exception(exc)

    @router.post("/delete")
    def delete_sources(bucket: str, body: DeleteSourcesBody):
        try:
            return engine.delete_sources(bucket, body.filenames)
        except Exception as exc:
            return _map_exception(exc)

    @router.get("/ls")
    def ls_entries(
        bucket: str,
        path: str = "",
        source_ids: list[int] | None = Query(default=None),
        filter_sources: bool = Query(default=False),
    ):
        try:
            return engine.ls(bucket, path, source_ids=_resolve_source_ids(source_ids, filter_sources))
        except Exception as exc:
            return _map_exception(exc)

    @router.post("/grep")
    def grep_blocks(bucket: str, body: GrepBody):
        try:
            return engine.grep(
                bucket,
                body.query,
                scope=body.scope,
                max_results=body.max_results,
                source_ids=body.source_ids,
            )
        except Exception as exc:
            return _map_exception(exc)

    @router.get("/read")
    def read_block(
        bucket: str,
        key: str,
        source_ids: list[int] | None = Query(default=None),
        filter_sources: bool = Query(default=False),
    ):
        try:
            return engine.read(bucket, key, source_ids=_resolve_source_ids(source_ids, filter_sources))
        except Exception as exc:
            return _map_exception(exc)

    @router.post("/read-blocks")
    def read_blocks(bucket: str, body: ReadBlocksBody):
        try:
            return {"blocks": engine.read_blocks(bucket, body.keys, source_ids=body.source_ids)}
        except Exception as exc:
            return _map_exception(exc)

    @router.post("/search")
    def search_vectors(bucket: str, body: SearchBody):
        try:
            return {
                "results": engine.search(
                    bucket,
                    body.query_vector,
                    top_k=body.top_k,
                    source_ids=body.source_ids,
                )
            }
        except Exception as exc:
            return _map_exception(exc)

    @router.get("/documents")
    def list_documents(
        bucket: str,
        source_ids: list[int] | None = Query(default=None),
        filter_sources: bool = Query(default=False),
    ):
        try:
            return {"documents": engine.list_documents(bucket, source_ids=_resolve_source_ids(source_ids, filter_sources))}
        except Exception as exc:
            return _map_exception(exc)

    @router.get("/documents/full")
    def full_document(
        bucket: str,
        key: str,
        source_ids: list[int] | None = Query(default=None),
        filter_sources: bool = Query(default=False),
    ):
        try:
            return engine.full_document(bucket, key, source_ids=_resolve_source_ids(source_ids, filter_sources))
        except Exception as exc:
            return _map_exception(exc)

    return router
