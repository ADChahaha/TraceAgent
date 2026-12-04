"""worker_client 轻量查询编码子进程：取消/超时 kill、失败映射、真实模型编码。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np
import pytest

from service.file_extraction_agent.core.tools import worker_client


def _write_slow_worker(tmp_path: Path) -> tuple[Path, Path]:
    pid_file = tmp_path / "pid.txt"
    script = tmp_path / "slow_worker.py"
    script.write_text(
        "import os, sys, time\n"
        "sys.stdin.buffer.read()\n"
        "open(os.environ['WORKER_PID_FILE'], 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    return script, pid_file


async def _wait_for_file(path: Path) -> int:
    for _ in range(250):
        if path.exists():
            return int(path.read_text())
        await asyncio.sleep(0.02)
    raise AssertionError(f"{path} was not created")


async def test_encode_query_cancellation_kills_worker(tmp_path, monkeypatch):
    script, pid_file = _write_slow_worker(tmp_path)
    monkeypatch.setenv("WORKER_PID_FILE", str(pid_file))
    monkeypatch.setattr(worker_client, "_worker_command", lambda: [sys.executable, str(script)])

    task = asyncio.create_task(worker_client.encode_query(model_id="m", query="付款期限"))
    pid = await _wait_for_file(pid_file)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    import psutil

    for _ in range(100):
        if not psutil.pid_exists(pid):
            break
        await asyncio.sleep(0.02)
    assert not psutil.pid_exists(pid), "worker process was not killed"


async def test_run_operation_failure_returns_error(tmp_path, monkeypatch):
    script = tmp_path / "fail_worker.py"
    script.write_text(
        "import sys\nsys.stdin.buffer.read()\nsys.stderr.write('boom')\nsys.exit(3)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(worker_client, "_worker_command", lambda: [sys.executable, str(script)])

    result = await worker_client.encode_query(model_id="m", query="付款期限")

    assert result["ok"] is False
    assert "boom" in result["errors"][0]["message"]


async def test_search_embedding_tool_cancellation_kills_worker_and_skips_http(tmp_path, monkeypatch):
    """search_embedding 执行编码期间取消，必须立即强杀子进程且不发起向量检索 HTTP。"""
    from service.file_extraction_agent.core.contracts import KnowledgeContext
    from service.file_extraction_agent.core.tools import build_tools

    script, pid_file = _write_slow_worker(tmp_path)
    monkeypatch.setenv("WORKER_PID_FILE", str(pid_file))
    monkeypatch.setattr(worker_client, "_worker_command", lambda: [sys.executable, str(script)])

    http_called = []

    class _RecordingStore:
        async def get_manifest(self, bucket): return {}
        async def ls(self, *args, **kwargs): return {}
        async def grep(self, *args, **kwargs): return {}
        async def read(self, *args, **kwargs): return {}
        async def search_vectors(self, *args, **kwargs):
            http_called.append(True)
            return {"results": []}

    search = next(
        t
        for t in build_tools(KnowledgeContext(bucket="res_x", model_id="m", dimension=2), _RecordingStore())
        if t.name == "search_embedding"
    )
    task = asyncio.create_task(search.ainvoke({"query": "付款期限", "top_k": 3}))
    pid = await _wait_for_file(pid_file)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    import psutil

    for _ in range(100):
        if not psutil.pid_exists(pid):
            break
        await asyncio.sleep(0.02)
    assert not psutil.pid_exists(pid)
    assert http_called == []


async def test_real_worker_encode_query_returns_normalized_vector(monkeypatch):
    pytest.importorskip("openvino")
    from huggingface_hub import snapshot_download
    from document_service.document_resources.model import DEFAULT_EMBEDDING_MODEL

    try:
        snapshot_download(DEFAULT_EMBEDDING_MODEL, local_files_only=True)
    except Exception:
        pytest.skip("embedding model is not cached locally")

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    result = await worker_client.encode_query(model_id=DEFAULT_EMBEDDING_MODEL, query="付款期限")

    assert result["ok"] is True
    vec = np.asarray(result["vector"], dtype=np.float32)
    assert vec.shape == (384,)
    assert abs(float(np.linalg.norm(vec)) - 1.0) < 1e-4
