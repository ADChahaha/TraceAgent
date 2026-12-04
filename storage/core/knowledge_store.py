"""在线知识库（notebook.sqlite）引擎：按桶并发锁与短事务增删改查。"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any

from storage.core.knowledge_queries import (
    full_document_query,
    grep_query,
    list_documents_query,
    ls_query,
    natural_sort_key,
    read_blocks_query,
    read_query,
    search_query,
)
from storage.core.knowledge_schema import (
    ALLOWED_BACKENDS,
    DB_FILENAME,
    DDL,
    KnowledgeBaseCorruptError,
    KnowledgeBaseNotFoundError,
    SCHEMA_VERSION,
    assert_compatible_manifest,
    decode_vectors,
    safe_doc_subpath,
    validate_and_read_manifest,
)
from storage.core.knowledge_writer import insert_chunks, insert_sources
from storage.core.object_store import BUCKET_NAME_RE, InvalidBucketName, InvalidKey


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class KnowledgeStoreEngine:
    """管理每个会话桶内 notebook.sqlite 的事务写入与只读检索。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._locks_guard = threading.Lock()
        self._bucket_locks: dict[str, threading.RLock] = {}

    def _bucket_lock(self, bucket: str) -> threading.RLock:
        self._bucket_dir(bucket)
        with self._locks_guard:
            lock = self._bucket_locks.get(bucket)
            if lock is None:
                lock = threading.RLock()
                self._bucket_locks[bucket] = lock
            return lock

    def _bucket_dir(self, bucket: str) -> Path:
        if not isinstance(bucket, str) or not BUCKET_NAME_RE.fullmatch(bucket):
            raise InvalidBucketName(f"invalid bucket name: {bucket}")
        path = self.root / bucket
        if path.parent != self.root:
            raise InvalidBucketName(f"invalid bucket name: {bucket}")
        return path

    def _db_path(self, bucket: str) -> Path:
        return self._bucket_dir(bucket) / DB_FILENAME

    def _connect(self, db_path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.DatabaseError as exc:
            conn.close()
            raise KnowledgeBaseCorruptError(f"corrupt knowledge base file: {exc}") from exc
        return conn

    def _open_existing(self, bucket: str) -> tuple[sqlite3.Connection, dict[str, Any]]:
        db_path = self._db_path(bucket)
        if not db_path.is_file():
            raise KnowledgeBaseNotFoundError(f"knowledge base not found for bucket: {bucket}", code="KBNotFound")
        conn = self._connect(db_path)
        try:
            manifest = validate_and_read_manifest(conn)
            return conn, manifest
        except Exception:
            conn.close()
            raise

    def _remove_db_files(self, db_path: Path) -> None:
        for suffix in ("", "-wal", "-shm"):
            target = Path(f"{db_path}{suffix}")
            if target.is_file():
                target.unlink()

    def get_manifest(self, bucket: str) -> dict[str, Any] | None:
        with self._bucket_lock(bucket):
            db_path = self._db_path(bucket)
            if not db_path.is_file():
                return None
            conn, manifest = self._open_existing(bucket)
            with closing(conn):
                return manifest

    def upsert(self, bucket: str, payload: dict[str, Any]) -> dict[str, Any]:
        model_id = str(payload.get("embedding_model") or "").strip()
        backend = str(payload.get("embedding_backend") or "").strip()
        chunk_size = int(payload["chunk_size"]) if payload.get("chunk_size") is not None else 0
        overlap = int(payload["overlap"]) if payload.get("overlap") is not None else -1
        dimension = int(payload["dimension"]) if payload.get("dimension") is not None else 0
        next_doc_number = int(payload["next_doc_number"]) if payload.get("next_doc_number") is not None else 1
        remove_filenames = [str(name) for name in (payload.get("remove_filenames") or [])]
        sources = list(payload.get("sources") or [])
        chunks = list(payload.get("chunks") or [])
        vectors = decode_vectors(payload.get("vectors_b64"), chunks, dimension)

        if not model_id or backend not in ALLOWED_BACKENDS or chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
            raise ValueError("invalid embedding or chunking configuration")
        if next_doc_number < 1 or dimension < 0:
            raise ValueError("invalid manifest counters")

        with self._bucket_lock(bucket):
            bucket_dir = self._bucket_dir(bucket)
            bucket_dir.mkdir(parents=True, exist_ok=True)
            db_path = self._db_path(bucket)
            existed = db_path.is_file()
            conn = self._connect(db_path)
            delete_after = False
            try:
                if existed:
                    current = validate_and_read_manifest(conn)
                    assert_compatible_manifest(current, model_id, backend, chunk_size, overlap, dimension, vectors)
                    effective_dim = current["dimension"] or dimension
                    effective_next = max(current["next_doc_number"], next_doc_number)
                    new_revision = current["revision"] + 1
                else:
                    conn.executescript(DDL)
                    effective_dim, effective_next, new_revision = dimension, next_doc_number, 1

                conn.execute("BEGIN IMMEDIATE")
                for fname in set(remove_filenames) | {str(s["filename"]) for s in sources}:
                    conn.execute("DELETE FROM sources WHERE filename = ?", (fname,))

                source_ids_by_doc, new_block_keys = insert_sources(conn, sources, _utc_now())
                insert_chunks(conn, chunks, vectors, source_ids_by_doc, new_block_keys)

                remaining = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
                if remaining == 0:
                    conn.execute("COMMIT")
                    delete_after = True
                    return {"revision": 0, "remaining_sources": 0, "sources": []}

                conn.execute(
                    "INSERT INTO manifest(id, version, embedding_model, embedding_backend, chunk_size, overlap, "
                    "dimension, revision, next_doc_number) VALUES(1, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET dimension=excluded.dimension, revision=excluded.revision, "
                    "next_doc_number=excluded.next_doc_number",
                    (SCHEMA_VERSION, model_id, backend, chunk_size, overlap, effective_dim, new_revision, effective_next),
                )
                conn.execute("COMMIT")
                return validate_and_read_manifest(conn)
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                conn.close()
                if not existed and db_path.is_file():
                    self._remove_db_files(db_path)
                raise
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
                if delete_after:
                    self._remove_db_files(db_path)

    def delete_sources(self, bucket: str, filenames: list[str]) -> dict[str, Any]:
        with self._bucket_lock(bucket):
            db_path = self._db_path(bucket)
            conn, current = self._open_existing(bucket)
            delete_after = False
            try:
                conn.execute("BEGIN IMMEDIATE")
                for fname in filenames:
                    conn.execute("DELETE FROM sources WHERE filename = ?", (str(fname),))
                remaining = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
                if remaining == 0:
                    conn.execute("COMMIT")
                    delete_after = True
                    return {"deleted": True, "remaining_sources": 0, "revision": 0, "sources": []}
                conn.execute("UPDATE manifest SET revision = ? WHERE id = 1", (current["revision"] + 1,))
                conn.execute("COMMIT")
                manifest = validate_and_read_manifest(conn)
                manifest["remaining_sources"] = len(manifest["sources"])
                return manifest
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()
                if delete_after:
                    self._remove_db_files(db_path)

    def ls(self, bucket: str, path: str = "", *, source_ids: list[int] | None = None) -> dict[str, Any]:
        normalized = safe_doc_subpath(path) if path and path.strip() else "documents"
        with self._bucket_lock(bucket):
            conn, _ = self._open_existing(bucket)
            with closing(conn):
                return ls_query(conn, normalized, source_ids=source_ids)

    def grep(
        self, bucket: str, query: str, *, scope: str = "", max_results: int = 20, source_ids: list[int] | None = None
    ) -> dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query is required")
        normalized_scope = safe_doc_subpath(scope) if scope and scope.strip() else "documents"
        with self._bucket_lock(bucket):
            conn, _ = self._open_existing(bucket)
            with closing(conn):
                return grep_query(conn, query, normalized_scope, max_results, source_ids=source_ids)

    def read(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]:
        normalized = safe_doc_subpath(key, require_file=True)
        with self._bucket_lock(bucket):
            conn, _ = self._open_existing(bucket)
            with closing(conn):
                text = read_query(conn, normalized, source_ids=source_ids)
        if text is None:
            raise KnowledgeBaseNotFoundError(f"file not found: {normalized}", code="BlockNotFound")
        return {"key": normalized, "text": text}

    def read_blocks(self, bucket: str, keys: list[str], *, source_ids: list[int] | None = None) -> list[dict[str, Any]]:
        if not keys:
            raise ValueError("keys are required")
        normalized_keys = [safe_doc_subpath(key, require_file=True) for key in keys]
        with self._bucket_lock(bucket):
            conn, _ = self._open_existing(bucket)
            with closing(conn):
                return read_blocks_query(conn, normalized_keys, source_ids=source_ids)

    def search(
        self, bucket: str, query_vector: list[float], *, top_k: int = 5, source_ids: list[int] | None = None
    ) -> list[dict[str, Any]]:
        with self._bucket_lock(bucket):
            conn, manifest = self._open_existing(bucket)
            with closing(conn):
                return search_query(conn, manifest["dimension"], query_vector, top_k=top_k, source_ids=source_ids)

    def list_documents(self, bucket: str, *, source_ids: list[int] | None = None) -> list[dict[str, Any]]:
        with self._bucket_lock(bucket):
            conn, _ = self._open_existing(bucket)
            with closing(conn):
                return list_documents_query(conn, source_ids=source_ids, sort_key=natural_sort_key)

    def full_document(self, bucket: str, key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]:
        normalized = safe_doc_subpath(key)
        parts = normalized.split("/")
        if len(parts) < 2:
            raise InvalidKey(f"invalid document path: {key!r}")
        root_key = "/".join(parts[:2])
        with self._bucket_lock(bucket):
            conn, _ = self._open_existing(bucket)
            with closing(conn):
                blocks = full_document_query(conn, root_key, source_ids=source_ids, sort_key=natural_sort_key)
        if not blocks:
            raise KnowledgeBaseNotFoundError(f"document not found: {root_key}", code="DocumentNotFound")
        return {"key": root_key, "blocks": blocks}


__all__ = [
    "KnowledgeBaseCorruptError",
    "KnowledgeBaseNotFoundError",
    "KnowledgeStoreEngine",
]
