"""Tests for the event log other local apps read."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts/lib"))
import machine_events  # noqa: E402

START = datetime.fromisoformat("2026-12-25T18:00:00+01:00")
RESET = {"resets_at": START + timedelta(hours=5)}
SAME = timedelta(minutes=5)


class MachineEventsTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        environment = patch.dict(os.environ, {"DOTFILES_STATE_HOME": state.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.log = Path(state.name) / "machine-events/events.jsonl"

    def record(self, kind="5h", time=START, data=RESET):
        return machine_events.record(f"codex.quota.{kind}.started", time, data, SAME)

    def events(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_writes_the_documented_format_readable_only_by_the_user(self):
        self.assertTrue(self.record())
        (event,) = self.events()
        self.assertEqual(len(event.pop("id")), 36)
        self.assertEqual(event, {
            "v": 1, "time": "2026-12-25T17:00:00Z", "source": "codex-resume", "type": "codex.quota.5h.started",
            "title": "New 5-hour Codex quota started", "data": {"resets_at": "2026-12-25T22:00:00Z"}})
        self.assertEqual(stat.S_IMODE(self.log.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.log.parent.stat().st_mode), 0o700)

    def test_the_same_start_is_recorded_once_per_type(self):
        self.assertTrue(self.record())
        self.assertFalse(self.record(time=START + timedelta(seconds=2)))
        self.assertTrue(self.record("weekly"))
        self.assertTrue(self.record(time=START + timedelta(hours=5)))
        self.assertEqual([event["type"].split(".")[2] for event in self.events()], ["5h", "weekly", "5h"])
        self.assertEqual(len({event["id"] for event in self.events()}), 3)

    def test_refuses_undeclared_types_fields_and_text(self):
        for kind, data in (("daily", RESET), ("5h", {**RESET, "chat": "Secret"}), ("5h", {}),
                           ("5h", {"resets_at": "Secret"})):
            with self.subTest(kind=kind, data=data), self.assertRaises(ValueError):
                self.record(kind, data=data)
        self.assertFalse(self.log.exists())

    def test_only_a_banked_reset_may_lack_an_expiry(self):
        self.assertTrue(machine_events.record("codex.reset.banked", START, {"expires_at": None}, None))
        self.assertEqual(self.events()[0]["data"], {"expires_at": None})
        for kind, field in (("codex.reset.expiring", "expires_at"), ("codex.quota.5h.started", "resets_at")):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                machine_events.record(kind, START, {field: None}, None)

    def test_a_truncated_last_line_does_not_swallow_the_next_event(self):
        self.record()
        with self.log.open("a") as log:
            log.write('{"v": 1, "ty')
        self.assertTrue(self.record("weekly"))
        lines = self.log.read_text().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[2])["type"], "codex.quota.weekly.started")


if __name__ == "__main__":
    unittest.main()
