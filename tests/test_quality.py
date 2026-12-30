from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from minupeatus_data.database import BuildMeta, write_database
from minupeatus_data.gtfs import read_feed
from minupeatus_data.quality import (
    Counts,
    QualityLimits,
    check_feed,
    check_round_trip,
    check_timetable,
)
from minupeatus_data.services import calendar_base_for
from minupeatus_data.timetable import build_timetable
from tests.feeds import TODAY, Edit, everywhere, fixture_zip, replace

FIXTURE_LIMITS = QualityLimits(
    max_count_change=0.20, min_stops=1, min_routes=1, min_trips=1, active_days_ahead=7, coverage_warning_days=7,
)
FIXTURE_COUNTS = Counts(stops=12, routes=3, trips=7)


class QualityTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def feed_failures(self, edits: dict[str, Edit]) -> list[str]:
        return check_feed(read_feed(fixture_zip(self.tmp, edits)))

    def timetable_report(self, today: date = TODAY, previous: Counts | None = None,
                         limits: QualityLimits = FIXTURE_LIMITS,
                         edits: dict[str, Edit] | None = None) -> tuple[list[str], list[str]]:
        timetable = build_timetable(read_feed(fixture_zip(self.tmp, edits)), calendar_base_for(today))
        report = check_timetable(timetable, today, previous, limits)
        return list(report.failures), list(report.warnings)

    def test_clean_fixture_passes_every_check(self) -> None:
        self.assertEqual(self.feed_failures({}), [])
        self.assertEqual(self.timetable_report(previous=FIXTURE_COUNTS), ([], []))

    def test_trip_with_missing_route_fails(self) -> None:
        failures = self.feed_failures({"trips.txt": replace("R3,SA,M1", "R9,SA,M1")})
        self.assertEqual(len(failures), 1)
        self.assertIn("route", failures[0])

    def test_trip_with_missing_service_fails(self) -> None:
        failures = self.feed_failures({"trips.txt": replace("R1,WD,T1", "R1,XX,T1")})
        self.assertEqual(len(failures), 1)
        self.assertIn("service", failures[0])

    def test_stop_time_with_missing_stop_fails(self) -> None:
        failures = self.feed_failures({"stop_times.txt": replace(",5,3,", ",99,3,")})
        self.assertEqual(len(failures), 1)
        self.assertIn("stop", failures[0])

    def test_a_stop_without_a_register_number_is_a_warning_not_a_failure(self) -> None:
        """The country does not go without a timetable for two posts of Narva (owner's decision, TZ §6.2)."""
        for stop_id in ("4420219-1", "S5", "05", "-5", "5.0"):
            with self.subTest(stop_id=stop_id):
                edits: dict[str, Edit] = {
                    "stops.txt": replace("\n5,", f"\n{stop_id},"),
                    "stop_times.txt": everywhere(",5,3,", f",{stop_id},3,"),
                }
                self.assertEqual(self.feed_failures(edits), [])
                failures, warnings = self.timetable_report(edits=edits)
                self.assertEqual(failures, [])
                self.assertEqual(warnings, [f"1 stops have no register number: {stop_id}"])

    def test_trip_without_stop_times_fails(self) -> None:
        failures = self.feed_failures({"trips.txt": lambda text: text + "R3,SA,M2,Mustla,0\n"})
        self.assertEqual(len(failures), 1)
        self.assertIn("M2", failures[0])

    def test_route_with_missing_agency_fails(self) -> None:
        failures = self.feed_failures({"routes.txt": replace("R2,A2", "R2,A9")})
        self.assertEqual(len(failures), 1)
        self.assertIn("agency", failures[0])

    def test_time_going_backwards_along_a_trip_fails(self) -> None:
        failures = self.feed_failures({"stop_times.txt": replace("T1,08:15:00,08:16:00", "T1,08:05:00,08:16:00")})
        self.assertEqual(len(failures), 1)
        self.assertIn("T1", failures[0])

    def test_departure_before_arrival_at_a_stop_fails(self) -> None:
        failures = self.feed_failures({"stop_times.txt": replace("T1,08:15:00,08:16:00", "T1,08:15:00,08:14:00")})
        self.assertEqual(len(failures), 1)

    def test_no_trips_ahead_and_expired_data_fail(self) -> None:
        failures, _ = self.timetable_report(today=date(2028, 1, 3))
        self.assertTrue(any("no trips on 2028-01-03" in f for f in failures), failures)
        self.assertTrue(any("valid_to 2027-12-31" in f for f in failures), failures)

    def test_count_change_over_20_percent_fails(self) -> None:
        failures, _ = self.timetable_report(previous=Counts(stops=12, routes=3, trips=10))
        self.assertEqual(len(failures), 1)
        self.assertIn("trips", failures[0])

    def test_count_below_minimum_fails(self) -> None:
        limits = QualityLimits(
            max_count_change=0.20, min_stops=1, min_routes=1, min_trips=100, active_days_ahead=7,
            coverage_warning_days=7,
        )
        failures, _ = self.timetable_report(limits=limits)
        self.assertEqual(len(failures), 1)
        self.assertIn("trips", failures[0])

    def test_authority_running_out_is_a_warning_not_a_failure(self) -> None:
        failures, warnings = self.timetable_report(today=date(2027, 1, 6))
        self.assertEqual(failures, [])
        self.assertEqual(warnings, ["Saaremaa: timetable ends 2027-01-10"])

    def test_round_trip_catches_a_database_that_lost_times(self) -> None:
        feed = read_feed(fixture_zip(self.tmp))
        base = calendar_base_for(TODAY)
        path = self.tmp / "timetable.db"
        write_database(build_timetable(feed, base), BuildMeta("v", "t", "f"), path)
        self.assertEqual(check_round_trip(path, feed, base), [])

        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE trip SET start_sec = start_sec + 60 WHERE id = 1")
            db.commit()
        failures = check_round_trip(path, feed, base)
        self.assertEqual(len(failures), 1)
        self.assertIn("round trip", failures[0])


if __name__ == "__main__":
    unittest.main()
