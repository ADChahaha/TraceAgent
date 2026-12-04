"""storage 在线知识库（notebook.sqlite）引擎与 HTTP 端点集成测试。"""

from __future__ import annotations

import base64
import threading
import uuid

from fastapi.testclient import TestClient
import numpy as np
import pytest

from storage.main import create_app


def _b64(vectors: list[list[float]]) -> str:
    arr = np.asarray(vectors, dtype="<f4")
    return base64.b64encode(arr.tobytes()).decode("ascii")


def _sample_upsert_payload(
    *,
    filename: str = "contract.pdf",
    root_key: str = "documents/001-contract",
    doc_name: str = "001-contract",
    block_key: str = "documents/001-contract/001-sec/001-terms.md",
    text: str = "第3.2条 付款金额为 $8,500，期限30天。",
    vector: list[float] | None = None,
    next_doc_number: int = 2,
    remove_filenames: list[str] | None = None,
) -> dict:
    vec = vector or [1.0, 0.0]
    return {
        "embedding_model": "fake-model",
        "embedding_backend": "openvino",
        "chunk_size": 256,
        "overlap": 32,
        "dimension": len(vec),
        "next_doc_number": next_doc_number,
        "remove_filenames": remove_filenames or [],
        "sources": [
            {
                "filename": filename,
                "root_key": root_key,
                "nodes": [
                    {"key": root_key, "parent_key": "documents", "name": doc_name, "kind": "dir", "sort_order": 1},
                    {
                        "key": f"{root_key}/001-sec",
                        "parent_key": root_key,
                        "name": "001-sec",
                        "kind": "dir",
                        "sort_order": 1,
                    },
                    {
                        "key": block_key,
                        "parent_key": f"{root_key}/001-sec",
                        "name": block_key.rsplit("/", 1)[-1],
                        "kind": "md",
                        "sort_order": 1,
                    },
                ],
                "blocks": [{"key": block_key, "content": text}],
            }
        ],
        "chunks": [
            {
                "document": doc_name,
                "chunk_id": f"{doc_name}#c1",
                "text": text,
                "token_range": [0, 8],
                "covered_files": [block_key],
            }
        ],
        "vectors_b64": _b64([vec]),
    }


@pytest.fixture
def client(tmp_path):
    app = create_app(data_root=tmp_path)
    with TestClient(app) as test_client:
        yield test_client, tmp_path


def test_upsert_query_incremental_delete_and_cleanup(client):
    http, root = client
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    assert http.get(f"/kb/{bucket}/manifest").status_code == 404

    first = http.post(f"/kb/{bucket}/upsert", json=_sample_upsert_payload())
    assert first.status_code == 200
    assert first.json()["revision"] == 1
    assert (root / bucket / "notebook.sqlite").is_file()

    second_payload = _sample_upsert_payload(
        filename="annex.pdf",
        root_key="documents/002-annex",
        doc_name="002-annex",
        block_key="documents/002-annex/001-fee.md",
        text="Clause 4: fee is 500 USD.",
        vector=[0.0, 1.0],
        next_doc_number=3,
    )
    second_payload["sources"][0]["nodes"] = [
        {"key": "documents/002-annex", "parent_key": "documents", "name": "002-annex", "kind": "dir", "sort_order": 2},
        {
            "key": "documents/002-annex/001-fee.md",
            "parent_key": "documents/002-annex",
            "name": "001-fee.md",
            "kind": "md",
            "sort_order": 1,
        },
    ]
    second = http.post(f"/kb/{bucket}/upsert", json=second_payload)
    assert second.status_code == 200
    assert second.json()["revision"] == 2
    assert len(second.json()["sources"]) == 2

    ls_root = http.get(f"/kb/{bucket}/ls", params={"path": ""}).json()
    assert [entry["path"] for entry in ls_root["entries"]] == ["documents/001-contract", "documents/002-annex"]
    assert ls_root["text"] == "001-contract/\n002-annex/"

    grep_exact = http.post(f"/kb/{bucket}/grep", json={"query": "$8,500", "scope": "documents/001-contract"}).json()
    assert grep_exact["output"] == "documents/001-contract/001-sec/001-terms.md:1:第3.2条 付款金额为 $8,500，期限30天。"
    grep_case = http.post(f"/kb/{bucket}/grep", json={"query": "clause 4"}).json()
    assert "documents/002-annex/001-fee.md:1:Clause 4" in grep_case["output"]

    read_one = http.get(f"/kb/{bucket}/read", params={"key": "documents/002-annex/001-fee.md"}).json()
    assert read_one["text"] == "Clause 4: fee is 500 USD."

    blocks = http.post(
        f"/kb/{bucket}/read-blocks",
        json={"keys": ["documents/002-annex/001-fee.md", "documents/missing.md"]},
    ).json()["blocks"]
    assert blocks == [
        {"key": "documents/002-annex/001-fee.md", "text": "Clause 4: fee is 500 USD.", "found": True},
        {"key": "documents/missing.md", "text": "", "found": False},
    ]

    search = http.post(f"/kb/{bucket}/search", json={"query_vector": [0.9, 0.1], "top_k": 2}).json()["results"]
    assert [item["document"] for item in search] == ["001-contract", "002-annex"]
    assert search[0]["covered_files"] == ["documents/001-contract/001-sec/001-terms.md"]

    # 预留 source_ids 过滤：只检索第 2 个来源
    annex_id = next(s["source_id"] for s in second.json()["sources"] if s["filename"] == "annex.pdf")
    filtered = http.post(
        f"/kb/{bucket}/search",
        json={"query_vector": [0.9, 0.1], "top_k": 2, "source_ids": [annex_id]},
    ).json()["results"]
    assert [item["document"] for item in filtered] == ["002-annex"]

    full = http.get(f"/kb/{bucket}/documents/full", params={"key": "documents/001-contract/001-sec/001-terms.md"}).json()
    assert full["key"] == "documents/001-contract"
    assert len(full["blocks"]) == 1

    # 删除第一个文件后，第二个文件编号 002 保留不重排
    deleted = http.post(f"/kb/{bucket}/delete", json={"filenames": ["contract.pdf"]})
    assert deleted.status_code == 200
    assert deleted.json()["revision"] == 3
    assert [s["root_key"] for s in deleted.json()["sources"]] == ["documents/002-annex"]

    # 删除全部后清理 notebook.sqlite
    cleared = http.post(f"/kb/{bucket}/delete", json={"filenames": ["annex.pdf"]})
    assert cleared.status_code == 200
    assert cleared.json()["remaining_sources"] == 0
    assert not (root / bucket / "notebook.sqlite").exists()


