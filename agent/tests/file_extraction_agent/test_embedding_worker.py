"""轻量查询编码 worker：只接收 model_id 与短文本 query，输出 1 条归一化向量。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from document_service.document_resources.model import DEFAULT_EMBEDDING_MODEL
from service.file_extraction_agent.core.tools import worker

AGENT_ROOT = Path(__file__).resolve().parents[2]


class _FakeEmbedder:
    def __init__(self, model_id: str):
        self.model_id = model_id

    def encode(self, texts):
        assert texts == ["付款期限"]
        return np.asarray([[3.0, 4.0]], dtype=np.float32)


def test_handle_rejects_unknown_operation():
    response = worker.handle({"operation": "nope", "args": {}})
    assert response["ok"] is False
    assert "unknown operation" in response["errors"][0]["message"]


def test_encode_query_returns_unit_vector(monkeypatch):
    monkeypatch.setattr(worker, "_embedder_class", lambda: _FakeEmbedder)
    response = worker.handle({"operation": "encode_query", "args": {"model_id": "m", "query": "付款期限"}})
    assert response["ok"] is True
    assert np.allclose(response["vector"], [0.6, 0.8])


def test_encode_query_rejects_missing_model_or_empty_query():
    assert worker.handle({"operation": "encode_query", "args": {"model_id": "", "query": "q"}})["ok"] is False
    assert worker.handle({"operation": "encode_query", "args": {"model_id": "m", "query": "  "}})["ok"] is False


def test_worker_subprocess_entry_with_real_model(monkeypatch):
    from huggingface_hub import snapshot_download

    try:
        snapshot_download(DEFAULT_EMBEDDING_MODEL, local_files_only=True)
    except Exception:
        pytest.skip("embedding model is not cached locally")

    request = {"operation": "encode_query", "args": {"model_id": DEFAULT_EMBEDDING_MODEL, "query": "付款期限"}}
    env = {**os.environ, "HF_HUB_OFFLINE": "1"}
    result = subprocess.run(
        [sys.executable, "-m", "service.file_extraction_agent.core.tools.worker"],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=AGENT_ROOT,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    assert response["ok"] is True
    assert len(response["vector"]) == 384
