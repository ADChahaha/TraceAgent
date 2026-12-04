"""根据 KnowledgeContext 与 AsyncKnowledgeStore 绑定四个按需文档问答工具。"""

from __future__ import annotations

from langchain_core.tools import BaseTool

from service.file_extraction_agent.core.contracts import KnowledgeContext, KnowledgeReader
from service.file_extraction_agent.core.tools.base import run_async_tool
from service.file_extraction_agent.core.tools.embedding import build_search_embedding
from service.file_extraction_agent.core.tools.grep import build_grep
from service.file_extraction_agent.core.tools.ls import build_ls
from service.file_extraction_agent.core.tools.read import _locator_error, build_read
from service.file_extraction_agent.core.tools.worker_client import encode_query


def build_tools(
    context: KnowledgeContext,
    knowledge_store: KnowledgeReader,
    *,
    query_encoder=encode_query,
) -> list[BaseTool]:
    """为单轮问答绑定 ls / grep / read / search_embedding 四个异步按需工具。"""
    return [
        build_ls(knowledge_store, context.bucket),
        build_grep(knowledge_store, context.bucket),
        build_read(knowledge_store, context.bucket),
        build_search_embedding(knowledge_store, context, query_encoder=query_encoder),
    ]


__all__ = [
    "build_tools",
    "encode_query",
    "run_async_tool",
    "_locator_error",
]
