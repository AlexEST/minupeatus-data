"""Service days as bitmaps (TZ §6.1 `service.days`): bit N set = the service runs on calendar_base + N.

Byte N // 8, bit N % 8, least significant bit first. calendar.txt and calendar_dates.txt are merged here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta

from minupeatus_data.config import HORIZON_DAYS
from minupeatus_data.gtfs import CalendarException, CalendarRule

BITMAP_BYTES = HORIZON_DAYS // 8


def calendar_base_for(today: date) -> date:
    """The first day of the previous month.

    It stays the same for a whole month, so an unchanged feed builds an identical database and is not
    published again (TZ §5.1 step 5); it always covers yesterday, whose trips run past midnight.
    """
    first_of_month = today.replace(day=1)
    return (first_of_month - timedelta(days=1)).replace(day=1)


def is_active(days: bytes, offset: int) -> bool:
    return 0 <= offset < len(days) * 8 and bool(days[offset // 8] >> (offset % 8) & 1)


def active_offsets(days: bytes) -> list[int]:
    return [offset for offset in range(len(days) * 8) if is_active(days, offset)]


def service_bitmaps(
    rules: Iterable[CalendarRule], exceptions: Iterable[CalendarException], base: date
) -> dict[str, bytes]:
    active: dict[str, set[int]] = defaultdict(set)
    for rule in rules:
        days = active[rule.service_id]
        for offset in range(HORIZON_DAYS):
            day = base + timedelta(days=offset)
            if rule.start <= day <= rule.end and rule.weekdays[day.weekday()]:
                days.add(offset)
    for exception in exceptions:
        days = active[exception.service_id]
        offset = (exception.day - base).days
        if not 0 <= offset < HORIZON_DAYS:
            continue
        if exception.added:
            days.add(offset)
        else:
            days.discard(offset)
    return {service_id: _bitmap(offsets) for service_id, offsets in active.items()}


def _bitmap(offsets: Iterable[int]) -> bytes:
    bits = bytearray(BITMAP_BYTES)
    for offset in offsets:
        bits[offset // 8] |= 1 << (offset % 8)
    return bytes(bits)
