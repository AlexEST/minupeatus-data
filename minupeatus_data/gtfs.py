"""Reads the GTFS zip once, at the boundary, into typed records (TZ §5.1 steps 1–2).

Everything after this module trusts these records: times are seconds, dates are dates, flags are 0–3.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REQUIRED_COLUMNS: Mapping[str, tuple[str, ...]] = {
    "agency.txt": ("agency_id", "agency_name", "agency_url"),
    "stops.txt": ("stop_id", "stop_name", "stop_lat", "stop_lon", "stop_area"),
    "routes.txt": ("route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "competent_authority"),
    "trips.txt": ("route_id", "service_id", "trip_id"),
    "stop_times.txt": ("trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"),
    "calendar.txt": (
        "service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "start_date", "end_date",
    ),
    "calendar_dates.txt": ("service_id", "date", "exception_type"),
}
WEEKDAY_COLUMNS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
BOARDING_TYPES = range(0, 4)  # GTFS pickup_type / drop_off_type: 0 regular, 1 none, 2 phone, 3 ask driver
STATION_LOCATION_TYPE = "1"
EXCEPTION_ADDED = "1"
EXCEPTION_REMOVED = "2"


class FeedFormatError(Exception):
    """The feed does not have the shape the pipeline expects; nothing is built from it."""


@dataclass(frozen=True, slots=True)
class Agency:
    agency_id: str
    name: str
    url: str
    phone: str


@dataclass(frozen=True, slots=True)
class Stop:
    stop_id: str
    code: str
    name: str
    lat: float
    lon: float
    area: str
    parent_station: str
    is_station: bool


@dataclass(frozen=True, slots=True)
class Route:
    route_id: str
    agency_id: str
    short_name: str
    long_name: str
    route_type: int
    color: str
    authority: str


@dataclass(frozen=True, slots=True)
class Trip:
    trip_id: str
    route_id: str
    service_id: str
    direction: int
    headsign: str


@dataclass(frozen=True, slots=True)
class StopTime:
    stop_id: str
    arrival_sec: int
    departure_sec: int
    pickup_type: int
    drop_off_type: int


@dataclass(frozen=True, slots=True)
class CalendarRule:
    service_id: str
    weekdays: tuple[bool, bool, bool, bool, bool, bool, bool]
    start: date
    end: date


@dataclass(frozen=True, slots=True)
class CalendarException:
    service_id: str
    day: date
    added: bool


@dataclass(frozen=True)
class Feed:
    agencies: tuple[Agency, ...]
    stops: tuple[Stop, ...]
    routes: tuple[Route, ...]
    trips: tuple[Trip, ...]
    stop_times: Mapping[str, tuple[StopTime, ...]]  # trip_id -> stop times in stop_sequence order
    calendar_rules: tuple[CalendarRule, ...]
    calendar_exceptions: tuple[CalendarException, ...]


class _Row:
    """One CSV row addressed by column name, with the file and line for error messages."""

    __slots__ = ("_index", "_values", "file", "line")

    def __init__(self, index: Mapping[str, int], values: list[str], file: str, line: int) -> None:
        self._index = index
        self._values = values
        self.file = file
        self.line = line

    def __getitem__(self, column: str) -> str:
        return self._values[self._index[column]].strip()

    def get(self, column: str) -> str:
        position = self._index.get(column)
        if position is None or position >= len(self._values):
            return ""
        return self._values[position].strip()

    def error(self, message: str) -> FeedFormatError:
        return FeedFormatError(f"{self.file} line {self.line}: {message}")


def _rows(archive: zipfile.ZipFile, name: str) -> Iterator[_Row]:
    with archive.open(name) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
        header = [column.strip() for column in next(reader, [])]
        index = {column: i for i, column in enumerate(header)}
        for line, values in enumerate(reader, start=2):
            if values:
                yield _Row(index, values, name, line)


def _header(archive: zipfile.ZipFile, name: str) -> list[str]:
    with archive.open(name) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
        return [column.strip() for column in next(reader, [])]


def check_structure(archive: zipfile.ZipFile) -> None:
    names = set(archive.namelist())
    problems: list[str] = []
    for name, columns in REQUIRED_COLUMNS.items():
        if name not in names:
            problems.append(f"{name}: file missing")
            continue
        missing = [c for c in columns if c not in _header(archive, name)]
        if missing:
            problems.append(f"{name}: columns missing: {', '.join(missing)}")
    if problems:
        raise FeedFormatError("; ".join(problems))


def parse_time(row: _Row, column: str) -> int:
    parts = row[column].split(":")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise row.error(f"{column} is not HH:MM:SS: {row[column]!r}")
    hours, minutes, seconds = (int(p) for p in parts)
    return hours * 3600 + minutes * 60 + seconds


def parse_date(row: _Row, column: str) -> date:
    value = row[column]
    if len(value) != 8 or not value.isdigit():
        raise row.error(f"{column} is not YYYYMMDD: {value!r}")
    try:
        return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))
    except ValueError as error:
        raise row.error(f"{column} is not a date: {value!r}") from error


def parse_int(row: _Row, column: str, default: int | None = None) -> int:
    value = row.get(column)
    if value == "" and default is not None:
        return default
    try:
        return int(value)
    except ValueError as error:
        raise row.error(f"{column} is not an integer: {value!r}") from error


def parse_float(row: _Row, column: str) -> float:
    try:
        return float(row[column])
    except ValueError as error:
        raise row.error(f"{column} is not a number: {row[column]!r}") from error


def parse_boarding(row: _Row, column: str) -> int:
    value = parse_int(row, column, default=0)
    if value not in BOARDING_TYPES:
        raise row.error(f"{column} is not 0–3: {value}")
    return value


def _read_stop_times(archive: zipfile.ZipFile) -> dict[str, tuple[StopTime, ...]]:
    by_trip: dict[str, list[tuple[int, StopTime]]] = defaultdict(list)
    for row in _rows(archive, "stop_times.txt"):
        by_trip[row["trip_id"]].append((
            parse_int(row, "stop_sequence"),
            StopTime(
                stop_id=row["stop_id"],
                arrival_sec=parse_time(row, "arrival_time"),
                departure_sec=parse_time(row, "departure_time"),
                pickup_type=parse_boarding(row, "pickup_type"),
                drop_off_type=parse_boarding(row, "drop_off_type"),
            ),
        ))
    return {
        trip_id: tuple(st for _, st in sorted(rows, key=lambda pair: pair[0]))
        for trip_id, rows in by_trip.items()
    }


def _weekdays(row: _Row) -> tuple[bool, bool, bool, bool, bool, bool, bool]:
    flags = tuple(row[c] == "1" for c in WEEKDAY_COLUMNS)
    return (flags[0], flags[1], flags[2], flags[3], flags[4], flags[5], flags[6])


def _exception(row: _Row) -> CalendarException:
    kind = row["exception_type"]
    if kind not in (EXCEPTION_ADDED, EXCEPTION_REMOVED):
        raise row.error(f"exception_type is not 1 or 2: {kind!r}")
    return CalendarException(row["service_id"], parse_date(row, "date"), kind == EXCEPTION_ADDED)


def read_feed(path: Path) -> Feed:
    with zipfile.ZipFile(path) as archive:
        check_structure(archive)
        return Feed(
            agencies=tuple(
                Agency(r["agency_id"], r["agency_name"], r["agency_url"], r.get("agency_phone"))
                for r in _rows(archive, "agency.txt")
            ),
            stops=tuple(
                Stop(
                    stop_id=r["stop_id"],
                    code=r.get("stop_code"),
                    name=r["stop_name"],
                    lat=parse_float(r, "stop_lat"),
                    lon=parse_float(r, "stop_lon"),
                    area=r["stop_area"],
                    parent_station=r.get("parent_station"),
                    is_station=r.get("location_type") == STATION_LOCATION_TYPE,
                )
                for r in _rows(archive, "stops.txt")
            ),
            routes=tuple(
                Route(
                    route_id=r["route_id"],
                    agency_id=r["agency_id"],
                    short_name=r["route_short_name"],
                    long_name=r["route_long_name"],
                    route_type=parse_int(r, "route_type"),
                    color=r.get("route_color"),
                    authority=r["competent_authority"],
                )
                for r in _rows(archive, "routes.txt")
            ),
            trips=tuple(
                Trip(r["trip_id"], r["route_id"], r["service_id"], parse_int(r, "direction_id", default=0),
                     r.get("trip_headsign"))
                for r in _rows(archive, "trips.txt")
            ),
            stop_times=_read_stop_times(archive),
            calendar_rules=tuple(
                CalendarRule(r["service_id"], _weekdays(r), parse_date(r, "start_date"), parse_date(r, "end_date"))
                for r in _rows(archive, "calendar.txt")
            ),
            calendar_exceptions=tuple(_exception(r) for r in _rows(archive, "calendar_dates.txt")),
        )
