from __future__ import annotations

from collections.abc import Sequence


class FakeStore:
    """An object store in memory that remembers what was done to it, in order."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.log: list[str] = []

    def put(self, key: str, body: bytes, content_type: str) -> None:
        self.objects[key] = (body, content_type)
        self.log.append(f"put {key}")

    def keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.objects if k.startswith(prefix))

    def delete(self, keys: Sequence[str]) -> None:
        for key in keys:
            del self.objects[key]
            self.log.append(f"delete {key}")
