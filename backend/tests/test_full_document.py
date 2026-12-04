from fastapi.testclient import TestClient

from backend.core.config import BackendSettings
from backend.main import create_app
from backend.tests.session_fakes import FakeKnowledgeStore, FakeStore
from backend.tests.test_qa_task_flow import AutoAgent


def test_full_document_returns_ordered_blocks_of_only_selected_document(tmp_path):
    store = FakeStore()
    kb = FakeKnowledgeStore()
    app = create_app(
        settings=BackendSettings(database_path=tmp_path / "full.sqlite3"),
        agent_client=AutoAgent(object_store=store, knowledge_store=kb),
        object_store=store,
        knowledge_store=kb,
    )
    with TestClient(app) as client:
        session_id = client.post("/chat/sessions").json()["session_id"]
        client.post(f"/chat/sessions/{session_id}/files", files={"files": ("contract.docx", b"doc")})
        kb.put_blocks(
            f"res_{session_id}",
            {
                "documents/001-contract/010-End/001-last.md": "Last paragraph",
                "documents/002-other/001-first.md": "Other document",
                "documents/001-contract/002-Terms/001-budget.md": "**Budget:** 48,000",
                "documents/001-contract/001-intro.md": "Introduction",
            },
        )
        url = f"/chat/sessions/{session_id}/documents/full"
        response = client.get(url, params={"key": "documents/001-contract/002-Terms/001-budget.md"})
        assert response.status_code == 200
        result = response.json()
        assert result["key"] == "documents/001-contract"
        assert [block["text"] for block in result["blocks"]] == ["Introduction", "**Budget:** 48,000", "Last paragraph"]
        assert client.get(url, params={"key": "documents/001-contract"}).json() == result
        assert client.get(url, params={"key": "documents/missing"}).status_code == 404
        assert client.get(url, params={"key": "documents/../secret"}).status_code == 422
        other = client.post("/chat/sessions").json()["session_id"]
        assert client.get(f"/chat/sessions/{other}/documents/full", params={"key": result["key"]}).status_code == 404


def test_backend_reads_from_real_storage_knowledge_store_over_http(tmp_path):
    """通过 httpx ASGITransport 对接真实 storage notebook.sqlite，验证 backend 全链路读取。"""
    import base64
    import struct
    import httpx
    import pytest

    storage_main = pytest.importorskip("storage.main")
    from traceagent_shared.knowledge_store import AsyncHttpKnowledgeStore

    storage_app = storage_main.create_app(data_root=tmp_path / "storage")
    kb = AsyncHttpKnowledgeStore(
        endpoint_url="http://storage.test",
        transport=httpx.ASGITransport(app=storage_app),
    )
    store = FakeStore()
    app = create_app(
        settings=BackendSettings(database_path=tmp_path / "real-kb.sqlite3"),
        agent_client=AutoAgent(object_store=store),
        object_store=store,
        knowledge_store=kb,
    )
    with TestClient(app) as client:
        try:
            session_id = client.post("/chat/sessions").json()["session_id"]
            client.post(f"/chat/sessions/{session_id}/files", files={"files": ("contract.docx", b"doc")})
            bucket = f"res_{session_id}"
            payload = {
                "embedding_model": "m",
                "embedding_backend": "openvino",
                "chunk_size": 256,
                "overlap": 32,
                "dimension": 2,
                "next_doc_number": 2,
                "remove_filenames": [],
                "sources": [
                    {
                        "filename": "contract.docx",
                        "root_key": "documents/001-contract",
                        "nodes": [
                            {"key": "documents/001-contract", "parent_key": "documents", "name": "001-contract", "kind": "dir", "sort_order": 1},
                            {"key": "documents/001-contract/001-intro.md", "parent_key": "documents/001-contract", "name": "001-intro.md", "kind": "md", "sort_order": 1},
                        ],
                        "blocks": [{"key": "documents/001-contract/001-intro.md", "content": "Real SQLite block"}],
                    }
                ],
                "chunks": [
                    {
                        "document": "001-contract",
                        "chunk_id": "001-contract#c1",
                        "text": "Real SQLite block",
                        "token_range": [0, 3],
                        "covered_files": ["documents/001-contract/001-intro.md"],
                    }
                ],
                "vectors_b64": base64.b64encode(struct.pack("<2f", 1.0, 0.0)).decode("ascii"),
            }
            storage_app.state.knowledge_engine.upsert(bucket, payload)
            assert client.get(f"/chat/sessions/{session_id}/documents").json()["documents"] == [
                {"key": "documents/001-contract/001-intro.md", "size": len("Real SQLite block".encode("utf-8"))}
            ]
            assert client.get(
                f"/chat/sessions/{session_id}/blocks",
                params={"key": "documents/001-contract/001-intro.md"},
            ).json() == {"key": "documents/001-contract/001-intro.md", "text": "Real SQLite block", "found": True}
            assert client.get(
                f"/chat/sessions/{session_id}/documents/full",
                params={"key": "documents/001-contract/001-intro.md"},
            ).json() == {
                "key": "documents/001-contract",
                "blocks": [{"key": "documents/001-contract/001-intro.md", "text": "Real SQLite block"}],
            }
        finally:
            client.portal.call(kb.aclose)

