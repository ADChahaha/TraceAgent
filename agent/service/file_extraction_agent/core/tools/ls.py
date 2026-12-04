"""`ls` tool: 经 AsyncKnowledgeStore 按需列举单层目录与 .md 块节点。"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from service.file_extraction_agent.core.contracts import JsonObject, KnowledgeReader
from service.file_extraction_agent.core.tools.base import run_async_tool


def build_ls(knowledge_store: KnowledgeReader, bucket: str) -> BaseTool:
    @tool
    async def ls(path: str = "") -> JsonObject:
        """List one level of the document workspace at a directory path.

        Use this to see document structure. Leave path empty for the root,
        或原样传入上次 ls 返回的目录 key（例如 documents/001-contract）。
        Directory names show a trailing slash in ls output.
        ls returns only direct child directories and .md block files; it does
        NOT recursively expand descendants and does NOT return file text.
        To get content, call read on a child file path.
        Start every investigation here to understand document layout before reading.
        """

        return await run_async_tool(lambda: knowledge_store.ls(bucket, path))

    return ls


__all__ = ["build_ls"]
