"""异步测试辅助：事件序列替身、空知识库替身与 protobuf 线级流包装。"""

import asyncio

from service.file_extraction_agent.core.contracts import KnowledgeContext
from traceagent_shared.object_store import parse_resource_path


class _StubAsyncKnowledgeStore:
    async def get_manifest(self, bucket): return {"version": 1, "embedding_model": "m", "embedding_backend": "openvino", "dimension": 3}
    async def ls(self, bucket, path="", *, source_ids=None): return {"ok": True, "path": path or "documents", "entries": [], "text": ""}
    async def grep(self, bucket, query, *, scope="", max_results=20, source_ids=None): return {"ok": True, "query": query, "scope": scope, "output": ""}
    async def read(self, bucket, key, *, source_ids=None): return {"key": key, "text": ""}
    async def search_vectors(self, bucket, query_vector, *, top_k=5, source_ids=None): return {"results": []}


async def async_items(items):
    for item in items:
        yield item


async def wait_event(event, timeout=None):
    try:
        await asyncio.wait_for(event.wait(), timeout)
        return True
    except TimeoutError:
        return False


def _to_context(source) -> KnowledgeContext:
    if isinstance(source, KnowledgeContext):
        return source
    if isinstance(source, list) and source:
        loc = getattr(source[0], "location", None) or (source[0].get("location") if isinstance(source[0], dict) else None)
        if loc:
            bucket, _ = parse_resource_path(loc)
            return KnowledgeContext(bucket=bucket, model_id="m", dimension=3)
    return KnowledgeContext(bucket="res_test", model_id="m", dimension=3)


async def wire_stream(workspace=None, qa_model=None, messages=(), run_options=None, *, knowledge_store=None):
    """测试组合：service 执行事件 -> 生产 protobuf 编码器，保留线级回归断言。"""
    from contextlib import aclosing
    from service.file_extraction_agent.application import stream_execution
    from routes.file_extraction_agent import encode_completion_stream

    ctx = _to_context(workspace)
    store = knowledge_store if knowledge_store is not None else _StubAsyncKnowledgeStore()
    async with aclosing(
        encode_completion_stream(stream_execution(ctx, qa_model, list(messages), run_options, knowledge_store=store))
    ) as events:
        async for event in events:
            yield event
