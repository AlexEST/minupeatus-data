"""Stage 0: facts about the feed used in REPORT_stage0.md that are not covered by the other scripts.

Usage: python -I -X utf8 stage0/feed_facts.py <regional_dir> <naive.sqlite> <compact.sqlite> <calendar_base YYYY-MM-DD>
"""

from __future__ import annotations

import csv
import gzip
import io
import sqlite3
import sys
import tempfile
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

WEEKDAY_COLUMNS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
HORIZON_DAYS = 400
SAMPLE_MONDAYS = (date(2026, 12, 7), date(2027, 1, 4), date(2027, 3, 1))


def read_member(archive: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.TextIOWrapper(archive.open(name), encoding="utf-8-sig")))


def regional_validity(regional_dir: Path) -> None:
    print("## regional feeds: feed_info validity")
    for path in sorted(regional_dir.glob("*.zip")):
        with zipfile.ZipFile(path) as archive:
            info = read_member(archive, "feed_info.txt")[0]
        print(f"{path.stem:<14} {info['feed_start_date']}..{info['feed_end_date']}  {info['feed_version']}")


def naive_facts(naive: sqlite3.Connection) -> None:
    queries = {
        "pickup/drop_off types": "SELECT pickup_type, drop_off_type, count(*) FROM stop_times GROUP BY 1, 2",
        "times >= 24:00:00, max": "SELECT count(*), max(departure_time) FROM stop_times WHERE departure_time >= '24:00:00'",
        "arrival != departure": "SELECT count(*) FROM stop_times WHERE arrival_time <> departure_time",
        "route types": "SELECT route_type, count(*) FROM routes GROUP BY 1",
        "routes / distinct short names": "SELECT count(*), count(DISTINCT route_short_name) FROM routes",
        "stations (location_type=1) / children": "SELECT sum(location_type='1'), sum(parent_station<>'') FROM stops",
        "stops with '(' in name": "SELECT count(*) FROM stops WHERE stop_name LIKE '%(%'",
        "stops with stop_desc": "SELECT count(*) FROM stops WHERE stop_desc <> ''",
        "distinct stop_area / authority": "SELECT count(DISTINCT stop_area), count(DISTINCT authority) FROM stops",
        "trip_id unique": "SELECT count(*) = count(DISTINCT trip_id) FROM trips",
    }
    print("## naive db facts")
    for label, sql in queries.items():
        print(f"{label}: {naive.execute(sql).fetchall()}")


def active_trips_naive(naive: sqlite3.Connection, day: date) -> int:
    ds = day.strftime("%Y%m%d")
    weekday = WEEKDAY_COLUMNS[day.weekday()]
    row: tuple[int] = naive.execute(
        f"""
        WITH active AS (
          SELECT service_id FROM calendar
          WHERE start_date <= :d AND end_date >= :d AND {weekday} = '1'
            AND service_id NOT IN (SELECT service_id FROM calendar_dates WHERE date = :d AND exception_type = '2')
          UNION SELECT service_id FROM calendar_dates WHERE date = :d AND exception_type = '1')
        SELECT count(*) FROM trips WHERE service_id IN active
        """,
        {"d": ds},
    ).fetchone()
    return row[0]


