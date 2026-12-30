"""Two nights in a row: what the app keeps a number of must still be under that number in the next file (TZ §6.2)."""

from __future__ import annotations

import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

from minupeatus_data.gtfs import Route, read_feed
from minupeatus_data.numbers import line_numbers
from minupeatus_data.services import calendar_base_for
from minupeatus_data.timetable import Timetable, build_timetable
from tests.feeds import TODAY, Edit, everywhere, fixture_zip, replace


def without_stop(stop_id: str) -> Callable[[str], str]:
    """The night after: no trip calls at the stop any more."""
    return lambda text: "".join(line for line in text.splitlines(keepends=True) if line.split(",")[3] != stop_id)


def route(route_id: str, short_name: str, long_name: str, authority: str = "Hiiumaa") -> Route:
    return Route(route_id=route_id, agency_id="A1", short_name=short_name, long_name=long_name, route_type=3,
                 authority=authority, color="")


class NumbersTest(unittest.TestCase):
    def night(self, edits: dict[str, Edit] | None = None) -> Timetable:
        with tempfile.TemporaryDirectory() as tmp:
            return build_timetable(read_feed(fixture_zip(Path(tmp), edits)), calendar_base_for(TODAY))

    def stops(self, timetable: Timetable) -> dict[int, tuple[str, str]]:
        return {g.id: (g.name, g.area) for g in timetable.groups}

    def lines(self, timetable: Timetable) -> dict[int, tuple[str, str]]:
        return {r.id: (r.short_name, r.authority) for r in timetable.routes}

    def test_a_stop_that_goes_takes_its_number_with_it_and_leaves_the_others_theirs(self) -> None:
        before = self.stops(self.night())
        after = self.stops(self.night({"stop_times.txt": without_stop("12")}))

        self.assertEqual(before.pop(12), ("Energia", "Narva linn"))
        self.assertEqual(after, before)

    def test_a_stop_group_is_numbered_by_the_smallest_of_its_posts(self) -> None:
        johvi = ("Jõhvi bussijaam", "Jõhvi vald")  # posts 1 and 2
        self.assertEqual(self.stops(self.night())[1], johvi)
        self.assertEqual(self.stops(self.night({"stop_times.txt": without_stop("2")}))[1], johvi)

    def test_a_stop_without_a_register_number_has_one_of_its_own_every_night(self) -> None:
        """Narva, 30 December 2026: two new posts came with a code, 4420219-1, where the number is."""
        renamed: dict[str, Edit] = {"stops.txt": replace("\n5,", "\n4420219-1,")}
        in_trips = everywhere(",5,3,", ",4420219-1,3,")
        before = self.stops(self.night({**renamed, "stop_times.txt": in_trips}))
        after = self.stops(self.night({**renamed, "stop_times.txt": lambda text: without_stop("12")(in_trips(text))}))

        [number] = [n for n, stop in before.items() if stop == ("Pargi", "Jõhvi vald")]
        self.assertTrue(0 < number < 2**63)
        before.pop(12)
        self.assertEqual(after, before)

    def test_a_group_goes_by_the_register_number_when_one_of_its_posts_has_none(self) -> None:
        with_code = self.night({"stops.txt": replace("\n3,", "\n4420219-1,"),
                                "stop_times.txt": everywhere(",3,2,", ",4420219-1,2,")})
        self.assertEqual(self.stops(with_code)[4], ("Kooli", "Jõhvi vald"))  # posts 3 and 4

    def test_a_line_keeps_its_number_when_the_feed_gives_it_a_new_id(self) -> None:
        renamed = everywhere("R1,", "Z1,")
        before = self.lines(self.night())
        self.assertEqual(self.lines(self.night({"routes.txt": renamed, "trips.txt": renamed})), before)

    def test_every_line_has_a_number_of_its_own(self) -> None:
        twins = [route("a", "6461", "Kärdla - Kassari"), route("b", "6461", "Kärdla - Käina")]
        doubles = [route("c", "1", "Ring"), route("d", "1", "Ring")]
        elsewhere = [route("e", "1", "Ring", authority="Narva linn")]
        numbers = line_numbers(twins + doubles + elsewhere)

        self.assertEqual(len(set(numbers.values())), 5)
        # Told apart by what they are, not by the order or the ids the feed gives them.
        again = line_numbers([route("y", "6461", "Kärdla - Käina"), route("x", "6461", "Kärdla - Kassari")])
        self.assertEqual((again["x"], again["y"]), (numbers["a"], numbers["b"]))

    def test_numbers_fit_the_database_and_the_phone(self) -> None:
        numbers = line_numbers([route(str(i), str(i), "") for i in range(1000)]).values()
        self.assertTrue(all(0 < number < 2**63 for number in numbers))


if __name__ == "__main__":
    unittest.main()
