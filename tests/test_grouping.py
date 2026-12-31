from __future__ import annotations

import unittest

from minupeatus_data.grouping import StopGroup, group_stops
from minupeatus_data.gtfs import Stop

# Around Balti jaam, Tallinn: about 111 m per 0.001° of latitude.
LAT, LON = 59.4400, 24.7370


def stop(stop_id: str, name: str, dlat_m: float, area: str, parent: str = "", station: bool = False) -> Stop:
    return Stop(stop_id, "", name, LAT + dlat_m / 111_195, LON, area, parent, station)


def groups_of(stops: list[Stop]) -> list[StopGroup]:
    return group_stops(stops, {s.stop_id for s in stops if not s.is_station})


def group_with(groups: list[StopGroup], stop_id: str) -> StopGroup:
    return next(g for g in groups if stop_id in g.member_ids)


class GroupingTest(unittest.TestCase):
    """Owner decision 2026-12-06 (REPORT_stage2.md): same names join across a stop_area border and into a station."""

    def test_same_name_close_by_is_one_group_across_an_area_border(self) -> None:
        groups = groups_of([
            stop("a", "Telliskivi", 0, "Põhja-Tallinn"),
            stop("b", "Telliskivi", 90, "Kesklinn"),
            stop("c", "Telliskivi", 140, "Põhja-Tallinn"),
        ])

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].member_ids, ("a", "b", "c"))
        self.assertEqual(groups[0].area, "Põhja-Tallinn", "the area most of the group's stops are in")

    def test_a_group_has_the_area_of_the_stops_that_have_one(self) -> None:
        """Magnetitehas in Narva: the feed of 30 December 2026 gives the area of one of its two posts only."""
        for without in (["b"], ["b", "c"]):
            with self.subTest(without=without):
                posts = [stop("a", "Magnetitehas", 0, "Narva linn"),
                         *(stop(post, "Magnetitehas", 7, "") for post in without)]
                self.assertEqual([g.area for g in groups_of(posts)], ["Narva linn"])

        self.assertEqual([g.area for g in groups_of([stop("a", "Valmiera", 0, "")])], [""])

    def test_same_name_far_apart_stays_apart_whatever_the_area(self) -> None:
        groups = groups_of([stop("a", "Kooli", 0, "Saaremaa vald"), stop("b", "Kooli", 2_000, "Saaremaa vald")])

        self.assertEqual(len(groups), 2)

    def test_a_stop_named_like_a_station_and_near_it_joins_the_station(self) -> None:
        groups = groups_of([
            stop("st", "Balti jaam (train station)", 0, "Põhja-Tallinn", station=True),
            stop("p1", "Balti jaam 1 (train station)", 30, "Põhja-Tallinn", parent="st"),
            stop("p2", "Balti jaam 2 (train station)", 60, "Põhja-Tallinn", parent="st"),
            stop("bus", "Balti jaam (train station)", 200, "Kesklinn"),
            stop("far", "Balti jaam (train station)", 900, "Kesklinn"),
            stop("other", "Telliskivi", 100, "Põhja-Tallinn"),
        ])

        station = group_with(groups, "p1")
        self.assertEqual(station.member_ids, ("bus", "p1", "p2"))
        self.assertEqual((station.name, station.area), ("Balti jaam (train station)", "Põhja-Tallinn"))
        self.assertNotIn("far", station.member_ids)
        self.assertNotIn("other", station.member_ids)

    def test_distance_to_a_station_counts_from_its_platforms_too(self) -> None:
        groups = groups_of([
            stop("st", "Jaam", 0, "A", station=True),
            stop("p1", "Jaam 5", 220, "A", parent="st"),
            stop("bus", "Jaam", 400, "A"),
        ])

        self.assertEqual(group_with(groups, "p1").member_ids, ("bus", "p1"))


if __name__ == "__main__":
    unittest.main()
