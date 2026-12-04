"""文档分块与在线知识库向量检索端到端验证。"""

from __future__ import annotations

import base64
import uuid

import numpy as np

from document_service.document_resources.index import build_index, chunk_text
from traceagent_shared.knowledge_store import build_knowledge_store


class _FakeEmbedder:
    def encode(self, texts):
        vectors = []
        for text in texts:
            n = sum(ord(ch) for ch in text) or 1
            vectors.append([float(n % 2), float(len(text) % 3), float(n % 5)])
        return np.array(vectors, dtype=np.float32)


def _fake_tokenize(text):
    return [(i, i + 1) for i in range(len(text))]


def _segments():
    return [
        ("documents/001-contract/001-termination.md", "Either party may terminate with notice."),
        ("documents/001-contract/002-notice.md", "Notice must be written in the same language."),
        ("documents/001-contract/003-terms.md", "Payment is due within 30 days."),
    ]


def test_chunk_text_slides_with_fixed_window_and_overlap():
    text = "abcdefghijklmnopqrstuvwxyz"
    spans = chunk_text(text, tokenize=_fake_tokenize, chunk_size=8, overlap=2)
    assert spans[0].token_range == (0, 8)
    assert spans[1].token_range == (6, 14)
    assert spans[2].token_range == (12, 20)
    assert spans[-1].token_range[-1] <= len(text)


def test_build_index_and_remote_knowledge_store_search_top_k():
    index = build_index(
        {"001-contract": _segments()},
        embedder=_FakeEmbedder(),
        model_id="fake-a8m",
        tokenize=_fake_tokenize,
        chunk_size=12,
        overlap=0,
    )
    assert index.chunks and index.dimension == 3
    nodes = [
        {"key": "documents/001-contract", "parent_key": "documents", "name": "001-contract", "kind": "dir", "sort_order": 1},
        *[
            {
                "key": key,
                "parent_key": "documents/001-contract",
                "name": key.rsplit("/", 1)[-1],
                "kind": "md",
                "sort_order": idx + 1,
            }
            for idx, (key, _) in enumerate(_segments())
        ],
    ]
    blocks = [{"key": key, "content": text} for key, text in _segments()]
    vectors_b64 = base64.b64encode(np.ascontiguousarray(index.vectors, dtype="<f4").tobytes()).decode("ascii")
    payload = {
        "embedding_model": "fake-a8m",
        "embedding_backend": "openvino",
        "chunk_size": 12,
        "overlap": 0,
        "dimension": index.dimension,
        "next_doc_number": 2,
        "remove_filenames": [],
        "sources": [{"filename": "contract.pdf", "root_key": "documents/001-contract", "nodes": nodes, "blocks": blocks}],
        "chunks": [
            {
                "document": c.document,
                "chunk_id": c.chunk_id,
                "text": c.text,
                "token_range": list(c.token_range),
                "covered_files": list(c.covered_files),
            }
            for c in index.chunks
        ],
        "vectors_b64": vectors_b64,
    }
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    kb = build_knowledge_store()
    try:
        kb.upsert(bucket, payload)
        results = kb.search_vectors(bucket, [1.0, 0.0, 1.0], top_k=2)["results"]
        assert len(results) == 2
        assert results[0]["score"] >= results[1]["score"]
        assert all(item["covered_files"] and item["chunk_id"] for item in results)
    finally:
        kb.close()
