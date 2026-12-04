"""在线知识库（notebook.sqlite）的表结构、路径安全校验与一致性校验。"""

from __future__ import annotations

import base64
import json
import sqlite3
from typing import Any

import numpy as np

from storage.core.object_store import InvalidKey

SCHEMA_VERSION = 1
ALLOWED_BACKENDS = frozenset({"openvino", "torch"})
DB_FILENAME = "notebook.sqlite"

DDL = """
CREATE TABLE IF NOT EXISTS manifest (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_backend TEXT NOT NULL,
    chunk_size INTEGER NOT NULL,
    overlap INTEGER NOT NULL,
    dimension INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    next_doc_number INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sources (
    source_id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL UNIQUE,
    root_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes (
    key TEXT PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    parent_key TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('dir', 'md')),
    sort_order INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_parent ON nodes(parent_key, sort_order, key);
CREATE INDEX IF NOT EXISTS idx_nodes_source ON nodes(source_id);
CREATE TABLE IF NOT EXISTS blocks (
    key TEXT PRIMARY KEY REFERENCES nodes(key) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    byte_size INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blocks_source ON blocks(source_id);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    document TEXT NOT NULL,
    text TEXT NOT NULL,
    token_start INTEGER NOT NULL,
    token_end INTEGER NOT NULL,
    covered_files_json TEXT NOT NULL,
    vector_blob BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source_id);
"""


class KnowledgeBaseNotFoundError(FileNotFoundError):
    """目标会话知识库、文档或块不存在。"""

    def __init__(self, message: str, *, code: str = "KBNotFound") -> None:
        super().__init__(message)
        self.code = code


class KnowledgeBaseCorruptError(RuntimeError):
    """已持久化的知识库损坏或写入配置冲突（拒绝静默重建）。"""


def safe_doc_subpath(key: str, *, require_file: bool = False) -> str:
    """校验并归一化 documents/... 路径，拒绝绝对路径、空白与 .. 逃逸。"""
    if not isinstance(key, str) or not key.strip() or "\\" in key or key.startswith("/"):
        raise InvalidKey(f"invalid document key: {key!r}")
    if require_file and key.endswith("/"):
        raise InvalidKey(f"document file key required: {key!r}")
    trimmed = key[:-1] if key.endswith("/") else key
    parts = trimmed.split("/")
    if any(part in {"", ".", ".."} or not part.strip() for part in parts):
        raise InvalidKey(f"invalid document key: {key!r}")
    normalized = "/".join(parts)
    if normalized != "documents" and not normalized.startswith("documents/"):
        raise InvalidKey(f"key escapes documents root: {key!r}")
    if require_file and (normalized == "documents" or len(parts) < 2):
        raise InvalidKey(f"document file key required: {key!r}")
    return normalized


def validate_and_read_manifest(conn: sqlite3.Connection) -> dict[str, Any]:
    """校验 notebook.sqlite 清单、块引用与向量完整性并返回 manifest 字典。"""
    try:
        row = conn.execute(
            "SELECT version, embedding_model, embedding_backend, chunk_size, overlap, "
            "dimension, revision, next_doc_number FROM manifest WHERE id = 1"
        ).fetchone()
    except sqlite3.DatabaseError as exc:
        raise KnowledgeBaseCorruptError(f"corrupt knowledge base manifest: {exc}") from exc
    if row is None:
        raise KnowledgeBaseCorruptError("missing knowledge base manifest")
    if row["version"] != SCHEMA_VERSION:
        raise KnowledgeBaseCorruptError("unsupported knowledge base version")
    if not row["embedding_model"] or row["embedding_backend"] not in ALLOWED_BACKENDS:
        raise KnowledgeBaseCorruptError("invalid embedding configuration in manifest")
    if row["chunk_size"] <= 0 or row["overlap"] < 0 or row["overlap"] >= row["chunk_size"]:
        raise KnowledgeBaseCorruptError("invalid chunking configuration in manifest")
    dimension = int(row["dimension"])
    if dimension < 0 or int(row["next_doc_number"]) < 1:
        raise KnowledgeBaseCorruptError("invalid manifest counters")

    try:
        block_keys = {r["key"] for r in conn.execute("SELECT key FROM blocks").fetchall()}
        chunk_rows = conn.execute("SELECT covered_files_json, vector_blob FROM chunks").fetchall()
        sources = [
            {"source_id": int(r["source_id"]), "filename": r["filename"], "root_key": r["root_key"]}
            for r in conn.execute(
                "SELECT source_id, filename, root_key FROM sources ORDER BY source_id"
            ).fetchall()
        ]
    except sqlite3.DatabaseError as exc:
        raise KnowledgeBaseCorruptError(f"corrupt knowledge base tables: {exc}") from exc

    for chunk in chunk_rows:
        try:
            covered = json.loads(chunk["covered_files_json"])
        except (TypeError, ValueError) as exc:
            raise KnowledgeBaseCorruptError("invalid chunk covered_files") from exc
        if not isinstance(covered, list) or not covered:
            raise KnowledgeBaseCorruptError("chunk requires document references")
        for key in covered:
            if not isinstance(key, str) or key not in block_keys:
                raise KnowledgeBaseCorruptError(f"invalid chunk document reference: {key!r}")
        blob = bytes(chunk["vector_blob"])
        if dimension == 0 or len(blob) != dimension * 4:
            raise KnowledgeBaseCorruptError("invalid chunk vector length")
        vec = np.frombuffer(blob, dtype="<f4")
        if not np.isfinite(vec).all():
            raise KnowledgeBaseCorruptError("non-finite chunk vector")

    return {
        "version": int(row["version"]),
        "embedding_model": row["embedding_model"],
        "embedding_backend": row["embedding_backend"],
        "chunk_size": int(row["chunk_size"]),
        "overlap": int(row["overlap"]),
        "dimension": dimension,
        "revision": int(row["revision"]),
        "next_doc_number": int(row["next_doc_number"]),
        "sources": sources,
    }


def decode_vectors(encoded: Any, chunks: list[dict[str, Any]], dimension: int) -> np.ndarray:
    """将 base64 little-endian float32 向量块解码并校验维度与有限值。"""
    if not chunks:
        return np.zeros((0, dimension), dtype=np.float32)
    if not isinstance(encoded, str) or dimension <= 0:
        raise ValueError("vectors_b64 and positive dimension are required for non-empty chunks")
    raw = base64.b64decode(encoded)
    expected = len(chunks) * dimension * 4
    if len(raw) != expected:
        raise ValueError("vector payload byte length does not match chunks and dimension")
    vectors = np.frombuffer(raw, dtype="<f4").reshape(len(chunks), dimension).astype(np.float32)
    if not np.isfinite(vectors).all():
        raise ValueError("vectors contain non-finite values")
    return vectors


def assert_compatible_manifest(
    current: dict[str, Any],
    model_id: str,
    backend: str,
    chunk_size: int,
    overlap: int,
    dimension: int,
    vectors: np.ndarray,
) -> None:
    """增量写入前校验新批次模型、分块及向量维度与现有库一致。"""
    if (
        current["embedding_model"] != model_id
        or current["embedding_backend"] != backend
        or current["chunk_size"] != chunk_size
        or current["overlap"] != overlap
    ):
        raise KnowledgeBaseCorruptError("embedding/chunking config conflicts with existing knowledge base")
    if current["dimension"] > 0 and vectors.shape[0] > 0 and dimension != current["dimension"]:
        raise KnowledgeBaseCorruptError("embedding dimension conflicts with existing knowledge base")
