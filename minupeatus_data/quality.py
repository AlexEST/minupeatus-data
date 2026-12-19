"""Quality checks (TZ §5.2). A failure stops the build and nothing is published; a warning is only logged.

check_feed runs on the parsed feed before the build (the build trusts what it passes);
check_timetable and check_round_trip run on the result.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from minupeatus_data import config
from minupeatus_data.database import restored_trips
from minupeatus_data.gtfs import Feed
from minupeatus_data.numbers import is_register_number
from minupeatus_data.services import is_active
from minupeatus_data.timetable import Timetable, kept_trips

EXAMPLES_SHOWN = 5


@dataclass(frozen=True)
class QualityLimits:
    max_count_change: float
    min_stops: int
    min_routes: int
    min_trips: int
    active_days_ahead: int
    coverage_warning_days: int


PRODUCTION_LIMITS = QualityLimits(
    max_count_change=config.MAX_COUNT_CHANGE,
    min_stops=config.MIN_STOPS,
    min_routes=config.MIN_ROUTES,
    min_trips=config.MIN_TRIPS,
    active_days_ahead=config.ACTIVE_DAYS_AHEAD,
    coverage_warning_days=config.COVERAGE_WARNING_DAYS,
)


@dataclass(frozen=True)
class Counts:
    stops: int
    routes: int
    trips: int

    @staticmethod
    def of(timetable: Timetable) -> Counts:
        return Counts(stops=len(timetable.stops), routes=len(timetable.routes), trips=len(timetable.trips))


@dataclass(frozen=True)
class QualityReport:
    failures: tuple[str, ...]
    warnings: tuple[str, ...]


def _problem(what: str, examples: Sequence[str]) -> list[str]:
    if not examples:
        return []
    shown = ", ".join(examples[:EXAMPLES_SHOWN])
    more = f" and {len(examples) - EXAMPLES_SHOWN} more" if len(examples) > EXAMPLES_SHOWN else ""
    return [f"{len(examples)} {what}: {shown}{more}"]


def check_feed(feed: Feed) -> list[str]:
    """Nothing points into the void, and time never runs backwards along a trip."""
    route_ids = {r.route_id for r in feed.routes}
    agency_ids = {a.agency_id for a in feed.agencies}
    stop_ids = {s.stop_id for s in feed.stops}
    service_ids = {c.service_id for c in feed.calendar_rules} | {e.service_id for e in feed.calendar_exceptions}
    failures: list[str] = []
    failures += _problem("routes reference a missing agency",
                         [f"{r.route_id}→{r.agency_id}" for r in feed.routes if r.agency_id not in agency_ids])
    failures += _problem("trips reference a missing route",
                         [f"{t.trip_id}→{t.route_id}" for t in feed.trips if t.route_id not in route_ids])
    failures += _problem("trips reference a missing service",
                         [f"{t.trip_id}→{t.service_id}" for t in feed.trips if t.service_id not in service_ids])
    failures += _problem("trips have fewer than 2 stop times",
                         [t.trip_id for t in feed.trips if len(feed.stop_times.get(t.trip_id, ())) < 2])
    failures += _problem("stop times reference a missing stop", sorted({
        f"{trip_id}→{st.stop_id}" for trip_id, sts in feed.stop_times.items() for st in sts
        if st.stop_id not in stop_ids
    }))
    failures += _problem("stops have no register number to number their group by", sorted({
        st.stop_id for sts in feed.stop_times.values() for st in sts
        if st.stop_id in stop_ids and not is_register_number(st.stop_id)
    }))
    failures += _problem("trips have times going backwards", sorted(
        trip_id for trip_id, sts in feed.stop_times.items()
        if any(st.departure_sec < st.arrival_sec for st in sts)
        or any(b.arrival_sec < a.departure_sec for a, b in zip(sts, sts[1:]))
    ))
    return failures


def _change(previous: int, current: int) -> float:
    return abs(current - previous) / previous if previous else float("inf")


def check_timetable(timetable: Timetable, today: date, previous: Counts | None,
                    limits: QualityLimits) -> QualityReport:
    failures: list[str] = []
    counts = Counts.of(timetable)
    for name, value, minimum in (("stops", counts.stops, limits.min_stops),
                                 ("routes", counts.routes, limits.min_routes),
                                 ("trips", counts.trips, limits.min_trips)):
        if value < minimum:
            failures.append(f"{name}: {value} is below the minimum {minimum}")
        if previous is not None:
            before = getattr(previous, name)
            if _change(before, value) > limits.max_count_change:
                failures.append(f"{name}: {before} → {value}, more than {limits.max_count_change:.0%} change")

    service_days = {s.id: s.days for s in timetable.services}
    for ahead in range(limits.active_days_ahead):
        day = today + timedelta(days=ahead)
        offset = (day - timetable.calendar_base).days
        if not any(is_active(service_days[t.service_id], offset) for t in timetable.trips):
            failures.append(f"no trips on {day.isoformat()}")
    if timetable.valid_to < today:
        failures.append(f"valid_to {timetable.valid_to.isoformat()} is before {today.isoformat()}")

    warn_before = today + timedelta(days=limits.coverage_warning_days)
    warnings = [
        f"{c.authority or '(no authority)'}: timetable ends {c.valid_to.isoformat()}"
        for c in timetable.coverage if c.valid_to < warn_before
    ]
    return QualityReport(tuple(failures), tuple(warnings))


def check_round_trip(db_path: Path, feed: Feed, calendar_base: date) -> list[str]:
    """TZ §6.3: every kept trip's stop_times come back from the compact database unchanged."""
    expected = Counter(
        tuple((st.stop_id, st.arrival_sec, st.departure_sec) for st in feed.stop_times[t.trip_id])
        for t in kept_trips(feed, calendar_base)
    )
    restored = restored_trips(db_path)
    if restored == expected:
        return []
    missing = sum((expected - restored).values())
    extra = sum((restored - expected).values())
    return [f"round trip: {missing} trips not restored, {extra} restored trips not in the feed"]
