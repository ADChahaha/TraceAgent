"""会话资源增量构建、删除保留编号/向量与坏知识库拒绝保护测试。"""

import importlib
from types import SimpleNamespace
import uuid

import numpy as np
import pytest
from traceagent_shared.knowledge_store import KnowledgeBaseCorruptError


@pytest.fixture
def app():
    return importlib.import_module("document_service.document_resources.application")


@pytest.fixture
def parsed(app, monkeypatch):
    monkeypatch.setattr(
        app.processor,
        "process",
        lambda file: SimpleNamespace(filename=file.filename, html=f"<p>{file.filename}</p>"),
    )


def upload_file(name, content=b"pdf"):
    return SimpleNamespace(filename=name, content=content)


def raw_ref(bucket, name):
    return {"type": "raw", "location": f"s3://{bucket}/raw/{name}"}


def raw_locations(refs):
    return [ref.location for ref in refs if ref.type == "raw"]


@pytest.fixture
def indexed(app, s3_store, kb_store, parsed, monkeypatch, tmp_path):
    """写入真实知识库与 raw，随后禁止解析、模型加载及 raw 下载。"""
    from document_service.document_resources import model

    session_id = uuid.uuid4().hex[:10]
    bucket = f"res_{session_id}"
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path / "resources"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "torch")
    monkeypatch.setattr(
        model,
        "get_embedder",
        lambda **kwargs: SimpleNamespace(
            tokenize=lambda text: [(i, i + 1) for i in range(len(text))],
            encode=lambda texts: np.arange(1, len(texts) * 2 + 1, dtype=np.float32).reshape(-1, 2),
        ),
    )
    app.prepare_session_resources(
        session_id,
        [upload_file(name) for name in ("a.pdf", "b.pdf", "c.pdf")],
        store=s3_store,
        knowledge_store=kb_store,
    )
    monkeypatch.setattr(app.processor, "process", lambda *args: pytest.fail("删除不能重新解析"))
    monkeypatch.setattr(model, "get_embedder", lambda **kwargs: pytest.fail("删除不能加载 embedding 模型"))
    original_get = s3_store.get_object

    def get(bkt, key):
        assert not key.startswith("raw/"), "删除不能下载原文件"
        return original_get(bkt, key)

    monkeypatch.setattr(s3_store, "get_object", get)
    return session_id, bucket, s3_store, kb_store


def test_remove_preserves_paths_and_vectors_across_repeated_deletes(app, indexed):
    session_id, bucket, s3_store, kb_store = indexed
    before_docs = kb_store.list_documents(bucket)
    before_search = kb_store.search_vectors(bucket, [1.0, 0.0], top_k=10)["results"]

    for name, remaining in [("a.pdf", ["b.pdf", "c.pdf"]), ("b.pdf", ["c.pdf"])]:
        refs = app.prepare_session_resources(
            session_id, [], [raw_ref(bucket, name)], store=s3_store, knowledge_store=kb_store
        )
        assert raw_locations(refs) == [f"s3://{bucket}/raw/{file}" for file in remaining]
        assert sorted(s3_store.list_objects(bucket, "raw/")) == [f"raw/{file}" for file in remaining]
        manifest = kb_store.get_manifest(bucket)
        assert [s["filename"] for s in manifest["sources"]] == remaining
        # 未删文档的路径、内容与分数完全保留
        expected_docs = [doc for doc in before_docs if doc["key"].split("/")[1].split("-", 1)[1] + ".pdf" in remaining]
        assert kb_store.list_documents(bucket) == expected_docs
        after_search = kb_store.search_vectors(bucket, [1.0, 0.0], top_k=10)["results"]
        expected_search = [r for r in before_search if r["document"].split("-", 1)[1] + ".pdf" in remaining]
        assert after_search == expected_search

    app.prepare_session_resources(
        session_id, [], [raw_ref(bucket, "c.pdf")], store=s3_store, knowledge_store=kb_store
    )
    assert s3_store.list_objects(bucket, "") == []
    assert kb_store.get_manifest(bucket) is None


