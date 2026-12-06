"""Stop groups (TZ §6.2 as decided by the owner, REPORT_stage0.md §12 decision 3).

1. A stop with a parent_station belongs to the station's group.
2. Any other stop: same normalized name and same stop_area, split into single-link clusters of
   GROUP_CLUSTER_RADIUS_M (stop_area is a municipality, so one name can mean villages far apart).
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


def _named_group(members: Sequence[Stop]) -> StopGroup:
    return StopGroup(
        name=_most_common_name(members),
        area=members[0].area,
        lat=sum(s.lat for s in members) / len(members),
        lon=sum(s.lon for s in members) / len(members),
        member_ids=tuple(sorted(s.stop_id for s in members)),
    )


def group_stops(all_stops: Sequence[Stop], used_ids: set[str]) -> list[StopGroup]:
    """Groups of the used stops, in a stable order (name, area, first member)."""
    stations = {s.stop_id: s for s in all_stops if s.is_station}
    by_station: dict[str, list[Stop]] = defaultdict(list)
    by_name_area: dict[tuple[str, str], list[Stop]] = defaultdict(list)
    for stop in sorted((s for s in all_stops if s.stop_id in used_ids), key=lambda s: s.stop_id):
        if stop.parent_station in stations:
            by_station[stop.parent_station].append(stop)
        else:
            by_name_area[(normalize(stop.name), stop.area)].append(stop)

    groups = [_station_group(stations[station_id], members) for station_id, members in by_station.items()]
    for members in by_name_area.values():
        groups.extend(_named_group(cluster) for cluster in _clusters(members, GROUP_CLUSTER_RADIUS_M))
    return sorted(groups, key=lambda g: (normalize(g.name), g.area, g.member_ids))