def test_corrupt_kb_and_config_conflict_rejected_without_rebuild(client):
    http, root = client
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    assert http.post(f"/kb/{bucket}/upsert", json=_sample_upsert_payload()).status_code == 200

    # 1. 模型/分块冲突返回 409
    conflict = _sample_upsert_payload(filename="b.pdf", root_key="documents/002-b", doc_name="002-b")
    conflict["embedding_model"] = "other-model"
    assert http.post(f"/kb/{bucket}/upsert", json=conflict).status_code == 409

    # 2. 损坏库文件后显式拒绝，不静默覆盖
    (root / bucket / "notebook.sqlite").write_bytes(b"corrupt sqlite bytes")
    assert http.get(f"/kb/{bucket}/manifest").status_code == 409
    assert http.post(f"/kb/{bucket}/delete", json={"filenames": ["contract.pdf"]}).status_code == 409
    assert http.post(f"/kb/{bucket}/upsert", json=_sample_upsert_payload()).status_code == 409


def test_path_and_bucket_security_rejects_traversal(client):
    http, _ = client
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    assert http.post(f"/kb/{bucket}/upsert", json=_sample_upsert_payload()).status_code == 200

    assert http.get("/kb/bad.bucket/ls").status_code == 400
    assert http.get(f"/kb/{bucket}/ls", params={"path": "../etc"}).status_code == 400
    assert http.get(f"/kb/{bucket}/read", params={"key": "manifest.json"}).status_code == 400
    assert http.get(f"/kb/{bucket}/read", params={"key": "documents//a.md"}).status_code == 400
    assert http.get(f"/kb/{bucket}/documents/full", params={"key": "documents/../secret"}).status_code == 400
    assert http.post(f"/kb/{bucket}/read-blocks", json={"keys": ["documents\\..\\secret"]}).status_code == 400
    assert http.post(f"/kb/{bucket}/read-blocks", json={"keys": ["manifest.json"]}).status_code == 400
    assert http.post(f"/kb/{bucket}/read-blocks", json={"keys": ["documents/./001-a.md"]}).status_code == 400

    zero_counter = _sample_upsert_payload(filename="c.pdf", root_key="documents/002-c", doc_name="002-c", next_doc_number=0)
    assert http.post(f"/kb/{bucket}/upsert", json=zero_counter).status_code == 400

    bad_parent = _sample_upsert_payload(filename="d.pdf", root_key="documents/002-d", doc_name="002-d")
    bad_parent["sources"][0]["nodes"][0]["parent_key"] = "documents/001-contract"
    assert http.post(f"/kb/{bucket}/upsert", json=bad_parent).status_code == 400


def test_concurrent_reads_and_writes_on_same_bucket(client):
    http, _ = client
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    assert http.post(f"/kb/{bucket}/upsert", json=_sample_upsert_payload()).status_code == 200
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            res = http.get(f"/kb/{bucket}/ls")
            assert res.status_code == 200
            search = http.post(f"/kb/{bucket}/search", json={"query_vector": [1.0, 0.0], "top_k": 1})
            assert search.status_code == 200
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
