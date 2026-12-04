"""普通 Python 请求 -> 业务入口预检在线知识库 -> 类型化事件；不依赖 RPC。"""

import importlib
from contextlib import aclosing

import pytest

from service.file_extraction_agent.core.contracts import KnowledgeContext, MessageDelta
from service.file_extraction_agent.schemas import DocumentQaMessage, ResourceRef


@pytest.mark.asyncio
async def test_application_prepares_before_emitting_and_closes(monkeypatch):
    app = importlib.import_module("service.file_extraction_agent.application")
    calls = []
    stub_store = object()

    async def fake_resolve(refs, *, knowledge_store):
        calls.append((refs, knowledge_store))
        return KnowledgeContext(bucket="res_test", model_id="m", dimension=2)

    async def outputs(**kwargs):
        assert kwargs["context"] == KnowledgeContext(bucket="res_test", model_id="m", dimension=2)
        assert kwargs["knowledge_store"] is stub_store
        try:
            yield MessageDelta("m", "回答")
        finally:
            calls.append("closed")

    monkeypatch.setattr(app, "resolve_knowledge_context", fake_resolve)
    monkeypatch.setattr(app, "build_qa_model", lambda config: object())
    monkeypatch.setattr(app, "run_qa_stream", outputs)
    refs = [ResourceRef(type="documents", location="s3://test/documents?rev=1")]
    async with aclosing(
        app.stream_completion(
            completion_id="cmp_test",
            resource_refs=refs,
            messages=[DocumentQaMessage(role="user", content="问题")],
            knowledge_store=stub_store,
        )
    ) as events:
        first = await anext(events)
        assert calls == [(refs, stub_store)]
        assert first.type == "completion.created"
        assert not hasattr(first, "DESCRIPTOR")
        await anext(events)
        assert (await anext(events)).delta == "回答"
    assert calls[-1] == "closed"


@pytest.mark.asyncio
@pytest.mark.parametrize("completion_id,messages", [("../bad", [DocumentQaMessage(role="user", content="问题")]), ("valid", [])])
async def test_invalid_request_never_prepares(monkeypatch, completion_id, messages):
    app = importlib.import_module("service.file_extraction_agent.application")

    async def fail_resolve(*args, **kwargs):
        pytest.fail("无效输入不能触发资源预检")

    monkeypatch.setattr(app, "resolve_knowledge_context", fail_resolve)
    with pytest.raises(ValueError):
        await anext(app.stream_completion(completion_id=completion_id, resource_refs=[], messages=messages))


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), object()])
async def test_service_rejects_invalid_json_without_transport(monkeypatch, invalid):
    from langchain_core.messages import ToolMessage

    app = importlib.import_module("service.file_extraction_agent.application")
    closed = []

    async def outputs(**kwargs):
        try:
            yield ToolMessage(
                content="结果",
                artifact={"nested": [invalid]},
                tool_call_id="call",
                name="read",
                additional_kwargs={"tool_args": {}},
            )
        finally:
            closed.append(True)

    monkeypatch.setattr(app, "run_qa_stream", outputs)
    events = [
        event
        async for event in app.stream_execution(
            KnowledgeContext(bucket="res_test", model_id="m"), object(), [], knowledge_store=object()
        )
    ]
    assert [event.type for event in events] == ["completion.created", "source_indexed", "completion.failed"]
    assert [event.seq for event in events] == [1, 2, 3]
    assert closed == [True]
