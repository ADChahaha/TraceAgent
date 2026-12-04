"""notebook.sqlite 只读检索与读取实现（预留 source_ids 过滤）。"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Callable

import numpy as np


def natural_sort_key(key: str) -> list[int | str]:
    """提取路径内数字段做自然排序，保留章节与块原文顺序。"""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", key)]


def _source_filter(source_ids: list[int] | None, *, column: str = "source_id") -> tuple[str, list[Any]] | None:
    """构造可选 source_ids SQL 条件；空列表显式表示命中零个来源。"""
    if source_ids is None:
        return "", []
    cleaned = [int(item) for item in source_ids]
    if not cleaned:
        return None
    placeholders = ",".join("?" for _ in cleaned)
    return f" AND {column} IN ({placeholders})", cleaned


def ls_query(conn: sqlite3.Connection, parent_key: str, *, source_ids: list[int] | None = None) -> dict[str, Any]:
    filt = _source_filter(source_ids)
    if filt is None:
        return {"ok": True, "path": parent_key, "entries": [], "text": ""}
    clause, params = filt
    rows = conn.execute(
        f"SELECT name, key, kind, sort_order FROM nodes WHERE parent_key = ?{clause} "
        "ORDER BY sort_order, key",
        (parent_key, *params),
    ).fetchall()
    entries = [
        {"name": row["name"], "path": row["key"], "kind": row["kind"], "order": int(row["sort_order"])}
        for row in rows
    ]
    lines = [f"{entry['name']}/" if entry["kind"] == "dir" else entry["name"] for entry in entries]
    return {"ok": True, "path": parent_key, "entries": entries, "text": "\n".join(lines)}


def grep_query(
    conn: sqlite3.Connection,
    query: str,
    scope: str,
    max_results: int = 20,
    *,
    source_ids: list[int] | None = None,
) -> dict[str, Any]:
    """在块正文按行执行不区分大小写精确字面匹配（避免分词损失条款号与数值）。"""
    filt = _source_filter(source_ids)
    if filt is None:
        return {"ok": True, "query": query, "scope": scope, "output": ""}
    clause, params = filt
    bounded = max(1, min(int(max_results or 20), 50))
    needle = query.lower()
    if scope == "documents":
        rows = conn.execute(
            f"SELECT key, content FROM blocks WHERE 1=1{clause} ORDER BY key",
            params,
        ).fetchall()
    else:
        escaped = scope.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = conn.execute(
            f"SELECT key, content FROM blocks WHERE (key = ? OR key LIKE ? ESCAPE '\\'){clause} ORDER BY key",
            (scope, f"{escaped}/%", *params),
        ).fetchall()

    lines: list[str] = []
    for row in rows:
        key = row["key"]
        for index, line in enumerate(row["content"].splitlines(), start=1):
            if needle in line.lower():
                lines.append(f"{key}:{index}:{line}")
                if len(lines) >= bounded:
                    return {"ok": True, "query": query, "scope": scope, "output": "\n".join(lines)}
    return {"ok": True, "query": query, "scope": scope, "output": "\n".join(lines)}


def read_query(conn: sqlite3.Connection, key: str, *, source_ids: list[int] | None = None) -> str | None:
    filt = _source_filter(source_ids)
    if filt is None:
        return None
    clause, params = filt
    row = conn.execute(
        f"SELECT content FROM blocks WHERE key = ?{clause}",
        (key, *params),
    ).fetchone()
    return str(row["content"]) if row is not None else None


def read_blocks_query(
    conn: sqlite3.Connection, keys: list[str], *, source_ids: list[int] | None = None
) -> list[dict[str, Any]]:
    filt = _source_filter(source_ids)
    if filt is None:
        return [{"key": key, "text": "", "found": False} for key in keys]
    clause, params = filt
    unique = list(dict.fromkeys(keys))
    placeholders = ",".join("?" for _ in unique)
    rows = conn.execute(
        f"SELECT key, content FROM blocks WHERE key IN ({placeholders}){clause}",
        (*unique, *params),
    ).fetchall()
    by_key = {row["key"]: str(row["content"]) for row in rows}
    return [
        {"key": key, "text": by_key.get(key, ""), "found": key in by_key}
        for key in keys
    ]


def search_query(
    conn: sqlite3.Connection,
    dimension: int,
    query_vector: list[float],
    *,
    top_k: int = 5,
    source_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(query_vector, list) or not query_vector:
        raise ValueError("query_vector must be a non-empty float list")
    query = np.asarray(query_vector, dtype=np.float32).reshape(-1)
    if not np.isfinite(query).all():
        raise ValueError("query_vector contains non-finite values")
    norm = float(np.linalg.norm(query))
    if norm <= 0:
        raise ValueError("query_vector norm must be positive")
    query = query / norm

    filt = _source_filter(source_ids)
    if filt is None:
        return []
    clause, params = filt
    rows = conn.execute(
        f"SELECT chunk_id, document, text, token_start, token_end, covered_files_json, vector_blob "
        f"FROM chunks WHERE 1=1{clause} ORDER BY rowid",
        params,
    ).fetchall()
    if not rows or dimension <= 0:
        return []
    if query.shape[0] != dimension:
        raise ValueError("query dimension does not match index vectors")

    matrix = np.frombuffer(b"".join(bytes(r["vector_blob"]) for r in rows), dtype="<f4").reshape(len(rows), dimension)
    scores = matrix @ query
    limit = max(1, min(int(top_k or 5), min(50, len(rows))))
    order = np.argsort(-scores)[:limit]
    results: list[dict[str, Any]] = []
    for pos in order:
        row = rows[int(pos)]
        results.append(
            {
                "score": float(scores[int(pos)]),
                "document": row["document"],
                "chunk_id": row["chunk_id"],
                "text": row["text"],
                "token_range": [int(row["token_start"]), int(row["token_end"])],
                "covered_files": json.loads(row["covered_files_json"]),
            }
        )
    return results


def list_documents_query(
    conn: sqlite3.Connection,
    *,
    source_ids: list[int] | None = None,
    sort_key: Callable[[str], list[int | str]] = natural_sort_key,
) -> list[dict[str, Any]]:
    filt = _source_filter(source_ids)
    if filt is None:
        return []
    clause, params = filt
    rows = conn.execute(
        f"SELECT key, byte_size FROM blocks WHERE 1=1{clause}",
        params,
    ).fetchall()
    items = [{"key": row["key"], "size": int(row["byte_size"])} for row in rows]
    items.sort(key=lambda item: sort_key(item["key"]))
    return items


def full_document_query(
    conn: sqlite3.Connection,
    root_key: str,
    *,
    source_ids: list[int] | None = None,
    sort_key: Callable[[str], list[int | str]] = natural_sort_key,
) -> list[dict[str, str]]:
    filt = _source_filter(source_ids)
    if filt is None:
        return []
    clause, params = filt
    escaped = root_key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute(
        f"SELECT key, content FROM blocks WHERE (key = ? OR key LIKE ? ESCAPE '\\'){clause}",
        (root_key, f"{escaped}/%", *params),
    ).fetchall()
    blocks = [{"key": row["key"], "text": str(row["content"])} for row in rows]
    blocks.sort(key=lambda item: sort_key(item["key"]))
    return blocks
