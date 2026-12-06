from __future__ import annotations

import sqlite3
import tempfile
import unittest
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

from minupeatus_data.database import BuildMeta, content_hash, restored_trips, write_database
from minupeatus_data.gtfs import Feed, read_feed
from minupeatus_data.services import calendar_base_for, is_active
from minupeatus_data.timetable import Timetable, build_timetable, encode_flags
from tests.feeds import TODAY, fixture_zip, replace, reverse_rows

BASE = calendar_base_for(TODAY)


def meta(version: str = "2026-12-07.1", built_at: str = "2026-12-07T01:20:00Z") -> BuildMeta:
    return BuildMeta(data_version=version, built_at=built_at, feed_sha256="0" * 64)


def kept_stop_times(feed: Feed, trip_ids: set[str]) -> Counter[tuple[tuple[str, int, int], ...]]:
    return Counter(
        tuple((st.stop_id, st.arrival_sec, st.departure_sec) for st in feed.stop_times[trip_id])
        for trip_id in trip_ids
    )


class BuildTest(unittest.TestCase):
    feed: Feed
    timetable: Timetable

    @classmethod
    def setUpClass(cls) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cls.feed = read_feed(fixture_zip(Path(tmp)))
        cls.timetable = build_timetable(cls.feed, BASE)

    def group_of(self, gtfs_stop_id: str) -> int:
        return next(s.group_id for s in self.timetable.stops if s.gtfs_id == gtfs_stop_id)

    def group_named(self, gtfs_stop_id: str) -> tuple[str, str]:
        group_id = self.group_of(gtfs_stop_id)
        group = next(g for g in self.timetable.groups if g.id == group_id)
        return group.name, group.area

    def test_calendar_base_is_the_first_day_of_the_previous_month(self) -> None:
        self.assertEqual(BASE, date(2026, 11, 1))
        self.assertEqual(calendar_base_for(date(2027, 1, 1)), date(2026, 12, 1))

    def test_trips_of_past_seasons_and_unused_stops_are_left_out(self) -> None:
        self.assertEqual(len(self.timetable.trips), 7)
        self.assertNotIn("S13", {s.gtfs_id for s in self.timetable.stops})
        self.assertNotIn("ST1", {s.gtfs_id for s in self.timetable.stops})

    def test_platforms_of_a_station_form_one_group_named_after_it(self) -> None:
        self.assertEqual(self.group_of("S1"), self.group_of("S2"))
        group = next(g for g in self.timetable.groups if g.id == self.group_of("S1"))
        self.assertEqual((group.name, group.area, group.lat, group.lon), ("Jõhvi bussijaam", "Jõhvi vald", 59.3571, 27.4102))

    def test_same_name_groups_split_by_area_and_by_distance(self) -> None:
        self.assertEqual(self.group_of("S3"), self.group_of("S4"))  # 20 m apart
        self.assertNotEqual(self.group_of("S3"), self.group_of("S6"))  # other area
        self.assertEqual(self.group_named("S6"), ("Kooli", "Narva linn"))
        self.assertNotEqual(self.group_of("S9"), self.group_of("S10"))  # same area, 25 km apart
        self.assertEqual(len(self.timetable.groups), 10)

    def test_group_names_are_normalized_for_search(self) -> None:
        names = {g.name: g.name_norm for g in self.timetable.groups}
        self.assertEqual(names["Jõhvi bussijaam"], "iohvi busiam")

    def test_service_days_follow_weekdays_and_exceptions(self) -> None:
        weekday_service = next(t.service_id for t in self.timetable.trips if t.start_sec == 8 * 3600)
        days = next(s.days for s in self.timetable.services if s.id == weekday_service)

        self.assertEqual(len(days), 50)
        self.assertTrue(is_active(days, (date(2026, 12, 7) - BASE).days))
        self.assertFalse(is_active(days, (date(2026, 12, 24) - BASE).days))  # removed
        self.assertTrue(is_active(days, (date(2026, 12, 26) - BASE).days))  # added Saturday
        self.assertFalse(is_active(days, (date(2026, 12, 27) - BASE).days))

    def test_trips_with_same_stops_and_spacing_share_pattern_and_profile(self) -> None:
        by_start = {t.start_sec: t for t in self.timetable.trips}
        t1, t2 = by_start[8 * 3600], by_start[23 * 3600 + 30 * 60]
        l1, l2, l3 = by_start[6 * 3600], by_start[6 * 3600 + 30 * 60], by_start[7 * 3600]

        self.assertEqual((t1.pattern_id, t1.profile_id), (t2.pattern_id, t2.profile_id))
        self.assertEqual((l1.pattern_id, l1.profile_id), (l2.pattern_id, l2.profile_id))
        self.assertEqual(l1.pattern_id, l3.pattern_id)
        self.assertNotEqual(l1.profile_id, l3.profile_id)
        self.assertEqual(len(self.timetable.patterns), 4)
        self.assertEqual(len(self.timetable.profiles), 5)

    def test_loop_pattern_keeps_its_first_stop_at_both_ends(self) -> None:
        loop = next(p for p in self.timetable.patterns if p.headsign == "Ring")
        stop_ids = [next(s.gtfs_id for s in self.timetable.stops if s.id == stop_id) for stop_id, _ in loop.stops]
        self.assertEqual(stop_ids, ["S7", "S8", "S11", "S12", "S7"])

    def test_pickup_and_drop_off_flags_are_kept_per_pattern_stop(self) -> None:
        towards_narva = next(p for p in self.timetable.patterns if p.headsign == "Narva")
        self.assertEqual(
            [flags for _, flags in towards_narva.stops],
            [0, encode_flags(pickup_type=0, drop_off_type=1), 0, encode_flags(pickup_type=1, drop_off_type=0), 0],
        )

    def test_trip_headsign_is_stored_only_when_it_differs_from_the_pattern(self) -> None:
        self.assertEqual(sorted(t.headsign for t in self.timetable.trips if t.headsign is not None), ["Kreenholm"])

    def test_coverage_per_authority_within_the_horizon(self) -> None:
        coverage = {c.authority: (c.valid_from, c.valid_to) for c in self.timetable.coverage}
        self.assertEqual(coverage, {
            "Ida-Virumaa": (date(2026, 11, 1), date(2027, 12, 5)),
            "Narva linn": (date(2026, 11, 2), date(2027, 12, 3)),
            "Saaremaa": (date(2026, 12, 1), date(2027, 1, 10)),
        })
        self.assertEqual((self.timetable.valid_from, self.timetable.valid_to), (date(2026, 11, 1), date(2027, 12, 5)))

    def test_transfers_join_groups_closer_than_300_m_both_ways(self) -> None:
        kooli_narva, bussijaam = self.group_of("S6"), self.group_of("S7")
        pairs = {(t.from_group, t.to_group): t.walk_sec for t in self.timetable.transfers}
        self.assertEqual(set(pairs), {(kooli_narva, bussijaam), (bussijaam, kooli_narva)})
        self.assertTrue(150 < pairs[(kooli_narva, bussijaam)] < 250)


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def build(self, name: str, feed: Feed, build_meta: BuildMeta | None = None) -> Path:
        path = self.tmp / name
        write_database(build_timetable(feed, BASE), build_meta or meta(), path)
        return path

    def test_every_kept_trip_round_trips_through_the_database(self) -> None:
        feed = read_feed(fixture_zip(self.tmp))
        path = self.build("timetable.db", feed)

        kept = {t.trip_id for t in feed.trips if t.trip_id != "T_OLD"}
        self.assertEqual(restored_trips(path), kept_stop_times(feed, kept))

    def test_tables_indexes_and_meta_are_in_place(self) -> None:
        path = self.build("timetable.db", read_feed(fixture_zip(self.tmp)))

        with closing(sqlite3.connect(path)) as db:
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
            meta_rows = dict(db.execute("SELECT key, value FROM meta").fetchall())
        self.assertTrue({
            "meta", "agency", "stop_group", "stop", "route", "pattern", "pattern_stop", "time_profile",
            "service", "trip", "transfer", "coverage",
        } <= names)
        self.assertTrue({"stop_group_idx", "pattern_stop_stop_idx", "trip_pattern_idx", "stop_group_name_idx",
                         "route_short_name_idx"} <= names)
        self.assertEqual(meta_rows["schema_version"], "1")
        self.assertEqual(meta_rows["calendar_base"], "2026-11-01")
        self.assertEqual((meta_rows["valid_from"], meta_rows["valid_to"]), ("2026-11-01", "2027-12-05"))
        self.assertEqual(meta_rows["data_version"], "2026-12-07.1")

    def test_content_hash_ignores_row_order_and_build_details(self) -> None:
        plain = self.build("a.db", read_feed(fixture_zip(self.tmp)))
        shuffled_dir = self.tmp / "shuffled"
        shuffled_dir.mkdir()
        shuffled_feed = read_feed(fixture_zip(shuffled_dir, {
            name: reverse_rows for name in ("stops.txt", "routes.txt", "trips.txt", "stop_times.txt", "calendar.txt")
        }))
        shuffled = self.build("b.db", shuffled_feed, meta(version="2026-12-08.3", built_at="2026-12-08T01:20:00Z"))

        self.assertEqual(content_hash(plain), content_hash(shuffled))

    def test_content_hash_changes_when_a_departure_changes(self) -> None:
        plain = self.build("a.db", read_feed(fixture_zip(self.tmp)))
        changed_dir = self.tmp / "changed"
        changed_dir.mkdir()
        changed = self.build("b.db", read_feed(fixture_zip(changed_dir, {
            "stop_times.txt": replace("M1,12:40:00,12:40:00", "M1,12:41:00,12:41:00"),
        })))

        self.assertNotEqual(content_hash(plain), content_hash(changed))


if __name__ == "__main__":
    unittest.main()
