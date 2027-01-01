"""Tests for the Mac status other local apps read."""

from datetime import date, datetime
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts/lib"))
import mac_status  # noqa: E402

NOW = datetime.fromisoformat("2027-01-01T08:45:00+01:00")


def sections():
    unread = {"state": "not_installed", "checked_at": None, "windows": {"5h": None, "weekly": None}}
    return {
        "codex_resume": {"recurring": True, "every_minutes": 15, "morning": "09:00", "start_weekly_window": False,
                         "last_check_at": NOW, "waiting_chats": 2},
        "limits": {"codex": {"state": "ok", "checked_at": NOW, "windows": {
            "5h": {"used_percent": 0, "resets_at": None}, "weekly": {"used_percent": 7, "resets_at": NOW}}},
                   "claude": unread},
        "agent_awake": None,
        "maintenance": {"due": [{"item": "dotfiles-update", "due_since": date(2026, 12, 28)}]},
    }


class MacStatusTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.state = Path(state.name)
        environment = patch.dict(os.environ, {"DOTFILES_STATE_HOME": state.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.path = self.state / "machine-events/status.json"

    def test_writes_the_documented_format_readable_only_by_the_user(self):
        mac_status.write(NOW, sections())
        self.assertEqual(json.loads(self.path.read_text()), {
            "v": 1, "updated_at": "2027-01-01T07:45:00Z",
            "codex_resume": {"recurring": True, "every_minutes": 15, "morning": "09:00",
                             "start_weekly_window": False, "last_check_at": "2027-01-01T07:45:00Z",
                             "waiting_chats": 2},
            "limits": {
                "codex": {"state": "ok", "checked_at": "2027-01-01T07:45:00Z", "windows": {
                    "5h": {"used_percent": 0, "resets_at": None},
                    "weekly": {"used_percent": 7, "resets_at": "2027-01-01T07:45:00Z"}}},
                "claude": {"state": "not_installed", "checked_at": None, "windows": {"5h": None, "weekly": None}}},
            "agent_awake": None,
            "maintenance": {"due": [{"item": "dotfiles-update", "due_since": "2026-12-28"}]}})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual([path.name for path in self.path.parent.iterdir()], ["status.json"])

    def test_refuses_undeclared_fields_and_text_and_keeps_the_earlier_status(self):
        mac_status.write(NOW, sections())
        before = self.path.read_text()

        def changed(change):
            status = sections()
            change(status)
            return status

        for name, status in {
            "extra section": changed(lambda s: s.update(chats=["Secret"])),
            "missing section": changed(lambda s: s.pop("limits")),
            "extra field": changed(lambda s: s["codex_resume"].update(chat="Secret")),
            "text for a number": changed(lambda s: s["codex_resume"].update(waiting_chats="Secret")),
            "text for a time": changed(lambda s: s["codex_resume"].update(last_check_at="Secret")),
            "text for the morning": changed(lambda s: s["codex_resume"].update(morning="Secret")),
            "error text": changed(lambda s: s["limits"]["codex"].update(state="Secret error")),
            "repository": changed(lambda s: s["maintenance"]["due"][0].update(item="secret-repository")),
        }.items():
            with self.subTest(name), self.assertRaises(ValueError):
                mac_status.write(NOW, status)
        self.assertEqual(self.path.read_text(), before)

    def test_agent_awake_keeps_the_mac_awake_only_when_installed_and_sleep_is_disabled(self):
        for installed, disabled, awake in ((True, 1, True), (True, 0, False), (False, 1, False)):
            answer = subprocess.CompletedProcess([], 0, f"System-wide power settings:\n SleepDisabled\t\t{disabled}\n")
            with (self.subTest(installed=installed, disabled=disabled),
                  patch.object(mac_status.agent_awake, "installed", return_value=installed),
                  patch.object(mac_status.subprocess, "run", return_value=answer)):
                self.assertEqual(mac_status.agent_awake_section(), {"installed": installed, "keeping_awake": awake})

    def test_maintenance_lists_what_is_due_on_this_mac_without_repositories(self):
        runs = [{"event": "run", "item": "dotfiles-update", "outcome": "completed", "at": "2026-12-21T10:00:00+01:00"},
                {"event": "run", "item": "clean-caches", "outcome": "completed", "at": "2026-12-20T10:00:00+01:00"},
                {"event": "add", "repo": "/secret-repository", "roots": [], "at": "2020-01-01T10:00:00+01:00"}]
        (self.state / "runs.jsonl").write_text("".join(json.dumps(run) + "\n" for run in runs))
        due = {row["item"]: row["due_since"] for row in mac_status.maintenance_section(date(2027, 1, 1))["due"]}
        # dotfiles-update is due every 7 days and clean-caches every 30.
        self.assertEqual(due["dotfiles-update"], date(2026, 12, 28))
        self.assertNotIn("clean-caches", due)
        self.assertNotIn("secret", str(due))


if __name__ == "__main__":
    unittest.main()
