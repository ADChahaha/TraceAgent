"""会话资源入口：桶内 raw 语义、知识库写入代理、边界校验与解析失败隔离。"""

import importlib
from types import SimpleNamespace

import pytest
from storage.core.object_store import DirectoryObjectStore
from traceagent_shared.knowledge_store import KnowledgeBaseNotFoundError


class _MemoryKnowledgeStore:
    def __init__(self) -> None:
        self.manifests: dict[str, dict] = {}
        self.deleted: list[tuple[str, list[str]]] = []

    def get_manifest(self, bucket: str):
        return self.manifests.get(bucket)

    def delete_sources(self, bucket: str, filenames: list[str]):
        self.deleted.append((bucket, list(filenames)))
        if bucket not in self.manifests:
            raise KnowledgeBaseNotFoundError(bucket)
        return {"remaining_sources": 0, "revision": 0}


@pytest.fixture
def app():
    return importlib.import_module("document_service.document_resources.application")


@pytest.fixture
def store(tmp_path):
    return DirectoryObjectStore(tmp_path / "storage")


@pytest.fixture
def kb():
    return _MemoryKnowledgeStore()


@pytest.fixture
def parsed(app, monkeypatch):
    monkeypatch.setattr(
        app.processor,
        "process",
        lambda file: SimpleNamespace(filename=file.filename, html=f"<p>{file.filename}</p>"),
    )


@pytest.fixture
def published(app, monkeypatch, kb):
    calls = []

    def fake_publish(knowledge_store, bucket, documents, **kwargs):
        calls.append((knowledge_store, bucket, list(documents), kwargs))
        knowledge_store.manifests[bucket] = {"revision": 1}
        return []

    monkeypatch.setattr(app, "publish_resources", fake_publish)
    return calls


def upload_file(name, content=b"pdf"):
    return SimpleNamespace(filename=name, content=content)


def raw_ref(bucket, name):
    return {"type": "raw", "location": f"s3://{bucket}/raw/{name}"}


def raw_locations(refs):
    return [ref.location for ref in refs if ref.type == "raw"]


def test_upload_writes_raw_to_session_bucket_and_publishes_parsed_documents(app, store, kb, parsed, published):
    refs = app.prepare_session_resources("s1", [upload_file("a.pdf")], store=store, knowledge_store=kb)
    assert store.get_object("res_s1", "raw/a.pdf") == b"pdf"
    assert len(published) == 1
    assert published[0][0] is kb
    assert published[0][1] == "res_s1"
    assert [(doc.filename, doc.html) for doc in published[0][2]] == [("a.pdf", "<p>a.pdf</p>")]
    assert raw_locations(refs) == ["s3://res_s1/raw/a.pdf"]


def test_second_upload_reuses_bucket_and_keeps_previous_raws(app, store, kb, parsed, published, tmp_path):
    app.prepare_session_resources("s1", [upload_file("a.pdf")], store=store, knowledge_store=kb)
    refs = app.prepare_session_resources("s1", [upload_file("b.pdf")], store=store, knowledge_store=kb)
    assert raw_locations(refs) == ["s3://res_s1/raw/a.pdf", "s3://res_s1/raw/b.pdf"]
    assert store.get_object("res_s1", "raw/a.pdf") == b"pdf"
    assert [doc.filename for doc in published[1][2]] == ["b.pdf"]
    assert {path.name for path in (tmp_path / "storage").iterdir()} == {"res_s1"}


def test_remove_raw_with_empty_files_deletes_object_and_prunes(app, store, kb, parsed, published, monkeypatch):
    pruned = []
    monkeypatch.setattr(
        app,
        "remove_published_documents",
        lambda knowledge_store, bucket, names: pruned.append((bucket, names)) or [],
    )
    first = app.prepare_session_resources("s1", [upload_file("a.pdf"), upload_file("b.pdf")], store=store, knowledge_store=kb)
    target = next(ref.location for ref in first if ref.type == "raw" and ref.location.endswith("/raw/a.pdf"))
    refs = app.prepare_session_resources("s1", [], [{"type": "raw", "location": target}], store=store, knowledge_store=kb)
    assert raw_locations(refs) == ["s3://res_s1/raw/b.pdf"]
    assert store.get_object("res_s1", "raw/a.pdf") is None
    assert store.get_object("res_s1", "raw/b.pdf") == b"pdf"
    assert len(published) == 1
    assert pruned == [("res_s1", {"a.pdf"})]


def test_remove_last_raw_clears_published_artifacts(app, store, kb, parsed, published):
    first = app.prepare_session_resources("s1", [upload_file("a.pdf")], store=store, knowledge_store=kb)
    target = next(ref.location for ref in first if ref.type == "raw")
    refs = app.prepare_session_resources("s1", [], [{"type": "raw", "location": target}], store=store, knowledge_store=kb)
    assert refs == []
    assert len(published) == 1
    assert kb.deleted == [("res_s1", ["a.pdf"])]
    assert store.get_object("res_s1", "raw/a.pdf") is None
    assert store.list_objects("res_s1", "raw/") == []


def test_unknown_remove_target_is_ignored(app, store, kb, parsed, published):
    refs = app.prepare_session_resources(
        "s1", [upload_file("a.pdf")], [raw_ref("res_s1", "ghost.pdf")], store=store, knowledge_store=kb
    )
    assert raw_locations(refs) == ["s3://res_s1/raw/a.pdf"]


