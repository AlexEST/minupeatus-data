"""Stage 0: prototype of the compact timetable.db from TZ §6, built to measure its size.

This is a measurement prototype, not the stage 1 pipeline: no quality checks, no tests,
placeholder name normalization. It reads the naive SQLite made by naive_db.py, writes the
compact schema, runs the §6.3 round-trip check over every kept trip, and prints sizes.

Usage: python -I -X utf8 stage0/compact_db.py <naive.sqlite> <out.sqlite> <calendar_base YYYY-MM-DD>
"""

from __future__ import annotations

import math
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

HORIZON_DAYS = 400
GROUP_CLUSTER_RADIUS_M = 1000.0
TRANSFER_RADIUS_M = 300.0
WALK_SPEED_M_PER_S = 1.2
EARTH_RADIUS_M = 6_371_000.0
WEEKDAY_COLUMNS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE agency(id INTEGER PRIMARY KEY, name TEXT, url TEXT, phone TEXT);
CREATE TABLE stop_group(id INTEGER PRIMARY KEY, name TEXT, name_norm TEXT, area TEXT, lat REAL, lon REAL);
CREATE TABLE stop(id INTEGER PRIMARY KEY, gtfs_id TEXT, group_id INTEGER, name TEXT, code TEXT, lat REAL, lon REAL);
CREATE TABLE route(id INTEGER PRIMARY KEY, gtfs_id TEXT, agency_id INTEGER, short_name TEXT, long_name TEXT,
                   type INTEGER, authority TEXT, color TEXT);
CREATE TABLE pattern(id INTEGER PRIMARY KEY, route_id INTEGER, direction INTEGER, headsign TEXT, stop_count INTEGER);
CREATE TABLE pattern_stop(pattern_id INTEGER, seq INTEGER, stop_id INTEGER, PRIMARY KEY(pattern_id, seq)) WITHOUT ROWID;
CREATE TABLE time_profile(id INTEGER PRIMARY KEY, pattern_id INTEGER, offsets BLOB);
CREATE TABLE service(id INTEGER PRIMARY KEY, days BLOB);
CREATE TABLE trip(id INTEGER PRIMARY KEY, pattern_id INTEGER, profile_id INTEGER, service_id INTEGER,
                  start_sec INTEGER, headsign TEXT);
