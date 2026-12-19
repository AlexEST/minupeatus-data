"""The hand-made GTFS fixture (tests/fixture) as a zip, optionally edited for one test.

What the fixture holds (TZ §14):
- R1 "102" Jõhvi - Narva (Ida-Virumaa): T1 and T2 share one time profile, T2 runs past midnight (24:30);
  T3 runs the other way on weekends; T_OLD belongs to a season long gone. Kooli (3) has no drop-off and
  Kooli in Narva (6) no pickup on the way to Narva.
- R2 "1" Narva ring (Narva linn): a loop that starts and ends at Narva bussijaam; L1 and L2 share a profile,
  L3 has its own profile and its own headsign.
- R3 "61" Mustla - Mustla (Saaremaa): its service ends 2027-01-10.
- WD: weekdays, no service on 2026-12-24, extra service on Saturday 2026-12-26.
- Stops: Jõhvi bussijaam platforms under station ST1; two Kooli 20 m apart in Jõhvi vald; Kooli in Narva linn
  234 m from Narva bussijaam; two Mustla 25 km apart in Saaremaa vald; 13 used by no trip.
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path

FIXTURE_DIR = Path(__file__).parent / "fixture"

# A Monday inside every service of the fixture except OLD.
TODAY = date(2026, 12, 7)

Edit = Callable[[str], str] | None


def fixture_zip(target_dir: Path, edits: Mapping[str, Edit] | None = None) -> Path:
    """Zip the fixture into target_dir. edits: file name -> text transform, or None to leave the file out."""
    edits = edits or {}
    path = target_dir / "fixture_gtfs.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for source in sorted(FIXTURE_DIR.glob("*.txt")):
            text = source.read_text(encoding="utf-8")
            if source.name in edits:
                edit = edits[source.name]
                if edit is None:
                    continue
                text = edit(text)
            archive.writestr(source.name, text)
    return path


def replace(old: str, new: str) -> Callable[[str], str]:
    def apply(text: str) -> str:
        if old not in text:
            raise AssertionError(f"fixture edit: {old!r} not found")
        return text.replace(old, new, 1)

    return apply


def everywhere(old: str, new: str) -> Callable[[str], str]:
    return lambda text: text.replace(old, new)


def drop_column(column: str) -> Callable[[str], str]:
    def apply(text: str) -> str:
        lines = text.splitlines()
        header = lines[0].split(",")
        index = header.index(column)
        return "\n".join(",".join(c for i, c in enumerate(line.split(",")) if i != index) for line in lines) + "\n"

    return apply


def reverse_rows(text: str) -> str:
    """Same rows in the opposite order: content must not depend on row order."""
    header, *rows = text.splitlines()
    return "\n".join([header, *reversed(rows)]) + "\n"
