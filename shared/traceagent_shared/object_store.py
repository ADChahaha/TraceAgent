"""通用对象存储接口（S3 语义）与 boto3 实现。

业务代码只依赖 ObjectStore 接口（bucket + key 语义），不依赖具体实现。当前实现为
S3ObjectStore：通过 boto3 访问 storage 服务（或任何 S3 兼容 endpoint）的 S3 API。

资源定位统一用 s3://<bucket>[/<key>] 形式表达（parse_resource_path），
写侧和读侧都用它解析出 bucket 与 key。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import boto3
from botocore.handlers import add_expect_header

from traceagent_shared.config import get_optional_str, get_str, load_config, resolve_storage_endpoint


@dataclass(frozen=True)
class ResourceRef:
    """资源定位项：type（raw/documents/index）+ location（s3:// URL）。"""

    type: str
    location: str


class ObjectStore(Protocol):
    """对象存储的 S3 语义接口。"""

    def create_bucket(self, bucket: str) -> None: ...
    def put_object(self, bucket: str, key: str, data: bytes, content_type: str | None = None) -> None: ...
    def get_object(self, bucket: str, key: str) -> bytes | None: ...
    def head_object(self, bucket: str, key: str) -> dict | None: ...
    def delete_object(self, bucket: str, key: str) -> None: ...
    def list_objects(self, bucket: str, prefix: str = "") -> list[str]: ...


class S3ObjectStore:
    """boto3 实现的 S3 兼容对象存储客户端。"""

    def __init__(self, *, endpoint_url: str | None = None, bucket_prefix: str = "") -> None:
        config = load_config()
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=get_str(config, "storage", "access_key", "S3_ACCESS_KEY", "minioadmin"),
            aws_secret_access_key=get_str(config, "storage", "secret_key", "S3_SECRET_KEY", "minioadmin"),
            region_name="us-east-1",
        )
        # 写入内容已是 bytes，直接发送，避免兼容端点的 100 Continue 超时等待。
        self._client.meta.events.unregister("before-call.s3", add_expect_header)
        self.bucket_prefix = bucket_prefix

    def _bucket(self, bucket: str) -> str:
        return f"{self.bucket_prefix}{bucket}" if self.bucket_prefix else bucket

    def create_bucket(self, bucket: str) -> None:
        self._client.create_bucket(Bucket=self._bucket(bucket))

    def put_object(self, bucket: str, key: str, data: bytes, content_type: str | None = None) -> None:
        kwargs = {"Bucket": self._bucket(bucket), "Key": key, "Body": data}
        if content_type:
            kwargs["ContentType"] = content_type
        self._client.put_object(**kwargs)

    def get_object(self, bucket: str, key: str) -> bytes | None:
        try:
            response = self._client.get_object(Bucket=self._bucket(bucket), Key=key)
        except self._client.exceptions.NoSuchKey:
            return None
        return response["Body"].read()

    def head_object(self, bucket: str, key: str) -> dict | None:
        try:
            response = self._client.head_object(Bucket=self._bucket(bucket), Key=key)
        except self._client.exceptions.ClientError:
            return None
        return {"size": response.get("ContentLength")}

    def delete_object(self, bucket: str, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket(bucket), Key=key)

    def list_objects(self, bucket: str, prefix: str = "") -> list[str]:
        response = self._client.list_objects_v2(Bucket=self._bucket(bucket), Prefix=prefix)
        return [item["Key"] for item in response.get("Contents", [])]


def build_s3_object_store() -> S3ObjectStore:
    """按 config.toml 与环境变量构造默认 S3ObjectStore。

    S3_ENDPOINT_URL / [storage].endpoint_url：storage 服务地址，缺省推导为本地 storage 地址。
    S3_BUCKET_PREFIX / [storage].bucket_prefix：可选桶名前缀。
    """
    config = load_config()
    return S3ObjectStore(
        endpoint_url=resolve_storage_endpoint(config),
        bucket_prefix=get_optional_str(config, "storage", "bucket_prefix", "S3_BUCKET_PREFIX") or "",
    )


def parse_resource_path(resource_path: str) -> tuple[str, str]:
    """解析 s3://<bucket>[/<key>] -> (bucket, key)。

    bucket 必填；key 可省略，缺省为空串（指向资源根）。非 s3:// 前缀抛 ValueError。
    """
    if not isinstance(resource_path, str) or not resource_path.startswith("s3://"):
        raise ValueError(f"resource_path must be an s3:// URL: {resource_path!r}")
    remainder = resource_path[len("s3://"):]
    if not remainder or remainder.startswith("/"):
        raise ValueError(f"resource_path must include a bucket: {resource_path!r}")
    first_slash = remainder.find("/")
    if first_slash == -1:
        return remainder, ""
    bucket = remainder[:first_slash]
    key = remainder[first_slash + 1:].lstrip("/")
    return bucket, key


__all__ = [
    "ObjectStore",
    "S3ObjectStore",
    "build_s3_object_store",
    "parse_resource_path",
]