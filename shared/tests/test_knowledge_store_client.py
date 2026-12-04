"""shared HttpKnowledgeStore / AsyncHttpKnowledgeStore 与 storage_server 端到端契约测试。"""

from __future__ import annotations

import base64
import uuid

import numpy as np
import pytest

from traceagent_shared.knowledge_store import (
    AsyncHttpKnowledgeStore,
    HttpKnowledgeStore,
    InvalidKnowledgePathError,
    KnowledgeBaseCorruptError,
    KnowledgeBaseNotFoundError,
    build_async_knowledge_store,
    build_knowledge_store,
)


def _payload(text: str = "付款期限三十天") -> dict:
    vec = np.asarray([[1.0, 0.0]], dtype="<f4")
    key = "documents/001-doc/001-p.md"
    return {
        "embedding_model": "m",
        "embedding_backend": "openvino",
        "chunk_size": 256,
        "overlap": 32,
        "dimension": 2,
        "next_doc_number": 2,
        "remove_filenames": [],
        "sources": [
            {
                "filename": "doc.pdf",
                "root_key": "documents/001-doc",
                "nodes": [
                    {"key": "documents/001-doc", "parent_key": "documents", "name": "001-doc", "kind": "dir", "sort_order": 1},
                    {"key": key, "parent_key": "documents/001-doc", "name": "001-p.md", "kind": "md", "sort_order": 1},
                ],
                "blocks": [{"key": key, "content": text}],
            }
        ],
        "chunks": [
            {
                "document": "001-doc",
                "chunk_id": "001-doc#c1",
                "text": text,
                "token_range": [0, 5],
                "covered_files": [key],
            }
        ],
        "vectors_b64": base64.b64encode(vec.tobytes()).decode("ascii"),
    }


def test_sync_and_async_knowledge_store_roundtrip_bypassing_proxy(monkeypatch, s3_store):
    # 即使注入失效代理环境变量，本地回环默认应绕过代理直连 storage。
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")

    sync_client = build_knowledge_store()
    assert isinstance(sync_client, HttpKnowledgeStore)
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    assert sync_client.get_manifest(bucket) is None

    s3_store.create_bucket(bucket)
    s3_store.put_object(bucket, "raw/doc.pdf", b"%PDF-1.4")

    manifest = sync_client.upsert(bucket, _payload())
    assert manifest["revision"] == 1
    # S3_BUCKET_PREFIX 使知识库与 raw 对象落在同一物理目录
    assert "raw/doc.pdf" in s3_store.list_objects(bucket, "raw/")

    ls_res = sync_client.ls(bucket)
    assert ls_res["entries"][0]["path"] == "documents/001-doc"
    grep_res = sync_client.grep(bucket, "三十天")
    assert "documents/001-doc/001-p.md:1:" in grep_res["output"]
    assert sync_client.read(bucket, "documents/001-doc/001-p.md")["text"] == "付款期限三十天"
    assert sync_client.list_documents(bucket) == [
        {"key": "documents/001-doc/001-p.md", "size": len("付款期限三十天".encode("utf-8"))}
    ]
    assert sync_client.read_full_document(bucket, "documents/001-doc")["blocks"][0]["text"] == "付款期限三十天"

    import asyncio

    async def check_async():
        async_client = build_async_knowledge_store()
        assert isinstance(async_client, AsyncHttpKnowledgeStore)
        try:
            assert (await async_client.get_manifest(bucket))["revision"] == 1
            search_res = await async_client.search_vectors(bucket, [1.0, 0.0], top_k=1)
            assert search_res["results"][0]["covered_files"] == ["documents/001-doc/001-p.md"]
            blocks = await async_client.read_blocks(bucket, ["documents/001-doc/001-p.md", "documents/missing.md"])
            assert blocks[0]["found"] is True and blocks[1]["found"] is False
            assert await async_client.ls(bucket, source_ids=[]) == {
                "ok": True,
                "path": "documents",
                "entries": [],
                "text": "",
            }
            assert await async_client.list_documents(bucket, source_ids=[]) == []
            with pytest.raises(KnowledgeBaseNotFoundError):
                await async_client.read_full_document(bucket, "documents/001-doc", source_ids=[])
            with pytest.raises(KnowledgeBaseNotFoundError):
                await async_client.read(bucket, "documents/001-doc/001-p.md", source_ids=[])
            with pytest.raises(KnowledgeBaseNotFoundError):
                await async_client.read(bucket, "documents/missing.md")
            with pytest.raises(InvalidKnowledgePathError):
                await async_client.read(bucket, "../secret.md")
        finally:
            await async_client.aclose()

    asyncio.run(check_async())
    assert sync_client.ls(bucket, source_ids=[])["entries"] == []
    assert sync_client.list_documents(bucket, source_ids=[]) == []
    with pytest.raises(KnowledgeBaseNotFoundError):
        sync_client.read_full_document(bucket, "documents/001-doc", source_ids=[])

    conflict = _payload()
    conflict["embedding_model"] = "other-model"
    with pytest.raises(KnowledgeBaseCorruptError):
        sync_client.upsert(bucket, conflict)

    deleted = sync_client.delete_sources(bucket, ["doc.pdf"])
    assert deleted["remaining_sources"] == 0
    assert sync_client.get_manifest(bucket) is None
    sync_client.close()
