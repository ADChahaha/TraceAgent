"""document_service gRPC 路由层：只依赖抽象协议与注入的存储工厂。"""

from __future__ import annotations

import asyncio

import grpc
from agent_proto import agent_pb2 as pb
from agent_proto import agent_pb2_grpc
from document_service.document_resources import prepare_session_resources
from document_service.document_resources.protocols import KnowledgeStoreFactory, ObjectStoreFactory
from document_service.document_resources.schemas import UploadedFile


async def create_document_resource(
    request,
    context,
    *,
    store_factory: ObjectStoreFactory,
    knowledge_store_factory: KnowledgeStoreFactory,
):
    try:
        files = [UploadedFile(filename=file.filename, content=bytes(file.content)) for file in request.files]
        remove_raw = [{"type": ref.type, "location": ref.location} for ref in request.remove_raw]
        def _run_prepare():
            kb_store = knowledge_store_factory()
            try:
                return prepare_session_resources(
                    request.session_id,
                    files,
                    remove_raw,
                    store=store_factory(),
                    knowledge_store=kb_store,
                )
            finally:
                close = getattr(kb_store, "close", None)
                if callable(close):
                    close()

        refs = await asyncio.to_thread(_run_prepare)
        return pb.PrepareResourcesResponse(
            resource_path=[pb.ResourceRef(type=ref.type, location=ref.location) for ref in refs],
        )
    except ValueError as exc:
        await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
    except Exception as exc:
        await context.abort(grpc.StatusCode.INTERNAL, f"document resource preparation failed: {exc}")


class DocumentResourceService(agent_pb2_grpc.DocumentResourceServiceServicer):
    """独立 document service 的 gRPC 实现，由装配根注入对象存储与知识库工厂。"""

    def __init__(
        self,
        *,
        store_factory: ObjectStoreFactory,
        knowledge_store_factory: KnowledgeStoreFactory,
    ):
        self._store_factory = store_factory
        self._knowledge_store_factory = knowledge_store_factory

    async def PrepareResources(self, request, context):
        return await create_document_resource(
            request,
            context,
            store_factory=self._store_factory,
            knowledge_store_factory=self._knowledge_store_factory,
        )
