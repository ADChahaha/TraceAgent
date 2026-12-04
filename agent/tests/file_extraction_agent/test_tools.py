"""按需异步工具（ls / grep / read / search_embedding）与错误/取消契约测试。"""

from __future__ import annotations

import asyncio
import inspect
import re

import pytest
from traceagent_shared.knowledge_store import InvalidKnowledgePathError, KnowledgeBaseNotFoundError

from service.file_extraction_agent.core.contracts import KnowledgeContext
from service.file_extraction_agent.core.messages import build_qa_messages
from service.file_extraction_agent.core.tools import build_tools, run_async_tool


class _RecordingAsyncKnowledgeStore:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.blocks = {
            "documents/0001-contract/0001-section/0001-block.md": "Payment due in 30 days.",
        }

    async def get_manifest(self, bucket: str):
        return {"version": 1, "embedding_model": "fake-m", "embedding_backend": "openvino", "dimension": 2}

    async def ls(self, bucket: str, path: str = "", *, source_ids=None):
        self.calls.append(("ls", bucket, path))
        return {
            "ok": True,
            "path": path or "documents",
            "entries": [{"name": "0001-contract", "path": "documents/0001-contract", "kind": "dir", "order": 1}],
            "text": "0001-contract/",
        }

    async def grep(self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids=None):
        self.calls.append(("grep", bucket, query, scope, max_results))
        return {
            "ok": True,
            "query": query,
            "scope": scope,
            "output": "documents/0001-contract/0001-section/0001-block.md:1:Payment due in 30 days.",
        }

    async def read(self, bucket: str, key: str, *, source_ids=None):
        self.calls.append(("read", bucket, key))
        if ".." in key or not key.startswith("documents/"):
            raise InvalidKnowledgePathError(f"invalid key: {key}")
        if key not in self.blocks:
            raise KnowledgeBaseNotFoundError(f"missing: {key}", code="BlockNotFound")
        return {"key": key, "text": self.blocks[key]}

    async def search_vectors(self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids=None):
        self.calls.append(("search", bucket, list(query_vector), top_k))
        return {
            "results": [
                {
                    "score": 0.99,
                    "document": "0001-contract",
                    "chunk_id": "0001-contract#c1",
                    "text": "Payment due in 30 days.",
                    "token_range": [0, 5],
                    "covered_files": ["documents/0001-contract/0001-section/0001-block.md"],
                }
            ]
        }


def _ctx(dimension: int = 2) -> KnowledgeContext:
    return KnowledgeContext(bucket="res_example", model_id="fake-m", dimension=dimension)


def test_build_tools_exposes_qa_navigation_tools_only():
    tools = build_tools(_ctx(), _RecordingAsyncKnowledgeStore())
    tool_names = [getattr(tool, "name", getattr(tool, "__name__", "")) for tool in tools]
    assert tool_names == ["ls", "grep", "read", "search_embedding"]
    assert all(inspect.iscoroutinefunction(tool.coroutine) for tool in tools)


def test_embedding_tool_does_not_advertise_unused_scope():
    search = next(tool for tool in build_tools(_ctx(), _RecordingAsyncKnowledgeStore()) if tool.name == "search_embedding")
    assert set(search.args) == {"query", "top_k"}


async def test_ls_grep_read_call_knowledge_store_without_subprocesses():
    store = _RecordingAsyncKnowledgeStore()
    async def forbidden_encoder(**kwargs):
        raise AssertionError("ls/grep/read must not launch query encoder worker")

    tools = {t.name: t for t in build_tools(_ctx(), store, query_encoder=forbidden_encoder)}
    ls_res = await tools["ls"].ainvoke({"path": ""})
    grep_res = await tools["grep"].ainvoke({"query": "30 days", "scope": "", "max_results": 5})
    read_res = await tools["read"].ainvoke({"path": "documents/0001-contract/0001-section/0001-block.md"})

    assert ls_res["ok"] is True and ls_res["text"] == "0001-contract/"
    assert grep_res["ok"] is True and "30 days" in grep_res["output"]
    assert read_res == {
        "ok": True,
        "path": "documents/0001-contract/0001-section/0001-block.md",
        "text": "Payment due in 30 days.",
    }
    assert [c[0] for c in store.calls] == ["ls", "grep", "read"]


async def test_read_rejects_missing_or_empty_path():
    store = _RecordingAsyncKnowledgeStore()
    read_tool = next(t for t in build_tools(_ctx(), store) if t.name == "read")

    empty_res = await read_tool.ainvoke({"path": ""})
    missing_res = await read_tool.ainvoke({"path": "documents/missing.md"})
    escape_res = await read_tool.ainvoke({"path": "../secret.md"})
    assert empty_res["ok"] is False and empty_res["errors"][0]["code"] == "BAD_PATH"
    assert missing_res["ok"] is False and missing_res["errors"][0]["code"] == "BAD_PATH"
    assert escape_res["ok"] is False and escape_res["errors"][0]["code"] == "BAD_PATH"


async def test_search_embedding_encodes_short_query_and_searches_remote_vectors():
    store = _RecordingAsyncKnowledgeStore()
    encoder_calls = []

    async def fake_encoder(*, model_id: str, query: str):
        encoder_calls.append((model_id, query))
        return {"ok": True, "vector": [1.0, 0.0]}

    search = next(t for t in build_tools(_ctx(dimension=2), store, query_encoder=fake_encoder) if t.name == "search_embedding")
    empty = await search.ainvoke({"query": "   ", "top_k": 3})
    assert empty["ok"] is False and empty["errors"][0]["code"] == "BAD_QUERY"
    assert encoder_calls == []

    result = await search.ainvoke({"query": "payment", "top_k": 4})
    assert encoder_calls == [("fake-m", "payment")]
    assert store.calls == [("search", "res_example", [1.0, 0.0], 4)]
    assert result["ok"] is True
    assert result["results"][0]["covered_files"] == ["documents/0001-contract/0001-section/0001-block.md"]


async def test_search_embedding_skips_encoder_when_kb_has_no_vectors():
    store = _RecordingAsyncKnowledgeStore()

    async def forbidden(**kwargs):
        raise AssertionError("empty vector index should not start worker")

    search = next(t for t in build_tools(_ctx(dimension=0), store, query_encoder=forbidden) if t.name == "search_embedding")
    res = await search.ainvoke({"query": "anything", "top_k": 3})
    assert res == {"ok": True, "query": "anything", "results": []}


async def test_model_path_examples_can_be_read_from_knowledge_store():
    store = _RecordingAsyncKnowledgeStore()
    read_tool = next(t for t in build_tools(_ctx(), store) if t.name == "read")
    prompt = build_qa_messages([])[0].content
    links = re.findall(r"\]\(([^)]+\.md)\)", prompt)
    assert links
    for path in links:
        assert (await read_tool.ainvoke({"path": path}))["ok"] is True
    for tool in build_tools(_ctx(), store):
        if tool.name in {"ls", "read"}:
            assert "absolute" not in tool.description.lower()


async def test_run_async_tool_normalizes_errors_and_propagates_cancellation():
    assert await run_async_tool(lambda: asyncio.sleep(0, result={"ok": True})) == {"ok": True}

    async def fail_val():
        raise ValueError("bad key")

    res = await run_async_tool(fail_val)
    assert res == {"ok": False, "errors": [{"code": "BAD_PATH", "message": "bad key"}]}

    async def cancel_coro():
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await run_async_tool(cancel_coro)