def is_active(bitmap: bytes, offset: int) -> bool:
    return bool(bitmap[offset // 8] >> (offset % 8) & 1)


def calendar_cross_check(naive: sqlite3.Connection, compact: sqlite3.Connection, base: date) -> None:
    """Independent check of the service bitmaps: per-day trip counts straight from GTFS vs compact."""
    bitmaps = dict(compact.execute("SELECT id, days FROM service").fetchall())
    trip_services = [sid for (sid,) in compact.execute("SELECT service_id FROM trip")]
    mismatched_days = 0
    for offset in range(HORIZON_DAYS):
        day = base + timedelta(days=offset)
        expected = active_trips_naive(naive, day)
        actual = sum(1 for sid in trip_services if is_active(bitmaps[sid], offset))
        if expected != actual:
            mismatched_days += 1
    print(f"## calendar cross-check: {HORIZON_DAYS} days, {mismatched_days} days with mismatching trip counts")


def coverage_by_authority(compact: sqlite3.Connection, base: date) -> None:
    bitmaps = dict(compact.execute("SELECT id, days FROM service").fetchall())
    trips_per_day: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for authority, service_id, count in compact.execute(
        """SELECT r.authority, t.service_id, count(*) FROM trip t
           JOIN pattern p ON p.id = t.pattern_id JOIN route r ON r.id = p.route_id GROUP BY 1, 2"""
    ):
        for offset in range(HORIZON_DAYS):
            if is_active(bitmaps[service_id], offset):
                trips_per_day[authority][offset] += count
    print("## coverage by competent_authority: last active day; trips on " + ", ".join(map(str, SAMPLE_MONDAYS)))
    for authority, per_day in sorted(trips_per_day.items(), key=lambda kv: max(kv[1])):
        last = base + timedelta(days=max(per_day))
        samples = [per_day.get((d - base).days, 0) for d in SAMPLE_MONDAYS]
        print(f"{authority or '(empty)':<20} {last}  {samples}")
    totals = [sum(per_day.get((d - base).days, 0) for per_day in trips_per_day.values()) for d in SAMPLE_MONDAYS]
    print(f"{'TOTAL':<20} {'':<10}  {totals}")


def duplicate_trips(compact: sqlite3.Connection) -> None:
    stops_of: dict[int, list[int]] = defaultdict(list)
    for pattern_id, stop_id in compact.execute("SELECT pattern_id, stop_id FROM pattern_stop ORDER BY pattern_id, seq"):
        stops_of[pattern_id].append(stop_id)
    profiles = dict(compact.execute("SELECT id, offsets FROM time_profile").fetchall())
    services = dict(compact.execute("SELECT id, days FROM service").fetchall())
    seen: dict[tuple[tuple[int, ...], bytes, int, bytes], int] = defaultdict(int)
    for pattern_id, profile_id, service_id, start in compact.execute(
        "SELECT pattern_id, profile_id, service_id, start_sec FROM trip"
    ):
        seen[(tuple(stops_of[pattern_id]), profiles[profile_id], start, services[service_id])] += 1
    print(f"## exact duplicate trips (same stops, times, days): {sum(n - 1 for n in seen.values() if n > 1)}")


def table_sizes(compact_path: Path) -> None:
    """Size of each table with its own indexes, copied alone into an empty db (dbstat is not compiled in)."""
    source = sqlite3.connect(compact_path)
    tables = [name for (name,) in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    print("## compact table sizes (table + its indexes, raw / gzip -9)")
    with tempfile.TemporaryDirectory() as tmp:
        for table in tables:
            single = Path(tmp) / f"{table}.sqlite"
            target = sqlite3.connect(single)
            target.execute("ATTACH ? AS src", (str(compact_path),))
            for (sql,) in source.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name = ? AND sql IS NOT NULL ORDER BY type DESC", (table,)
            ):
                target.execute(sql)
                if sql.startswith("CREATE TABLE"):
                    target.execute(f"INSERT INTO main.{table} SELECT * FROM src.{table}")
            target.commit()
            target.execute("DETACH src")
            target.execute("VACUUM")
            target.close()
            raw = single.read_bytes()
            print(f"{table:<14} {len(raw):>10,} {len(gzip.compress(raw, 9)):>10,}")
    source.close()


def main(argv: list[str]) -> None:
    regional_dir, naive_path, compact_path = Path(argv[1]), Path(argv[2]), Path(argv[3])
    base = date.fromisoformat(argv[4])
    naive = sqlite3.connect(naive_path)
    compact = sqlite3.connect(compact_path)
    regional_validity(regional_dir)
    naive_facts(naive)
    calendar_cross_check(naive, compact, base)
    coverage_by_authority(compact, base)
    duplicate_trips(compact)
    table_sizes(compact_path)


if __name__ == "__main__":
    main(sys.argv)
