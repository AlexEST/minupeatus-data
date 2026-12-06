"""Stage 0: inventory of GTFS zip files — files, sizes, columns, row counts.

Usage: python -I stage0/inventory.py <out.json> <feed.zip> [<feed.zip> ...]
"""

from __future__ import annotations

import csv
import io
import json
import sys
import zipfile
from pathlib import Path
from typing import TypedDict


class FileInventory(TypedDict):
    name: str
    size_compressed: int
    size_raw: int
    columns: list[str]
    rows: int


class FeedInventory(TypedDict):
    feed: str
    zip_bytes: int
    files: list[FileInventory]


def inventory_file(archive: zipfile.ZipFile, member: zipfile.ZipInfo) -> FileInventory:
    with archive.open(member) as raw:
        text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
        reader = csv.reader(text)
        header = next(reader, [])
        row_count = sum(1 for _ in reader)
    return FileInventory(
        name=member.filename,
        size_compressed=member.compress_size,
        size_raw=member.file_size,
        columns=[column.strip() for column in header],
        rows=row_count,
    )


def inventory_feed(path: Path) -> FeedInventory:
    with zipfile.ZipFile(path) as archive:
        files = [
            inventory_file(archive, member)
            for member in archive.infolist()
            if member.filename.endswith(".txt")
        ]
    return FeedInventory(feed=path.stem, zip_bytes=path.stat().st_size, files=files)


def main(argv: list[str]) -> None:
    out_path = Path(argv[1])
    feeds = [inventory_feed(Path(arg)) for arg in argv[2:]]
    out_path.write_text(json.dumps(feeds, ensure_ascii=False, indent=1), encoding="utf-8")
    for feed in feeds:
        print(f"== {feed['feed']} ({feed['zip_bytes']:,} B zip)")
        for f in feed["files"]:
            print(f"  {f['name']:<24} rows={f['rows']:>10,}  raw={f['size_raw']:>12,}  cols={','.join(f['columns'])}")


if __name__ == "__main__":
    main(sys.argv)
