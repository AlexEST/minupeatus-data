"""time_profile.offsets (TZ §6.1): stop times relative to the trip's first departure.

Encoded as zigzag varints of deltas, two per stop: arrival − previous departure (for the first stop:
arrival − start, usually 0), then departure − arrival. Zigzag keeps an early first arrival representable.
"""

from __future__ import annotations

from collections.abc import Sequence

SEVEN_BITS = 0x7F
CONTINUE = 0x80


def _zigzag(value: int) -> int:
    return value * 2 if value >= 0 else -value * 2 - 1


def _unzigzag(value: int) -> int:
    return value // 2 if value % 2 == 0 else -(value + 1) // 2


def encode(times: Sequence[tuple[int, int]], start_sec: int) -> bytes:
    """times: (arrival_sec, departure_sec) per stop, absolute; start_sec: departure from the first stop."""
    out = bytearray()
    previous = start_sec
    for arrival, departure in times:
        for delta in (arrival - previous, departure - arrival):
            value = _zigzag(delta)
            while value > SEVEN_BITS:
                out.append((value & SEVEN_BITS) | CONTINUE)
                value >>= 7
            out.append(value)
        previous = departure
    return bytes(out)


def decode(blob: bytes, start_sec: int) -> list[tuple[int, int]]:
    deltas: list[int] = []
    value = shift = 0
    for byte in blob:
        value |= (byte & SEVEN_BITS) << shift
        if byte & CONTINUE:
            shift += 7
            continue
        deltas.append(_unzigzag(value))
        value = shift = 0
    times: list[tuple[int, int]] = []
    previous = start_sec
    for i in range(0, len(deltas), 2):
        arrival = previous + deltas[i]
        departure = arrival + deltas[i + 1]
        times.append((arrival, departure))
        previous = departure
    return times
