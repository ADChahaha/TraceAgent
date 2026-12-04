"""轻量查询编码子进程入口：stdin 短 query JSON -> OpenVINO 编码 -> 1 条归一化 float32 向量。

子进程不导入文档正文、不加载全量向量矩阵、不访问 storage 服务；
父进程只在取消或超时时强杀本进程。
"""

from __future__ import annotations

import json
import sys
from typing import Any

import numpy as np


def _embedder_class():
    from service.file_extraction_agent.core.tools.ov_embedder import OpenVinoQueryEmbedder

    return OpenVinoQueryEmbedder


def handle(request: dict[str, Any]) -> dict[str, Any]:
    """处理单次短文本 query 编码请求，输出归一化向量列表。"""
    operation = request.get("operation")
    if operation != "encode_query":
        return _error(f"unknown operation: {operation}")
    args = request.get("args")
    args = args if isinstance(args, dict) else {}
    model_id = str(args.get("model_id") or request.get("model_id") or "").strip()
    query = args.get("query") if "query" in args else request.get("query")
    if not model_id:
        return _error("model_id is required")
    if not isinstance(query, str) or not query.strip():
        return _error("query is required")
    try:
        embedder = _embedder_class()(model_id)
        vector = np.asarray(embedder.encode([query]), dtype=np.float32).reshape(-1)
        if not np.isfinite(vector).all():
            return _error("query vector contains non-finite values")
        norm = float(np.linalg.norm(vector))
        if norm <= 0:
            return _error("query vector is empty")
        normalized = (vector / norm).astype(np.float32)
        return {"ok": True, "vector": [float(v) for v in normalized.tolist()]}
    except Exception as exc:  # noqa: BLE001 - 子进程边界统一转错误响应
        return _error(str(exc))


def _error(message: str) -> dict[str, Any]:
    return {"ok": False, "errors": [{"message": message}]}


def main() -> int:
    raw = sys.stdin.buffer.read()
    try:
        request = json.loads(raw.decode("utf-8"))
        if not isinstance(request, dict):
            raise ValueError("request must be a JSON object")
        response = handle(request)
    except Exception as exc:  # noqa: BLE001 - 子进程边界统一转错误响应
        response = _error(str(exc))
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
