"""Stop groups (TZ §6.2 as decided by the owner: REPORT_stage0.md §12 decision 3, amended in REPORT_stage2.md).

1. A stop with a parent_station belongs to the station's group.
2. A stop with the station's normalized name within GROUP_CLUSTER_RADIUS_M of the station or one of its platforms
   joins that group too (a bus stop "Balti jaam (train station)" next to the platforms).
3. Any other stop: same normalized name, single-link clusters of GROUP_CLUSTER_RADIUS_M, whatever the stop_area —
   stop_area is a municipality or a Tallinn district, and their borders run along streets between two sides of a stop.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from minupeatus_data.config import GROUP_CLUSTER_RADIUS_M
from minupeatus_data.geo import distance_m
from minupeatus_data.gtfs import Stop
from minupeatus_data.normalize import normalize


@dataclass(frozen=True)
class StopGroup:
    name: str
    area: str
    lat: float
    lon: float
    member_ids: tuple[str, ...]


def _clusters(stops: Sequence[Stop], radius_m: float) -> list[list[Stop]]:
    parent = list(range(len(stops)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(stops)):
        for j in range(i + 1, len(stops)):
            if distance_m(stops[i].lat, stops[i].lon, stops[j].lat, stops[j].lon) < radius_m:
                parent[root(i)] = root(j)
    clusters: dict[int, list[Stop]] = defaultdict(list)
    for i, stop in enumerate(stops):
        clusters[root(i)].append(stop)
    return list(clusters.values())


def _most_common_name(stops: Sequence[Stop]) -> str:
    counts = Counter(s.name for s in stops)
    return min(counts, key=lambda name: (-counts[name], name))


def _station_group(station: Stop, members: Sequence[Stop]) -> StopGroup:
    return StopGroup(
        name=station.name,
        area=station.area or members[0].area,
        lat=station.lat,
        lon=station.lon,
        member_ids=tuple(sorted(s.stop_id for s in members)),
    )


def _most_common_area(stops: Sequence[Stop]) -> str:
    """Of the stops that have one: the feed leaves it out here and there."""
    counts = Counter(s.area for s in stops if s.area)
    return min(counts, key=lambda area: (-counts[area], area), default="")


def _named_group(members: Sequence[Stop]) -> StopGroup:
    return StopGroup(
        name=_most_common_name(members),
        area=_most_common_area(members),
        lat=sum(s.lat for s in members) / len(members),
        lon=sum(s.lon for s in members) / len(members),
        member_ids=tuple(sorted(s.stop_id for s in members)),
    )


def _near_station(stop: Stop, station: Stop, platforms: Sequence[Stop]) -> bool:
    return any(distance_m(stop.lat, stop.lon, p.lat, p.lon) < GROUP_CLUSTER_RADIUS_M for p in (station, *platforms))


def group_stops(all_stops: Sequence[Stop], used_ids: set[str]) -> list[StopGroup]:
    """Groups of the used stops, in a stable order (name, area, first member)."""
    stations = {s.stop_id: s for s in all_stops if s.is_station}
    by_station: dict[str, list[Stop]] = defaultdict(list)
    by_name: dict[str, list[Stop]] = defaultdict(list)
    for stop in sorted((s for s in all_stops if s.stop_id in used_ids), key=lambda s: s.stop_id):
        if stop.parent_station in stations:
            by_station[stop.parent_station].append(stop)
        else:
            by_name[normalize(stop.name)].append(stop)

    platforms = {station_id: list(members) for station_id, members in by_station.items()}
    for station_id in sorted(platforms):
        station = stations[station_id]
        same_name = by_name.get(normalize(station.name), [])
        joining = [s for s in same_name if _near_station(s, station, platforms[station_id])]
        by_station[station_id].extend(joining)
        for stop in joining:
            same_name.remove(stop)

    groups = [_station_group(stations[station_id], members) for station_id, members in by_station.items()]
    for members in by_name.values():
        groups.extend(_named_group(cluster) for cluster in _clusters(members, GROUP_CLUSTER_RADIUS_M))
    return sorted(groups, key=lambda g: (normalize(g.name), g.area, g.member_ids))