def test_remove_corrupt_kb_leaves_raw_unchanged(app, indexed, monkeypatch):
    session_id, bucket, s3_store, kb_store = indexed
    before_docs = kb_store.list_documents(bucket)

    def broken_delete(bkt, filenames):
        raise KnowledgeBaseCorruptError("corrupt db")

    monkeypatch.setattr(kb_store, "delete_sources", broken_delete)
    with pytest.raises(KnowledgeBaseCorruptError):
        app.prepare_session_resources(
            session_id, [], [raw_ref(bucket, "a.pdf")], store=s3_store, knowledge_store=kb_store
        )
    assert sorted(s3_store.list_objects(bucket, "raw/")) == ["raw/a.pdf", "raw/b.pdf", "raw/c.pdf"]
    assert kb_store.list_documents(bucket) == before_docs


def test_remove_multiple_and_unknown_targets_without_rebuilding(app, indexed):
    session_id, bucket, s3_store, kb_store = indexed
    refs = app.prepare_session_resources(
        session_id,
        [],
        [raw_ref(bucket, name) for name in ("a.pdf", "c.pdf", "ghost.pdf")],
        store=s3_store,
        knowledge_store=kb_store,
    )
    assert raw_locations(refs) == [f"s3://{bucket}/raw/b.pdf"]
    rev_before = kb_store.get_manifest(bucket)["revision"]
    same_refs = app.prepare_session_resources(
        session_id, [], [raw_ref(bucket, "a.pdf")], store=s3_store, knowledge_store=kb_store
    )
    assert same_refs == refs
    assert kb_store.get_manifest(bucket)["revision"] == rev_before


def test_remove_preserves_empty_document_without_vectors(app, s3_store, kb_store, monkeypatch, tmp_path):
    from document_service.document_resources import model

    session_id = uuid.uuid4().hex[:10]
    bucket = f"res_{session_id}"
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path / "resources"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "torch")
    monkeypatch.setattr(model, "get_embedder", lambda **kwargs: SimpleNamespace(tokenize=lambda text: []))
    monkeypatch.setattr(app.processor, "process", lambda file: SimpleNamespace(filename=file.filename, html="<div></div>"))
    app.prepare_session_resources(
        session_id, [upload_file("a.pdf"), upload_file("b.pdf")], store=s3_store, knowledge_store=kb_store
    )
    refs = app.prepare_session_resources(
        session_id, [], [raw_ref(bucket, "a.pdf")], store=s3_store, knowledge_store=kb_store
    )
    assert raw_locations(refs) == [f"s3://{bucket}/raw/b.pdf"]


def test_upload_only_encodes_new_documents_and_preserves_existing_artifacts(app, s3_store, kb_store, monkeypatch, tmp_path):
    from document_service.document_resources import model

    parsed_names, encoded = [], []

    def parse(file):
        parsed_names.append(file.filename)
        return SimpleNamespace(filename=file.filename, html=f"<p>{file.read().decode()}</p>")

    def encode(texts):
        encoded.extend(texts)
        return np.array([[len(text), 1] for text in texts], dtype=np.float32)

    monkeypatch.setattr(app.processor, "process", parse)
    monkeypatch.setattr(
        model,
        "get_embedder",
        lambda **kwargs: SimpleNamespace(tokenize=lambda text: [(i, i + 1) for i in range(len(text))], encode=encode),
    )
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path / "resources"))
    session_id = uuid.uuid4().hex[:10]
    bucket = f"res_{session_id}"
    app.prepare_session_resources(
        session_id,
        [upload_file("a.pdf", b"old a"), upload_file("b.pdf", b"old b")],
        store=s3_store,
        knowledge_store=kb_store,
    )
    before_docs = kb_store.list_documents(bucket)
    before_search = {r["chunk_id"]: r for r in kb_store.search_vectors(bucket, [1.0, 0.0], top_k=10)["results"]}
    original_get = s3_store.get_object

    def get(bkt, key):
        assert not key.startswith("raw/"), "补传不能下载旧原文件"
        return original_get(bkt, key)

    monkeypatch.setattr(s3_store, "get_object", get)
    parsed_names.clear()
    encoded.clear()
    app.prepare_session_resources(session_id, [upload_file("c.pdf", b"new c")], store=s3_store, knowledge_store=kb_store)
    assert parsed_names == ["c.pdf"] and encoded == ["new c"]
    after_docs = kb_store.list_documents(bucket)
    assert after_docs[:2] == before_docs
    assert [d["key"].split("/")[1][:3] for d in after_docs] == ["001", "002", "003"]

    parsed_names.clear()
    encoded.clear()
    app.prepare_session_resources(
        session_id,
        [upload_file("a.pdf", b"updated a"), upload_file("d.pdf", b"new d")],
        [raw_ref(bucket, "c.pdf")],
        store=s3_store,
        knowledge_store=kb_store,
    )
    assert parsed_names == ["a.pdf", "d.pdf"] and encoded == ["updated a", "new d"]
    final_search = kb_store.search_vectors(bucket, [1.0, 0.0], top_k=10)["results"]
    assert {item["text"] for item in final_search} == {"old b", "updated a", "new d"}
    b_chunk = next(item for item in final_search if item["text"] == "old b")
    assert b_chunk == before_search[b_chunk["chunk_id"]]
    assert sorted(s3_store.list_objects(bucket, "raw/")) == ["raw/a.pdf", "raw/b.pdf", "raw/d.pdf"]


