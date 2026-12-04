"""独立 document service 写入在线知识库后，agent service 按需读取并执行问答的集成测试。"""

import io
import uuid

import grpc
import numpy as np
import pytest
from docx import Document

from agent_proto import agent_pb2 as pb
from document_service.document_resources import model as embedding_model
from traceagent_shared.object_store import parse_resource_path


@pytest.fixture
def session_id():
    return uuid.uuid4().hex[:12]


@pytest.fixture
def resources(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENT_RESOURCES_ROOT", str(tmp_path))
    calls = []

    class Embedder:
        def tokenize(self, text):
            return [(i, i + 1) for i in range(len(text))]

        def encode(self, texts):
            calls.extend(texts)
            return np.array([[1.0, 0.0] for _ in texts], dtype=np.float32)

    monkeypatch.setattr(embedding_model, "get_embedder", lambda **kwargs: Embedder())
    return tmp_path, calls


def upload(document_rpc, session_id):
    document = Document()
    document.add_heading("合同", 1)
    document.add_paragraph("付款期限为三十天。")
    data = io.BytesIO()
    document.save(data)
    return document_rpc.PrepareResources(
        pb.PrepareResourcesRequest(
            session_id=session_id,
            files=[
                pb.UploadedFile(filename="合同.docx", content=data.getvalue()),
                pb.UploadedFile(filename="附件.docx", content=data.getvalue()),
            ],
        ),
        timeout=10,
    )


def chat_request(refs, completion_id="cmp_resource"):
    return pb.ChatCompletionRequest(
        completion_id=completion_id,
        resource_path=[pb.ResourceRef(type=ref.type, location=ref.location) for ref in refs],
        messages=[pb.QaMessage(role="user", content="你好")],
    )


def _bucket(refs):
    documents_location = next(ref.location for ref in refs if ref.type == "documents")
    bucket, _ = parse_resource_path(documents_location)
    return bucket


def test_qa_uses_prepared_kb_without_rebuilding_or_creating_zip(
    resources, document_rpc, rpc, monkeypatch, s3_store, kb_store, session_id
):
    """document service 写入在线知识库后，agent 两轮复用且只读消费，不产生 zip 也不修改知识库。"""
    from tests.file_extraction_agent.test_streaming_retry import StreamingModel
    from service.file_extraction_agent import application as qa_route

    model = StreamingModel()
    model._release.set()
    monkeypatch.setattr(qa_route, "build_qa_model", lambda config: model)
    refs = list(upload(document_rpc, session_id).resource_path)
    bucket = _bucket(refs)
    assert s3_store.get_object(bucket, "documents.zip") is None
    before_manifest = kb_store.get_manifest(bucket)
    before_raw = sorted(s3_store.list_objects(bucket))
    for cid in ("cmp_first", "cmp_second"):
        events = list(rpc.ChatCompletion(chat_request(refs, completion_id=cid), timeout=5))
        assert events[-1].type == "completion.completed"
        assert "".join(e.delta for e in events if e.type == "model_message.delta") == "前半后半"
        assert sum(e.type == "model_message.done" for e in events) == 1
    assert sorted(s3_store.list_objects(bucket)) == before_raw
    assert kb_store.get_manifest(bucket) == before_manifest


def test_qa_rejects_unmanaged_resource_path(resources, rpc):
    """缺少 documents/index 定位的资源引用在首事件前返回 INVALID_ARGUMENT。"""
    with pytest.raises(grpc.RpcError) as error:
        next(
            rpc.ChatCompletion(
                pb.ChatCompletionRequest(
                    completion_id="cmp_bad",
                    resource_path=[pb.ResourceRef(type="raw", location="s3://nonexistent/raw/a.pdf")],
                    messages=[pb.QaMessage(role="user", content="你好")],
                ),
                timeout=5,
            )
        )
    assert error.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_qa_rejects_missing_knowledge_base_without_rebuilding(resources, rpc):
    """会话知识库不存在时在首事件前返回 INVALID_ARGUMENT，不静默建库。"""
    refs = [
        pb.ResourceRef(type="documents", location="s3://res_missing_kb/documents?rev=1"),
        pb.ResourceRef(type="index", location="s3://res_missing_kb/index?rev=1"),
    ]
    with pytest.raises(grpc.RpcError) as error:
        next(rpc.ChatCompletion(chat_request(refs), timeout=5))
    assert error.value.code() == grpc.StatusCode.INVALID_ARGUMENT