CREATE TABLE transfer(from_group INTEGER, to_group INTEGER, walk_sec INTEGER);
"""

INDEXES = """
CREATE INDEX stop_group_idx ON stop(group_id);
CREATE INDEX pattern_stop_stop_idx ON pattern_stop(stop_id);
CREATE INDEX trip_pattern_idx ON trip(pattern_id, start_sec);
CREATE INDEX stop_group_name_idx ON stop_group(name_norm);
CREATE INDEX route_short_name_idx ON route(short_name);
"""


@dataclass(frozen=True)
class StopTime:
    stop_id: str
    arrival_sec: int
    departure_sec: int
    pickup_type: int
    drop_off_type: int


def parse_gtfs_time(value: str) -> int:
    hours, minutes, seconds = value.strip().split(":")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds)


def parse_gtfs_date(value: str) -> date:
    return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))


def placeholder_normalize(name: str) -> str:
    """Stand-in for Appendix A (lowercase, no diacritics). Same length class, enough for sizing."""
    decomposed = unicodedata.normalize("NFKD", name.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def encode_varint(value: int, out: bytearray) -> None:
    zigzag = (value << 1) ^ (value >> 63)
    while True:
        byte = zigzag & 0x7F
        zigzag >>= 7
        if zigzag:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def decode_varints(blob: bytes) -> list[int]:
    values: list[int] = []
    shift = 0
    accumulator = 0
    for byte in blob:
        accumulator |= (byte & 0x7F) << shift
        if byte & 0x80:
            shift += 7
            continue
        values.append((accumulator >> 1) ^ -(accumulator & 1))
        accumulator = 0
        shift = 0
    return values


def encode_offsets(stop_times: list[StopTime]) -> bytes:
    """Offsets from the first departure, as deltas: arr0, dep0-arr0, arr1-dep0, dep1-arr1, ..."""
    start = stop_times[0].departure_sec
    out = bytearray()
    previous = start
    for st in stop_times:
        encode_varint(st.arrival_sec - previous, out)
        encode_varint(st.departure_sec - st.arrival_sec, out)
        previous = st.departure_sec
    return bytes(out)


def decode_offsets(blob: bytes, start_sec: int) -> list[tuple[int, int]]:
    deltas = decode_varints(blob)
    times: list[tuple[int, int]] = []
    previous = start_sec
    for i in range(0, len(deltas), 2):
        arrival = previous + deltas[i]
        departure = arrival + deltas[i + 1]
        times.append((arrival, departure))
        previous = departure
    return times


def service_bitmaps(connection: sqlite3.Connection, base: date) -> dict[str, bytes]:
    active: dict[str, set[int]] = defaultdict(set)
    for row in connection.execute(f"SELECT service_id, start_date, end_date, {', '.join(WEEKDAY_COLUMNS)} FROM calendar"):
        service_id, start, end = row[0], parse_gtfs_date(row[1]), parse_gtfs_date(row[2])
        weekdays = [flag == "1" for flag in row[3:]]
        for offset in range(HORIZON_DAYS):
            day = base + timedelta(days=offset)
            if start <= day <= end and weekdays[day.weekday()]:
                active[service_id].add(offset)
        active.setdefault(service_id, set())
    for service_id, day_text, exception_type in connection.execute("SELECT service_id, date, exception_type FROM calendar_dates"):
        offset = (parse_gtfs_date(day_text) - base).days
        if not 0 <= offset < HORIZON_DAYS:
            active.setdefault(service_id, set())
            continue
        if exception_type == "1":
            active[service_id].add(offset)
        else:
            active[service_id].discard(offset)
    bitmaps: dict[str, bytes] = {}
    for service_id, offsets in active.items():
        bits = bytearray(HORIZON_DAYS // 8)
        for offset in offsets:
            bits[offset // 8] |= 1 << (offset % 8)
        bitmaps[service_id] = bytes(bits)
    return bitmaps


def group_stops(stops: list[tuple[str, str, str, float, float]]) -> dict[str, int]:
    """(name, stop_area) then single-link cluster at GROUP_CLUSTER_RADIUS_M. Returns stop_id -> group index."""
    by_key: dict[tuple[str, str], list[tuple[str, str, str, float, float]]] = defaultdict(list)
    for stop in stops:
        by_key[(stop[1], stop[2])].append(stop)
    group_of: dict[str, int] = {}
    next_group = 0
    for members in by_key.values():
        parent = list(range(len(members)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                if distance_m(members[i][3], members[i][4], members[j][3], members[j][4]) < GROUP_CLUSTER_RADIUS_M:
                    parent[find(i)] = find(j)
        roots: dict[int, int] = {}
        for i, member in enumerate(members):
            root = find(i)
            if root not in roots:
                roots[root] = next_group
                next_group += 1
            group_of[member[0]] = roots[root]
    return group_of


def load_trips(connection: sqlite3.Connection) -> dict[str, list[StopTime]]:
    trips: dict[str, list[tuple[int, StopTime]]] = defaultdict(list)
    for trip_id, stop_id, seq, arr, dep, pickup, drop_off in connection.execute(
        "SELECT trip_id, stop_id, stop_sequence, arrival_time, departure_time, pickup_type, drop_off_type FROM stop_times"
    ):
        trips[trip_id].append(
            (int(seq), StopTime(stop_id, parse_gtfs_time(arr), parse_gtfs_time(dep), int(pickup or 0), int(drop_off or 0)))
        )
    return {trip_id: [st for _, st in sorted(rows, key=lambda r: r[0])] for trip_id, rows in trips.items()}


def build(naive_path: Path, out_path: Path, base: date) -> None:
    src = sqlite3.connect(naive_path)
    out_path.unlink(missing_ok=True)
    dst = sqlite3.connect(out_path)
    dst.executescript(SCHEMA)

    bitmaps = service_bitmaps(src, base)
    empty_bitmap = bytes(HORIZON_DAYS // 8)
    live_services = {sid for sid, bits in bitmaps.items() if bits != empty_bitmap}

    trips_meta = src.execute("SELECT trip_id, route_id, service_id, direction_id, trip_headsign FROM trips").fetchall()
    stop_times = load_trips(src)
    kept = [t for t in trips_meta if t[2] in live_services and t[0] in stop_times]

    # --- stops & groups (only stops used by kept trips)
    used_stop_ids = {st.stop_id for t in kept for st in stop_times[t[0]]}
    stop_rows = [
        (r[0], r[1], r[2] or "", float(r[3]), float(r[4]), r[5])
        for r in src.execute("SELECT stop_id, stop_name, stop_area, stop_lat, stop_lon, stop_code FROM stops")
        if r[0] in used_stop_ids
    ]
    group_of = group_stops([(r[0], r[1], r[2], r[3], r[4]) for r in stop_rows])
    group_members: dict[int, list[tuple[str, str, str, float, float, str]]] = defaultdict(list)
    for row in stop_rows:
        group_members[group_of[row[0]]].append(row)
    for group_id, members in group_members.items():
        lat = sum(m[3] for m in members) / len(members)
        lon = sum(m[4] for m in members) / len(members)
        dst.execute("INSERT INTO stop_group VALUES (?,?,?,?,?,?)",
                    (group_id, members[0][1], placeholder_normalize(members[0][1]), members[0][2], lat, lon))
    stop_key = {row[0]: i for i, row in enumerate(stop_rows)}
    dst.executemany("INSERT INTO stop VALUES (?,?,?,?,?,?,?)",
                    [(stop_key[r[0]], r[0], group_of[r[0]], r[1], r[5], r[3], r[4]) for r in stop_rows])

    # --- agencies & routes
    agency_key: dict[str, int] = {}
    for i, (aid, name, url, phone) in enumerate(src.execute("SELECT agency_id, agency_name, agency_url, agency_phone FROM agency")):
        agency_key[aid] = i
        dst.execute("INSERT INTO agency VALUES (?,?,?,?)", (i, name, url, phone))
    route_key: dict[str, int] = {}
    used_routes = {t[1] for t in kept}
    for i, r in enumerate(src.execute(
        "SELECT route_id, agency_id, route_short_name, route_long_name, route_type, competent_authority, route_color FROM routes"
    )):
        if r[0] not in used_routes:
            continue
        route_key[r[0]] = i
        dst.execute("INSERT INTO route VALUES (?,?,?,?,?,?,?,?)",
                    (i, r[0], agency_key.get(r[1]), r[2], r[3], int(r[4]), r[5], r[6]))

    # --- patterns, profiles, trips
    pattern_key: dict[tuple[int, int, tuple[str, ...]], int] = {}
    pattern_with_flags: set[tuple[int, int, tuple[str, ...], tuple[tuple[int, int], ...]]] = set()
    pattern_headsigns: dict[int, Counter[str]] = defaultdict(Counter)
    profile_key: dict[tuple[int, bytes], int] = {}
    trip_rows: list[tuple[int, int, str, int, str]] = []
    non_monotonic = 0
    for trip_id, route_id, service_id, direction, headsign in kept:
        sts = stop_times[trip_id]
        stops_seq = tuple(st.stop_id for st in sts)
        pkey = (route_key[route_id], int(direction or 0), stops_seq)
        pattern_id = pattern_key.setdefault(pkey, len(pattern_key))
        pattern_with_flags.add((*pkey, tuple((st.pickup_type, st.drop_off_type) for st in sts)))
        pattern_headsigns[pattern_id][headsign] += 1
        if any(b.arrival_sec < a.departure_sec or b.departure_sec < b.arrival_sec for a, b in zip(sts, sts[1:])):
            non_monotonic += 1
        offsets = encode_offsets(sts)
        profile_id = profile_key.setdefault((pattern_id, offsets), len(profile_key))
        trip_rows.append((pattern_id, profile_id, service_id, sts[0].departure_sec, headsign))

    pattern_headsign = {pid: counts.most_common(1)[0][0] for pid, counts in pattern_headsigns.items()}
    for (route_id, direction, stops_seq), pattern_id in pattern_key.items():
        dst.execute("INSERT INTO pattern VALUES (?,?,?,?,?)",
                    (pattern_id, route_id, direction, pattern_headsign[pattern_id], len(stops_seq)))
        dst.executemany("INSERT INTO pattern_stop VALUES (?,?,?)",
                        [(pattern_id, seq, stop_key[sid]) for seq, sid in enumerate(stops_seq)])
    dst.executemany("INSERT INTO time_profile VALUES (?,?,?)",
                    [(pid, pattern_id, blob) for (pattern_id, blob), pid in profile_key.items()])
    service_key = {sid: i for i, sid in enumerate(sorted(live_services))}
    dst.executemany("INSERT INTO service VALUES (?,?)", [(service_key[s], bitmaps[s]) for s in sorted(live_services)])
    dst.executemany(
        "INSERT INTO trip VALUES (?,?,?,?,?,?)",
        [(i, p, prof, service_key[s], start, None if hs == pattern_headsign[p] else hs)
         for i, (p, prof, s, start, hs) in enumerate(trip_rows)],
    )

    # --- transfers between groups within TRANSFER_RADIUS_M (grid bucketing)
    groups = dst.execute("SELECT id, lat, lon FROM stop_group").fetchall()
    cell_deg = 0.005
    grid: dict[tuple[int, int], list[tuple[int, float, float]]] = defaultdict(list)
    for g in groups:
        grid[(int(g[1] / cell_deg), int(g[2] / (cell_deg * 2)))].append(g)
    transfers: list[tuple[int, int, int]] = []
    for (cx, cy), cell in grid.items():
        neighbours = [n for dx in (-1, 0, 1) for dy in (-1, 0, 1) for n in grid.get((cx + dx, cy + dy), [])]
        for a in cell:
            for b in neighbours:
                if a[0] != b[0]:
                    d = distance_m(a[1], a[2], b[1], b[2])
                    if d < TRANSFER_RADIUS_M:
                        transfers.append((a[0], b[0], round(d / WALK_SPEED_M_PER_S)))
    dst.executemany("INSERT INTO transfer VALUES (?,?,?)", transfers)

    dst.executemany("INSERT INTO meta VALUES (?,?)", [
        ("schema_version", "1"), ("calendar_base", base.isoformat()), ("data_version", "stage0"),
    ])
    dst.executescript(INDEXES)
    dst.commit()
    dst.execute("VACUUM")

    print(f"calendar_base={base} horizon={HORIZON_DAYS} days")
    print(f"services: {len(bitmaps):,} total, {len(live_services):,} active in horizon")
    print(f"trips: {len(trips_meta):,} in feed, {len(kept):,} kept (active in horizon)")
    print(f"stops used: {len(stop_rows):,}; stop groups: {len(group_members):,}")
    print(f"routes: {len(route_key):,}")
    print(f"patterns: {len(pattern_key):,} (with pickup/drop-off flags in the key: {len(pattern_with_flags):,})")
    print(f"pattern_stop rows: {sum(len(k[2]) for k in pattern_key):,}")
    print(f"time_profiles: {len(profile_key):,}")
    print(f"transfers: {len(transfers):,}")
    print(f"trips with non-monotonic times: {non_monotonic:,}")
    dst.close()
    round_trip(src, out_path, kept, stop_times)
    src.close()


def round_trip(src: sqlite3.Connection, compact_path: Path, kept: list[tuple[str, str, str, str, str]],
               stop_times: dict[str, list[StopTime]]) -> None:
    """TZ §6.3: rebuild every kept trip's stop_times from the compact db and compare."""
    db = sqlite3.connect(compact_path)
    pattern_stops: dict[int, list[str]] = defaultdict(list)
    for pattern_id, gtfs_id in db.execute(
        "SELECT ps.pattern_id, s.gtfs_id FROM pattern_stop ps JOIN stop s ON s.id = ps.stop_id ORDER BY ps.pattern_id, ps.seq"
    ):
        pattern_stops[pattern_id].append(gtfs_id)
    profiles = {pid: blob for pid, blob in db.execute("SELECT id, offsets FROM time_profile")}
    mismatches = 0
    rebuilt = db.execute("SELECT id, pattern_id, profile_id, start_sec FROM trip ORDER BY id").fetchall()
    for (trip_id, *_), (_, pattern_id, profile_id, start_sec) in zip(kept, rebuilt):
        times = decode_offsets(profiles[profile_id], start_sec)
        restored = list(zip(pattern_stops[pattern_id], times))
        original = [(st.stop_id, (st.arrival_sec, st.departure_sec)) for st in stop_times[trip_id]]
        if restored != original:
            mismatches += 1
    db.close()
    print(f"round-trip: {len(rebuilt):,} trips rebuilt, {mismatches} mismatches")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]), date.fromisoformat(sys.argv[3]))