def test_failed_incremental_embedding_keeps_all_objects_unchanged(app, s3_store, kb_store, parsed, monkeypatch, tmp_path):
    from document_service.document_resources import model

    session_id = uuid.uuid4().hex[:10]
    bucket = f"res_{session_id}"
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path / "resources"))
    monkeypatch.setattr(
        model,
        "get_embedder",
        lambda **kwargs: SimpleNamespace(
            tokenize=lambda text: [(i, i + 1) for i in range(len(text))],
            encode=lambda texts: np.ones((len(texts), 2), dtype=np.float32),
        ),
    )
    app.prepare_session_resources(session_id, [upload_file("a.pdf")], store=s3_store, knowledge_store=kb_store)
    before_manifest = kb_store.get_manifest(bucket)

    def fail(**kwargs):
        raise RuntimeError("embedding failed")

    monkeypatch.setattr(model, "get_embedder", fail)
    with pytest.raises(RuntimeError, match="embedding failed"):
        app.prepare_session_resources(session_id, [upload_file("b.pdf")], store=s3_store, knowledge_store=kb_store)
    assert kb_store.get_manifest(bucket) == before_manifest
    assert s3_store.list_objects(bucket, "raw/") == ["raw/a.pdf"]


@pytest.mark.parametrize("first_empty", [False, True])
def test_incremental_upload_handles_documents_without_chunks(app, s3_store, kb_store, monkeypatch, tmp_path, first_empty):
    from document_service.document_resources import model

    session_id = uuid.uuid4().hex[:10]
    bucket = f"res_{session_id}"
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path / "resources"))
    monkeypatch.setattr(
        app.processor,
        "process",
        lambda file: SimpleNamespace(
            filename=file.filename, html="<div></div>" if file.filename == "empty.pdf" else "<p>正文</p>"
        ),
    )
    monkeypatch.setattr(
        model,
        "get_embedder",
        lambda **kwargs: SimpleNamespace(
            tokenize=lambda text: [(i, i + 1) for i in range(len(text))],
            encode=lambda texts: np.ones((len(texts), 2), dtype=np.float32),
        ),
    )
    names = ["empty.pdf", "text.pdf"] if first_empty else ["text.pdf", "empty.pdf"]
    for name in names:
        app.prepare_session_resources(session_id, [upload_file(name)], store=s3_store, knowledge_store=kb_store)
    manifest = kb_store.get_manifest(bucket)
    assert manifest["dimension"] == 2
    assert len(kb_store.search_vectors(bucket, [1.0, 0.0], top_k=5)["results"]) == 1
    refs = app.prepare_session_resources(
        session_id, [], [raw_ref(bucket, "text.pdf")], store=s3_store, knowledge_store=kb_store
    )
    assert raw_locations(refs) == [f"s3://{bucket}/raw/empty.pdf"]
