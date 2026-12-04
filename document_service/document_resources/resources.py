"""HTML -> 本地临时文档树 -> 分块向量化 -> 写入在线知识库（notebook.sqlite）。"""

from __future__ import annotations

import base64
from dataclasses import asdict
from pathlib import Path
import shutil
import uuid

import numpy as np

from traceagent_shared.config import get_int, get_optional_str, get_str, load_config
from traceagent_shared.knowledge_store import KnowledgeStore
from traceagent_shared.object_store import ResourceRef
from document_service.document_resources import model
from document_service.document_resources.documents import materialize_tree, order_key
from document_service.document_resources.index import Chunk, build_index
from document_service.document_resources.schemas import InputDocument


def resources_root() -> Path:
    config = load_config()
    configured = get_optional_str(config, "document_service", "resources_root", "DOCUMENT_RESOURCES_ROOT")
    return Path(configured or (Path(__file__).resolve().parents[2] / "data" / "resources")).resolve()


def resource_refs(bucket: str, revision: int) -> list[ResourceRef]:
    """生成指向当前修订版本在线知识库的逻辑引用。"""
    return [
        ResourceRef(type="documents", location=f"s3://{bucket}/documents?rev={revision}"),
        ResourceRef(type="index", location=f"s3://{bucket}/index?rev={revision}"),
    ]


def publish_resources(
    knowledge_store: KnowledgeStore,
    bucket: str,
    documents: list[InputDocument],
    *,
    incremental: bool = False,
    removed: set[str] | frozenset[str] = frozenset(),
) -> list[ResourceRef]:
    """解析批次文档、生成块与分块向量并事务写入会话 notebook.sqlite。"""
    if not documents or any(not doc.filename.strip() or not doc.html.strip() for doc in documents):
        raise ValueError("documents require non-empty filename and html")
    parent = resources_root()
    parent.mkdir(parents=True, exist_ok=True)
    temporary = parent / f".building-{uuid.uuid4().hex}"
    temporary.mkdir()
    try:
        previous = knowledge_store.get_manifest(bucket)
        if incremental and previous is None:
            raise ValueError(f"missing published knowledge base for bucket: {bucket}")
        config = load_config() if previous is None else {}
        model_id = (
            previous["embedding_model"]
            if previous
            else get_str(config, "document_service", "embedding_model", "EMBEDDING_MODEL", model.DEFAULT_EMBEDDING_MODEL)
        )
        backend = (
            previous["embedding_backend"]
            if previous
            else get_str(config, "document_service", "embedding_backend", "EMBEDDING_BACKEND", "openvino")
        )
        chunk_size = (
            int(previous["chunk_size"])
            if previous
            else get_int(config, "document_service", "embedding_chunk_size", "EMBEDDING_CHUNK_SIZE", 256)
        )
        overlap = (
            int(previous["overlap"])
            if previous
            else get_int(config, "document_service", "embedding_chunk_overlap", "EMBEDDING_CHUNK_OVERLAP", 32)
        )
        next_number = int(previous["next_doc_number"]) if previous else 1

        staging = materialize_tree(documents, temporary / "new-documents")
        sources_payload: list[dict] = []
        streams: dict[str, list[tuple[str, str]]] = {}
        for source, entry in zip(documents, sorted(staging.iterdir(), key=lambda item: order_key(item.name))):
            root_name = f"{next_number:03d}-" + entry.name.split("-", 1)[1]
            next_number += 1
            nodes, blocks, doc_stream = _collect_source_tree(entry, root_name)
            sources_payload.append(
                {
                    "filename": source.filename,
                    "root_key": f"documents/{root_name}",
                    "nodes": nodes,
                    "blocks": blocks,
                }
            )
            if doc_stream:
                streams[root_name] = doc_stream

        embedder = model.get_embedder(model_id=model_id, backend=backend)
        index = build_index(
            streams,
            embedder=embedder,
            model_id=model_id,
            tokenize=embedder.tokenize,
            chunk_size=chunk_size,
            overlap=overlap,
        )
        _validate_index(index, blocks_by_doc={s["root_key"].split("/", 1)[1]: {b["key"] for b in s["blocks"]} for s in sources_payload}, previous=previous)

        vectors = np.ascontiguousarray(index.vectors, dtype="<f4")
        vectors_b64 = base64.b64encode(vectors.tobytes()).decode("ascii") if len(index.chunks) else ""
        manifest = knowledge_store.upsert(
            bucket,
            {
                "embedding_model": model_id,
                "embedding_backend": backend,
                "chunk_size": chunk_size,
                "overlap": overlap,
                "dimension": int(index.dimension),
                "next_doc_number": next_number,
                "remove_filenames": sorted(removed),
                "sources": sources_payload,
                "chunks": [_chunk_payload(chunk) for chunk in index.chunks],
                "vectors_b64": vectors_b64,
            },
        )
    finally:
        if temporary.resolve().parent == parent and not temporary.is_symlink():
            shutil.rmtree(temporary, ignore_errors=True)
    return resource_refs(bucket, int(manifest["revision"]))


