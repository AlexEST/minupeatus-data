from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from minupeatus_data.pipeline import BuildFailed, RunInput, run
from minupeatus_data.publish import ObjectStore
from minupeatus_data.state import load_state
from tests.fakes import FakeStore
from tests.feeds import TODAY, fixture_zip, replace
from tests.test_quality import FIXTURE_LIMITS


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.state = self.tmp / "state" / "last_build.json"
        self.store = FakeStore()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_once(self, feed: Path | None = None, today: date = TODAY, store: ObjectStore | None = None,
                 now: str = "2026-12-07T01:20:00Z") -> str:
        result = run(RunInput(
            feed_path=feed or fixture_zip(self.tmp),
            today=today,
            now=now,
            state_path=self.state,
            work_dir=self.tmp / "work",
            store=store,
            limits=FIXTURE_LIMITS,
        ))
        return result.outcome

    def test_first_run_publishes_and_records_the_build(self) -> None:
        self.assertEqual(self.run_once(store=self.store), "published")

        self.assertEqual(self.store.keys("v1/"), ["v1/db/2026-12-07.1.sqlite.gz", "v1/manifest.json"])
        state = load_state(self.state)
        assert state.published is not None and state.last_check is not None
        self.assertEqual(state.published.data_version, "2026-12-07.1")
        self.assertEqual((state.published.counts.stops, state.published.counts.trips), (12, 7))
        self.assertEqual(state.last_check.outcome, "published")
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["published"]["calendar_base"],
                         "2026-11-01")

    def test_unchanged_content_is_not_published_again_but_the_check_is_recorded(self) -> None:
        self.run_once(store=self.store)
        uploads = list(self.store.log)

        outcome = self.run_once(store=self.store, now="2026-12-08T01:20:00Z", today=date(2026, 12, 8))

        self.assertEqual(outcome, "unchanged")
        self.assertEqual(self.store.log, uploads)
        state = load_state(self.state)
        assert state.published is not None and state.last_check is not None
        self.assertEqual(state.published.data_version, "2026-12-07.1")
        self.assertEqual((state.last_check.at, state.last_check.outcome), ("2026-12-08T01:20:00Z", "unchanged"))

    def test_changed_content_on_the_same_day_gets_the_next_version(self) -> None:
        self.run_once(store=self.store)
        changed_dir = self.tmp / "changed"
        changed_dir.mkdir()
        changed = fixture_zip(changed_dir, {"stop_times.txt": replace("M1,12:40:00,12:40:00", "M1,12:41:00,12:41:00")})

        self.assertEqual(self.run_once(feed=changed, store=self.store), "published")

        manifest = json.loads(self.store.objects["v1/manifest.json"][0])
        self.assertEqual(manifest["data_version"], "2026-12-07.2")

    def test_failed_quality_check_publishes_nothing_and_keeps_the_state(self) -> None:
        self.run_once(store=self.store)
        before = self.state.read_text(encoding="utf-8")
        uploads = list(self.store.log)
        broken_dir = self.tmp / "broken"
        broken_dir.mkdir()
        broken = fixture_zip(broken_dir, {"trips.txt": replace("R3,SA,M1", "R9,SA,M1")})

        with self.assertRaises(BuildFailed) as caught:
            self.run_once(feed=broken, store=self.store)

        self.assertIn("missing route", caught.exception.failures[0])
        self.assertEqual(self.store.log, uploads)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)

    def test_dry_run_builds_without_publishing_or_state(self) -> None:
        self.assertEqual(self.run_once(store=None), "dry-run")

        self.assertFalse(self.state.exists())
        self.assertTrue((self.tmp / "work" / "timetable.db").exists())


if __name__ == "__main__":
    unittest.main()
