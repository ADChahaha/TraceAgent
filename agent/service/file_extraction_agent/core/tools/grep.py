"""`grep` tool: 经 AsyncKnowledgeStore 在块正文内执行不区分大小写精确字面检索。"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from service.file_extraction_agent.core.contracts import JsonObject, KnowledgeReader
from service.file_extraction_agent.core.tools.base import run_async_tool


def build_grep(knowledge_store: KnowledgeReader, bucket: str) -> BaseTool:
    @tool
    async def grep(query: str, scope: str = "", max_results: int = 20) -> JsonObject:
        """Full-text search across readable blocks.

        Use for targeted lookups: dates, names, amounts, specific terms.
        Results are candidates only — NOT final evidence. Always read a
        candidate before citing it in your answer.
        scope: optional key prefix path to limit search to a section.
        max_results: default 20, max 50.
        """

        if not isinstance(query, str) or not query.strip():
            return {"ok": False, "errors": [{"code": "BAD_QUERY", "message": "query is required"}]}
        return await run_async_tool(
            lambda: knowledge_store.grep(bucket, query, scope=scope, max_results=max_results)
        )

    return grep


__all__ = ["build_grep"]
