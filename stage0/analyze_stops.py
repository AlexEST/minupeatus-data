"""Stage 0: compare stop grouping strategies from TZ §6.2.

A: group by (stop_name, stop_area)            — feed has stop_area
B: group by (stop_name, 250 m single-link cluster) — fallback without stop_area

Reports group counts and how spread out the groups are.

Usage: python -I -X utf8 stage0/analyze_stops.py <naive.sqlite>
"""

from __future__ import annotations

import math
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass

EARTH_RADIUS_M = 6_371_000.0
CLUSTER_RADIUS_M = 250.0
SPREAD_THRESHOLDS_M = (250, 500, 1000, 3000)


@dataclass(frozen=True)
class Stop:
    stop_id: str
    name: str
    area: str
    lat: float
    lon: float


def distance_m(a: Stop, b: Stop) -> float:
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat = lat2 - lat1
    dlon = math.radians(b.lon - a.lon)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def spread_m(stops: list[Stop]) -> float:
    return max((distance_m(a, b) for i, a in enumerate(stops) for b in stops[i + 1 :]), default=0.0)


def cluster(stops: list[Stop], radius_m: float) -> list[list[Stop]]:
    """Single-link clustering: stops closer than radius_m end up in one cluster."""
    parent = list(range(len(stops)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(stops)):
        for j in range(i + 1, len(stops)):
            if distance_m(stops[i], stops[j]) < radius_m:
                parent[find(i)] = find(j)
    clusters: dict[int, list[Stop]] = defaultdict(list)
    for i, stop in enumerate(stops):
        clusters[find(i)].append(stop)
    return list(clusters.values())


def load_used_stops(connection: sqlite3.Connection) -> list[Stop]:
    rows = connection.execute(
        """
        SELECT s.stop_id, s.stop_name, s.stop_area, s.stop_lat, s.stop_lon
        FROM stops s
        WHERE s.stop_id IN (SELECT DISTINCT stop_id FROM stop_times)
        """
    ).fetchall()
    return [Stop(r[0], r[1], r[2], float(r[3]), float(r[4])) for r in rows]


def describe(label: str, groups: list[list[Stop]]) -> None:
    sizes = [len(g) for g in groups]
    spreads = [spread_m(g) for g in groups]
    print(f"{label}: {len(groups):,} groups, max size {max(sizes)}, "
          f"avg size {sum(sizes) / len(sizes):.2f}")
    for threshold in SPREAD_THRESHOLDS_M:
        over = sum(1 for s in spreads if s > threshold)
        print(f"   groups wider than {threshold:>5} m: {over:,}")
    worst = sorted(zip(spreads, groups), key=lambda pair: -pair[0])[:8]
    for spread, group in worst:
        print(f"   widest: {group[0].name!r} / {group[0].area!r}: {len(group)} stops, {spread:,.0f} m")


def main(db_path: str) -> None:
    connection = sqlite3.connect(db_path)
    stops = load_used_stops(connection)
    all_stops = connection.execute("SELECT count(*) FROM stops").fetchone()[0]
    print(f"stops in stops.txt: {all_stops:,}; used by stop_times: {len(stops):,}")
    print(f"empty stop_area among used: {sum(1 for s in stops if not s.area):,}")

    by_name_area: dict[tuple[str, str], list[Stop]] = defaultdict(list)
    by_name: dict[str, list[Stop]] = defaultdict(list)
    for stop in stops:
        by_name_area[(stop.name, stop.area)].append(stop)
        by_name[stop.name].append(stop)

    describe("A (name, stop_area)", list(by_name_area.values()))

    clustered = [c for same_name in by_name.values() for c in cluster(same_name, CLUSTER_RADIUS_M)]
    describe(f"B (name, {CLUSTER_RADIUS_M:.0f} m cluster)", clustered)

    a_then_cluster = [c for g in by_name_area.values() for c in cluster(g, 1000.0)]
    describe("A+ (name, stop_area, then 1000 m cluster)", a_then_cluster)

    names_in_many_areas = sum(1 for g in by_name.values() if len({s.area for s in g}) > 1)
    print(f"distinct names: {len(by_name):,}; names used in >1 stop_area: {names_in_many_areas:,}")


if __name__ == "__main__":
    main(sys.argv[1])
