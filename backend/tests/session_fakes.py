"""SessionManager / SessionRegistry 测试共用的内存替身与异步辅助函数。"""

from __future__ import annotations

import asyncio
import copy
import re

from traceagent_shared.knowledge_store import (
    InvalidKnowledgePathError,
    KnowledgeBaseNotFoundError,
)
from traceagent_shared.object_store import parse_resource_path

from backend.core.config import BackendSettings
from backend.core.db import ThreadLocalDatabase, initialize_database
from backend.services.session_registry import SessionRegistry


def _natural_sort_key(key: str) -> list[int | str]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", key)]


class FakeCall:
    def __init__(self):
        self.events = asyncio.Queue()
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        self.events.put_nowait(None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.events.get()
        if event is None:
            raise StopAsyncIteration
        return event


class FakeStore:
    """内存对象存储替身，镜像 raw/<filename> 的持久与读取。"""

    def __init__(self):
        self.objects = {}

    def create_bucket(self, bucket):
        self.objects.setdefault(bucket, {})

    def put_object(self, bucket, key, data, content_type=None):
        self.objects.setdefault(bucket, {})[key] = bytes(data)

    def get_object(self, bucket, key):
        return self.objects.get(bucket, {}).get(key)

    def head_object(self, bucket, key):
        data = self.objects.get(bucket, {}).get(key)
        return None if data is None else {"size": len(data)}

    def delete_object(self, bucket, key):
        self.objects.get(bucket, {}).pop(key, None)

    def list_objects(self, bucket, prefix=""):
        return sorted(key for key in self.objects.get(bucket, {}) if key.startswith(prefix))


class FakeKnowledgeStore:
    """内存异步知识库替身，模拟 notebook.sqlite 按会话桶读写与错误语义。"""

    def __init__(self):
        self.buckets: dict[str, dict[str, str]] = {}
        self.revisions: dict[str, int] = {}
        self.read_calls: list[tuple[str, list[str]]] = []

    def put_blocks(self, bucket: str, blocks: dict[str, str]) -> None:
        self.buckets.setdefault(bucket, {}).update(blocks)
        self.revisions.setdefault(bucket, 1)

    async def get_manifest(self, bucket: str):
        if bucket not in self.buckets:
            return None
        return {
            "version": 1,
            "embedding_model": "fake",
            "embedding_backend": "openvino",
            "dimension": 2,
            "revision": self.revisions.get(bucket, 1),
        }

    async def read_blocks(self, bucket: str, keys: list[str], *, source_ids=None):
        self.read_calls.append((bucket, list(keys)))
        if bucket not in self.buckets:
            raise KnowledgeBaseNotFoundError(f"missing kb: {bucket}")
        blocks = self.buckets[bucket]
        return [
            {"key": key, "text": blocks.get(key, ""), "found": key in blocks}
            for key in keys
        ]

    async def list_documents(self, bucket: str, *, source_ids=None):
        if bucket not in self.buckets:
            raise KnowledgeBaseNotFoundError(f"missing kb: {bucket}")
        blocks = self.buckets[bucket]
        return [
            {"key": key, "size": len(blocks[key].encode("utf-8"))}
            for key in sorted(blocks, key=_natural_sort_key)
        ]

    async def read_full_document(self, bucket: str, key: str, *, source_ids=None):
        parts = key.split("/")
        if len(parts) < 2 or parts[0] != "documents" or any(part in {"", ".", ".."} for part in parts):
            raise InvalidKnowledgePathError("invalid document path")
        if bucket not in self.buckets:
            raise KnowledgeBaseNotFoundError(f"missing kb: {bucket}")
        root = "/".join(parts[:2])
        blocks = self.buckets[bucket]
        matched = [
            name for name in sorted(blocks, key=_natural_sort_key)
            if name.endswith(".md") and (name == root or name.startswith(root + "/"))
        ]
        if not matched:
            raise KnowledgeBaseNotFoundError(f"document not found: {root}", code="DocumentNotFound")
        return {"key": root, "blocks": [{"key": name, "text": blocks[name]} for name in matched]}

    async def aclose(self) -> None:
        return None


class FakeAgent:
    def __init__(self, object_store=None, knowledge_store=None):
        self.calls = []
        self.requests = []
        self.created = asyncio.Queue()
        self.prepared = []
        self.object_store = object_store
        self.knowledge_store = knowledge_store

    async def prepare_resources(self, *, session_id, files, remove_raw=None):
        self.prepared.append((session_id, files, list(remove_raw or [])))
        bucket = f"res_{session_id}"
        if self.object_store is not None:
            self.object_store.create_bucket(bucket)
        removed = {ref["location"] for ref in (remove_raw or [])}
        for file in files:
            location = f"s3://{bucket}/raw/{file['filename']}"
            if location in removed:
                continue
            if self.object_store is not None:
                self.object_store.put_object(bucket, f"raw/{file['filename']}", file["content"])
        for ref in remove_raw or []:
            bucket_name, key = parse_resource_path(ref["location"])
            if self.object_store is not None and ref["type"] == "raw":
                self.object_store.delete_object(bucket_name, key)
        if self.object_store is not None:
            raw_keys = self.object_store.list_objects(bucket, "raw/")
            if not raw_keys:
                if self.knowledge_store is not None:
                    self.knowledge_store.buckets.pop(bucket, None)
                return []
        else:
            raw_keys = [f"raw/{file['filename']}" for file in files if f"s3://{bucket}/raw/{file['filename']}" not in removed]
            if not raw_keys:
                return []

        rev = 1
        if self.knowledge_store is not None:
            rev = self.knowledge_store.revisions.get(bucket, 0) + 1
            self.knowledge_store.revisions[bucket] = rev
            self.knowledge_store.buckets.setdefault(bucket, {})
        refs = [
            {"type": "documents", "location": f"s3://{bucket}/documents?rev={rev}"},
            {"type": "index", "location": f"s3://{bucket}/index?rev={rev}"},
        ]
        refs.extend({"type": "raw", "location": f"s3://{bucket}/{key}"} for key in sorted(raw_keys))
        return refs

    def chat_completion(self, **request):
        call = FakeCall()
        self.requests.append(copy.deepcopy(request))
        self.calls.append(call)
        self.created.put_nowait(call)
        return call


async def setup(tmp_path, **overrides):
    settings = BackendSettings(database_path=tmp_path / "sessions.sqlite3", **overrides)
    database = ThreadLocalDatabase(settings.database_path)
    initialize_database(database.connect())
    store = FakeStore()
    kb = FakeKnowledgeStore()
    agent = FakeAgent(object_store=store, knowledge_store=kb)
    registry = SessionRegistry(
        database=database,
        agent_client=agent,
        settings=settings,
        object_store=store,
        knowledge_store=kb,
    )
    await registry.start()
    return registry, database, agent


async def new_session_complete(registry, content, **kwargs):
    session_id = await registry.create_session()
    manager = await registry.get_or_create(session_id)
    context = await manager.create_completion(content=content, **kwargs)
    return manager, context


async def next_type(subscription, expected):
    while True:
        event = await asyncio.wait_for(subscription.receive(), 2)
        if event["type"] == expected:
            return event


async def wait_for_condition(predicate, timeout=2):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def expire_idle(manager, registry):
    manager.last_activity = asyncio.get_running_loop().time() - registry.settings.session_idle_seconds - 1


async def finish(call, manager, turn_id, text="回答"):
    context = await manager.attach()
    await call.events.put({"type": "model_message.done", "seq": 1, "message_id": "m1", "content": text})
    await call.events.put({"type": "completion.completed", "seq": 2})
    await next_type(context.subscription, "turn.completed")
    await manager.detach(context.subscription.id)
