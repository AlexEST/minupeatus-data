"""Stage 0: load a GTFS zip into SQLite as-is (one table per file, all values as text).

This is the "naive" baseline from TZ §15 stage 0. shapes.txt is skipped by default
because shapes are out of scope for v1 (TZ §2); pass --with-shapes to include it.

Usage: python -I stage0/naive_db.py <feed.zip> <out.sqlite> [--with-shapes]
"""

from __future__ import annotations

import csv
import io
import sqlite3
import sys
import zipfile
from pathlib import Path

SKIPPED_BY_DEFAULT = frozenset({"shapes.txt"})
BATCH_ROWS = 50_000


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def load_member(connection: sqlite3.Connection, archive: zipfile.ZipFile, member: str) -> int:
    table = quote_identifier(member.removesuffix(".txt"))
    with archive.open(member) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
        header = [column.strip() for column in next(reader)]
        columns = ", ".join(quote_identifier(c) for c in header)
        connection.execute(f"CREATE TABLE {table} ({columns})")
        insert = f"INSERT INTO {table} VALUES ({', '.join('?' * len(header))})"
        loaded = 0
        batch: list[list[str]] = []
        for row in reader:
            batch.append(row)
            if len(batch) >= BATCH_ROWS:
                connection.executemany(insert, batch)
                loaded += len(batch)
                batch.clear()
        connection.executemany(insert, batch)
        return loaded + len(batch)


def build(feed: Path, out: Path, with_shapes: bool) -> None:
    out.unlink(missing_ok=True)
    connection = sqlite3.connect(out)
    try:
        with zipfile.ZipFile(feed) as archive:
            for member in archive.namelist():
                if not member.endswith(".txt"):
                    continue
                if member in SKIPPED_BY_DEFAULT and not with_shapes:
                    continue
                rows = load_member(connection, archive, member)
                print(f"{member:<24} {rows:>10,} rows")
        connection.commit()
        connection.execute("VACUUM")
    finally:
        connection.close()
    print(f"naive db: {out.stat().st_size:,} B")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]), with_shapes="--with-shapes" in sys.argv[3:])
