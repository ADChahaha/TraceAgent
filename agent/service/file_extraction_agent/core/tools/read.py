"""`read` tool: 经 AsyncKnowledgeStore 按需读取单个 `.md` 块原文。"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from service.file_extraction_agent.core.contracts import JsonObject, KnowledgeReader
from service.file_extraction_agent.core.tools.base import run_async_tool


def _locator_error(path: str) -> JsonObject | None:
    if not isinstance(path, str) or not path.strip():
        return {
            "ok": False,
            "errors": [
                {
                    "code": "BAD_PATH",
                    "message": "请原样使用 ls 返回的 .md 对象 key，例如 documents/001-contract/001-section/001-block.md",
                }
            ],
        }
    return None


def build_read(knowledge_store: KnowledgeReader, bucket: str) -> BaseTool:
    @tool
    async def read(path: str) -> JsonObject:
        """Read one .md block file.

        path 必须原样使用 ls 返回的 .md 对象 key（例如 documents/001-contract/001-section/001-block.md），
        不传本机路径或 s3:// URL。返回文件的 Markdown 内容。
        Paragraphs return plain text; lists return markdown bullets; tables
        return a markdown table. After reading, narrate what the block contains
        with actual values — then move on or cite it in your answer with a link.
        """

        err = _locator_error(path)
        if err is not None:
            return err

        async def execute() -> JsonObject:
            res = await knowledge_store.read(bucket, path)
            return {"ok": True, "path": res.get("key", path), "text": res.get("text", "")}

        return await run_async_tool(execute)

    return read


__all__ = ["build_read", "_locator_error"]