def remove_published_documents(
    knowledge_store: KnowledgeStore, bucket: str, removed: set[str]
) -> list[ResourceRef]:
    """按文件名从知识库裁剪来源，保留未删除文档的编号、路径与向量。"""
    result = knowledge_store.delete_sources(bucket, sorted(removed))
    if int(result.get("remaining_sources") or 0) == 0:
        return []
    return resource_refs(bucket, int(result["revision"]))


def _collect_source_tree(entry: Path, root_name: str) -> tuple[list[dict], list[dict], list[tuple[str, str]]]:
    """提取单个文档目录的 nodes、blocks 与供向量化的有序文本流。"""
    root_key = f"documents/{root_name}"
    blocks: list[dict] = []
    stream: list[tuple[str, str]] = []
    nodes_by_key: dict[str, dict] = {}

    def walk(directory: Path, parent_key: str) -> bool:
        has_md = False
        for child in sorted(directory.iterdir(), key=lambda item: order_key(item.name)):
            if child.is_dir():
                child_key = f"{parent_key}/{child.name}"
                if walk(child, child_key):
                    has_md = True
                    nodes_by_key.setdefault(
                        child_key,
                        {
                            "key": child_key,
                            "parent_key": parent_key,
                            "name": child.name,
                            "kind": "dir",
                            "sort_order": order_key(child.name),
                        },
                    )
            elif child.suffix == ".md":
                has_md = True
                block_key = f"{parent_key}/{child.name}"
                content = child.read_text(encoding="utf-8")
                blocks.append({"key": block_key, "content": content})
                stream.append((block_key, content))
                nodes_by_key[block_key] = {
                    "key": block_key,
                    "parent_key": parent_key,
                    "name": child.name,
                    "kind": "md",
                    "sort_order": order_key(child.name),
                }
        return has_md

    if walk(entry, root_key):
        nodes_by_key[root_key] = {
            "key": root_key,
            "parent_key": "documents",
            "name": root_name,
            "kind": "dir",
            "sort_order": order_key(root_name),
        }
    return list(nodes_by_key.values()), blocks, stream


def _validate_index(index, *, blocks_by_doc: dict[str, set[str]], previous: dict | None) -> None:
    if previous is not None and int(previous.get("dimension") or 0) > 0 and index.chunks:
        if index.dimension != int(previous["dimension"]):
            raise ValueError("embedding dimension changed")
    if index.chunks:
        if (
            index.vectors.ndim != 2
            or index.vectors.shape != (len(index.chunks), index.dimension)
            or not np.isfinite(index.vectors).all()
        ):
            raise ValueError("invalid index vectors")
    for chunk in index.chunks:
        if not chunk.covered_files:
            raise ValueError("chunk requires document references")
        valid_keys = blocks_by_doc.get(chunk.document, set())
        if any(path not in valid_keys for path in chunk.covered_files):
            raise ValueError("invalid index document reference")


def _chunk_payload(chunk: Chunk) -> dict:
    raw = asdict(chunk)
    return {
        "document": raw["document"],
        "chunk_id": raw["chunk_id"],
        "text": raw["text"],
        "token_range": list(raw["token_range"]),
        "covered_files": list(raw["covered_files"]),
    }
