"""The compact timetable (TZ §6): patterns, time profiles and trips as four numbers.

Pure: Feed in, Timetable out. Stop groups and lines have numbers that outlive one file (numbers.py); every other id
is assigned from a sorted natural key, so the same feed content gives the same rows whatever order the feed lists them
in (TZ §5.1 step 5 compares content hashes).
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from minupeatus_data import offsets
from minupeatus_data.config import TRANSFER_RADIUS_M, WALK_SPEED_M_PER_S
from minupeatus_data.geo import EARTH_RADIUS_M, distance_m
from minupeatus_data.grouping import group_stops
from minupeatus_data.gtfs import Feed, StopTime, Trip
from minupeatus_data.normalize import normalize
from minupeatus_data.numbers import group_number, line_numbers
from minupeatus_data.services import active_offsets, service_bitmaps

DROP_OFF_SHIFT = 2
# Estonia lies below 60° N: a longitude cell sized for 60° is at least TRANSFER_RADIUS_M wide everywhere.
GRID_LATITUDE_DEG = 60.0


class EmptyTimetableError(Exception):
    """No trip of the feed runs within the horizon."""


def encode_flags(pickup_type: int, drop_off_type: int) -> int:
    """pattern_stop.flags: GTFS pickup_type in bits 0–1, drop_off_type in bits 2–3."""
    return pickup_type | (drop_off_type << DROP_OFF_SHIFT)


@dataclass(frozen=True)
class AgencyRow:
    id: int
    name: str
    url: str
    phone: str


@dataclass(frozen=True)
class GroupRow:
    id: int
    name: str
    name_norm: str
    area: str
    lat: float
    lon: float


@dataclass(frozen=True)
class StopRow:
    id: int
    gtfs_id: str
    group_id: int
    name: str
    code: str
    lat: float
    lon: float


@dataclass(frozen=True)
class RouteRow:
    id: int
    gtfs_id: str
    agency_id: int | None
    short_name: str
    long_name: str
    route_type: int
    authority: str
    color: str


@dataclass(frozen=True)
class PatternRow:
    id: int
    route_id: int
    direction: int
    headsign: str
    stops: tuple[tuple[int, int], ...]  # (stop row id, flags) in order


@dataclass(frozen=True)
class ProfileRow:
    id: int
    pattern_id: int
    offsets: bytes


@dataclass(frozen=True)
class ServiceRow:
    id: int
    days: bytes


@dataclass(frozen=True)
class TripRow:
    id: int
    pattern_id: int
    profile_id: int
    service_id: int
    start_sec: int
    headsign: str | None  # None when it equals the pattern's headsign


@dataclass(frozen=True)
class TransferRow:
    from_group: int
    to_group: int
    walk_sec: int


@dataclass(frozen=True)
class CoverageRow:
    authority: str
    valid_from: date
    valid_to: date


@dataclass(frozen=True)
class Timetable:
    calendar_base: date
    valid_from: date
    valid_to: date
    agencies: tuple[AgencyRow, ...]
    groups: tuple[GroupRow, ...]
    stops: tuple[StopRow, ...]
    routes: tuple[RouteRow, ...]
    patterns: tuple[PatternRow, ...]
    profiles: tuple[ProfileRow, ...]
    services: tuple[ServiceRow, ...]
    trips: tuple[TripRow, ...]
    transfers: tuple[TransferRow, ...]
    coverage: tuple[CoverageRow, ...]


PatternKey = tuple[int, int, tuple[tuple[int, int], ...]]


def _ids(keys: Sequence[str]) -> dict[str, int]:
    return {key: i for i, key in enumerate(sorted(set(keys)), start=1)}


def _most_common(values: Sequence[str]) -> str:
    counts = Counter(values)
    return min(counts, key=lambda value: (-counts[value], value))


def _transfers(groups: Sequence[GroupRow]) -> list[TransferRow]:
    cell_lat = math.degrees(TRANSFER_RADIUS_M / EARTH_RADIUS_M)
    cell_lon = cell_lat / math.cos(math.radians(GRID_LATITUDE_DEG))
    grid: dict[tuple[int, int], list[GroupRow]] = defaultdict(list)
    for group in groups:
        grid[(math.floor(group.lat / cell_lat), math.floor(group.lon / cell_lon))].append(group)
    transfers: list[TransferRow] = []
    for (row, column), cell in grid.items():
        neighbours = [g for dr in (-1, 0, 1) for dc in (-1, 0, 1) for g in grid.get((row + dr, column + dc), [])]
        for a in cell:
            for b in neighbours:
                if a.id == b.id:
                    continue
                meters = distance_m(a.lat, a.lon, b.lat, b.lon)
                if meters < TRANSFER_RADIUS_M:
                    transfers.append(TransferRow(a.id, b.id, round(meters / WALK_SPEED_M_PER_S)))
    return sorted(transfers, key=lambda t: (t.from_group, t.to_group))


def _coverage(trips: Sequence[Trip], route_authority: dict[str, str], live: dict[str, bytes],
              base: date) -> list[CoverageRow]:
    services_by_authority: dict[str, set[str]] = defaultdict(set)
    for trip in trips:
        services_by_authority[route_authority[trip.route_id]].add(trip.service_id)
    rows: list[CoverageRow] = []
    for authority, service_ids in sorted(services_by_authority.items()):
        days = [offset for sid in service_ids for offset in active_offsets(live[sid])]
        rows.append(CoverageRow(authority, base + timedelta(days=min(days)), base + timedelta(days=max(days))))
    return rows


def _live_services(feed: Feed, calendar_base: date) -> dict[str, bytes]:
    bitmaps = service_bitmaps(feed.calendar_rules, feed.calendar_exceptions, calendar_base)
    return {sid: days for sid, days in bitmaps.items() if any(days)}


def _running(feed: Feed, live: dict[str, bytes]) -> list[Trip]:
    return [t for t in feed.trips if t.service_id in live]


def kept_trips(feed: Feed, calendar_base: date) -> list[Trip]:
    """The trips that run at least once within the horizon; the others are past or too far ahead."""
    return _running(feed, _live_services(feed, calendar_base))


def build_timetable(feed: Feed, calendar_base: date) -> Timetable:
    live = _live_services(feed, calendar_base)
    trips = _running(feed, live)
    if not trips:
        raise EmptyTimetableError(f"no trip runs within the horizon from {calendar_base}")
    stop_times: dict[str, tuple[StopTime, ...]] = {t.trip_id: feed.stop_times[t.trip_id] for t in trips}

    # Stops and groups
    used_stop_ids = {st.stop_id for sts in stop_times.values() for st in sts}
    stop_key = _ids(list(used_stop_ids))
    stops_by_id = {s.stop_id: s for s in feed.stops}
    groups = group_stops(feed.stops, used_stop_ids)
    group_rows = tuple(
        GroupRow(group_number(g.member_ids), g.name, normalize(g.name), g.area, g.lat, g.lon) for g in groups
    )
    group_of = {member: row.id for row, g in zip(group_rows, groups) for member in g.member_ids}
    stop_rows = tuple(
        StopRow(stop_key[sid], sid, group_of[sid], stops_by_id[sid].name, stops_by_id[sid].code,
                stops_by_id[sid].lat, stops_by_id[sid].lon)
        for sid in sorted(stop_key, key=stop_key.__getitem__)
    )

    # Routes and agencies
    routes_by_id = {r.route_id: r for r in feed.routes}
    running_route_ids = {t.route_id for t in trips}
    route_key = line_numbers([routes_by_id[rid] for rid in running_route_ids])
    agency_key = _ids([routes_by_id[rid].agency_id for rid in route_key if routes_by_id[rid].agency_id])
    agencies_by_id = {a.agency_id: a for a in feed.agencies}
    agency_rows = tuple(
        AgencyRow(i, agencies_by_id[aid].name, agencies_by_id[aid].url, agencies_by_id[aid].phone)
        for aid, i in sorted(agency_key.items(), key=lambda kv: kv[1])
    )
    route_rows = tuple(
        RouteRow(i, rid, agency_key.get(routes_by_id[rid].agency_id), routes_by_id[rid].short_name,
                 routes_by_id[rid].long_name, routes_by_id[rid].route_type, routes_by_id[rid].authority,
                 routes_by_id[rid].color)
        for rid, i in sorted(route_key.items(), key=lambda kv: kv[1])
    )

    # Patterns, profiles, trips
    pattern_of_trip: dict[str, PatternKey] = {}
    headsigns: dict[PatternKey, list[str]] = defaultdict(list)
    for trip in trips:
        key = (route_key[trip.route_id], trip.direction,
               tuple((stop_key[st.stop_id], encode_flags(st.pickup_type, st.drop_off_type))
                     for st in stop_times[trip.trip_id]))
        pattern_of_trip[trip.trip_id] = key
        headsigns[key].append(trip.headsign)
    pattern_key = {key: i for i, key in enumerate(sorted(headsigns), start=1)}
    pattern_rows = tuple(
        PatternRow(i, key[0], key[1], _most_common(headsigns[key]), key[2]) for key, i in pattern_key.items()
    )
    pattern_headsign = {row.id: row.headsign for row in pattern_rows}

    profile_of_trip: dict[str, tuple[int, bytes]] = {}
    for trip in trips:
        sts = stop_times[trip.trip_id]
        blob = offsets.encode([(st.arrival_sec, st.departure_sec) for st in sts], sts[0].departure_sec)
        profile_of_trip[trip.trip_id] = (pattern_key[pattern_of_trip[trip.trip_id]], blob)
    profile_key = {key: i for i, key in enumerate(sorted(set(profile_of_trip.values())), start=1)}
    profile_rows = tuple(ProfileRow(i, key[0], key[1]) for key, i in profile_key.items())

    service_key = _ids([t.service_id for t in trips])
    service_rows = tuple(ServiceRow(i, live[sid]) for sid, i in sorted(service_key.items(), key=lambda kv: kv[1]))

    trip_values = sorted(
        (
            pattern_key[pattern_of_trip[t.trip_id]],
            stop_times[t.trip_id][0].departure_sec,
            profile_key[profile_of_trip[t.trip_id]],
            service_key[t.service_id],
            t.headsign,
        )
        for t in trips
    )
    trip_rows = tuple(
        TripRow(i, pattern_id, profile_id, service_id, start_sec,
                None if headsign == pattern_headsign[pattern_id] else headsign)
        for i, (pattern_id, start_sec, profile_id, service_id, headsign) in enumerate(trip_values, start=1)
    )

    coverage = _coverage(trips, {rid: r.authority for rid, r in routes_by_id.items()}, live, calendar_base)
    return Timetable(
        calendar_base=calendar_base,
        valid_from=min(c.valid_from for c in coverage),
        valid_to=max(c.valid_to for c in coverage),
        agencies=agency_rows,
        groups=group_rows,
        stops=stop_rows,
        routes=route_rows,
        patterns=pattern_rows,
        profiles=profile_rows,
        services=service_rows,
        trips=trip_rows,
        transfers=tuple(_transfers(group_rows)),
        coverage=tuple(coverage),
    )
