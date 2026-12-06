from __future__ import annotations

import gzip
import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from minupeatus_data.publish import next_version, prune, publish
from tests.fakes import FakeStore


class PublishTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "timetable.db"
        self.db.write_bytes(b"SQLite format 3\x00" + bytes(range(256)) * 40)
        self.store = FakeStore()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def publish(self, version: str = "2026-12-07.1") -> None:
        publish(self.store, self.db, version, "2026-12-07T01:20:00Z", date(2026, 11, 1), date(2027, 12, 5))

    def test_database_is_uploaded_before_the_manifest(self) -> None:
        self.publish()

        self.assertEqual(self.store.log, ["put v1/db/2026-12-07.1.sqlite.gz", "put v1/manifest.json"])

    def test_manifest_describes_the_uploaded_file(self) -> None:
        self.publish()

        body, content_type = self.store.objects["v1/manifest.json"]
        manifest = json.loads(body)
        gz, gz_type = self.store.objects["v1/db/2026-12-07.1.sqlite.gz"]
        raw = self.db.read_bytes()
        self.assertEqual(content_type, "application/json; charset=utf-8")
        self.assertEqual(gz_type, "application/gzip")
        self.assertEqual(gzip.decompress(gz), raw)
        self.assertEqual(manifest, {
            "manifest_schema": 1,
            "data_version": "2026-12-07.1",
            "db_schema": 1,
            "built_at": "2026-12-07T01:20:00Z",
            "valid_from": "2026-11-01",
            "valid_to": "2027-12-05",
            "db": {
                "path": "/minupeatus/v1/db/2026-12-07.1.sqlite.gz",
                "size_gz": len(gz),
                "size_raw": len(raw),
                "sha256_raw": hashlib.sha256(raw).hexdigest(),
            },
        })

    def test_same_database_gives_the_same_bytes(self) -> None:
        self.publish()
        first = self.store.objects["v1/db/2026-12-07.1.sqlite.gz"][0]
        self.publish()

        self.assertEqual(self.store.objects["v1/db/2026-12-07.1.sqlite.gz"][0], first)

    def test_prune_keeps_the_five_newest_versions(self) -> None:
        versions = ["2026-12-01.1", "2026-12-02.1", "2026-12-02.2", "2026-12-02.10", "2026-12-03.1",
                    "2026-12-04.1", "2026-12-05.1"]
        for version in versions:
            self.store.put(f"v1/db/{version}.sqlite.gz", b"", "application/gzip")
        self.store.put("v1/manifest.json", b"{}", "application/json")

        deleted = prune(self.store, keep=5)

        self.assertEqual(deleted, ["v1/db/2026-12-01.1.sqlite.gz", "v1/db/2026-12-02.1.sqlite.gz"])
        self.assertIn("v1/db/2026-12-02.10.sqlite.gz", self.store.objects)
        self.assertIn("v1/manifest.json", self.store.objects)

    def test_next_version_counts_within_a_day(self) -> None:
        today = date(2026, 12, 7)
        self.assertEqual(next_version(None, today), "2026-12-07.1")
        self.assertEqual(next_version("2026-12-06.3", today), "2026-12-07.1")
        self.assertEqual(next_version("2026-12-07.1", today), "2026-12-07.2")
        self.assertEqual(next_version("2026-12-07.9", today), "2026-12-07.10")


if __name__ == "__main__":
    unittest.main()
