"""notebook.sqlite 写入辅助：插入来源、节点、块与分块向量。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import numpy as np

from storage.core.knowledge_schema import safe_doc_subpath
from storage.core.object_store import InvalidKey


def insert_sources(
    conn: sqlite3.Connection, sources: list[dict[str, Any]], now: str
) -> tuple[dict[str, int], set[str]]:
    """按批写入来源元信息、目录树节点与 Markdown 块正文。"""
    source_ids_by_doc: dict[str, int] = {}
    new_block_keys: set[str] = set()
    for src in sources:
        filename = str(src["filename"]).strip()
        root_key = safe_doc_subpath(str(src["root_key"]))
        if not filename or root_key == "documents" or len(root_key.split("/")) != 2:
            raise InvalidKey(f"invalid source root_key: {src.get('root_key')!r}")
        cur = conn.execute(
            "INSERT INTO sources(filename, root_key, created_at, updated_at) VALUES(?, ?, ?, ?)",
            (filename, root_key, now, now),
        )
        source_id = int(cur.lastrowid)
        source_ids_by_doc[root_key.split("/", 1)[1]] = source_id
        for node in src.get("nodes") or []:
            n_key = safe_doc_subpath(str(node["key"]))
            parent_key = safe_doc_subpath(str(node["parent_key"]))
            if n_key != root_key and not n_key.startswith(root_key + "/"):
                raise InvalidKey(f"node escapes source root: {n_key}")
            if n_key == root_key:
                if parent_key != "documents":
                    raise InvalidKey(f"invalid root node parent_key: {parent_key}")
            elif (parent_key != root_key and not parent_key.startswith(root_key + "/")) or not n_key.startswith(
                parent_key + "/"
            ):
                raise InvalidKey(f"invalid node parent_key: {parent_key} for {n_key}")
            conn.execute(
                "INSERT INTO nodes(key, source_id, parent_key, name, kind, sort_order) VALUES(?, ?, ?, ?, ?, ?)",
                (n_key, source_id, parent_key, str(node["name"]), str(node["kind"]), int(node["sort_order"])),
            )
        for blk in src.get("blocks") or []:
            b_key = safe_doc_subpath(str(blk["key"]), require_file=True)
            if not b_key.startswith(root_key + "/"):
                raise InvalidKey(f"block escapes source root: {b_key}")
            content = str(blk["content"])
            new_block_keys.add(b_key)
            conn.execute(
                "INSERT INTO blocks(key, source_id, content, byte_size) VALUES(?, ?, ?, ?)",
                (b_key, source_id, content, len(content.encode("utf-8"))),
            )
    return source_ids_by_doc, new_block_keys


def insert_chunks(
    conn: sqlite3.Connection,
    chunks: list[dict[str, Any]],
    vectors: np.ndarray,
    source_ids_by_doc: dict[str, int],
    new_block_keys: set[str],
) -> None:
    """校验分块覆盖路径并写入 chunks 表与 little-endian float32 向量。"""
    for idx, chunk in enumerate(chunks):
        doc_name = str(chunk["document"])
        if doc_name not in source_ids_by_doc:
            raise ValueError(f"chunk references unknown source: {doc_name}")
        covered = [safe_doc_subpath(str(p), require_file=True) for p in (chunk.get("covered_files") or [])]
        if not covered or any(p not in new_block_keys for p in covered):
            raise InvalidKey("chunk covered_files must exist in uploaded blocks")
        token_range = chunk.get("token_range") or [0, 0]
        vec_blob = np.ascontiguousarray(vectors[idx], dtype="<f4").tobytes()
        conn.execute(
            "INSERT INTO chunks(chunk_id, source_id, document, text, token_start, token_end, "
            "covered_files_json, vector_blob) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(chunk["chunk_id"]),
                source_ids_by_doc[doc_name],
                doc_name,
                str(chunk["text"]),
                int(token_range[0]),
                int(token_range[1]),
                json.dumps(covered, ensure_ascii=False),
                vec_blob,
            ),
        )
