"""`search_embedding` tool: 轻量 OpenVINO 子进程编码 query -> 远端向量检索 top-k。"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from service.file_extraction_agent.core.contracts import JsonObject, KnowledgeContext, KnowledgeReader
from service.file_extraction_agent.core.tools.base import run_async_tool
from service.file_extraction_agent.core.tools.worker_client import encode_query


def build_search_embedding(
    knowledge_store: KnowledgeReader,
    context: KnowledgeContext,
    *,
    query_encoder=encode_query,
) -> BaseTool:
    @tool
    async def search_embedding(query: str, top_k: int = 5) -> JsonObject:
        """Semantic search across chunks using embeddings.

        Returns up to top_k text chunks that are semantically (not just
        lexically) related to query. Use when grep returns nothing useful or
        when the answer's wording differs from the document's wording.
        Chunks are fixed windows that may span multiple .md block files — each
        result carries a `document` (source doc name) and `covered_files` (the
        .md block paths the chunk spans), so you can read them to verify and
        cite. Each result also includes the chunk `text` directly.
        Results are candidates only, NOT final evidence. Always read a covered
        file before citing it in your answer.
        """

        if not isinstance(query, str) or not query.strip():
            return {"ok": False, "errors": [{"code": "BAD_QUERY", "message": "query is required"}]}
        if context.dimension <= 0:
            return {"ok": True, "query": query, "results": []}

        async def execute() -> JsonObject:
            encoded = await query_encoder(model_id=context.model_id, query=query)
            if encoded.get("ok") is not True:
                return encoded
            vector = encoded.get("vector")
            if not isinstance(vector, list) or not vector:
                return {"ok": False, "errors": [{"message": "query encoder returned empty vector"}]}
            res = await knowledge_store.search_vectors(context.bucket, vector, top_k=top_k)
            return {"ok": True, "query": query, "results": list(res.get("results") or [])}

        return await run_async_tool(execute)

    return search_embedding


__all__ = ["build_search_embedding"]
