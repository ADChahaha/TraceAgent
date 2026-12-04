"""工具公共处理与错误映射（不引入具体存储实现，遵守 DIP）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from service.file_extraction_agent.core.contracts import JsonObject


async def run_async_tool(execute: Callable[[], Awaitable[JsonObject]]) -> JsonObject:
    """执行异步知识库查询；将普通异常转为结构化失败对象，取消异常原样传播。"""
    try:
        return await execute()
    except ValueError as exc:
        return {"ok": False, "errors": [{"code": "BAD_PATH", "message": str(exc)}]}
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code in {"KBNotFound", "BlockNotFound", "DocumentNotFound"}:
            return {"ok": False, "errors": [{"code": "BAD_PATH", "message": str(exc)}]}
        return {"ok": False, "errors": [{"message": str(exc)}]}


__all__ = ["run_async_tool"]