def test_same_name_upload_replaces_raw(app, store, kb, parsed, published):
    app.prepare_session_resources("s1", [upload_file("a.pdf", b"v1")], store=store, knowledge_store=kb)
    refs = app.prepare_session_resources("s1", [upload_file("a.pdf", b"v2")], store=store, knowledge_store=kb)
    assert store.get_object("res_s1", "raw/a.pdf") == b"v2"
    assert raw_locations(refs) == ["s3://res_s1/raw/a.pdf"]


def test_empty_request_without_removal_is_rejected(app, store, kb, parsed):
    with pytest.raises(ValueError):
        app.prepare_session_resources("s1", [], store=store, knowledge_store=kb)


def test_invalid_session_id_is_rejected(app, store, kb, parsed):
    for session_id in ("", "  ", "a/b", "a\\b", ".", ".."):
        with pytest.raises(ValueError):
            app.prepare_session_resources(session_id, [upload_file("a.pdf")], store=store, knowledge_store=kb)


def test_remove_raw_must_be_raw_in_session_bucket(app, store, kb, parsed):
    for ref in (
        {"type": "documents", "location": "s3://res_s1/documents?rev=1"},
        {"type": "raw", "location": "s3://res_other/raw/a.pdf"},
        {"type": "raw", "location": "not-s3"},
    ):
        with pytest.raises(ValueError):
            app.prepare_session_resources("s1", [], [ref], store=store, knowledge_store=kb)


def test_upload_parses_only_new_files(app, store, kb, monkeypatch, published):
    seen = []

    def parse(file_obj):
        seen.append((file_obj.filename, file_obj.read()))
        return SimpleNamespace(filename=file_obj.filename, html="<p>x</p>")

    monkeypatch.setattr(app.processor, "process", parse)
    app.prepare_session_resources("s1", [upload_file("a.pdf", b"first")], store=store, knowledge_store=kb)
    app.prepare_session_resources("s1", [upload_file("b.pdf", b"second")], store=store, knowledge_store=kb)
    assert seen == [("a.pdf", b"first"), ("b.pdf", b"second")]


def test_upload_rejects_invalid_filename_or_content(app, store, kb, parsed):
    for bad in (
        SimpleNamespace(filename="", content=b"x"),
        SimpleNamespace(filename="a/b.pdf", content=b"x"),
        SimpleNamespace(filename="a.pdf", content=b""),
    ):
        with pytest.raises(ValueError):
            app.prepare_session_resources("s1", [bad], store=store, knowledge_store=kb)
    assert store.list_objects("res_s1", "raw/") == []


def test_invalid_batch_never_parses(app, store, kb, monkeypatch):
    monkeypatch.setattr(app.processor, "process", lambda *args: pytest.fail("不能解析部分批次"))
    with pytest.raises(app.processor.UnsupportedFileTypeError):
        app.prepare_session_resources("s1", [upload_file("bad.txt")], store=store, knowledge_store=kb)


def test_failed_parse_leaves_session_bucket_unchanged(app, store, kb, published, monkeypatch):
    def parse(file_obj):
        if file_obj.filename == "bad.pdf":
            raise RuntimeError("corrupt document")
        return SimpleNamespace(filename=file_obj.filename, html="<p>ok</p>")

    monkeypatch.setattr(app.processor, "process", parse)
    app.prepare_session_resources("s1", [upload_file("a.pdf", b"good")], store=store, knowledge_store=kb)
    before = dict(kb.manifests)

    with pytest.raises(RuntimeError, match="corrupt document"):
        app.prepare_session_resources("s1", [upload_file("bad.pdf", b"broken")], store=store, knowledge_store=kb)

    assert store.get_object("res_s1", "raw/bad.pdf") is None
    assert kb.manifests == before
    refs = app.prepare_session_resources("s1", [upload_file("b.pdf", b"second")], store=store, knowledge_store=kb)
    assert [ref.location for ref in refs if ref.type == "raw"] == [
        "s3://res_s1/raw/a.pdf",
        "s3://res_s1/raw/b.pdf",
    ]


@pytest.mark.parametrize("backend", ["openvino", "torch"])
def test_preparation_reuses_model_for_tokenization(monkeypatch, tmp_path, backend, kb_store):
    import sys
    import uuid
    import numpy as np
    from document_service.document_resources import model, publish_resources
    from document_service.document_resources.schemas import InputDocument

    constructed, tokenized, encoded = [], [], []

    class SentenceTransformer:
        def __init__(self, model_id, **kwargs):
            constructed.append((model_id, kwargs))

        def tokenizer(self, text, **kwargs):
            tokenized.append(text)
            return {"offset_mapping": [(i, i + 1) for i in range(len(text))]}

        def get_sentence_embedding_dimension(self):
            return 2

        def encode(self, texts):
            encoded.extend(texts)
            return np.ones((len(texts), 2), dtype=np.float32)

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=SentenceTransformer))
    monkeypatch.setattr(model, "_backend_cache", {})
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path))
    monkeypatch.setenv("EMBEDDING_MODEL", "test-model")
    monkeypatch.setenv("EMBEDDING_BACKEND", backend)
    bucket = f"res_{uuid.uuid4().hex[:8]}"
    for _ in range(2):
        refs = publish_resources(
            kb_store,
            bucket,
            [InputDocument(filename="合同.html", html="<h1>合同</h1><p>付款期限三十天。</p>")],
        )
        assert [ref.type for ref in refs] == ["documents", "index"]
    options = {"trust_remote_code": True}
    if backend == "openvino":
        options["backend"] = "openvino"
    assert constructed == [("test-model", options)]
    assert tokenized and encoded and tokenized == encoded
