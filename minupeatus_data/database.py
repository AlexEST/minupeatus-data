"""Writes and reads timetable.db (TZ §6.1 plus the owner's decisions: pattern_stop.flags, coverage)."""

from __future__ import annotations

import hashlib
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from minupeatus_data import offsets
from minupeatus_data.config import SCHEMA_VERSION
from minupeatus_data.timetable import Timetable

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE agency(id INTEGER PRIMARY KEY, name TEXT, url TEXT, phone TEXT);
CREATE TABLE stop_group(id INTEGER PRIMARY KEY, name TEXT, name_norm TEXT, area TEXT, lat REAL, lon REAL);
CREATE TABLE stop(id INTEGER PRIMARY KEY, gtfs_id TEXT, group_id INTEGER, name TEXT, code TEXT, lat REAL, lon REAL);
CREATE TABLE route(id INTEGER PRIMARY KEY, gtfs_id TEXT, agency_id INTEGER, short_name TEXT, long_name TEXT,
                   type INTEGER, authority TEXT, color TEXT);
CREATE TABLE pattern(id INTEGER PRIMARY KEY, route_id INTEGER, direction INTEGER, headsign TEXT, stop_count INTEGER);
CREATE TABLE pattern_stop(pattern_id INTEGER, seq INTEGER, stop_id INTEGER, flags INTEGER,
                          PRIMARY KEY(pattern_id, seq)) WITHOUT ROWID;
CREATE TABLE time_profile(id INTEGER PRIMARY KEY, pattern_id INTEGER, offsets BLOB);
CREATE TABLE service(id INTEGER PRIMARY KEY, days BLOB);
CREATE TABLE trip(id INTEGER PRIMARY KEY, pattern_id INTEGER, profile_id INTEGER, service_id INTEGER,
                  start_sec INTEGER, headsign TEXT);
CREATE TABLE transfer(from_group INTEGER, to_group INTEGER, walk_sec INTEGER);
CREATE TABLE coverage(authority TEXT PRIMARY KEY, valid_from TEXT, valid_to TEXT);
"""

INDEXES = """
CREATE INDEX stop_group_idx ON stop(group_id);
CREATE INDEX pattern_stop_stop_idx ON pattern_stop(stop_id);
CREATE INDEX trip_pattern_idx ON trip(pattern_id, start_sec);
CREATE INDEX stop_group_name_idx ON stop_group(name_norm);
CREATE INDEX route_short_name_idx ON route(short_name);
"""

# meta keys that differ between two builds of the same content; left out of the content hash.
BUILD_SPECIFIC_META = ("data_version", "built_at", "feed_sha256")


@dataclass(frozen=True)
class BuildMeta:
    data_version: str
    built_at: str
    feed_sha256: str


def write_database(timetable: Timetable, build: BuildMeta, path: Path) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO meta VALUES (?, ?)", [
            ("schema_version", str(SCHEMA_VERSION)),
            ("data_version", build.data_version),
            ("built_at", build.built_at),
            ("feed_sha256", build.feed_sha256),
            ("valid_from", timetable.valid_from.isoformat()),
            ("valid_to", timetable.valid_to.isoformat()),
            ("calendar_base", timetable.calendar_base.isoformat()),
        ])
        db.executemany("INSERT INTO agency VALUES (?, ?, ?, ?)",
                       [(a.id, a.name, a.url, a.phone) for a in timetable.agencies])
        db.executemany("INSERT INTO stop_group VALUES (?, ?, ?, ?, ?, ?)",
                       [(g.id, g.name, g.name_norm, g.area, g.lat, g.lon) for g in timetable.groups])
        db.executemany("INSERT INTO stop VALUES (?, ?, ?, ?, ?, ?, ?)",
                       [(s.id, s.gtfs_id, s.group_id, s.name, s.code, s.lat, s.lon) for s in timetable.stops])
        db.executemany("INSERT INTO route VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       [(r.id, r.gtfs_id, r.agency_id, r.short_name, r.long_name, r.route_type, r.authority, r.color)
                        for r in timetable.routes])
        db.executemany("INSERT INTO pattern VALUES (?, ?, ?, ?, ?)",
                       [(p.id, p.route_id, p.direction, p.headsign, len(p.stops)) for p in timetable.patterns])
        db.executemany("INSERT INTO pattern_stop VALUES (?, ?, ?, ?)",
                       [(p.id, seq, stop_id, flags) for p in timetable.patterns
                        for seq, (stop_id, flags) in enumerate(p.stops)])
        db.executemany("INSERT INTO time_profile VALUES (?, ?, ?)",
                       [(p.id, p.pattern_id, p.offsets) for p in timetable.profiles])
        db.executemany("INSERT INTO service VALUES (?, ?)", [(s.id, s.days) for s in timetable.services])
        db.executemany("INSERT INTO trip VALUES (?, ?, ?, ?, ?, ?)",
                       [(t.id, t.pattern_id, t.profile_id, t.service_id, t.start_sec, t.headsign)
                        for t in timetable.trips])
        db.executemany("INSERT INTO transfer VALUES (?, ?, ?)",
                       [(t.from_group, t.to_group, t.walk_sec) for t in timetable.transfers])
        db.executemany("INSERT INTO coverage VALUES (?, ?, ?)",
                       [(c.authority, c.valid_from.isoformat(), c.valid_to.isoformat()) for c in timetable.coverage])
        db.executescript(INDEXES)
        db.commit()
        db.execute("VACUUM")
    finally:
        db.close()


def content_hash(path: Path) -> str:
    """sha256 of every table's rows in a canonical order, without the build-specific meta keys."""
    digest = hashlib.sha256()
    with closing(sqlite3.connect(path)) as db:
        tables = [name for (name,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        for table in tables:
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            order = ", ".join(columns)
            digest.update(f"{table}({order})\n".encode())
            for row in db.execute(f"SELECT * FROM {table} ORDER BY {order}"):
                if table == "meta" and row[0] in BUILD_SPECIFIC_META:
                    continue
                digest.update(repr(row).encode())
                digest.update(b"\n")
    return digest.hexdigest()


def restored_trips(path: Path) -> Counter[tuple[tuple[str, int, int], ...]]:
    """Every trip's (gtfs stop id, arrival, departure) sequence rebuilt from the database (TZ §6.3)."""
    with closing(sqlite3.connect(path)) as db:
        pattern_stops: dict[int, list[str]] = {}
        for pattern_id, gtfs_id in db.execute(
            "SELECT ps.pattern_id, s.gtfs_id FROM pattern_stop ps JOIN stop s ON s.id = ps.stop_id "
            "ORDER BY ps.pattern_id, ps.seq"
        ):
            pattern_stops.setdefault(pattern_id, []).append(gtfs_id)
        profiles: dict[int, bytes] = dict(db.execute("SELECT id, offsets FROM time_profile").fetchall())
        restored: Counter[tuple[tuple[str, int, int], ...]] = Counter()
        for pattern_id, profile_id, start_sec in db.execute("SELECT pattern_id, profile_id, start_sec FROM trip"):
            times = offsets.decode(profiles[profile_id], start_sec)
            restored[tuple((stop, arr, dep) for stop, (arr, dep) in zip(pattern_stops[pattern_id], times))] += 1
    return restored
