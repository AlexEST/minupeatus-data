"""state/last_build.json (TZ §5.1 step 9): the last published version and the last check.

Committed by the workflow after every run: it is the build journal, and its commits keep the repository
active so GitHub does not switch the schedule off.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from minupeatus_data.quality import Counts

OUTCOMES = ("published", "unchanged")


class StateFormatError(Exception):
    """last_build.json is not what this version of the pipeline writes."""


@dataclass(frozen=True)
class Published:
    data_version: str
    content_sha256: str
    feed_sha256: str
    built_at: str
    calendar_base: str
    valid_from: str
    valid_to: str
    size_raw: int
    size_gz: int
    sha256_raw: str
    counts: Counts


@dataclass(frozen=True)
class LastCheck:
    at: str
    feed_sha256: str
    outcome: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class BuildState:
    published: Published | None
    last_check: LastCheck | None


EMPTY_STATE = BuildState(published=None, last_check=None)


def _published(raw: dict[str, Any]) -> Published:
    counts = raw["counts"]
    return Published(
        data_version=str(raw["data_version"]),
        content_sha256=str(raw["content_sha256"]),
        feed_sha256=str(raw["feed_sha256"]),
        built_at=str(raw["built_at"]),
        calendar_base=str(raw["calendar_base"]),
        valid_from=str(raw["valid_from"]),
        valid_to=str(raw["valid_to"]),
        size_raw=int(raw["size_raw"]),
        size_gz=int(raw["size_gz"]),
        sha256_raw=str(raw["sha256_raw"]),
        counts=Counts(stops=int(counts["stops"]), routes=int(counts["routes"]), trips=int(counts["trips"])),
    )


def _last_check(raw: dict[str, Any]) -> LastCheck:
    outcome = str(raw["outcome"])
    if outcome not in OUTCOMES:
        raise StateFormatError(f"unknown outcome {outcome!r}")
    return LastCheck(str(raw["at"]), str(raw["feed_sha256"]), outcome, tuple(str(w) for w in raw["warnings"]))


def load_state(path: Path) -> BuildState:
    if not path.exists():
        return EMPTY_STATE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return BuildState(
            published=_published(raw["published"]) if raw.get("published") else None,
            last_check=_last_check(raw["last_check"]) if raw.get("last_check") else None,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise StateFormatError(f"{path}: {error!r}") from error


def save_state(path: Path, state: BuildState) -> None:
    def published(p: Published) -> dict[str, Any]:
        return {
            "data_version": p.data_version, "content_sha256": p.content_sha256, "feed_sha256": p.feed_sha256,
            "built_at": p.built_at, "calendar_base": p.calendar_base, "valid_from": p.valid_from,
            "valid_to": p.valid_to, "size_raw": p.size_raw, "size_gz": p.size_gz, "sha256_raw": p.sha256_raw,
            "counts": {"stops": p.counts.stops, "routes": p.counts.routes, "trips": p.counts.trips},
        }

    def last_check(c: LastCheck) -> dict[str, Any]:
        return {"at": c.at, "feed_sha256": c.feed_sha256, "outcome": c.outcome, "warnings": list(c.warnings)}

    document = {
        "published": published(state.published) if state.published else None,
        "last_check": last_check(state.last_check) if state.last_check else None,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
