"""在线知识库作为生成端与问答工具之间的唯一业务交接，拒绝损坏或越界资源。"""

import ast
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from langchain_core.messages import AIMessage
import pytest
from traceagent_shared.knowledge_store import build_async_knowledge_store

from service.file_extraction_agent.application import resolve_knowledge_context
from service.file_extraction_agent.core.contracts import KnowledgeContext
from service.file_extraction_agent.core.executor import _execute_tools_parallel
from service.file_extraction_agent.core.graph import build_qa_graph
from service.file_extraction_agent.core.messages import build_qa_messages
from service.file_extraction_agent.core.model import ConfiguredChatModel
from service.file_extraction_agent.core.model_invocation import _invoke_model_message
from service.file_extraction_agent.core.tools import build_tools
from service.file_extraction_agent.schemas import DocumentQaMessage, RunOptions


def test_qa_package_does_not_import_resource_builder():
    root = Path(__file__).resolve().parents[2] / "service" / "file_extraction_agent"
    dependencies = []
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            dependencies.extend(
                (str(path.relative_to(root)), name)
                for name in names
                if name.startswith("document_service.document_resources")
            )
    assert dependencies == []


async def test_graph_keeps_retry_state_with_options_bound_outside():
    provider = Mock(spec=["bind_tools", "ainvoke"])
    provider.bind_tools.return_value = provider
    provider.ainvoke = AsyncMock()
    provider.ainvoke.return_value = AIMessage(content="回答", response_metadata={"finish_reason": "stop"})
    model = ConfiguredChatModel(provider, use_stream=False)
    graph = build_qa_graph(
        model,
        [],
        run_options=RunOptions(tool_execution_timeout=0.1),
        invoke_model=_invoke_model_message,
        execute_tools=_execute_tools_parallel,
    )
    messages = build_qa_messages([DocumentQaMessage(role="user", content="问题")])
    result = await graph.ainvoke({"messages": messages})
    assert set(result) == {"messages", "model_attempt", "model_failure", "retry_delay_seconds"}
    assert result["model_attempt"] == 0 and result["model_failure"] is None
    assert [message.content for message in result["messages"]][-2:] == ["问题", "回答"]


async def test_tools_read_prepared_knowledge_base_without_builder(resource_path, monkeypatch):
    from document_service import document_resources

    def forbidden(*args, **kwargs):
        raise AssertionError("问答工具不能调用资源生成端")

    monkeypatch.setattr(document_resources, "publish_resources", forbidden)
    monkeypatch.setattr(document_resources, "prepare_session_resources", forbidden)

    async_kb = build_async_knowledge_store()
    try:
        context = await resolve_knowledge_context(resource_path, knowledge_store=async_kb)
        tools = {t.name: t for t in build_tools(context, async_kb)}
        listing = await tools["ls"].ainvoke({"path": ""})
        assert listing["ok"] is True
        assert [entry["name"] for entry in listing["entries"]] == ["001-contract-合同"]
        doc_dir = listing["entries"][0]["path"]
        sub = await tools["ls"].ainvoke({"path": doc_dir})
        section_dir = sub["entries"][0]["path"]
        blocks = await tools["ls"].ainvoke({"path": section_dir})
        md_key = blocks["entries"][0]["path"]
        read_res = await tools["read"].ainvoke({"path": md_key})
        assert "terminate" in read_res["text"]
        assert not (await tools["read"].ainvoke({"path": "manifest.json"}))["ok"]
    finally:
        await async_kb.aclose()


@pytest.mark.parametrize("damage", ["missing_kb", "bad_version", "bad_backend"])
async def test_tool_preflight_rejects_damaged_resource(damage):
    class _DamagedStore:
        async def get_manifest(self, bucket):
            if damage == "missing_kb":
                return None
            if damage == "bad_version":
                return {"version": -1, "embedding_model": "m", "embedding_backend": "openvino", "dimension": 2}
            return {"version": 1, "embedding_model": "m", "embedding_backend": "invalid", "dimension": 2}

    from service.file_extraction_agent.schemas import ResourceRef

    refs = [
        ResourceRef(type="documents", location="s3://res_broken/documents?rev=1"),
        ResourceRef(type="index", location="s3://res_broken/index?rev=1"),
    ]
    with pytest.raises(ValueError):
        await resolve_knowledge_context(refs, knowledge_store=_DamagedStore())
