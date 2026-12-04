"""父进程侧轻量编码子进程客户端：下发短 query -> 等待向量结果 -> finally 强杀。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

WORKER_MODULE = "service.file_extraction_agent.core.tools.worker"
WORKER_TIMEOUT_SECONDS = 120.0
AGENT_ROOT = Path(__file__).resolve().parents[4]


def _worker_command() -> list[str]:
    return [sys.executable, "-m", WORKER_MODULE]


def _kill(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass


async def run_operation(*, operation: str, args: dict[str, Any]) -> dict[str, Any]:
    """启动一次性轻量编码子进程执行 operation；取消、超时或结束均在 finally kill。"""
    request: dict[str, Any] = {"operation": operation, "args": args}
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(AGENT_ROOT), env.get("PYTHONPATH", "")) if part
    )
    process = await asyncio.create_subprocess_exec(
        *_worker_command(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(AGENT_ROOT),
        env=env,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(json.dumps(request, ensure_ascii=False).encode("utf-8")),
            timeout=WORKER_TIMEOUT_SECONDS,
        )
        if process.returncode != 0 and not stdout:
            return _error(f"tool worker failed: {stderr.decode('utf-8', 'replace')[:500]}")
        try:
            response = json.loads(stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error(f"invalid tool worker response: {exc}")
        if not isinstance(response, dict):
            return _error("invalid tool worker response")
        return response
    except asyncio.TimeoutError:
        return _error("tool worker timed out")
    finally:
        _kill(process)


async def encode_query(*, model_id: str, query: str) -> dict[str, Any]:
    """在一次性子进程中编码单条 query，返回归一化向量或错误结构。"""
    return await run_operation(operation="encode_query", args={"model_id": model_id, "query": query})


def _error(message: str) -> dict[str, Any]:
    return {"ok": False, "errors": [{"message": message}]}


__all__ = ["encode_query", "run_operation"]
