"""会话资源入口：只解析上传批次，增量更新在线知识库，成功后再更新 raw 对象。"""

from dataclasses import dataclass
from io import BytesIO
from typing import Any

from traceagent_shared.knowledge_store import KnowledgeBaseNotFoundError, KnowledgeStore
from traceagent_shared.object_store import ObjectStore, ResourceRef, parse_resource_path
from document_service.document_processor import processor
from document_service.document_resources.resources import (
    publish_resources,
    remove_published_documents,
    resource_refs,
)
from document_service.document_resources.schemas import InputDocument, UploadedFile


@dataclass
class UploadFileProxy:
    filename: str
    file: Any

    def read(self, *args):
        return self.file.read(*args)

    def seek(self, *args):
        return self.file.seek(*args)


def prepare_session_resources(
    session_id: str,
    files: list[UploadedFile],
    remove_raw: list[dict] = (),
    store: ObjectStore | None = None,
    knowledge_store: KnowledgeStore | None = None,
) -> list[ResourceRef]:
    """上传仅处理新增或替换文件、删除裁剪知识库来源，成功后更新 raw 并返回全量引用。"""
    if store is None:
        raise ValueError("store is required")
    if knowledge_store is None:
        raise ValueError("knowledge_store is required")
    bucket = _session_bucket(session_id)
    removed = _removed_names(remove_raw, bucket)
    uploads = _validated_uploads(files)
    names = {key.removeprefix("raw/") for key in store.list_objects(bucket, "raw/")}

    if removed and not uploads:
        remaining = names - removed
        if remaining:
            if names & removed:
                refs = remove_published_documents(knowledge_store, bucket, names & removed)
            else:
                manifest = knowledge_store.get_manifest(bucket)
                if manifest is None:
                    raise ValueError(f"missing published knowledge base for bucket: {bucket}")
                refs = resource_refs(bucket, int(manifest["revision"]))
        else:
            refs = []
            if names & removed:
                _clear_knowledge_base(knowledge_store, bucket, names & removed)
        for name in names & removed:
            store.delete_object(bucket, f"raw/{name}")
        if remaining:
            refs.extend(ResourceRef(type="raw", location=f"s3://{bucket}/raw/{name}") for name in sorted(remaining))
        return refs

    if not uploads and not removed:
        raise ValueError("files or remove_raw must be non-empty")
    remaining = (names | uploads.keys()) - removed
    if not remaining:
        if names & removed:
            _clear_knowledge_base(knowledge_store, bucket, names & removed)
        for name in names & removed:
            store.delete_object(bucket, f"raw/{name}")
        return []

    additions = {name: content for name, content in uploads.items() if name not in removed}
    if additions:
        documents = _parse_documents(additions)
        refs = publish_resources(
            knowledge_store,
            bucket,
            documents,
            incremental=bool(names),
            removed=removed,
        )
    else:
        refs = remove_published_documents(knowledge_store, bucket, removed)

    # 解析、向量构建及知识库事务成功提交后才写/删 raw，失败不残留待处理原文件。
    for name, content in additions.items():
        store.put_object(bucket, f"raw/{name}", content)
    for name in names & removed:
        store.delete_object(bucket, f"raw/{name}")
    refs.extend(ResourceRef(type="raw", location=f"s3://{bucket}/raw/{name}") for name in sorted(remaining))
    return refs


def _clear_knowledge_base(knowledge_store: KnowledgeStore, bucket: str, targets: set[str]) -> None:
    try:
        knowledge_store.delete_sources(bucket, sorted(targets))
    except KnowledgeBaseNotFoundError:
        pass


def _session_bucket(session_id: str) -> str:
    """校验会话 id 并推导会话桶名 res_<session_id>。"""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id is required")
    session_id = session_id.strip()
    if "/" in session_id or "\\" in session_id or session_id in {".", ".."}:
        raise ValueError(f"invalid session_id: {session_id!r}")
    return f"res_{session_id}"


def _validated_uploads(files) -> dict[str, bytes]:
    """整批校验上传文件名与内容，返回 filename -> bytes；先校验后写桶。"""
    uploads = {}
    for file in files:
        filename = getattr(file, "filename", None)
        content = getattr(file, "content", None)
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError("files require non-empty filename")
        if "/" in filename or "\\" in filename or filename in {".", ".."}:
            raise ValueError(f"filename must not contain path separators: {filename!r}")
        if not isinstance(content, bytes) or not content:
            raise ValueError(f"file content must be non-empty bytes: {filename}")
        uploads[filename] = content
    return uploads


def _removed_names(remove_raw, bucket: str) -> set[str]:
    """校验 remove_raw 引用并取出要删除的 raw 文件名；type 或桶不匹配直接拒绝。"""
    removed = set()
    for ref in remove_raw:
        try:
            ref_type, location = ref["type"], ref["location"]
        except (TypeError, KeyError) as exc:
            raise ValueError("remove_raw entries require type and location") from exc
        if ref_type != "raw":
            raise ValueError(f"remove_raw only supports raw resources: {ref_type!r}")
        try:
            ref_bucket, key = parse_resource_path(location)
        except ValueError as exc:
            raise ValueError(f"invalid remove_raw location: {location!r}") from exc
        name = key.removeprefix("raw/") if key.startswith("raw/") else ""
        if ref_bucket != bucket or not name or "/" in name:
            raise ValueError(f"remove_raw must reference raw in session bucket: {location!r}")
        removed.add(name)
    return removed


def _parse_documents(raws: dict[str, bytes]) -> list[InputDocument]:
    """全批次类型校验后逐个解析；任一文件解析失败则整个请求失败。"""
    for name in raws:
        processor.detect_file_type(file_type=None, filename=name)
    documents = []
    for name, content in raws.items():
        with BytesIO(content) as buffered:
            try:
                result = processor.process(UploadFileProxy(name, buffered))
            except Exception as exc:
                raise RuntimeError(f"document parsing failed for {name}: {exc}") from exc
        documents.append(InputDocument(filename=result.filename, html=result.html))
    return documents
