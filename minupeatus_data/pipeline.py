"""The nightly build (TZ §5.1): download → check → build → check → publish if changed → record.

python -m minupeatus_data.pipeline [--feed PATH] [--today YYYY-MM-DD] [--publish]

Without --publish it is a dry run: the database is built and checked in the work directory, nothing is
uploaded and the state file is not touched.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from minupeatus_data import config
from minupeatus_data.database import BuildMeta, content_hash, write_database
from minupeatus_data.gtfs import FeedFormatError, read_feed
from minupeatus_data.publish import ObjectStore, R2Store, next_version, prune, publish
from minupeatus_data.quality import (
    PRODUCTION_LIMITS,
    Counts,
    QualityLimits,
    check_feed,
    check_round_trip,
    check_timetable,
)
from minupeatus_data.services import calendar_base_for
from minupeatus_data.state import BuildState, LastCheck, Published, load_state, save_state
from minupeatus_data.timetable import EmptyTimetableError, build_timetable

DEFAULT_STATE = Path("state/last_build.json")
DEFAULT_WORK = Path("work/build")
DB_FILE = "timetable.db"
FEED_FILE = "feed.zip"
HASH_CHUNK = 1 << 20


class BuildFailed(Exception):
    """A quality check failed; nothing was published."""

    def __init__(self, failures: list[str]) -> None:
        super().__init__("; ".join(failures))
        self.failures = tuple(failures)


@dataclass(frozen=True)
class RunInput:
    feed_path: Path
    today: date
    now: str  # build time, ISO 8601 UTC
    state_path: Path
    work_dir: Path
    store: ObjectStore | None  # None: dry run
    limits: QualityLimits


@dataclass(frozen=True)
class RunResult:
    outcome: str  # "published", "unchanged" or "dry-run"
    data_version: str
    warnings: tuple[str, ...]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def run(job: RunInput) -> RunResult:
    feed_sha256 = sha256_file(job.feed_path)
    feed = read_feed(job.feed_path)
    failures = check_feed(feed)
    if failures:
        raise BuildFailed(failures)

    base = calendar_base_for(job.today)
    try:
        timetable = build_timetable(feed, base)
    except EmptyTimetableError as error:
        raise BuildFailed([str(error)]) from error

    state = load_state(job.state_path)
    previous = state.published
    version = next_version(previous.data_version if previous else None, job.today)
    job.work_dir.mkdir(parents=True, exist_ok=True)
    db_path = job.work_dir / DB_FILE
    write_database(timetable, BuildMeta(version, job.now, feed_sha256), db_path)

    report = check_timetable(timetable, job.today, previous.counts if previous else None, job.limits)
    failures = list(report.failures) + check_round_trip(db_path, feed, base)
    if failures:
        raise BuildFailed(failures)
    if job.store is None:
        return RunResult("dry-run", version, report.warnings)

    content = content_hash(db_path)
    if previous is not None and previous.content_sha256 == content:
        save_state(job.state_path, BuildState(previous, LastCheck(job.now, feed_sha256, "unchanged", report.warnings)))
        return RunResult("unchanged", previous.data_version, report.warnings)

    uploaded = publish(job.store, db_path, version, job.now, timetable.valid_from, timetable.valid_to)
    prune(job.store, keep=config.KEEP_VERSIONS)
    published = Published(
        data_version=version,
        content_sha256=content,
        feed_sha256=feed_sha256,
        built_at=job.now,
        calendar_base=base.isoformat(),
        valid_from=timetable.valid_from.isoformat(),
        valid_to=timetable.valid_to.isoformat(),
        size_raw=uploaded.size_raw,
        size_gz=uploaded.size_gz,
        sha256_raw=uploaded.sha256_raw,
        counts=Counts.of(timetable),
    )
    save_state(job.state_path, BuildState(published, LastCheck(job.now, feed_sha256, "published", report.warnings)))
    return RunResult("published", version, report.warnings)


def download(url: str, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=config.FEED_DOWNLOAD_TIMEOUT_S) as response, partial.open("wb") as out:
        while chunk := response.read(HASH_CHUNK):
            out.write(chunk)
    partial.replace(target)
    return target


def _annotate(level: str, message: str) -> None:
    """GitHub Actions shows ::warning:: / ::error:: lines on the run's summary page."""
    prefix = f"::{level}::" if os.environ.get("GITHUB_ACTIONS") == "true" else f"{level}: "
    print(prefix + message, file=sys.stderr if level == "error" else sys.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--feed", type=Path, help="a GTFS zip on disk instead of downloading the feed")
    parser.add_argument("--today", type=date.fromisoformat, help="the Tallinn date of the build (default: now)")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--work", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--publish", action="store_true", help="upload to R2 (R2_* environment variables)")
    args = parser.parse_args(argv)

    now = datetime.now(UTC)
    today: date = args.today or now.astimezone(ZoneInfo(config.TIMEZONE)).date()
    feed_path: Path = args.feed or download(config.FEED_URL, args.work / FEED_FILE)
    job = RunInput(
        feed_path=feed_path,
        today=today,
        now=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        state_path=args.state,
        work_dir=args.work,
        store=R2Store.from_env() if args.publish else None,
        limits=PRODUCTION_LIMITS,
    )
    try:
        result = run(job)
    except (FeedFormatError, BuildFailed) as error:
        failures = error.failures if isinstance(error, BuildFailed) else (str(error),)
        for failure in failures:
            _annotate("error", failure)
        return 1
    for warning in result.warnings:
        _annotate("warning", warning)
    print(f"{result.outcome}: {result.data_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
