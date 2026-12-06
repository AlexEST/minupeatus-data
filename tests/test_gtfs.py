from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from minupeatus_data.gtfs import FeedFormatError, read_feed
from tests.feeds import drop_column, fixture_zip, replace


class ReadFeedTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_reads_every_file_of_the_fixture(self) -> None:
        feed = read_feed(fixture_zip(self.tmp))

        self.assertEqual(len(feed.agencies), 2)
        self.assertEqual(len(feed.stops), 14)
        self.assertEqual([r.route_id for r in feed.routes], ["R1", "R2", "R3"])
        self.assertEqual(len(feed.trips), 8)
        self.assertEqual(len(feed.calendar_rules), 4)
        self.assertEqual(len(feed.calendar_exceptions), 2)

    def test_stop_times_are_ordered_and_keep_times_past_midnight(self) -> None:
        feed = read_feed(fixture_zip(self.tmp))

        t2 = feed.stop_times["T2"]
        self.assertEqual([st.stop_id for st in t2], ["S1", "S3", "S5", "S6", "S7"])
        self.assertEqual(t2[-1].arrival_sec, 24 * 3600 + 30 * 60)
        self.assertEqual((t2[2].arrival_sec, t2[2].departure_sec), (23 * 3600 + 45 * 60, 23 * 3600 + 46 * 60))

    def test_reads_pickup_and_drop_off_with_empty_as_regular(self) -> None:
        feed = read_feed(fixture_zip(self.tmp))

        t1 = feed.stop_times["T1"]
        self.assertEqual([(st.pickup_type, st.drop_off_type) for st in t1], [(0, 0), (0, 1), (0, 0), (1, 0), (0, 0)])
        self.assertTrue(all(st.pickup_type == 0 and st.drop_off_type == 0 for st in feed.stop_times["L1"]))

    def test_reads_station_and_calendar(self) -> None:
        feed = read_feed(fixture_zip(self.tmp))

        station = next(s for s in feed.stops if s.stop_id == "ST1")
        platform = next(s for s in feed.stops if s.stop_id == "S1")
        self.assertTrue(station.is_station)
        self.assertEqual(platform.parent_station, "ST1")
        self.assertEqual(platform.area, "Jõhvi vald")
        weekdays = next(c for c in feed.calendar_rules if c.service_id == "WD")
        self.assertEqual(weekdays.weekdays, (True, True, True, True, True, False, False))
        self.assertEqual(weekdays.end, date(2027, 12, 31))
        removed = next(e for e in feed.calendar_exceptions if e.day == date(2026, 12, 24))
        self.assertFalse(removed.added)

    def test_missing_file_is_a_format_error(self) -> None:
        path = fixture_zip(self.tmp, {"calendar_dates.txt": None})

        with self.assertRaisesRegex(FeedFormatError, "calendar_dates.txt"):
            read_feed(path)

    def test_missing_column_is_a_format_error(self) -> None:
        path = fixture_zip(self.tmp, {"stops.txt": drop_column("stop_area")})

        with self.assertRaisesRegex(FeedFormatError, "stops.txt.*stop_area"):
            read_feed(path)

    def test_bad_time_is_a_format_error(self) -> None:
        path = fixture_zip(self.tmp, {"stop_times.txt": replace("T1,08:00:00,08:00:00", "T1,8 h,08:00:00")})

        with self.assertRaisesRegex(FeedFormatError, "stop_times.txt"):
            read_feed(path)

    def test_unknown_pickup_type_is_a_format_error(self) -> None:
        path = fixture_zip(self.tmp, {"stop_times.txt": replace("S3,2,0,1", "S3,2,7,1")})

        with self.assertRaisesRegex(FeedFormatError, "pickup_type"):
            read_feed(path)


if __name__ == "__main__":
    unittest.main()
