"""Numbers of stop groups and lines that stay the same from night to night (TZ §6.2).

The app keeps them between two files: in a saved route, on an open screen, in a widget. Numbered by place in a sorted
list, one stop more or less moved every number after it: 26-33 % of them meant another stop the next night.
Trips, patterns and the rest are still numbered by place: their numbers hold within one file only.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Sequence

from minupeatus_data.gtfs import Route

FIELD_SEPARATOR = "\x1f"
NUMBER_BYTES = 8  # an SQLite integer, a Long on the phone


def is_register_number(stop_id: str) -> bool:
    """The register numbers its posts with positive whole numbers, and a post keeps its number."""
    return stop_id.isascii() and stop_id.isdigit() and not stop_id.startswith("0")


def group_number(member_ids: Sequence[str]) -> int:
    """The smallest register number among the group's posts: a post is in one group, so no two groups share it.

    The register now and then gives a post another id than a number ("4420219-1", Narva, 30 December 2026). A group of
    such posts alone gets a number made of the id, like a line: the same every night until the register changes it.
    """
    register_numbers = [int(stop_id) for stop_id in member_ids if is_register_number(stop_id)]
    return min(register_numbers) if register_numbers else _number(min(member_ids))


def _number(*key: str) -> int:
    digest = hashlib.sha256(FIELD_SEPARATOR.join(key).encode()).digest()
    return int.from_bytes(digest[:NUMBER_BYTES], "big") >> 1  # without the sign bit


def line_numbers(routes: Sequence[Route]) -> dict[str, int]:
    """route_id -> the line's number, made of what the app knows a line by: region, type and short name.

    The feed's own route_ids will not do: some 200-300 of 2,350 are new every night. The few lines of a region that
    share a short name are told apart by the long name too, and by order when even that is the same.
    """
    namesakes: dict[tuple[str, str, str], list[Route]] = defaultdict(list)
    for route in sorted(routes, key=lambda r: r.route_id):
        namesakes[(route.authority, str(route.route_type), route.short_name)].append(route)
    numbers: dict[str, int] = {}
    for key, lines in namesakes.items():
        if len(lines) == 1:
            numbers[lines[0].route_id] = _number(*key)
            continue
        seen: Counter[str] = Counter()
        for line in lines:
            seen[line.long_name] += 1
            numbers[line.route_id] = _number(*key, line.long_name, str(seen[line.long_name]))
    return numbers
