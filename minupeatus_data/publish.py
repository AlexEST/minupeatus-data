"""Publication to R2 (TZ §5.1 steps 6–8, §7): the database first, then the manifest; keep the newest versions."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

import boto3
from mypy_boto3_s3 import S3Client

from minupeatus_data import config

DB_CONTENT_TYPE = "application/gzip"
MANIFEST_CONTENT_TYPE = "application/json; charset=utf-8"
VERSION_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})\.(\d+)$")
DELETE_BATCH = 1000  # S3 DeleteObjects limit
R2_ENV = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")


class ObjectStore(Protocol):
    def put(self, key: str, body: bytes, content_type: str) -> None: ...

    def keys(self, prefix: str) -> list[str]: ...

    def delete(self, keys: Sequence[str]) -> None: ...


class StoreConfigError(Exception):
    """R2 credentials are missing from the environment."""


class R2Store:
    """Cloudflare R2 through its S3 API (developers.cloudflare.com/r2/examples/aws/boto3)."""

    def __init__(self, account_id: str, access_key_id: str, secret_access_key: str, bucket: str) -> None:
        self._bucket = bucket
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name="auto",
        )

    @staticmethod
    def from_env(env: Mapping[str, str] = os.environ) -> R2Store:
        missing = [name for name in R2_ENV if not env.get(name)]
        if missing:
            raise StoreConfigError(f"missing environment variables: {', '.join(missing)}")
        return R2Store(env["R2_ACCOUNT_ID"], env["R2_ACCESS_KEY_ID"], env["R2_SECRET_ACCESS_KEY"], env["R2_BUCKET"])

    def put(self, key: str, body: bytes, content_type: str) -> None:
        self._client.put_object(Bucket=self._bucket, Key=key, Body=body, ContentType=content_type)

    def keys(self, prefix: str) -> list[str]:
        found: list[str] = []
        for page in self._client.get_paginator("list_objects_v2").paginate(Bucket=self._bucket, Prefix=prefix):
            found.extend(item["Key"] for item in page.get("Contents", []) if "Key" in item)
        return found

    def delete(self, keys: Sequence[str]) -> None:
        for start in range(0, len(keys), DELETE_BATCH):
            batch = keys[start:start + DELETE_BATCH]
            self._client.delete_objects(
                Bucket=self._bucket, Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
            )


@dataclass(frozen=True)
class PublishedFile:
    size_raw: int
    size_gz: int
    sha256_raw: str


def db_key(version: str) -> str:
    return f"{config.DB_KEY_PREFIX}{version}{config.DB_SUFFIX}"


def next_version(previous: str | None, today: date) -> str:
    """'YYYY-MM-DD.N': N counts the versions published on that day."""
    day = today.isoformat()
    match = VERSION_PATTERN.match(previous or "")
    if match and match.group(1) == day:
        return f"{day}.{int(match.group(2)) + 1}"
    return f"{day}.1"


def publish(store: ObjectStore, db_path: Path, version: str, built_at: str, valid_from: date,
            valid_to: date) -> PublishedFile:
    raw = db_path.read_bytes()
    # mtime=0: the same database always gives the same bytes, so a repeated upload changes nothing.
    gz = gzip.compress(raw, compresslevel=config.GZIP_LEVEL, mtime=0)
    published = PublishedFile(size_raw=len(raw), size_gz=len(gz), sha256_raw=hashlib.sha256(raw).hexdigest())
    manifest = {
        "manifest_schema": config.MANIFEST_SCHEMA,
        "data_version": version,
        "db_schema": config.SCHEMA_VERSION,
        "built_at": built_at,
        "valid_from": valid_from.isoformat(),
        "valid_to": valid_to.isoformat(),
        "db": {
            "path": f"{config.PUBLIC_PREFIX}/db/{version}{config.DB_SUFFIX}",
            "size_gz": published.size_gz,
            "size_raw": published.size_raw,
            "sha256_raw": published.sha256_raw,
        },
    }
    store.put(db_key(version), gz, DB_CONTENT_TYPE)
    store.put(config.MANIFEST_KEY, json.dumps(manifest, ensure_ascii=False, indent=2).encode(), MANIFEST_CONTENT_TYPE)
    return published


def _version_order(key: str) -> tuple[str, int] | None:
    name = key.removeprefix(config.DB_KEY_PREFIX).removesuffix(config.DB_SUFFIX)
    match = VERSION_PATTERN.match(name)
    return (match.group(1), int(match.group(2))) if match else None


def prune(store: ObjectStore, keep: int) -> list[str]:
    """Delete every database but the `keep` newest; keys that are not versions are left alone."""
    versions = [(order, key) for key in store.keys(config.DB_KEY_PREFIX) if (order := _version_order(key))]
    doomed = [key for _, key in sorted(versions, reverse=True)[keep:]]
    doomed.sort()
    if doomed:
        store.delete(doomed)
    return doomed
