"""Offline regression tests for codex-resume scheduling."""

from datetime import datetime, timedelta, timezone
from contextlib import ExitStack, contextmanager, nullcontext, redirect_stderr, redirect_stdout
import importlib.util
import fcntl
import io
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, call, patch


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/codex-resume.py"
SPEC = importlib.util.spec_from_file_location("codex_resume", SCRIPT)
codex_resume = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(codex_resume)

REMOTE_HOST = "remote-control:env_e_mini"
CATALOG_COLUMNS = (
    "host_id TEXT, thread_id TEXT, display_title TEXT, cwd TEXT, thread_source TEXT, "
    "missing_candidate INTEGER, source_updated_at REAL, source_recency_at REAL"
)


def write_catalog(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE local_thread_catalog_hosts (host_id TEXT PRIMARY KEY, host_kind TEXT)")
    connection.executemany("INSERT INTO local_thread_catalog_hosts VALUES (?, ?)", [
        ("local", "local"), (REMOTE_HOST, "remote-control"), ("chatgpt:account", "chatgpt"),
    ])
    connection.execute(f"CREATE TABLE local_thread_catalog ({CATALOG_COLUMNS})")
    connection.executemany("INSERT INTO local_thread_catalog VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    connection.commit()
    connection.close()


def seconds(text):
    return datetime.fromisoformat(text).timestamp()


def shown(moment):
    """Format a fixed moment as the script shows it, in the local time zone the tests pin."""
    return f"{datetime.fromisoformat(moment).astimezone():%d.%m.%Y kl. %H.%M}"


@contextmanager
def local_zone(name):
    """Set the system time zone, which the script uses for the offset of a future local time."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = previous
        time.tzset()


REAL_APP_SERVER_REQUEST = codex_resume.app_server_request
REAL_RECORD_QUOTA_STARTS = codex_resume.record_quota_starts
REAL_RECORD_BANKED_RESETS = codex_resume.record_banked_resets
REAL_RECORD_CLAUDE_QUOTAS = codex_resume.record_claude_quotas
REAL_WRITE_MAC_STATUS = codex_resume.write_mac_status
REAL_OPEN_APP = codex_resume.open_app
REAL_OPEN_CHAT = codex_resume.open_chat


RETRY_CHATS = codex_resume.retry_chats


class CodexResumeTests(unittest.TestCase):
    def setUp(self):
        # Scheduling and messages use the local time zone, which is UTC in CI; pin it so every test sees the same one.
        zone = local_zone("Europe/Oslo")
        zone.__enter__()
        self.addCleanup(zone.__exit__, None, None, None)
        # Keep agent-awake wake requests out of this Mac's ~/.cache and away from its root helper.
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.wakes = Path(state.name) / "wake"
        for name, value in (("wakes_dir", lambda: self.wakes),
                            ("DAEMON_PLIST", Path(state.name) / "absent.plist")):
            patcher = patch.object(codex_resume.agent_awake, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Never reach the real Codex CLI: a local chat would otherwise queue a real message.
        guard = patch.object(codex_resume, "app_server_request",
                             side_effect=AssertionError("unexpected Codex app server request"))
        guard.start()
        self.addCleanup(guard.stop)
        app = patch.object(codex_resume, "open_app")
        self.open_app = app.start()
        self.addCleanup(app.stop)
        chat = patch.object(codex_resume, "open_chat")
        self.open_chat = chat.start()
        self.addCleanup(chat.stop)
        # Every recurring check reads the banked resets; tests of those events use the real one.
        banked = patch.object(codex_resume, "record_banked_resets")
        self.record_banked_resets = banked.start()
        self.addCleanup(banked.stop)
        # Every recurring check also asks the real Claude Code for its limits.
        claude = patch.object(codex_resume, "record_claude_quotas")
        self.record_claude_quotas = claude.start()
        self.addCleanup(claude.stop)
        # Every recurring check also replaces this Mac's status, which reads the real power settings and run log.
        status = patch.object(codex_resume, "write_mac_status")
        self.write_mac_status = status.start()
        self.addCleanup(status.stop)
        # Following a taken message would read the usage limits; tests of the quota events use the real one.
        starts = patch.object(codex_resume, "record_quota_starts")
        self.record_quota_starts = starts.start()
        self.addCleanup(starts.stop)
        # --status reads the recurring job, so keep this Mac's job out of the output.
        recurring = patch.object(codex_resume, "RECURRING_PLIST_PATH", Path("/nonexistent/recurring.plist"))
        recurring.start()
        self.addCleanup(recurring.stop)
        # Reading chats a temporary error stopped would otherwise read this Mac's Codex chats; tests of them use
        # the real one.
        retrying = patch.object(codex_resume, "retry_chats", return_value=[])
        retrying.start()
        self.addCleanup(retrying.stop)
    def test_requires_valid_24_hour_time(self):
        for value in (
            "4:15", "24:00", "12:60", "+5h", "12:30pm",
            "24.00", "2400", "15.60", "1560", "153", "15..03", "15:03\n",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as error:
                    codex_resume.next_occurrence(value)
                self.assertIn(f"invalid time {value!r}", str(error.exception))
                self.assertIn("15:03, 15.03, or 1503", str(error.exception))

    def test_accepts_colon_dot_and_compact_times_with_same_scheduling(self):
        now = datetime.fromisoformat("2026-10-16T13:00:00+02:00")
        for formats, expected in (
            (("15:03", "15.03", "1503"), "2026-10-16T15:03:00+02:00"),
            (("04:15", "04.15", "0415"), "2026-10-17T04:15:00+02:00"),
            (("00:00", "00.00", "0000"), "2026-10-17T00:00:00+02:00"),
            (("23:59", "23.59", "2359"), "2026-10-16T23:59:00+02:00"),
        ):
            for value in formats:
                with self.subTest(value=value):
                    self.assertEqual(
                        codex_resume.next_occurrence(value, now),
                        datetime.fromisoformat(expected),
                    )

    def test_next_occurrence_uses_today_if_time_is_ahead(self):
        now = datetime.fromisoformat("2026-10-16T13:00:00+02:00")
        self.assertEqual(
            codex_resume.next_occurrence("16:30", now),
            datetime.fromisoformat("2026-10-16T16:30:00+02:00"),
        )

    def test_next_occurrence_moves_elapsed_time_to_tomorrow(self):
        now = datetime.fromisoformat("2026-10-16T16:30:00+02:00")
        self.assertEqual(
            codex_resume.next_occurrence("16:30", now),
            datetime.fromisoformat("2026-10-17T16:30:00+02:00"),
        )

    def test_next_occurrence_keeps_the_local_time_across_a_daylight_saving_change(self):
        for now, expected in (
            ("2026-10-24T23:00:00+02:00", "2026-10-25T09:00:00+01:00"),
            ("2026-03-28T23:00:00+01:00", "2026-03-29T09:00:00+02:00"),
        ):
            with self.subTest(now=now):
                self.assertEqual(codex_resume.next_occurrence("09:00", datetime.fromisoformat(now)),
                                 datetime.fromisoformat(expected))

    def test_scheduled_wait_targets_three_seconds_after_requested_minute(self):
        target = "2026-10-16T16:30:00+02:00"
        now = datetime.fromisoformat("2026-10-16T16:30:01+02:00")
        with patch.object(codex_resume.time, "sleep") as sleep:
            codex_resume.wait_until_scheduled_time(target, now)
        sleep.assert_called_once_with(2)

    def test_scheduled_wait_does_not_sleep_if_launchd_runs_late(self):
        target = "2026-10-16T16:30:00+02:00"
        now = datetime.fromisoformat("2026-10-16T16:30:05+02:00")
        with patch.object(codex_resume.time, "sleep") as sleep:
            codex_resume.wait_until_scheduled_time(target, now)
        sleep.assert_not_called()

    def test_a_late_scheduled_run_says_how_late_it_is(self):
        planned = datetime.now().astimezone() - timedelta(hours=2, minutes=36, seconds=10)
        with tempfile.TemporaryDirectory() as temporary:
            with (
                patch.object(codex_resume, "PLIST_PATH", Path(temporary) / "job.plist"),
                patch.object(codex_resume, "log_stamp", return_value=""),
                patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
                patch.object(codex_resume, "resume_through_queue") as queue,
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(codex_resume.main(["--scheduled", planned.isoformat()]), 0)
        self.assertEqual(queue.call_args.args[:2], (self.LOCAL_CHAT, None))
        self.assertEqual(output.getvalue(),
                         "Running now (2 h 36 min late; the Mac was probably asleep or off).\n")
        self.assertEqual(codex_resume.late_note(planned, planned + timedelta(seconds=119)), "")
        self.assertEqual(codex_resume.late_note(planned, planned + timedelta(minutes=5)),
                         "5 min late; the Mac was probably asleep or off")

    def test_help_lists_supported_flags(self):
        output = io.StringIO()
        with redirect_stdout(output):
            with self.assertRaises(SystemExit) as exit_code:
                codex_resume.main(["--help"])
        self.assertEqual(exit_code.exception.code, 0)
        for flag in ("--time", "--reset", "--limits", "--list", "--recurring", "--status", "--cancel", "--now",
                     "--message", "--chat", "--project", "--start-window", "--start-weekly-window"):
            self.assertIn(flag, output.getvalue())
        for hidden in ("--scheduled", "--recurring-check", "--every", "--used-up"):
            self.assertNotIn(hidden, output.getvalue())
        self.assertIn("goes through the Codex queue", output.getvalue())

    def test_actions_are_flags_and_must_be_selected_once(self):
        with self.assertRaises(SystemExit) as no_action:
            codex_resume.main([])
        self.assertEqual(no_action.exception.code, 2)
        with self.assertRaises(SystemExit) as multiple_actions:
            codex_resume.main(["--status", "--cancel"])
        self.assertEqual(multiple_actions.exception.code, 2)

    def test_schedule_starts_caffeinate_immediately_until_submission_finishes(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "com.hkjersem.codex-resume.plist"
            log_path = Path(temporary) / "codex-resume.log"
            at_half_past_four = datetime.fromisoformat("2026-10-16T16:30:00+02:00")
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", log_path),
                patch.object(codex_resume, "launchctl") as launchctl,
                patch("builtins.print"),
            ):
                codex_resume.schedule(at_half_past_four)
                with plist_path.open("rb") as agent_file:
                    plist = plistlib.load(agent_file)

            self.assertEqual(plist["Label"], codex_resume.LABEL)
            self.assertTrue(plist["RunAtLoad"])
            self.assertNotIn("StartCalendarInterval", plist)
            # Only idle sleep is held off; the display may sleep and the screen lock.
            self.assertEqual(plist["ProgramArguments"][:2], ["/usr/bin/caffeinate", "-i"])
            self.assertEqual(plist["ProgramArguments"][2:4], [
                sys.executable, str(codex_resume.SCRIPT_PATH),
            ])
            self.assertEqual(plist["ProgramArguments"][-2:], [
                "--scheduled", "2026-10-16T16:30:00+02:00",
            ])
            launchctl.assert_any_call("bootstrap", codex_resume.agent_domain(), str(plist_path))

    def test_schedule_asks_agent_awake_for_a_wake_only_when_it_is_installed(self):
        at_half_past_four = datetime.fromisoformat("2026-10-16T16:30:00+02:00")
        for installed in (False, True):
            with self.subTest(installed=installed), tempfile.TemporaryDirectory() as temporary:
                with (
                    patch.object(codex_resume, "PLIST_PATH", Path(temporary) / "job.plist"),
                    patch.object(codex_resume, "LOG_PATH", Path(temporary) / "codex-resume.log"),
                    patch.object(codex_resume, "launchctl"),
                    patch.object(codex_resume.agent_awake, "installed", return_value=installed),
                    redirect_stdout(io.StringIO()) as printed,
                ):
                    codex_resume.schedule(at_half_past_four)
                    codex_resume.schedule(at_half_past_four + timedelta(hours=1))
                wakes = sorted(path.name for path in self.wakes.glob("*")) if self.wakes.exists() else []
                # The later schedule replaces the first: 16.10.2026 kl. 17.30 +02:00, as `date -u -r` confirms.
                self.assertEqual(wakes, ["codex-resume.1792164600"] if installed else [])
                self.assertEqual("lid closed" in printed.getvalue(), installed)
        with patch.object(codex_resume, "remove_agent", return_value=True), redirect_stdout(io.StringIO()):
            self.assertEqual(codex_resume.main(["--cancel"]), 0)
        self.assertEqual(list(self.wakes.glob("*")), [])

    def test_waits_nap_briefly_so_a_wake_from_sleep_is_noticed(self):
        start = datetime.fromisoformat("2026-10-16T16:00:00+02:00")
        clock = [start]
        naps = []

        def nap(seconds):
            naps.append(seconds)
            # The Mac sleeps through the second nap for an hour.
            clock[0] += timedelta(seconds=seconds, hours=1 if len(naps) == 2 else 0)

        with patch.object(codex_resume.time, "sleep", side_effect=nap), \
                patch.object(codex_resume, "datetime", wraps=datetime) as fake:
            fake.now.side_effect = lambda zone=None: clock[0]
            codex_resume.sleep_until(start + timedelta(minutes=30))
        self.assertEqual(naps, [30, 30])

    def test_invalid_schedule_does_not_create_a_job(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "launchctl") as launchctl,
            ):
                with self.assertRaises(ValueError):
                    codex_resume.main(["--time", "25:00"])
            self.assertFalse(plist_path.exists())
            launchctl.assert_not_called()

    def test_cancel_unloads_before_removing_job(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            plist_path.write_text("scheduled")
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "launchctl") as launchctl,
            ):
                self.assertTrue(codex_resume.remove_agent())
            launchctl.assert_called_once_with(
                "bootout", f"{codex_resume.agent_domain()}/{codex_resume.LABEL}"
            )
            self.assertFalse(plist_path.exists())

    def test_failed_launchctl_bootstrap_removes_plist(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            log_path = Path(temporary) / "codex-resume.log"
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", log_path),
                patch.object(codex_resume, "launchctl",
                             side_effect=RuntimeError("bootstrap failed")),
            ):
                with self.assertRaisesRegex(RuntimeError, "bootstrap failed"):
                    codex_resume.schedule(datetime.fromisoformat("2026-10-16T16:30:00+02:00"))
            self.assertFalse(plist_path.exists())

    def test_scheduled_run_queues_to_the_latest_chat_and_unloads_agent(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            plist_path.write_text("scheduled")
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "wait_until_scheduled_time") as wait,
                patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
                patch.object(codex_resume, "resume_through_queue") as queue,
                patch.object(codex_resume, "launchctl") as launchctl,
            ):
                self.assertEqual(
                    codex_resume.main(["--scheduled", "2026-10-16T16:30:00+02:00"]),
                    0,
                )
            wait.assert_called_once_with("2026-10-16T16:30:00+02:00")
            queue.assert_called_once_with(self.LOCAL_CHAT, None, codex_resume.log_stamp)
            launchctl.assert_called_once_with(
                "bootout", f"{codex_resume.agent_domain()}/{codex_resume.LABEL}"
            )
            self.assertFalse(plist_path.exists())

    def test_scheduled_failure_is_logged_before_job_unloads_itself(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            plist_path.write_text("scheduled")
            stderr = io.StringIO()

            def bootout(*arguments):
                self.assertIn("Send failed", stderr.getvalue())
                raise SystemExit(0)  # launchd may terminate the calling process.

            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "wait_until_scheduled_time"),
                patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
                patch.object(codex_resume, "resume_through_queue", side_effect=RuntimeError("Send failed")),
                patch.object(codex_resume, "launchctl", side_effect=bootout),
                redirect_stderr(stderr),
            ):
                with self.assertRaises(SystemExit):
                    codex_resume.main(["--scheduled", "2026-10-16T16:30:00+02:00"])
            self.assertFalse(plist_path.exists())

    def test_message_is_validated_and_queued_in_the_latest_chat(self):
        with (
            patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
            patch.object(codex_resume, "resume_through_queue") as queue,
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(codex_resume.main(["--now", "--message", "  Resume if cut off  "]), 0)
        queue.assert_called_once_with(self.LOCAL_CHAT, "Resume if cut off")
        self.assertEqual(output.getvalue(), "Resuming in the latest chat, 'Find current project status'.\n")

    def test_invalid_messages_are_rejected_before_anything_is_queued(self):
        for value, fragment in (
            ("   ", "must not be empty"), ("one\ntwo", "single line"),
            ("tab\there", "single line"), ("/compact", "must not start with '/'"),
        ):
            with self.subTest(value=value):
                with patch.object(codex_resume, "resume_through_queue") as queue:
                    with self.assertRaisesRegex(ValueError, fragment):
                        codex_resume.main(["--now", "--message", value])
                queue.assert_not_called()

    def test_message_requires_time_or_now(self):
        for action in (["--status"], ["--cancel"], ["--list"], ["--limits"]):
            with self.subTest(action=action):
                with (
                    patch.object(codex_resume, "resume_through_queue") as queue,
                    redirect_stderr(io.StringIO()),
                ):
                    with self.assertRaises(SystemExit) as error:
                        codex_resume.main([*action, "--message", "resume"])
                self.assertEqual(error.exception.code, 2)
                queue.assert_not_called()

    def test_scheduled_message_is_stored_shown_and_used_when_it_runs(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "com.hkjersem.codex-resume.plist"
            output = io.StringIO()
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                patch.object(codex_resume, "next_occurrence",
                              return_value=datetime.fromisoformat("2026-10-16T16:30:00+02:00")),
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(output),
            ):
                codex_resume.main(["--time", "16:30", "--message", "Resume now"])
                codex_resume.main(["--status"])
            with plist_path.open("rb") as agent_file:
                arguments = plistlib.load(agent_file)["ProgramArguments"]
            self.assertEqual(arguments[-4:], [
                "--message", "Resume now", "--scheduled", "2026-10-16T16:30:00+02:00",
            ])
            self.assertEqual(output.getvalue().splitlines(), [
                "Codex resume scheduled for 16.10.2026 kl. 16.30 in the latest chat on this Mac "
                "with message: Resume now",
                "",
                "─ Recurring check ──────────────────────────────────────────",
                "  Not set up. Start it with --recurring <minutes>.",
                "",
                "─ Scheduled resume ─────────────────────────────────────────",
                "  At          16.10.2026 kl. 16.30",
                "  Chat        latest chat on this Mac",
                "  Message     Resume now",
            ])

            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "wait_until_scheduled_time"),
                patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
                patch.object(codex_resume, "resume_through_queue") as queue,
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(codex_resume.main(arguments[4:]), 0)
            self.assertEqual(queue.call_args.args[:2], (self.LOCAL_CHAT, "Resume now"))

    def chat_rows(self):
        return [
            ("local", "01a1-mine", "Find current project status", "/work/myntr", "user", 0,
             0, seconds("2026-09-04T13:56:00+02:00")),
            ("local", "01a2-new", "  Fresh\n  prompt  ", "/work/dash", None, 0,
             seconds("2026-10-18T09:00:00+02:00"), 0),
            ("local", "01a3-guard", "Guardian review", "/work", "guardian_review", 0,
             0, seconds("2026-10-19T11:29:00+02:00")),
            ("local", "01a4-old", "Find current project ideas", "/work/old", "user", 0,
             0, seconds("2026-08-01T10:00:00+02:00")),
            ("local", "01a5-gone", "Removed plan", "/work", "user", 1,
             0, seconds("2026-10-19T10:00:00+02:00")),
            ("local", "01a6-status", "Status board", "/work", "user", 0,
             0, seconds("2026-07-01T10:00:00+02:00")),
            (REMOTE_HOST, "01a7-mini", "Explore PWA roadmap", "/mini/local-relay", "user", 0,
             0, seconds("2026-10-10T08:00:00+02:00")),
            ("chatgpt:account", "6acf-web", "Plain ChatGPT chat", None, None, 0,
             0, seconds("2026-10-19T11:00:00+02:00")),
        ]

    def with_chats(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name)
        write_catalog(home / codex_resume.CHAT_CATALOG, self.chat_rows())
        patcher = patch.object(codex_resume, "CODEX_HOME", home)
        patcher.start()
        self.addCleanup(patcher.stop)
        return home

    def test_chat_list_shows_this_macs_chats_newest_first(self):
        self.with_chats()
        chats = codex_resume.load_chats()
        # Chats on a Mac the app reaches remotely, and plain ChatGPT chats, are left out.
        self.assertEqual([chat["id"] for chat in chats], ["01a2-new", "01a1-mine", "01a4-old", "01a6-status"])
        self.assertEqual(chats[0]["name"], "Fresh prompt")
        self.assertEqual(codex_resume.latest_chat()["id"], "01a2-new")
        output = io.StringIO()
        with redirect_stdout(output):
            codex_resume.list_chats("status")
            codex_resume.list_chats("pwa")
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], rf"^{shown('2026-09-04T13:56:00+02:00')}  01a1-mine  Find current project status\s+myntr$")
        self.assertRegex(lines[1], rf"^{shown('2026-07-01T10:00:00+02:00')}  01a6-status  Status board\s+work$")
        self.assertEqual(lines[2], "No matching chats.")
        self.assertNotIn("Guardian", output.getvalue())

    def test_chat_titles_set_since_the_app_started_are_used(self):
        home = self.with_chats()
        # The app's catalogue shows a title set through the app server only after a restart.
        connection = sqlite3.connect(home / "state_5.sqlite")
        connection.execute("CREATE TABLE threads (id TEXT, name TEXT)")
        connection.execute("INSERT INTO threads VALUES ('01a1-mine', 'Outdated name')")
        connection.commit()
        connection.close()
        # Codex moves to a new state_<N> database when its schema changes; the newest one is current.
        connection = sqlite3.connect(home / "state_12.sqlite")
        connection.execute("CREATE TABLE threads (id TEXT, name TEXT)")
        connection.executemany("INSERT INTO threads VALUES (?, ?)",
                               [("01a1-mine", "!Find current project status"), ("01a2-new", "")])
        connection.commit()
        connection.close()
        names = {chat["id"]: chat["name"] for chat in codex_resume.load_chats()}
        self.assertEqual((names["01a1-mine"], names["01a2-new"]), ("!Find current project status", "Fresh prompt"))

    def test_chats_the_catalogue_has_not_caught_up_with_are_listed(self):
        home = self.with_chats()
        # A chat whose first turn a usage limit stopped is in the sidebar but never reaches the catalogue.
        connection = sqlite3.connect(home / "state_5.sqlite")
        connection.execute(
            "CREATE TABLE threads (id TEXT, name TEXT, title TEXT, cwd TEXT, archived INTEGER, source TEXT, "
            "thread_source TEXT, first_user_message TEXT, recency_at INTEGER, updated_at INTEGER)")
        recent = int(seconds("2026-10-31T12:42:00+01:00"))
        connection.executemany("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            ("01b1-limited", "!!!Just a test", "Just a test, reply with ok", "/work/dash", 0, "vscode", "user",
             "Just a test, reply with ok", recent, recent),
            ("01b2-unnamed", "", "Plan the week", "/work", 0, "vscode", None, "Plan the week", 0, recent - 60),
            ("01b3-empty", "", "", "/home", 0, "vscode", None, "", recent, recent),
            ("01b4-archived", "Archived", "Archived", "/work", 1, "vscode", "user", "Old", recent, recent),
            ("01a2-new", "Archived recently", "", "/work/dash", 1, "vscode", "user", "Old", recent, recent),
            ("01a1-mine", "", "Still here", "/work/myntr", 0, "vscode", "user", "Ready", recent, recent),
            ("01b5-sub", "Helper", "Helper", "/work", 0, '{"subagent":{}}', "subagent", "Do it", recent, recent),
            ("01a5-gone", "Removed plan", "Removed plan", "/work", 0, "vscode", "user", "Plan", recent, recent),
            ("01a7-mini", "Explore PWA roadmap", "", "/mini/local-relay", 0, "vscode", "user", "Go", recent, recent),
        ])
        connection.commit()
        connection.close()
        chats = codex_resume.load_chats()
        self.assertEqual([chat["id"] for chat in chats],
                         ["01b1-limited", "01b2-unnamed", "01a2-new", "01a1-mine", "01a4-old", "01a6-status"])
        self.assertEqual((chats[0]["name"], chats[0]["cwd"]), ("!!!Just a test", "/work/dash"))
        self.assertEqual(chats[1]["name"], "Plan the week")
        self.assertEqual(codex_resume.resolve_project("dash")[1]["id"], "01b1-limited")
        # A stale sidebar can still list archived chats. Asking for their queue rejects the whole check.
        self.assertEqual([chat["id"] for chat in codex_resume.load_chats(require_threads=True)],
                         ["01b1-limited", "01b2-unnamed", "01a1-mine"])

    def test_weekly_start_needs_a_readable_thread_database(self):
        home = self.with_chats()
        with self.assertRaisesRegex(RuntimeError, "thread database"):
            codex_resume.idle_weekly_chat(datetime.now().astimezone())
        (home / "state_5.sqlite").write_text("corrupt")
        with self.assertRaisesRegex(RuntimeError, "Could not check for new Codex chats"):
            codex_resume.idle_weekly_chat(datetime.now().astimezone())

    def test_missing_chat_catalog_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(codex_resume, "CODEX_HOME", Path(temporary)):
            with self.assertRaisesRegex(RuntimeError, "chat list .* was not found"):
                codex_resume.load_chats()

    def test_chat_is_resolved_by_id_prefix_or_name_and_never_guessed(self):
        self.with_chats()
        self.assertEqual(codex_resume.resolve_chat("01a4")["id"], "01a4-old")
        self.assertEqual(codex_resume.resolve_chat("01a2-new")["id"], "01a2-new")
        self.assertEqual(codex_resume.resolve_chat("status board")["id"], "01a6-status")
        for query, expected in (
            ("stat boa", "01a6-status"), ("board status", "01a6-status"),
            ("fre pro", "01a2-new"), ("pro fre", "01a2-new"),
        ):
            with self.subTest(query=query):
                self.assertEqual(codex_resume.resolve_chat(query)["id"], expected)
        with self.assertRaisesRegex(RuntimeError, "No chat matches"):
            codex_resume.resolve_chat("status zebra")
        with self.assertRaises(RuntimeError) as ambiguous:
            codex_resume.resolve_chat("find current")
        message = str(ambiguous.exception)
        self.assertIn("2 chats match", message)
        self.assertIn(f"{shown('2026-09-04T13:56:00+02:00')}  01a1-mine", message)
        self.assertIn(f"{shown('2026-08-01T10:00:00+02:00')}  01a4-old", message)
        for query in ("guardian", "removed", "plain chatgpt", "explore pwa", "nothing like this"):
            with self.subTest(query=query), self.assertRaisesRegex(RuntimeError, "No chat matches"):
                codex_resume.resolve_chat(query)

    def test_chat_is_resolved_now_and_stored_for_scheduled_runs(self):
        self.with_chats()
        with (
            patch.object(codex_resume, "resume_through_queue") as queue,
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(codex_resume.main(["--now", "--chat", "01a1"]), 0)
        queue.assert_called_once()
        self.assertEqual(queue.call_args.args[0]["id"], "01a1-mine")
        self.assertEqual(output.getvalue(), "Resuming in chat 'Find current project status'.\n")
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            output = io.StringIO()
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(output),
            ):
                codex_resume.main(["--time", "16:30", "--chat", "status board"])
                codex_resume.main(["--status"])
            with plist_path.open("rb") as agent_file:
                arguments = plistlib.load(agent_file)["ProgramArguments"]
            self.assertEqual(arguments[-4:-2], ["--chat", "01a6-status"])
            self.assertEqual(output.getvalue().count("in chat 'Status board'."), 1)
            self.assertIn("\n  Chat        'Status board'\n", output.getvalue())
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "wait_until_scheduled_time"),
                patch.object(codex_resume, "resume_through_queue") as queue,
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(codex_resume.main(arguments[4:]), 0)
            self.assertEqual(queue.call_args.args[0]["name"], "Status board")

    def test_project_matches_folder_names_and_picks_its_latest_chat(self):
        self.with_chats()
        for query, chat_id in (("myntr", "01a1-mine"), ("DAS", "01a2-new"), ("/work", "01a6-status")):
            with self.subTest(query=query):
                self.assertEqual(codex_resume.resolve_project(query)[1]["id"], chat_id)
        with self.assertRaisesRegex(RuntimeError, "projects match 'o'") as error:
            codex_resume.resolve_project("o")
        self.assertIn("/work/old  'old'", str(error.exception))
        with self.assertRaisesRegex(RuntimeError, "No project matches 'local-relay'"):
            codex_resume.resolve_project("local-relay")

    def test_scheduled_project_uses_the_chat_that_is_latest_when_it_runs(self):
        home = self.with_chats()
        with (
            patch.object(codex_resume, "resume_through_queue") as queue,
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(codex_resume.main(["--now", "--project", "myntr"]), 0)
        self.assertEqual(queue.call_args.args[0]["id"], "01a1-mine")
        self.assertEqual(output.getvalue(), "Resuming in chat 'Find current project status' in project 'myntr'.\n")
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            output = io.StringIO()
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(output),
            ):
                codex_resume.main(["--time", "16:30", "--project", "myntr"])
                codex_resume.main(["--status"])
            with plist_path.open("rb") as agent_file:
                arguments = plistlib.load(agent_file)["ProgramArguments"]
            self.assertEqual(arguments[-4:-2], ["--project", "/work/myntr"])
            self.assertEqual(output.getvalue().count("in the latest chat in project 'myntr'."), 1)
            self.assertIn("\n  Chat        latest chat in project 'myntr'\n", output.getvalue())
            self.assertNotIn("in chat", output.getvalue())
            (home / codex_resume.CHAT_CATALOG).unlink()
            write_catalog(home / codex_resume.CHAT_CATALOG, self.chat_rows() + [
                ("local", "01a8-later", "Later myntr work", "/work/myntr", "user", 0,
                 0, seconds("2026-10-19T12:00:00+02:00")),
            ])
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "wait_until_scheduled_time"),
                patch.object(codex_resume, "resume_through_queue") as queue,
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(codex_resume.main(arguments[4:]), 0)
            self.assertEqual(queue.call_args.args[0]["id"], "01a8-later")

    def test_scheduled_project_without_chats_fails_and_unloads(self):
        self.with_chats()
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            plist_path.write_bytes(b"")
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "wait_until_scheduled_time"),
                patch.object(codex_resume, "resume_through_queue") as queue,
                patch.object(codex_resume, "launchctl") as launchctl,
                redirect_stderr(io.StringIO()) as errors,
            ):
                self.assertEqual(codex_resume.main(
                    ["--project", "/work/deleted", "--scheduled", "2026-10-19T16:30:00+02:00"]), 1)
            queue.assert_not_called()
            launchctl.assert_called_once()
            self.assertFalse(plist_path.exists())
            self.assertIn("No project matches '/work/deleted'", errors.getvalue())

    def test_project_and_chat_cannot_be_combined_and_need_an_action(self):
        for arguments in (["--now", "--chat", "x", "--project", "y"], ["--status", "--project", "y"]):
            with self.subTest(arguments=arguments), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    codex_resume.main(arguments)
                self.assertEqual(error.exception.code, 2)

    def test_chat_needs_an_action_that_uses_it(self):
        for arguments in (["--status", "--chat", "x"], ["--list", "--chat", "x"]):
            with self.subTest(arguments=arguments), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    codex_resume.main(arguments)
                self.assertEqual(error.exception.code, 2)

    def test_app_server_request_uses_the_shared_client_as_codex_resume(self):
        with patch.object(codex_resume.codex_app_server, "request", return_value={"ok": 1}) as request:
            self.assertEqual(REAL_APP_SERVER_REQUEST("thread/queue/list", {"threadId": "01a1"}), {"ok": 1})
        request.assert_called_once_with("thread/queue/list", {"threadId": "01a1"}, client="codex-resume")
        self.assertIs(codex_resume.AppServerRejectedError, codex_resume.codex_app_server.RejectedError)

    def fake_queue(self, listings, add_error=None, on_add=None, home=None):
        """Fake the app server's queue; each list request takes the next listing, repeating the last one."""
        calls = []

        def request(method, params=None):
            calls.append((method, params))
            if method == "thread/queue/add":
                if add_error is not None:
                    raise add_error
                if on_add is not None:
                    on_add()
                return {"queuedSubmission": {"id": "q1"}}
            if method == "thread/queue/list":
                listing = listings.pop(0) if len(listings) > 1 else listings[0]
                if isinstance(listing, Exception):
                    raise listing
                return listing
            raise AssertionError(f"unexpected {method}")

        if home is None:
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            home = Path(temporary.name)
        # Sleeping moves a fake clock on, so waits for the app end at once instead of spinning in real time.
        clock = [0.0]
        for patcher in (
            patch.object(codex_resume, "app_server_request", side_effect=request),
            patch.object(codex_resume, "CODEX_HOME", home),
            patch.object(codex_resume, "REPLY_RESULT_SECONDS", 0),
            patch.object(codex_resume.time, "sleep",
                         side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            patch.object(codex_resume.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        return calls

    def queued(self, *ids, cursor=None):
        return {"data": [{"id": item} for item in ids], "nextCursor": cursor}

    def write_session_log(self, *events, age=0, stamped=None):
        """Append reply events to the local chat's session log, as the app does, last written age seconds ago;
        the records are stamped at stamped, or now."""
        path = codex_resume.CODEX_HOME / "sessions/2026/10/20/rollout-2026-10-20T10-00-00-01a1-mine.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as log:
            log.write(json.dumps({"type": "response_item", "payload": {"type": "message"}}) + "\n")
            for event in events:
                payload = event if isinstance(event, dict) else {"type": event}
                moment = (stamped or datetime.now().astimezone()).astimezone(timezone.utc)
                log.write(json.dumps({"timestamp": f"{moment:%Y-%m-%dT%H:%M:%S.%f}"[:-3] + "Z",
                                      "type": "event_msg", "payload": payload}) + "\n")
        written = datetime.now().timestamp() - age
        os.utime(path, (written, written))

    LOCAL_CHAT = {"id": "01a1-mine", "name": "Find current project status", "cwd": "/work/myntr"}

    def limit_stop(self, turn):
        return {"type": "task_complete", "turn_id": turn,
                "error": {"message": "You've hit your usage limit.", "codex_error_info": "usage_limit_exceeded"}}

    def test_stuck_chat_is_one_whose_latest_replies_all_stopped_at_a_usage_limit(self):
        self.fake_queue([self.queued()])

        def times(since=None):
            stuck = codex_resume.stuck_at_limit(self.LOCAL_CHAT, since)
            return {key: stuck[key] for key in ("closed", "stopped")}

        first, last = (datetime.fromisoformat(moment) for moment in ("2026-10-20T19:00:00+02:00",
                                                                     "2026-10-20T19:30:00+02:00"))
        self.write_session_log("task_started", "task_complete", stamped=first - timedelta(hours=1))
        self.write_session_log("task_started", self.limit_stop("t1"), stamped=first)
        self.assertEqual(times(), {"closed": first, "stopped": first})
        # Messages sent while the limit is used up stop at it too; the chat stays stuck since the first stop.
        self.write_session_log("task_started", self.limit_stop("t2"), stamped=last)
        self.assertEqual(times(), {"closed": first, "stopped": last})
        # After a resume, only later stops count: the resumed reply hitting the limit again is a new stop.
        resumed = first + timedelta(minutes=10)
        self.assertEqual(times(resumed), {"closed": last, "stopped": last})
        self.assertIsNone(codex_resume.stuck_at_limit(self.LOCAL_CHAT, last + timedelta(seconds=1)))
        self.write_session_log("task_started")
        self.assertIsNone(codex_resume.stuck_at_limit(self.LOCAL_CHAT))
        self.write_session_log("task_complete")
        self.assertIsNone(codex_resume.stuck_at_limit(self.LOCAL_CHAT))
        self.write_session_log("task_started", self.limit_stop("t3"), "turn_aborted")
        self.assertIsNone(codex_resume.stuck_at_limit(self.LOCAL_CHAT))
        self.write_session_log({"type": "task_complete", "error": {"codex_error_info": "server_error"}})
        self.assertIsNone(codex_resume.stuck_at_limit(self.LOCAL_CHAT))
        self.write_session_log(self.limit_stop("t4"), stamped=last)
        self.assertEqual(times(), {"closed": last, "stopped": last})
        # A stamp without a time zone cannot be compared with the others, so it counts as unreadable.
        self.assertIsNone(codex_resume.record_time({"timestamp": "2026-10-20T20:00:00"}))
        self.assertFalse(codex_resume.written_since({"timestamp": "2026-10-20T20:00:00"}, first))
        self.assertEqual(codex_resume.record_time({"timestamp": "2026-10-20T18:00:00Z"}), first + timedelta(hours=1))
        self.assertIsNone(codex_resume.stuck_at_limit({**self.LOCAL_CHAT, "id": "01a1-unknown"}))

    def test_stuck_chats_do_not_age_out_while_waiting_newest_first(self):
        now = datetime.fromisoformat("2026-10-27T10:00:00+02:00")
        closed = now - timedelta(days=6)
        chats = {
            "older": (closed, closed + timedelta(hours=2)),
            "latest": (closed + timedelta(hours=3), closed + timedelta(hours=3)),
            "edge": (closed - timedelta(hours=21), closed - timedelta(hours=21)),
            "earlier-limit": (closed - timedelta(hours=22), closed),
            "stale": (closed, closed + timedelta(hours=5)),
            "fine": None,
        }
        catalogue = [{"id": name, "name": name, "updated": now - timedelta(days=9 if name == "stale" else 5)}
                     for name in chats]

        def stuck(chat, since):
            self.assertIsNone(since)
            self.assertNotEqual(chat["id"], "stale")
            times = chats[chat["id"]]
            return times and {"run": chat["id"], "closed": times[0], "stopped": times[1]}

        with (patch.object(codex_resume, "load_chats", return_value=catalogue),
              patch.object(codex_resume, "stuck_at_limit", side_effect=stuck)):
            found = codex_resume.stuck_chats(now)
        self.assertEqual([chat["id"] for chat in found], ["latest", "older", "earlier-limit", "edge"])
        self.assertEqual(found[0]["name"], "latest")

    def test_recent_session_activity_keeps_chats_with_a_stale_catalogue_in_the_scan(self):
        self.fake_queue([self.queued()])
        now = datetime.fromisoformat("2026-11-10T13:50:00+01:00")
        chat = {**self.LOCAL_CHAT, "updated": datetime.fromisoformat("2026-10-28T11:02:14+01:00")}
        with patch.object(codex_resume, "load_chats", return_value=[chat]):
            for reason, discover in (("usage_limit_exceeded", codex_resume.stuck_chats),
                                     ("internal_server_error", RETRY_CHATS)):
                with self.subTest(reason=reason):
                    self.write_session_log("task_started", {
                        "type": "task_complete", "error": {"codex_error_info": reason},
                    }, stamped=now)
                    path = codex_resume.chat_log(chat)
                    for age, expected in ((timedelta(), [chat["id"]]),
                                          (timedelta(days=8), [chat["id"]]),
                                          (timedelta(days=8, seconds=1), [])):
                        written = (now - age).timestamp()
                        os.utime(path, (written, written))
                        self.assertEqual([entry["id"] for entry in discover(now)], expected)
                    os.utime(path, (now.timestamp(), now.timestamp()))
                    self.assertEqual(discover(now, {chat["id"]: now + timedelta(seconds=1)}), [])

    def test_status_lists_stuck_chats_with_what_the_next_check_does(self):
        now = datetime.fromisoformat("2026-10-22T20:00:00+02:00")
        limit = now - timedelta(hours=10)
        stops = {"a": limit + timedelta(hours=4), "b": limit + timedelta(hours=3), "c": limit + timedelta(hours=2),
                 "d": limit + timedelta(hours=1), "old": limit - timedelta(days=2)}
        catalogue = [{"id": name, "name": name, "cwd": "/work/app", "updated": now} for name in stops]
        # Until the app titles a chat, the catalogue holds its folder.
        catalogue[2]["name"] = "/work/local-relay"
        catalogue[2]["cwd"] = "/work/local-relay"

        def stuck(chat, since):
            return {"closed": stops[chat["id"]], "stopped": stops[chat["id"]]}

        # A resume in the current Codex window leaves room for two until its reported reset at 20.29.
        # Resumes from the previous window do not consume its slots.
        state = {"resumed": {"x": now - timedelta(hours=1), "y": now - timedelta(hours=6)}}
        state["sends"] = list(state["resumed"].values())

        def overview(limits):
            with (patch.object(codex_resume, "load_chats", return_value=catalogue),
                  patch.object(codex_resume, "stuck_at_limit", side_effect=stuck),
                  patch.object(codex_resume, "local_now", return_value=now),
                  patch.object(codex_resume, "usage_limits", **limits),
                  patch.object(codex_resume, "usage_allowed", return_value=True),
                  redirect_stdout(io.StringIO()) as output):
                codex_resume.print_stuck_overview(state)
            return output.getvalue().splitlines()

        t = {name: shown(stop.isoformat()) for name, stop in stops.items()}
        room = shown("2026-10-22T20:29:00+02:00")
        width = len(room)

        def table(a, b, c, d, old):
            return [
                "",
                "─ Chats stopped by a usage limit (5) ───────────────────────",
                f"  {'Stopped':<{width}}  {'Continues':<{width}}  Chat",
                f"  {t['a']}  {a:<{width}}  'a'",
                f"  {t['b']}  {b:<{width}}  'b'",
                f"  {t['c']}  {c}  untitled (local-relay, c)",
                f"  {t['d']}  {d}  'd'",
                f"  {t['old']}  {old}  'old'",
            ]

        def limits(used):
            return {"return_value": [{"name": "5-hour", "minutes": 300, "used": used,
                                      "resets": datetime.fromisoformat("2026-10-22T20:29:00+02:00")}]}

        planned = table("next check", "next check", room, room, room)
        self.assertEqual(overview(limits(40)), planned)
        with self.assertRaisesRegex(RuntimeError, "app server is down"):
            overview({"side_effect": RuntimeError("app server is down")})
        # A used-up reset releases all three slots together, even though prior sends are less than five hours old.
        after_reset = shown("2026-10-22T20:30:00+02:00")
        self.assertEqual(overview(limits(100)), table(
            after_reset, after_reset, after_reset, shown("2026-10-23T01:30:00+02:00"),
            shown("2026-10-23T01:30:00+02:00")))

    def test_status_sorts_by_resume_time_then_newest_stop_with_unplanned_chats_last(self):
        now = datetime.fromisoformat("2026-11-10T13:55:00+01:00")
        planned = [
            ({"id": "later", "name": "later", "stopped": now}, "wait", now + timedelta(hours=5)),
            ({"id": "unplanned", "name": "unplanned", "stopped": now}, "wait", None),
            ({"id": "older", "name": "older", "stopped": now - timedelta(days=2)}, "wait",
             now + timedelta(hours=1)),
            ({"id": "newer", "name": "newer", "stopped": now - timedelta(days=1)}, "wait",
             now + timedelta(hours=1)),
            ({"id": "next", "name": "next", "stopped": now - timedelta(days=3)}, "resume", now),
        ]
        with (patch.object(codex_resume, "stuck_overview", return_value=planned),
              patch.object(codex_resume, "local_now", return_value=now),
              redirect_stdout(io.StringIO()) as output):
            codex_resume.print_stuck_overview({"resumed": {}, "sends": []})
        rows = output.getvalue().splitlines()[-5:]
        self.assertEqual([row.rsplit("  ", 1)[-1] for row in rows],
                         ["'next'", "'newer'", "'older'", "'later'", "'unplanned'"])

    def test_status_while_a_limit_is_used_up_counts_the_windows_that_pass_marked_chats_by(self):
        now = datetime.fromisoformat("2026-10-22T20:00:00+02:00")
        chats = [{"id": name, "name": name} for name in ("a", "!b")]
        window = {"start": now - timedelta(hours=2), "tier": 0, "early": False}

        def overview(resets):
            limits = [{"name": "5-hour", "minutes": 300, "used": 100, "resets": datetime.fromisoformat(resets)}]
            with (patch.object(codex_resume, "stuck_chats", return_value=chats),
                  patch.object(codex_resume, "usage_limits", return_value=limits)):
                found = codex_resume.stuck_overview(now, {}, [window["start"]], window)
            return {chat["id"]: at and f"{at:%d %H.%M}" for chat, _, at in found}

        # Removing !b's mark must not merge its tier with a's when the limit resets.
        self.assertEqual(overview("2026-10-22T23:59:00+02:00"), {"a": "23 00.00", "!b": "23 05.00"})
        # Two days from now is as far as it plans, however late the limit resets.
        self.assertEqual(overview("2026-10-25T19:59:00+02:00"), {"a": None, "!b": None})

    def test_status_keeps_passed_marked_chats_behind_unmarked_chats(self):
        now = datetime.fromisoformat("2026-10-28T11:04:00+01:00")
        first = datetime.fromisoformat("2026-10-28T08:09:00+01:00")
        later = datetime.fromisoformat("2026-10-28T09:08:00+01:00")
        chats = [{"id": name, "name": name}
                 for name in ("!new", "!old", "a", "b", "c")]
        window = {"start": first, "tier": 0, "early": False}
        limits = [{"name": "5-hour", "minutes": 300, "used": 100,
                   "resets": datetime.fromisoformat("2026-10-28T13:08:00+01:00")}]
        for morning, last in ((None, "28 23.09"), ("09:00", "29 04.00")):
            with (self.subTest(morning=morning),
                  patch.object(codex_resume, "stuck_chats", return_value=chats),
                  patch.object(codex_resume, "usage_limits", return_value=limits)):
                found = codex_resume.stuck_overview(
                    now, {}, [first, later, later], window, morning, passed={"!old": first})
            self.assertEqual({chat["id"]: f"{at:%d %H.%M}" for chat, _, at in found}, {
                "a": "28 13.09", "b": "28 13.09", "c": "28 13.09", "!new": "28 18.09", "!old": last,
            })

    def test_recurring_keeps_tiers_separate_after_removing_their_marks(self):
        state = {
            "resumed": {},
            "sends": ["2026-10-28T08:09:00+01:00", "2026-10-28T09:08:00+01:00",
                      "2026-10-28T09:08:00+01:00"],
            "window": {"start": "2026-10-28T08:09:00+01:00", "tier": 0, "early": False},
            "passed": {"new": "2026-10-28T08:09:00+01:00", "old": "2026-10-28T08:09:00+01:00"},
        }
        chats = [("new", "New"), ("old", "!Old"), ("a", "a"), ("b", "b"), ("c", "c")]
        for moment, expected in (("11:15", []), ("13:09", ["a", "b", "c"]), ("14:08", []),
                                 ("18:09", ["new"]), ("19:08", []), ("23:09", ["old"])):
            resumed, _, state = self.recurring(
                chats, state=state, now=f"2026-10-28T{moment}:00+01:00",
                stopped="2026-10-28T09:25:00+01:00")
            self.assertEqual(resumed, expected, moment)
            renamed = dict(self.renames)
            chats = [(chat, renamed.get(chat, title)) for chat, title in chats]

    def test_limit_reset_releases_all_three_resume_slots_together(self):
        now = datetime.fromisoformat("2026-10-28T13:09:00+01:00")
        previous = datetime.fromisoformat("2026-10-28T08:09:00+01:00")
        later = datetime.fromisoformat("2026-10-28T09:08:00+01:00")
        chats = [{"id": name, "name": name} for name in ("a", "b", "c")]
        window = {"start": previous, "tier": 0, "early": False}
        chosen, _ = codex_resume.plan_resumes(
            chats, now, [previous, later, later], window,
            limit_end=datetime.fromisoformat("2026-10-28T18:08:00+01:00"))
        self.assertEqual([chat["id"] for chat in chosen], ["a", "b", "c"])

    def test_recurring_uses_reported_reset_instead_of_each_sends_age(self):
        state = {
            "resumed": {},
            "sends": ["2026-10-28T08:09:00+01:00", "2026-10-28T09:08:00+01:00",
                      "2026-10-28T09:08:00+01:00"],
            "window": {"start": "2026-10-28T08:09:00+01:00", "tier": 0, "early": False},
        }
        resumed, _, state = self.recurring(
            ["a", "b", "c"], state=state, now="2026-10-28T13:00:00+01:00",
            stopped="2026-10-28T09:25:00+01:00", resets="2026-10-28T13:08:00+01:00",
            sent="2026-10-28T13:09:03+01:00", allowed=[True])
        self.assertEqual(resumed, ["a", "b", "c"])
        self.wait.assert_called_once_with("2026-10-28T13:09:00+01:00")
        # A new live reset, not the queueing time, is saved as the window's end.
        resumed, _, state = self.recurring(
            ["a", "b", "c", "d"], state=state, now="2026-10-28T13:15:00+01:00",
            stopped="2026-10-28T09:25:00+01:00", limit_end="2026-10-28T18:08:00+01:00")
        self.assertEqual(resumed, [])
        self.assertEqual(state["window"]["end"], "2026-10-28T18:08:00+01:00")
        resumed, _, _ = self.recurring(
            ["d"], state=state, now="2026-10-28T18:08:00+01:00",
            stopped="2026-10-28T09:25:00+01:00", limit_end="2026-10-28T23:08:00+01:00")
        self.assertEqual(resumed, ["d"])

    def test_window_codex_starts_seconds_after_the_sends_keeps_them(self):
        state = {
            "resumed": {},
            "sends": ["2026-10-28T08:09:00+01:00", "2026-10-28T09:08:00+01:00",
                      "2026-10-28T09:08:00+01:00"],
            "window": {"start": "2026-10-28T08:09:00+01:00", "tier": 0, "early": False},
            "passed": {"kill": "2026-10-28T08:09:00+01:00"},
            "tiers": {"kill": {"tier": 1, "marks": 0}},
        }
        resumed, _, state = self.recurring(
            ["a", "b", "c", ("kill", "Kill")], state=state, now="2026-10-28T13:00:00+01:00",
            stopped="2026-10-28T09:25:00+01:00", resets="2026-10-28T13:08:00+01:00",
            sent="2026-10-28T13:09:35+01:00", allowed=[True])
        self.assertEqual(resumed, ["a", "b", "c"])
        # Codex starts its window when it takes the first message, seconds after the sends were recorded.
        resumed, _, state = self.recurring(
            [("kill", "Kill")], state=state, now="2026-10-28T13:25:00+01:00",
            stopped="2026-10-28T09:25:00+01:00", limit_end="2026-10-28T18:09:46+01:00")
        self.assertEqual(resumed, [])
        resumed, _, _ = self.recurring(
            [("kill", "Kill")], state=state, now="2026-10-28T18:10:00+01:00",
            stopped="2026-10-28T09:25:00+01:00", limit_end="2026-10-28T23:10:00+01:00")
        self.assertEqual(resumed, ["kill"])

    def test_recurring_reports_unreadable_or_missing_five_hour_limits(self):
        with patch.object(codex_resume, "five_hour_reset",
                          side_effect=RuntimeError("Codex reported no 5-hour usage window")):
            with self.assertRaisesRegex(RuntimeError, "no 5-hour usage window"):
                self.recurring(["a"])
        self.usage.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "no 5-hour usage window"):
            codex_resume.five_hour_reset([
                {"minutes": 10080, "used": 10, "resets": datetime.fromisoformat("2026-11-04T08:08:00+01:00")}])

    def recurring(self, chats, allowed=True, state=None, queued=True, now="2026-10-21T10:00:00+02:00",
                  stopped="2026-10-21T01:00:00+02:00", minutes=15, resets=None, sent=None, after_wait=None,
                  morning=None, rename_error=None, scan_error=None, limit_end=None, weekly_reset=None,
                  weekly_used=1, left_queued=()):
        """Run one recurring check, set up every minutes, with chats stuck since stopped and a used-up limit
        resetting at resets; allowed is the answer, or the answers in turn, to whether the limits allow use.
        A wait ends at sent, with the chats in after_wait (default: the same) still stuck. Chats are named by
        their id, or given as (id, title); if given, reading them fails with scan_error and renaming one with
        rename_error, and self.renames records the new names. Following leaves the chats in left_queued queued.
        Return the chats it resumed, what it printed, and the state it saved."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        state_path = Path(temporary.name) / "state/recurring.json"
        if state is not None:
            state_path.parent.mkdir()
            state_path.write_text(state if isinstance(state, str) else json.dumps(state))
        self.state_path = state_path
        plist_path = Path(temporary.name) / "recurring.plist"
        if minutes is not None:
            plist_path.write_bytes(plistlib.dumps({"StartInterval": minutes * 60}))
        moment = datetime.fromisoformat(now)
        default_end = moment + timedelta(hours=5)
        if isinstance(state, dict) and state.get("window"):
            running = state["window"]
            end = datetime.fromisoformat(running.get("end", running["start"]))
            if "end" not in running:
                end += timedelta(hours=5)
            if end > moment:
                default_end = end
        windows = [{"name": "5-hour", "minutes": 300, "used": 100 if resets else 40,
                    "resets": datetime.fromisoformat(resets or limit_end) if resets or limit_end else default_end}]
        if weekly_reset is not None:
            windows.append({"name": "weekly", "minutes": 10080, "used": weekly_used,
                            "resets": datetime.fromisoformat(weekly_reset)})
        resumed = []

        def resume(chat, message, stamp):
            self.assertIsNone(message)
            # The resume is recorded before anything is queued, so a crash cannot send it twice.
            self.assertEqual(datetime.fromisoformat(json.loads(state_path.read_text())["resumed"][chat["id"]]),
                             datetime.fromisoformat(sent or now))
            resumed.append(chat["id"])
            outcome = queued.pop(0) if isinstance(queued, list) else queued
            if isinstance(outcome, Exception):
                raise outcome
            if outcome == "replying":
                return None
            if not outcome:
                raise codex_resume.NotQueuedError("Could not queue the message, so nothing was sent: rejected")
            return {"chat": chat, "item": "q", "path": None, "offset": 0,
                    "queued_at": datetime.fromisoformat(sent or now)}

        def stuck(moment, since):
            # As the real one does, stops before a chat's last resume do not count.
            if scan_error is not None:
                raise scan_error
            stop = datetime.fromisoformat(stopped)
            waited = after_wait is not None and wait.called
            found = [chat if isinstance(chat, tuple) else (chat, chat) for chat in (after_wait if waited else chats)]
            return [{**self.LOCAL_CHAT, "id": chat, "name": title, "stopped": stop}
                    for chat, title in found if chat not in since or since[chat] < stop]

        answers = {"side_effect": allowed} if isinstance(allowed, list) else {"return_value": allowed}
        self.renames = []

        def rename(method, params):
            self.assertEqual(method, "thread/name/set")
            if rename_error is not None:
                raise rename_error
            self.renames.append((params["threadId"], params["name"]))
            return {}

        with (patch.object(codex_resume, "RECURRING_STATE_PATH", state_path),
              patch.object(codex_resume, "RECURRING_PLIST_PATH", plist_path),
              patch.object(codex_resume, "stuck_chats", side_effect=stuck),
              patch.object(codex_resume, "usage_allowed", **answers) as usage,
              patch.object(codex_resume, "usage_limits", return_value=windows),
              patch.object(codex_resume, "wait_until_scheduled_time") as wait,
              patch.object(codex_resume, "local_now", return_value=datetime.fromisoformat(sent or now)),
              patch.object(codex_resume, "queue_message", side_effect=resume),
              patch.object(codex_resume, "watch_queued", side_effect=lambda entries, left=None: left.extend(
                  entry for entry in entries if entry["chat"]["id"] in left_queued)) as watch,
              patch.object(codex_resume, "app_server_request", side_effect=rename),
              patch.object(codex_resume, "log_stamp", return_value="[stamp] "),
              redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors):
            self.usage, self.wait, self.watch = usage, wait, watch
            try:
                codex_resume.recurring_check(datetime.fromisoformat(now), morning)
            finally:
                self.errors = errors.getvalue()
        return resumed, output.getvalue(), json.loads(state_path.read_text())

    def test_recurring_check_resumes_up_to_three_stuck_chats_once_per_stop(self):
        resumed, output, state = self.recurring(["a", "b", "c", "d"])
        self.assertEqual(resumed, ["a", "b", "c"])
        self.assertEqual(output.splitlines()[0], f"[stamp] Chat 'a' stopped at a usage limit "
                                                 f"{shown('2026-10-21T01:00:00+02:00')}; resuming it.")
        self.assertEqual(state["checked"], "2026-10-21T10:00:00+02:00")
        self.assertEqual(sorted(state["resumed"]), ["a", "b", "c"])
        # All three are queued before any is followed, so none waits for another's reply.
        self.watch.assert_called_once()
        self.assertEqual([entry["chat"]["id"] for entry in self.watch.call_args.args[0]], ["a", "b", "c"])
        # Within five hours the cap is spent; later, the next chat gets its turn, but never a resumed one again.
        self.assertEqual(self.recurring(["a", "d"], state=state, now="2026-10-21T14:59:00+02:00")[0], [])
        resumed, _, state = self.recurring(["a", "d"], state=state, now="2026-10-21T15:01:00+02:00")
        self.assertEqual(resumed, ["d"])
        self.assertEqual(self.recurring(["a", "b", "d"], state=state, now="2026-10-22T10:00:00+02:00")[0], [])
        # A limit stop after their resumes makes chats due again.
        self.assertEqual(self.recurring(["a", "b"], state=state, now="2026-10-22T10:00:00+02:00",
                                        stopped="2026-10-21T12:00:00+02:00")[0], ["a", "b"])

    def test_recurring_check_resumes_a_chat_again_after_its_resumed_reply_hits_the_limit(self):
        self.fake_queue([self.queued()])
        chat = {**self.LOCAL_CHAT, "updated": datetime.fromisoformat("2026-10-21T12:00:00+02:00")}
        self.write_session_log("task_started", self.limit_stop("t1"),
                               stamped=datetime.fromisoformat("2026-10-21T01:00:00+02:00"))
        state_path = codex_resume.CODEX_HOME / "recurring.json"
        sent = []
        with (patch.object(codex_resume, "RECURRING_STATE_PATH", state_path),
              patch.object(codex_resume, "load_chats", return_value=[chat]),
              patch.object(codex_resume, "usage_allowed", return_value=True),
              patch.object(codex_resume, "usage_limits", return_value=[
                  {"name": "5-hour", "minutes": 300, "used": 40,
                   "resets": datetime.fromisoformat("2026-10-21T15:00:00+02:00")}]),
              patch.object(codex_resume, "queue_message",
                           side_effect=lambda chat, *_, **__: sent.append(chat["id"])),
              redirect_stdout(io.StringIO())):
            codex_resume.recurring_check(datetime.fromisoformat("2026-10-21T10:00:00+02:00"))
            codex_resume.recurring_check(datetime.fromisoformat("2026-10-21T16:00:00+02:00"))
            self.assertEqual(sent, ["01a1-mine"])
            self.write_session_log("task_started", "token_count", self.limit_stop("t2"),
                                   stamped=datetime.fromisoformat("2026-10-21T11:00:00+02:00"))
            codex_resume.recurring_check(datetime.fromisoformat("2026-10-21T16:00:00+02:00"))
        self.assertEqual(sent, ["01a1-mine", "01a1-mine"])

    def overload_stop(self, turn):
        return {"type": "task_complete", "turn_id": turn,
                "error": {"message": "Selected model is at capacity. Please try a different model.",
                          "codex_error_info": "server_overloaded"}}

    def test_overloaded_chat_is_one_whose_last_reply_stopped_at_capacity_within_a_day(self):
        self.fake_queue([self.queued()])
        now = datetime.fromisoformat("2026-11-03T20:00:00+01:00")
        stopped = now - timedelta(hours=1)
        chat = {**self.LOCAL_CHAT, "updated": stopped}

        def found(resumed=None):
            with patch.object(codex_resume, "load_chats", return_value=[chat]):
                return [(item["id"], item["stopped"]) for item in RETRY_CHATS(now, resumed)]

        self.write_session_log("task_started", self.limit_stop("t1"), stamped=stopped - timedelta(hours=2))
        self.assertEqual(found(), [])
        self.write_session_log("task_started", self.overload_stop("t2"), stamped=stopped)
        self.assertEqual(found(), [("01a1-mine", stopped)])
        # Once resumed, only a later stop makes it due again.
        resumed = {"01a1-mine": stopped + timedelta(minutes=15)}
        self.assertEqual(found(resumed), [])
        again = stopped + timedelta(minutes=20)
        self.write_session_log("task_started", self.overload_stop("t3"), stamped=again)
        self.assertEqual(found(resumed), [("01a1-mine", again)])
        # A model at capacity for over a day, through every retry, is left alone.
        self.write_session_log("task_started", self.overload_stop("t0"), stamped=now - timedelta(hours=25))
        with patch.object(codex_resume, "stuck_at_limit",
                          side_effect=lambda chat, since, reasons: {"closed": now - timedelta(hours=25),
                                                                    "stopped": again,
                                                                    "reasons": ["server_overloaded"]}):
            self.assertEqual(found(resumed), [])
        # A finished reply ends the run.
        self.write_session_log("task_started", "task_complete", stamped=now)
        self.assertEqual(found(), [])

    def test_temporary_errors_written_as_objects_count_and_server_errors_are_retried_three_times(self):
        self.fake_queue([self.queued()])
        now = datetime.fromisoformat("2026-11-03T20:00:00+01:00")
        chat = {**self.LOCAL_CHAT, "updated": now}

        def found():
            with patch.object(codex_resume, "load_chats", return_value=[chat]):
                return [item["reason"] for item in RETRY_CHATS(now)]

        def stop(reason, minutes):
            self.write_session_log("task_started", {"type": "task_complete", "error": {"codex_error_info": reason}},
                                   stamped=now - timedelta(minutes=minutes))

        stop({"http_connection_failed": {"http_status_code": 502}}, 60)
        self.assertEqual(found(), ["http_connection_failed"])
        stop({"context_window_exceeded": None}, 55)
        self.assertEqual(found(), [])
        # The first server error and two retries that hit one again leave a third retry.
        for minutes in (50, 40, 30):
            stop("internal_server_error", minutes)
        self.assertEqual(found(), ["internal_server_error"])
        stop("internal_server_error", 20)
        self.assertEqual(found(), [])
        # Another temporary error between them starts the count again.
        stop("server_overloaded", 15)
        stop("internal_server_error", 10)
        self.assertEqual(found(), ["internal_server_error"])

    def test_recurring_check_resumes_an_overloaded_chat_at_once_outside_the_caps(self):
        self.fake_queue([self.queued()])
        chat = {**self.LOCAL_CHAT, "updated": datetime.fromisoformat("2026-11-03T20:00:00+01:00")}
        self.write_session_log("task_started", self.overload_stop("t1"),
                               stamped=datetime.fromisoformat("2026-11-03T20:01:00+01:00"))
        state_path = codex_resume.CODEX_HOME / "recurring.json"
        sent, allowed = [], [False, True, True, True]
        with (patch.object(codex_resume, "RECURRING_STATE_PATH", state_path),
              patch.object(codex_resume, "retry_chats", RETRY_CHATS),
              patch.object(codex_resume, "load_chats", return_value=[chat]),
              patch.object(codex_resume, "usage_allowed", side_effect=allowed),
              patch.object(codex_resume, "usage_limits", side_effect=AssertionError("no limit chat waits")),
              patch.object(codex_resume, "queue_message",
                           side_effect=lambda chat, *_, **__: sent.append(chat["id"])),
              redirect_stdout(io.StringIO()) as output):
            # Not while a limit is used up, as the reply would only stop at it.
            codex_resume.recurring_check(datetime.fromisoformat("2026-11-03T20:15:00+01:00"))
            self.assertEqual(sent, [])
            codex_resume.recurring_check(datetime.fromisoformat("2026-11-03T20:30:00+01:00"))
            codex_resume.recurring_check(datetime.fromisoformat("2026-11-03T20:45:00+01:00"))
            self.assertEqual(sent, ["01a1-mine"])
            self.write_session_log("task_started", self.overload_stop("t2"),
                                   stamped=datetime.fromisoformat("2026-11-03T20:50:00+01:00"))
            codex_resume.recurring_check(datetime.fromisoformat("2026-11-03T21:00:00+01:00"))
        self.assertEqual(sent, ["01a1-mine", "01a1-mine"])
        self.assertIn("stopped with a temporary error (model at capacity)", output.getvalue())
        state = json.loads(state_path.read_text())
        self.assertEqual(state["resumed"], {"01a1-mine": "2026-11-03T21:00:00+01:00"})
        # Neither counts towards the three-chat cap or starts a usage window.
        self.assertEqual(state["sends"], [])

    def test_recurring_keeps_an_older_marked_chat_after_days_without_quota(self):
        now = datetime.fromisoformat("2026-11-01T21:00:00+01:00")
        stops = {"old": now - timedelta(days=3), "new": now - timedelta(minutes=1)}
        catalogue = [{**self.LOCAL_CHAT, "id": chat, "name": "!Old" if chat == "old" else "New",
                      "updated": stop} for chat, stop in stops.items()]

        def stuck(chat, since):
            stop = stops[chat["id"]]
            return {"closed": stop, "stopped": stop} if since is None or stop > since else None

        sent = []

        def rename(chat, name, failure):
            next(entry for entry in catalogue if entry["id"] == chat["id"])["name"] = name
            return True

        with tempfile.TemporaryDirectory() as temporary:
            with (patch.object(codex_resume, "RECURRING_STATE_PATH", Path(temporary) / "recurring.json"),
                  patch.object(codex_resume, "RECURRING_PLIST_PATH", Path(temporary) / "absent.plist"),
                  patch.object(codex_resume, "load_chats", return_value=catalogue),
                  patch.object(codex_resume, "stuck_at_limit", side_effect=stuck),
                  patch.object(codex_resume, "usage_limits", return_value=[
                      {"name": "5-hour", "minutes": 300, "used": 100,
                       "resets": now + timedelta(hours=1)}]) as limits,
                  patch.object(codex_resume, "usage_allowed", return_value=False) as allowed,
                  patch.object(codex_resume, "queue_message",
                               side_effect=lambda chat, *args: sent.append(chat["id"]) or {"chat": chat}),
                  patch.object(codex_resume, "watch_queued"),
                  patch.object(codex_resume, "rename_chat", side_effect=rename),
                  redirect_stdout(io.StringIO())):
                codex_resume.recurring_check(now)
                self.assertEqual(sent, [])
                now += timedelta(days=2)
                limits.return_value[0]["resets"] = now + timedelta(hours=1)
                codex_resume.recurring_check(now)
                self.assertEqual(sent, [])
                limits.return_value = [{"name": "5-hour", "minutes": 300, "used": 40,
                                        "resets": now + timedelta(hours=5)}]
                allowed.return_value = True
                codex_resume.recurring_check(now)
                self.assertEqual(sent, ["new"])
                # The older chat still waits in its retained tier, even after another day.
                now += timedelta(days=1)
                limits.return_value[0]["resets"] = now + timedelta(hours=5)
                codex_resume.recurring_check(now)
                self.assertEqual(sent, ["new", "old"])
                codex_resume.recurring_check(now + timedelta(hours=6))
                self.assertEqual(sent, ["new", "old"])

    def test_recurring_check_stops_when_its_record_is_unreadable(self):
        for state in ("{\"resumed\": {\"a\": ", "[]", '{"resumed": {"a": "yesterday"}}',
                      '{"resumed": {"a": "2026-10-21T09:00:00"}}',
                      '{"resumed": {}, "tiers": {"a": {"tier": -1, "marks": 0}}}',
                      '{"resumed": {}, "tiers": {"a": {"tier": 1}}}',
                      '{"resumed": {}, "checked": "2026-10-21T09:00:00"}',
                      '{"resumed": {}, "weekly_reset": "2026-10-21T09:00:00"}',
                      '{"resumed": {}, "weekly_prompt_until": "2026-12-26T09:00:00"}',
                      '{"resumed": {}, "unattended": {"a": {"activity": [], "since": "2026-10-21T09:00:00Z"}}}',
                      '{"resumed": {}, "unattended": {"a": {"activity": ["a", "b", "c", ""], "since": "bad"}}}',
                      '{"resumed": {}, "unattended": {"a": {"activity": ["a", "b", "c", ""], '
                      '"since": "2026-10-21T09:00:00"}}}'):
            with self.subTest(state=state):
                with self.assertRaisesRegex(RuntimeError, "recurring.json .*; fix or delete it"):
                    self.recurring(["a"], state=state)
                self.usage.assert_not_called()

    def test_recurring_check_skips_while_another_check_runs(self):
        with tempfile.TemporaryDirectory() as temporary:
            state_path = Path(temporary) / "recurring.json"
            with (state_path.with_suffix(".lock").open("w") as lock,
                  patch.object(codex_resume, "RECURRING_STATE_PATH", state_path),
                  patch.object(codex_resume, "stuck_chats") as stuck):
                fcntl.flock(lock, fcntl.LOCK_EX)
                codex_resume.recurring_check()
                stuck.assert_not_called()
                fcntl.flock(lock, fcntl.LOCK_UN)
                stuck.return_value = []
                codex_resume.recurring_check()
                stuck.assert_called_once()

    def test_recurring_check_forgets_resumes_older_than_the_logs_it_scans(self):
        state = {"resumed": {"a": "2026-10-13T09:59:00+02:00", "b": "2026-10-13T10:00:00+02:00"}}
        resumed, _, state = self.recurring(["a", "b"], state=state, stopped="2026-10-13T08:00:00+02:00")
        self.assertEqual(resumed, ["a"])
        self.assertEqual(state["resumed"], {"b": "2026-10-13T10:00:00+02:00", "a": "2026-10-21T10:00:00+02:00"})

    def test_recurring_check_sends_nothing_while_a_limit_is_used_up(self):
        resumed, output, state = self.recurring(["a"], allowed=False)
        self.assertEqual((resumed, output, state["resumed"]), ([], "", {}))
        self.assertEqual(state["checked"], "2026-10-21T10:00:00+02:00")
        # Without the weekly option, the limits are only read when there is a chat to resume.
        self.recurring([])
        self.usage.assert_not_called()

    @contextmanager
    def idle_week(self):
        """A recurring check with two finished local chats and an unused week."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = patch.object(codex_resume, "CODEX_HOME", Path(temporary.name))
        home.start()
        self.addCleanup(home.stop)
        self.write_session_log("task_started", "task_complete")
        path = codex_resume.chat_log(self.LOCAL_CHAT)
        self.other_log = path.with_name(path.name.replace("01a1-mine", "older"))
        shutil.copyfile(path, self.other_log)
        self.now = datetime.fromisoformat("2026-12-26T06:00:00+01:00")
        self.chats = [{**self.LOCAL_CHAT, "updated": self.now - timedelta(hours=1)},
                      {**self.LOCAL_CHAT, "id": "older", "updated": self.now - timedelta(days=1)}]
        self.state_path = codex_resume.CODEX_HOME / "recurring.json"
        self.adds = []
        self.advance_idle_week(timedelta())
        self.add_error = None

        def request(method, params=None):
            if method == "account/rateLimits/read":
                if not sleep.called:
                    return self.first
                sleep.assert_called_once_with(15)
                sleep.reset_mock()
                return self.second
            if method == "thread/queue/add":
                self.assertTrue(json.loads(self.state_path.read_text())["weekly_prompt_until"])
                self.adds.append(params)
                if self.add_error:
                    raise self.add_error
                return {"queuedSubmission": {"id": "q1"}}
            raise AssertionError(method)

        with (patch.object(codex_resume, "RECURRING_STATE_PATH", self.state_path),
              patch.object(codex_resume, "load_chats", side_effect=lambda **_: self.chats),
              patch.object(codex_resume.time, "sleep") as sleep,
              patch.object(codex_resume, "local_now",
                           side_effect=lambda: self.now + timedelta(seconds=15 if sleep.called else 0)),
              patch.object(codex_resume, "app_server_request", side_effect=request),
              patch.object(codex_resume.codex_app_server, "AppServer") as server,
              patch.object(codex_resume, "watch_queued") as self.watch,
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            self.queues = server.return_value.__enter__.return_value.request
            self.queues.return_value = self.queued()
            yield

    def advance_idle_week(self, elapsed):
        """Move the clock and prepare two readings of an unused week, 15 seconds apart."""
        def limits(now):
            result = self.window_limits(15, now + timedelta(hours=2))
            result["rateLimits"]["secondary"].update(usedPercent=0, resetsAt=int((now + timedelta(days=7)).timestamp()))
            return result

        self.now += elapsed
        self.first = limits(self.now)
        self.second = limits(self.now + timedelta(seconds=15))

    def test_idle_week_is_opt_in_and_yields_to_waiting_chats_and_retries(self):
        with self.idle_week(), patch.object(codex_resume, "start_idle_week") as start:
            codex_resume.recurring_check(self.now)
            start.assert_not_called()
            with patch.object(codex_resume, "retry_chats", return_value=[self.chats[0]]), \
                    patch.object(codex_resume, "usage_allowed", return_value=False):
                codex_resume.recurring_check(self.now, start_weekly_window=True)
            start.assert_not_called()
            self.write_session_log("task_started", self.limit_stop("t1"), stamped=self.now)
            with patch.object(codex_resume, "rename_chat", return_value=True):
                codex_resume.recurring_check(self.now, "09:00", start_weekly_window=True)
            start.assert_not_called()
            self.assertEqual(self.adds, [])

    def test_idle_week_sends_one_question_to_newest_chat_even_during_morning_hold(self):
        with self.idle_week():
            codex_resume.recurring_check(self.now, "09:00", start_weekly_window=True)
            self.assertEqual(len(self.adds), 1)
            self.assertEqual(self.adds[0]["threadId"], "01a1-mine")
            self.assertEqual(self.adds[0]["input"][0]["text"],
                             "What’s next? Reply briefly with suggestions only. Don’t take any actions.")
            self.assertEqual(self.watch.call_args.args[0][0]["item"], "q1")
            state = json.loads(self.state_path.read_text())
            self.assertEqual((state["resumed"], state["sends"], state["window"]), ({}, [], None))
            self.advance_idle_week(timedelta(minutes=15))
            codex_resume.recurring_check(self.now, start_weekly_window=True)
            self.assertEqual(len(self.adds), 1)
            self.advance_idle_week(timedelta(days=7))
            codex_resume.recurring_check(self.now, start_weekly_window=True)
            self.assertEqual(len(self.adds), 2)

    def test_idle_week_needs_two_unused_moving_readings_and_permission(self):
        for case in ("used", "fixed", "short", "blocked", "exhausted", "missing", "unknown", "started", "lag"):
            with self.subTest(case=case), self.idle_week():
                weekly = self.second["rateLimits"]["secondary"]
                if case == "used":
                    self.first["rateLimits"]["secondary"]["usedPercent"] = 1
                elif case == "fixed":
                    self.second = self.first
                elif case == "short":
                    self.first["rateLimits"]["secondary"]["resetsAt"] -= 3600
                    weekly["resetsAt"] -= 3600
                elif case == "blocked":
                    self.second["ordinaryUsageAllowed"] = False
                elif case == "exhausted":
                    self.second["rateLimits"]["primary"]["usedPercent"] = 100
                elif case == "missing":
                    del self.second["rateLimits"]["secondary"]
                elif case == "unknown":
                    del weekly["usedPercent"]
                elif case == "started":
                    weekly["usedPercent"] = 1
                elif case == "lag":
                    weekly["resetsAt"] -= 8
                codex_resume.recurring_check(self.now, start_weekly_window=True)
                self.assertEqual(self.adds, [])

    def test_idle_week_can_start_again_after_confirmed_usage_and_early_reset(self):
        with self.idle_week():
            codex_resume.recurring_check(self.now, start_weekly_window=True)
            self.now += timedelta(days=1)
            self.first["rateLimits"]["secondary"]["usedPercent"] = 48
            codex_resume.recurring_check(self.now, start_weekly_window=True)
            self.assertEqual(len(self.adds), 1)
            self.advance_idle_week(timedelta(hours=1))
            codex_resume.recurring_check(self.now, start_weekly_window=True)
            self.assertEqual(len(self.adds), 2)

    def test_idle_week_skips_busy_missing_or_queued_chats(self):
        for case in ("empty", "busy", "target busy", "missing", "queued", "late start"):
            with self.subTest(case=case), self.idle_week():
                if case == "empty":
                    self.chats.clear()
                elif case == "busy":
                    self.other_log.write_text(self.other_log.read_text().replace("task_complete", "task_started"))
                elif case == "target busy":
                    self.write_session_log("task_started")
                elif case == "missing":
                    self.other_log.unlink()
                elif case == "queued":
                    self.queues.side_effect = lambda method, params: (
                        self.queued("pending") if params["threadId"] == "older" else self.queued())
                with patch.object(codex_resume, "replying", return_value=case == "late start"):
                    codex_resume.recurring_check(self.now, start_weekly_window=True)
                self.assertEqual(self.adds, [])

    def test_idle_week_retries_only_a_definite_queue_rejection(self):
        for rejected in (True, False):
            with self.subTest(rejected=rejected), self.idle_week():
                self.add_error = (codex_resume.AppServerRejectedError("no") if rejected else RuntimeError("lost"))
                with self.assertRaises(RuntimeError):
                    codex_resume.recurring_check(self.now, start_weekly_window=True)
                self.add_error = None
                codex_resume.recurring_check(self.now, start_weekly_window=True)
                self.assertEqual(len(self.adds), 2 if rejected else 1)

    def test_recurring_check_waits_for_a_reset_before_its_next_check_and_sends_a_minute_after(self):
        # The resume is recorded when the wait actually ended, which can be late, as when the Mac slept.
        resumed, output, state = self.recurring(["a"], allowed=[False, True], resets="2026-10-21T10:10:00+02:00",
                                                sent="2026-10-21T16:00:00+02:00")
        self.assertEqual(datetime.fromisoformat(self.wait.call_args.args[0]),
                         datetime.fromisoformat("2026-10-21T10:11:00+02:00"))
        self.assertEqual(resumed, ["a"])
        self.assertEqual(datetime.fromisoformat(state["resumed"]["a"]),
                         datetime.fromisoformat("2026-10-21T16:00:00+02:00"))
        # Only chats still stuck after the wait are resumed, not one resumed meanwhile.
        resumed, _, _ = self.recurring(["a", "b"], allowed=[False, True], resets="2026-10-21T10:10:00+02:00",
                                       sent="2026-10-21T10:11:03+02:00", after_wait=["b"])
        self.assertEqual(resumed, ["b"])
        resumed, _, _ = self.recurring(["a"], allowed=[False], resets="2026-10-21T10:10:00+02:00",
                                       sent="2026-10-21T10:11:03+02:00", after_wait=[])
        self.assertEqual(resumed, [])
        self.assertEqual(output.splitlines()[0], "[stamp] 1 chat(s) stopped at a usage limit; waiting until "
                                                 f"{shown('2026-10-21T10:11:00+02:00')}, a minute after it resets.")
        # A reset at or after the next check, a limit still used up after the wait, or a used-up limit with no
        # reset time (or no recurring job to know the interval) is left to a later check.
        for resets, allowed, minutes in (("2026-10-21T10:14:00+02:00", [False, True], 15),
                                         ("2026-10-21T10:10:00+02:00", [False, False], 15),
                                         (None, [False, True], 15),
                                         ("2026-10-21T10:10:00+02:00", [False, True], None)):
            with self.subTest(resets=resets, allowed=allowed, minutes=minutes):
                resumed, _, state = self.recurring(["a"], allowed=allowed, resets=resets, minutes=minutes)
                self.assertEqual((resumed, state["resumed"]), ([], {}))
                self.assertEqual(self.wait.called, allowed == [False, False])

    def test_recurring_check_follows_the_chats_it_queued_before_the_app_server_failed(self):
        with self.assertRaisesRegex(RuntimeError, "app-server crashed"):
            self.recurring(["a", "b", "c"], queued=[True, RuntimeError("app-server crashed"), True])
        self.watch.assert_called_once()
        self.assertEqual([entry["chat"]["id"] for entry in self.watch.call_args.args[0]], ["a"])
        # The failed chat stays recorded, as its message may have been queued, and c is left to a later check.
        self.assertEqual(sorted(json.loads(self.state_path.read_text())["resumed"]), ["a", "b"])

    def test_recurring_cap_counts_each_resume_even_of_the_same_chat(self):
        # a was resumed twice in the last five hours, which its single time in resumed cannot show.
        state = {"resumed": {"a": "2026-10-21T09:00:00+02:00"},
                 "sends": ["2026-10-21T04:00:00+02:00", "2026-10-21T07:00:00+02:00", "2026-10-21T09:00:00+02:00"]}
        resumed, _, state = self.recurring(["a", "b", "c"], state=state, stopped="2026-10-21T09:30:00+02:00",
                                            limit_end="2026-10-21T12:00:00+02:00")
        self.assertEqual(resumed, ["a"])
        # Sends older than five hours are dropped.
        self.assertEqual(state["sends"], ["2026-10-21T07:00:00+02:00", "2026-10-21T09:00:00+02:00",
                                          "2026-10-21T10:00:00+02:00"])

    def test_recurring_check_retries_a_chat_when_nothing_was_queued(self):
        resumed, _, state = self.recurring(["a"], queued=False)
        self.assertEqual((resumed, state["resumed"], state["sends"]), (["a"], {}, []))
        self.assertEqual(self.errors, "[stamp] Could not queue the message, so nothing was sent: rejected\n")
        self.assertEqual(self.recurring(["a"], state=state)[0], ["a"])
        earlier = {"resumed": {"a": "2026-10-20T10:00:00+02:00"}}
        resumed, _, state = self.recurring(["a"], state=earlier, queued=False)
        self.assertEqual((resumed, state["resumed"]), (["a"], earlier["resumed"]))

    def test_recurring_stops_retrying_after_24_uninterrupted_hours_of_opportunity(self):
        start = datetime.fromisoformat("2026-10-21T10:00:00+02:00")
        state = None
        for check in range(96):
            moment = start + timedelta(minutes=15 * check)
            resumed, _, state = self.recurring(["a"], queued=False, state=state, now=moment.isoformat())
            self.assertEqual(resumed, ["a"])
        resumed, _, state = self.recurring(
            ["a"], queued=False, state=state, now=(start + timedelta(hours=24)).isoformat())
        self.assertEqual(resumed, [])
        self.assertEqual(state["unattended"]["a"]["since"], start.isoformat())
        before = self.state_path.read_bytes()
        now = start + timedelta(hours=24)
        chat = {"id": "a", "name": "a", "stopped": datetime.fromisoformat("2026-10-21T01:00:00+02:00")}
        with (patch.object(codex_resume, "RECURRING_STATE_PATH", self.state_path),
              patch.object(codex_resume, "stuck_chats", return_value=[chat]),
              patch.object(codex_resume, "local_now", return_value=now),
              patch.object(codex_resume, "recurring_minutes", return_value=15),
              patch.object(codex_resume, "usage_limits", return_value=[
                  {"name": "5-hour", "minutes": 300, "used": 40, "resets": now + timedelta(hours=5)}]),
              patch.object(codex_resume, "usage_allowed", return_value=True),
              redirect_stdout(io.StringIO()) as output):
            codex_resume.print_stuck_overview(codex_resume.load_recurring_state())
        self.assertIn("24 hours unattended", output.getvalue())
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_recurring_restarts_the_clock_on_activity_and_observation_gaps(self):
        start = "2026-10-21T10:00:00+02:00"
        for change in ("message", "title", "gap"):
            with self.subTest(change=change):
                _, _, state = self.recurring(["a"], queued=False, now=start)
                later = "2026-10-21T10:15:00+02:00"
                chats, stopped = ["a"], "2026-10-21T01:00:00+02:00"
                if change == "message":
                    stopped = "2026-10-21T10:10:00+02:00"
                elif change == "title":
                    chats = [("a", "Renamed")]
                else:
                    later = "2026-10-22T10:00:00+02:00"
                resumed, _, state = self.recurring(chats, queued=False, state=state, now=later, stopped=stopped)
                self.assertEqual(resumed, ["a"])
                self.assertEqual(state["unattended"]["a"]["since"], later)

    def test_recurring_clears_the_clock_while_quota_or_scheduling_blocks_action(self):
        start = "2026-10-21T10:00:00+02:00"
        for barrier in ("quota", "capacity", "tier", "morning"):
            with self.subTest(barrier=barrier):
                _, _, state = self.recurring(["a"], queued=False, now=start)
                options = {}
                if barrier == "quota":
                    options["allowed"] = False
                elif barrier == "capacity":
                    state["sends"] = [start] * 3
                    options["limit_end"] = "2026-10-21T15:00:00+02:00"
                elif barrier == "tier":
                    state["window"] = {"start": start, "tier": 1, "early": False}
                else:
                    options.update(now="2026-10-21T23:00:00+02:00", morning="09:00")
                resumed, _, state = self.recurring(
                    ["a"], queued=False, state=state, **{"now": "2026-10-21T10:15:00+02:00", **options})
                self.assertEqual(resumed, [])
                self.assertEqual(state["unattended"], {})
                later = "2026-10-22T10:00:00+02:00"
                resumed, _, state = self.recurring(["a"], queued=False, state=state, now=later)
                self.assertEqual(resumed, ["a"])
                self.assertEqual(state["unattended"]["a"]["since"], later)

    def test_expired_chats_do_not_block_another_tier(self):
        chats = ["a", ("b", "!B")]
        _, _, state = self.recurring(chats, queued=False)
        state["checked"] = "2026-10-22T09:45:00+02:00"
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-22T10:00:00+02:00")
        self.assertEqual(resumed, ["b"])
        self.assertEqual(state["unattended"]["a"]["since"], "2026-10-21T10:00:00+02:00")
        self.assertNotIn("b", state["unattended"])
        self.assertEqual(state["tiers"]["a"], {"tier": 0, "marks": 0})

    def test_transcript_activity_and_running_turns_reset_the_clock(self):
        self.fake_queue([self.queued()])
        now = datetime.fromisoformat("2026-10-21T10:00:00+02:00")
        self.write_session_log("task_started", self.limit_stop("t1"), stamped=now)
        chat = {**self.LOCAL_CHAT, "updated": now}
        state = {"sends": [], "window": None, "passed": {}}
        first = codex_resume.stuck_at_limit(chat)
        codex_resume.observe_opportunities(state, [{**chat, **first}], now, None,
                                           now + timedelta(hours=5), True, 15)
        # A new message can be written before a new turn starts or the catalogue catches up.
        self.write_session_log()
        later = now + timedelta(minutes=15)
        latest = codex_resume.stuck_at_limit(chat)
        self.assertEqual(latest["stopped"], first["stopped"])
        codex_resume.observe_opportunities(state, [{**chat, **latest}], later, None,
                                           now + timedelta(hours=5), True, 15)
        self.assertEqual(state["unattended"][chat["id"]]["since"], later)
        self.write_session_log("task_started", stamped=later)
        with patch.object(codex_resume, "load_chats", return_value=[chat]):
            waiting = codex_resume.stuck_chats(later)
        codex_resume.observe_opportunities(state, waiting, later, None, now + timedelta(hours=5), True, 15)
        self.assertEqual(state["unattended"], {})

    def test_unreadable_observations_clear_the_clock_without_hiding_the_error(self):
        for error_type in (RuntimeError, OSError, ValueError, TypeError):
            with self.subTest(error=error_type):
                _, _, state = self.recurring(["a"], queued=False)
                with patch.object(codex_resume, "five_hour_reset", side_effect=error_type("quota is unreadable")):
                    with self.assertRaisesRegex(error_type, "quota is unreadable"):
                        self.recurring(["a"], state=state, now="2026-10-21T10:15:00+02:00")
                state = json.loads(self.state_path.read_text())
                self.assertEqual(state["unattended"], {})
                resumed, _, state = self.recurring(
                    ["a"], queued=False, state=state, now="2026-10-21T10:30:00+02:00")
                self.assertEqual(resumed, ["a"])
                self.assertEqual(state["unattended"]["a"]["since"], "2026-10-21T10:30:00+02:00")

    def test_clock_expiry_uses_elapsed_hours_across_the_autumn_time_change(self):
        _, _, state = self.recurring(["a"], queued=False, now="2026-10-24T12:00:00+02:00")
        state["checked"] = "2026-10-25T10:45:00+01:00"
        resumed, _, _ = self.recurring(["a"], queued=False, state=state, now="2026-10-25T11:00:00+01:00")
        self.assertEqual(resumed, [])

    def test_reconfiguring_recurring_resumes_starts_the_clock_fresh(self):
        _, _, state = self.recurring(["a"], queued=False)
        with tempfile.TemporaryDirectory() as temporary:
            with (patch.object(codex_resume, "RECURRING_STATE_PATH", self.state_path),
                  patch.object(codex_resume, "RECURRING_PLIST_PATH", Path(temporary) / "recurring.plist"),
                  patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                  patch.object(codex_resume, "launchctl"),
                  redirect_stdout(io.StringIO())):
                codex_resume.set_up_recurring(15)
        saved = json.loads(self.state_path.read_text())
        self.assertEqual(saved["unattended"], {})
        self.assertEqual(saved["checked"], state["checked"])

    def test_recurring_check_keeps_the_resume_when_the_message_may_have_been_queued(self):
        uncertain = RuntimeError("The message may have been queued: no reply. Check the chat before retrying.")
        with self.assertRaisesRegex(RuntimeError, "may have been queued"):
            self.recurring(["a", "b"], queued=uncertain)
        state = json.loads(self.state_path.read_text())
        # Only the first chat was tried, and its record stays so it is not sent twice.
        self.assertEqual(state["resumed"], {"a": "2026-10-21T10:00:00+02:00"})
        self.assertEqual(self.recurring(["a"], state=state)[0], [])

    def test_marked_chats_sit_out_a_window_per_mark(self):
        # Unmarked chats get the first window. Each waiting chat shows one ! per window it waits, so the chats
        # the next window takes have one.
        resumed, _, state = self.recurring(["!b", "a", "!!c", "d"])
        self.assertEqual((resumed, self.renames), (["a", "d"], []))
        self.assertEqual(state["window"], {"start": "2026-10-21T10:00:00+02:00", "tier": 0, "early": False,
                                           "end": "2026-10-21T15:00:00+02:00"})
        b, c, g = "!b", "!!c", "!g"
        # A marked chat that stops meanwhile cannot join the running window, though there is room.
        resumed, _, state = self.recurring([b, c, g], state=state, now="2026-10-21T10:15:00+02:00")
        self.assertEqual((resumed, self.renames), ([], []))
        # A check that cannot read the chats keeps the record of which window passed them by.
        with self.assertRaisesRegex(RuntimeError, "unreadable"):
            self.recurring([], state=state, now="2026-10-21T10:20:00+02:00", scan_error=RuntimeError("unreadable"))
        state = json.loads(self.state_path.read_text())
        resumed, _, state = self.recurring([b, c, g, "e"], state=state, now="2026-10-21T10:30:00+02:00")
        self.assertEqual((resumed, self.renames), (["e"], []))
        # The next window takes them as any other chats, newest first.
        resumed, _, state = self.recurring([b, g, c], state=state, now="2026-10-21T15:30:00+02:00")
        self.assertEqual((resumed, self.renames), (["!b", "!g"], [("!b", "b"), ("!g", "g"), ("!!c", "!c")]))
        resumed, _, state = self.recurring([("!!c", "!c")], state=state, now="2026-10-21T20:30:00+02:00")
        self.assertEqual((resumed, state["passed"]), (["!!c"], {}))
        # Tiers no chat waits in are not counted, so the next window's chat has exactly one !.
        resumed, _, state = self.recurring(["a", "!!!x"])
        self.assertEqual((resumed, self.renames), (["a"], [("!!!x", "!x")]))
        # A failed rename is retried at the next check, so the chat does not sit out a window it was not counted
        # as passed by.
        resumed, _, state = self.recurring(["a", "!!b"], rename_error=RuntimeError("app server is down"))
        self.assertEqual((resumed, state["passed"]), (["a"], {}))
        self.assertEqual(self.errors, "[stamp] Could not update the marks on chat '!!b': app server is down\n")
        # A failed rename is reported without stopping the run, and a window nothing was queued in never starts.
        resumed, _, _ = self.recurring(["!b"], rename_error=RuntimeError("app server is down"))
        self.assertEqual((resumed, self.watch.call_count), (["!b"], 1))
        self.assertEqual(self.errors, "[stamp] Could not remove the marks from chat '!b': app server is down\n")
        self.assertIsNone(self.recurring(["a"], queued=False)[2]["window"])
        # A chat Codex is already replying in gets nothing: it keeps its marks, and neither the cap nor a window
        # counts it, though its earlier stop is not resumed later.
        resumed, _, state = self.recurring(["!b"], queued="replying")
        self.assertEqual((resumed, self.renames, state["sends"], state["window"]), (["!b"], [], [], None))
        self.assertEqual(self.recurring(["!b"], state=state)[0], [])
        # A title of marks alone cannot be emptied, so that is reported.
        self.recurring(["!!"])
        self.assertEqual((self.renames, self.errors), ([], "[stamp] Could not remove the marks from chat '!!': its "
                                                            "title is only marks; rename it in the app\n"))

    def test_recurring_keeps_renamed_chats_behind_waiting_unmarked_chats(self):
        state = {
            "resumed": {},
            "sends": ["2026-10-21T08:09:00+02:00", "2026-10-21T09:08:00+02:00",
                      "2026-10-21T09:08:00+02:00"],
            "window": {"start": "2026-10-21T08:09:00+02:00", "tier": 0, "early": False},
            "passed": {},
        }
        resumed, _, state = self.recurring(["!new", "a", "b", "c"], state=state,
                                            now="2026-10-21T11:04:00+02:00")
        # The full window holds them all, and the marked chat waits two windows, though it shows one !.
        self.assertEqual((resumed, self.renames),
                         ([], [("!new", "!!new"), ("a", "!a"), ("b", "!b"), ("c", "!c")]))
        chats = [("!new", "!!new"), ("a", "!a"), ("b", "!b"), ("c", "!c")]
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-21T13:09:00+02:00")
        self.assertEqual((resumed, self.renames),
                         (["a", "b", "c"], [("a", "a"), ("b", "b"), ("c", "c"), ("!new", "!new")]))
        chats = ["!new"]
        for moment, expected in (("14:08", []), ("18:09", ["!new"])):
            resumed, _, state = self.recurring(chats, state=state, now=f"2026-10-21T{moment}:00+02:00")
            self.assertEqual(resumed, expected)
        self.assertEqual(state["held"], [])

    def test_recurring_only_admits_new_chats_of_the_running_windows_tier(self):
        _, _, state = self.recurring(["!b"])
        resumed, _, state = self.recurring(["a", "!c", "!!d"], state=state,
                                            now="2026-10-21T10:15:00+02:00")
        self.assertEqual(resumed, ["!c"])
        self.assertEqual(self.renames, [("!c", "c"), ("a", "!a")])
        resumed, _, state = self.recurring([("a", "!a"), "!!d"], state=state, now="2026-10-21T10:30:00+02:00")
        self.assertEqual((resumed, self.renames), ([], []))
        resumed, _, state = self.recurring([("a", "!a"), "!!d"], state=state, now="2026-10-21T15:00:00+02:00")
        self.assertEqual((resumed, self.renames), (["a"], [("a", "a"), ("!!d", "!d")]))

    def test_waiting_chats_show_one_mark_per_window_they_wait(self):
        # The fourth unmarked chat waits for the next window, and the marked one for the window after.
        resumed, output, state = self.recurring(["a", "b", "c", "d", "!e"])
        self.assertEqual((resumed, self.renames), (["a", "b", "c"], [("d", "!d"), ("!e", "!!e")]))
        self.assertIn("[stamp] Chat 'd' waits 1 window; renamed it '!d'.", output)
        self.assertEqual((state["tiers"]["d"], state["held"]), ({"tier": 0, "marks": 1}, []))
        # Removing the marks by hand leaves the chat unmarked, so the next check adds them back.
        resumed, _, state = self.recurring([("d", "d"), ("!e", "!!e")], state=state,
                                            now="2026-10-21T10:15:00+02:00")
        self.assertEqual((resumed, self.renames), ([], [("d", "!d")]))
        resumed, output, state = self.recurring([("d", "!d"), ("!e", "!!e")], state=state,
                                                now="2026-10-21T15:00:00+02:00")
        self.assertEqual((resumed, self.renames), (["d"], [("d", "d"), ("!e", "!e")]))
        self.assertIn("[stamp] Chat '!!e' waits 1 window; renamed it '!e'.", output)
        resumed, _, state = self.recurring(["!e"], state=state, now="2026-10-21T20:00:00+02:00")
        self.assertEqual((resumed, self.renames), (["!e"], [("!e", "e")]))

    def test_each_window_a_chat_waits_adds_a_mark(self):
        resumed, _, state = self.recurring(["a", "b", "c", "d", "e", "f", "g", "!h"])
        self.assertEqual((resumed, self.renames),
                         (["a", "b", "c"], [("d", "!d"), ("e", "!e"), ("f", "!f"), ("g", "!!g"), ("!h", "!!!h")]))
        chats = [("d", "!d"), ("e", "!e"), ("f", "!f"), ("g", "!!g"), ("!h", "!!!h")]
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-21T15:00:00+02:00")
        self.assertEqual((resumed, self.renames[3:]), (["d", "e", "f"], [("g", "!g"), ("!h", "!!h")]))

    def test_adding_a_mark_by_hand_moves_a_chat_one_tier_later(self):
        _, _, state = self.recurring(["a", "b", "c", "d", "e"])
        self.assertEqual(self.renames, [("d", "!d"), ("e", "!e")])
        resumed, _, state = self.recurring([("d", "!!d"), ("e", "!e")], state=state,
                                            now="2026-10-21T10:15:00+02:00")
        self.assertEqual((state["tiers"]["d"]["tier"], state["tiers"]["e"]["tier"]), (1, 0))
        resumed, _, state = self.recurring([("d", "!!d"), ("e", "!e")], state=state,
                                            now="2026-10-21T15:00:00+02:00")
        self.assertEqual((resumed, self.renames), (["e"], [("e", "e"), ("d", "!d")]))

    def test_chats_continued_by_hand_lose_their_marks(self):
        _, _, state = self.recurring(["a", "!b", "!!c"])
        self.assertEqual(self.renames, [])
        # Chats are named by their id here; !d was marked by hand while running and never waited.
        names = {"!b": "!b", "!!c": "!c", "!d": "!d"}
        with patch.object(codex_resume, "chat_names", return_value=names):
            # !b is continued by hand, so it no longer waits.
            _, output, state = self.recurring(["!!c"], state=state, now="2026-10-21T10:15:00+02:00")
            self.assertEqual(self.renames, [("!!c", "!c"), ("!b", "b")])
            self.assertIn("[stamp] Chat '!b' no longer waits; renamed it 'b'.", output)
            _, _, state = self.recurring([], state=state, now="2026-10-21T10:30:00+02:00")
        self.assertEqual(self.renames, [("!!c", "c")])

    def test_chats_held_for_the_morning_get_a_tilde(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T21:00:00+02:00"}
        resumed, output, state = self.recurring(["a", "b", "c"], now="2026-10-21T23:30:00+02:00", **night)
        self.assertEqual((resumed, self.renames, state["held"]), (["a"], [("b", "~!b"), ("c", "~!c")], ["b", "c"]))
        self.assertIn("[stamp] Chat 'b' waits 1 window, held for the morning; renamed it '~!b'.", output)
        # Removing the ~ by hand changes nothing: the next check adds it back.
        resumed, _, state = self.recurring([("b", "!b"), ("c", "~!c")], state=state,
                                            now="2026-10-22T01:00:00+02:00", **night)
        self.assertEqual((resumed, self.renames), ([], [("b", "~!b")]))
        resumed, _, state = self.recurring([("b", "~!b"), ("c", "~!c")], state=state,
                                            now="2026-10-22T04:30:00+02:00", **night)
        self.assertEqual((resumed, self.renames, state["held"]), (["b", "c"], [("b", "b"), ("c", "c")], []))

    def test_a_tilde_written_by_hand_is_left_alone_and_does_not_change_the_tier(self):
        _, _, state = self.recurring(["a", "b", "c"])
        resumed, _, state = self.recurring(["~x", "~!y"], state=state, now="2026-10-21T10:15:00+02:00")
        self.assertEqual((resumed, self.renames, state["held"]), ([], [("~x", "~!x"), ("~!y", "~!!y")], []))
        self.assertEqual(state["tiers"]["~!y"]["tier"], 1)
        chats = [("~x", "~!x"), ("~!y", "~!!y")]
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-21T15:00:00+02:00")
        self.assertEqual((resumed, self.renames), (["~x"], [("~x", "~x"), ("~!y", "~!y")]))

    def test_a_tilde_is_removed_from_chats_that_stop_waiting(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T21:00:00+02:00"}
        _, _, state = self.recurring(["a", "b", "c"], now="2026-10-21T23:30:00+02:00", **night)
        self.assertEqual(state["held"], ["b", "c"])
        # Continued by hand, the chats are no longer stuck.
        with patch.object(codex_resume, "chat_names", return_value={"b": "~!b", "c": "~!c"}):
            resumed, output, state = self.recurring([], state=state, now="2026-10-22T00:00:00+02:00", **night)
        self.assertEqual((resumed, sorted(self.renames), state["held"]), ([], [("b", "b"), ("c", "c")], []))
        self.assertIn("[stamp] Chat '~!b' no longer waits; renamed it 'b'.", output)

    def test_an_archived_chat_keeps_its_tilde_until_it_is_unarchived(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T21:00:00+02:00"}
        _, _, state = self.recurring(["a", "b", "c"], now="2026-10-21T23:30:00+02:00", **night)
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "state_5.sqlite"
            connection = sqlite3.connect(database)
            self.addCleanup(connection.close)
            connection.execute("CREATE TABLE threads (id TEXT, name TEXT, archived INTEGER)")
            connection.executemany("INSERT INTO threads VALUES (?, ?, ?)", [("b", "~!b", 1), ("c", "~!c", 0)])
            connection.commit()
            with patch.object(codex_resume, "thread_database", return_value=database):
                _, _, state = self.recurring([], state=state, now="2026-10-22T00:00:00+02:00", **night)
                self.assertEqual((self.renames, self.errors, state["held"]), ([("c", "c")], "", ["b"]))
                connection.execute("UPDATE threads SET archived = 0")
                connection.commit()
                _, _, state = self.recurring([], state=state, now="2026-10-22T00:15:00+02:00", **night)
        # c lost its ~ while b was archived, so only b is left.
        self.assertEqual((self.renames, state["held"]), ([("b", "!b")], []))

    def test_same_tier_chats_wait_for_the_limit_reset_when_capacity_is_full(self):
        state = {"resumed": {}, "sends": ["2026-10-21T10:00:00+02:00"]}
        resumed, _, state = self.recurring(["!a", "!b", "!c"], state=state)
        self.assertEqual(resumed, ["!a", "!b"])
        resumed, _, state = self.recurring(["!c"], state=state, now="2026-10-21T14:00:00+02:00")
        self.assertEqual(resumed, [])
        resumed, _, state = self.recurring(["!c"], state=state, now="2026-10-21T15:00:00+02:00")
        self.assertEqual(resumed, ["!c"])

    def test_manually_changing_marks_updates_a_retained_tier(self):
        _, _, state = self.recurring(["a", "!!b"])
        # The check removed one !, retaining tier 2. Removing the other by hand makes the chat unmarked.
        resumed, _, state = self.recurring([("!!b", "b"), "!c"], state=state,
                                            now="2026-10-21T10:15:00+02:00")
        self.assertEqual((resumed, self.renames), ([], [("!!b", "!b"), ("!c", "!!c")]))
        resumed, _, state = self.recurring([("!!b", "!b"), ("!c", "!!c")], state=state,
                                            now="2026-10-21T15:00:00+02:00")
        self.assertEqual(resumed, ["!!b"])
        # A later stop starts a fresh tier, not the one retained before its resume.
        self.assertEqual(self.recurring([("!!b", "b")], state=state,
                                        now="2026-10-21T15:15:00+02:00",
                                        stopped="2026-10-21T15:10:00+02:00")[0], ["!!b"])

    def test_at_night_chats_are_split_so_a_new_window_is_free_by_morning(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T21:00:00+02:00"}
        # A single chat waits for the window five hours before morning, which may start up to an hour late.
        self.assertEqual(self.recurring(["a"], now="2026-10-21T23:30:00+02:00", **night)[0], [])
        self.assertEqual(self.recurring(["a"], now="2026-10-22T04:00:00+02:00", **night)[0], ["a"])
        self.assertEqual(self.recurring(["a"], now="2026-10-22T05:01:00+02:00", **night)[0], [])
        self.assertEqual(self.recurring(["a"], now="2026-10-22T09:00:00+02:00", **night)[0], ["a"])
        self.assertEqual(self.recurring(["a"], now="2026-10-21T22:59:00+02:00", **night)[0], ["a"])
        self.assertEqual(self.recurring(["a"], now="2026-10-21T23:30:00+02:00")[0], ["a"])
        # Two or more are split, the late window getting the larger half; the early one takes no later chats.
        resumed, _, state = self.recurring(["a", "b", "c"], now="2026-10-21T23:30:00+02:00", **night)
        self.assertEqual((resumed, state["window"]["early"]), (["a"], True))
        self.assertEqual(self.recurring(["b", "c", "d"], state=state, now="2026-10-22T01:00:00+02:00",
                                        **night)[0], [])
        self.assertEqual(self.recurring(["b", "c"], state=state, now="2026-10-22T04:30:00+02:00",
                                        **night)[0], ["b", "c"])

    def test_a_used_up_weekly_limit_lifts_the_morning_hold_once_it_resets(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T01:00:00+02:00"}
        # A weekly window that merely began tonight, without the limit having been used up, keeps the hold.
        resumed, _, state = self.recurring(["a"], now="2026-10-21T07:24:00+02:00",
                                           weekly_reset="2026-10-28T07:16:00+02:00", **night)
        self.assertEqual((resumed, state["held"], state["weekly_reset"]), ([], ["a"], None))
        # A check that sees the weekly limit used up records its reset, as the limits stop showing it once it has.
        _, _, state = self.recurring(["a"], now="2026-10-21T06:30:00+02:00", allowed=False,
                                     weekly_reset="2026-10-21T07:16:00+02:00", weekly_used=100, **night)
        self.assertEqual(state["weekly_reset"], "2026-10-21T07:17:00+02:00")
        resumed, _, state = self.recurring(["a"], state=state, now="2026-10-21T07:24:00+02:00",
                                           weekly_reset="2026-10-28T07:16:00+02:00", **night)
        self.assertEqual((resumed, state["held"]), (["a"], []))
        # While the weekly limit is used up, its reset at 07.16 is planned as a new window, a minute after it.
        windows = [{"minutes": 300, "used": 100, "resets": datetime.fromisoformat("2026-10-21T07:16:00+02:00")},
                   {"minutes": 10080, "used": 100, "resets": datetime.fromisoformat("2026-10-21T07:16:00+02:00")}]
        forecast = codex_resume.limits_forecast(windows, "09:00")
        planned = codex_resume.resume_times([{"id": "a", "name": "a"}],
                                            datetime.fromisoformat("2026-10-21T07:00:00+02:00"), [], None, **forecast)
        self.assertEqual(planned, {"a": datetime.fromisoformat("2026-10-21T07:17:00+02:00")})

    def test_a_weekly_limit_reset_early_lifts_the_morning_hold_at_once(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T01:00:00+02:00"}
        _, _, state = self.recurring(["a"], now="2026-10-21T02:00:00+02:00", allowed=False,
                                     weekly_reset="2026-10-25T12:00:00+02:00", weekly_used=100, **night)
        self.assertEqual(state["weekly_reset"], "2026-10-25T12:01:00+02:00")
        # Reset for everyone days early, after the night's late window began, so the hold would last until 09.00.
        resumed, _, state = self.recurring(["a"], state=state, now="2026-10-21T05:30:00+02:00",
                                           weekly_reset="2026-10-28T05:20:00+02:00", weekly_used=0, **night)
        self.assertEqual((resumed, state["weekly_reset"]), (["a"], "2026-10-21T05:30:00+02:00"))

    def test_a_weekly_reset_at_night_starts_the_meter_with_a_full_window_at_once(self):
        night = {"morning": "09:00", "stopped": "2026-10-21T01:00:00+02:00"}
        chats = ["a", "b", "c", "d"]
        _, _, state = self.recurring(chats, now="2026-10-21T04:30:00+02:00", allowed=False,
                                     weekly_reset="2026-10-21T05:10:00+02:00", weekly_used=100, **night)
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-21T05:30:00+02:00",
                                           weekly_reset="2026-10-28T05:10:00+02:00", weekly_used=0, **night)
        self.assertEqual((resumed, state["held"]), (["a", "b", "c"], []))
        # The morning starts no window, so the next waits for the starter's window to end.
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-21T09:00:00+02:00",
                                           weekly_reset="2026-10-28T05:10:00+02:00", weekly_used=0, **night)
        self.assertEqual(resumed, [])
        resumed, _, state = self.recurring(chats, state=state, now="2026-10-21T10:30:00+02:00",
                                           weekly_reset="2026-10-28T05:10:00+02:00", weekly_used=0, **night)
        self.assertEqual(resumed, ["d"])
        # Before the late window, a full window goes too, rather than the night plan's smaller half.
        forecast = {"morning": "09:00", "weekly_reset": datetime.fromisoformat("2026-10-21T01:11:00+02:00")}
        planned = codex_resume.resume_times([{"id": chat, "name": chat} for chat in chats],
                                            datetime.fromisoformat("2026-10-21T01:30:00+02:00"), [], None, **forecast)
        self.assertEqual({chat: f"{at:%H:%M}" for chat, at in planned.items()},
                         {"a": "01:30", "b": "01:30", "c": "01:30", "d": "09:00"})

    def test_a_weekly_reset_at_night_keeps_one_chat_for_the_next_window_when_no_other_waits(self):
        def times(*names, now, reset):
            chats = [{"id": name, "name": name} for name in names]
            forecast = {"morning": "09:00", "weekly_reset": datetime.fromisoformat(reset)}
            planned = codex_resume.resume_times(chats, datetime.fromisoformat(now), [], None, **forecast)
            return {chat: f"{at:%H:%M}" for chat, at in planned.items()}

        self.assertEqual(times("a", "b", "c", now="2026-10-21T01:30:00+02:00", reset="2026-10-21T01:11:00+02:00"),
                         {"a": "01:30", "b": "01:30", "c": "09:00"})
        self.assertEqual(times("a", "b", "c", now="2026-10-21T05:30:00+02:00", reset="2026-10-21T05:11:00+02:00"),
                         {"a": "05:30", "b": "05:30", "c": "10:30"})
        self.assertEqual(times("a", "b", now="2026-10-21T05:30:00+02:00", reset="2026-10-21T05:11:00+02:00"),
                         {"a": "05:30", "b": "10:30"})
        # A single chat starts the new week, which comes first.
        self.assertEqual(times("a", now="2026-10-21T05:30:00+02:00", reset="2026-10-21T05:11:00+02:00"),
                         {"a": "05:30"})

    def test_resume_times_follow_tiers_windows_and_nights(self):
        def times(*names, now="2026-10-21T23:00:00+02:00"):
            chats = [{"id": name, "name": name} for name in names]
            planned = codex_resume.resume_times(chats, datetime.fromisoformat(now), [], None, "09:00")
            return {chat: f"{at:%H.%M}" for chat, at in planned.items()}

        # A tier that needs two windows must finish before the next tier starts.
        self.assertEqual(times("a", "b", "c", "d", "!e", now="2026-10-21T12:00:00+02:00"),
                         {"a": "12.00", "b": "12.00", "c": "12.00", "d": "17.00", "!e": "22.00"})
        self.assertEqual(times("a"), {"a": "04.00"})
        self.assertEqual(times("a", "b", "c"), {"a": "23.00", "b": "04.00", "c": "04.00"})
        self.assertEqual(times("!a", "!!b"), {"!a": "23.00", "!!b": "04.00"})
        self.assertEqual(times("!a", "!b"), {"!a": "23.00", "!b": "04.00"})
        # An early window that starts late runs past the late one's start, so the rest wait for morning.
        self.assertEqual(times("a", "b", now="2026-10-22T01:00:00+02:00"), {"a": "01.00", "b": "09.00"})

    def test_usage_is_allowed_only_when_no_limit_is_used_up(self):
        for result, allowed in (
            ({"rateLimits": {"primary": {"usedPercent": 99}, "secondary": {"usedPercent": 40}}}, True),
            ({"rateLimits": {"primary": {"usedPercent": 0}}, "ordinaryUsageAllowed": True}, True),
            ({"rateLimits": {"primary": {"usedPercent": 100}, "secondary": {"usedPercent": 40}}}, False),
            ({"rateLimits": {"primary": {"usedPercent": 5}, "secondary": {"usedPercent": 100}}}, False),
            ({"rateLimits": {"primary": {"usedPercent": 5}}, "ordinaryUsageAllowed": False}, False),
        ):
            with self.subTest(result=result):
                with patch.object(codex_resume, "app_server_request", return_value=result) as request:
                    self.assertEqual(codex_resume.usage_allowed(), allowed)
                request.assert_called_once_with("account/rateLimits/read")

    def test_recurring_sets_up_and_stops_its_own_job_next_to_the_scheduled_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "recurring.plist"
            scheduled_path = Path(temporary) / "job.plist"
            scheduled_path.write_text("scheduled")
            state_path = Path(temporary) / "recurring.json"
            with (
                patch.object(codex_resume, "RECURRING_PLIST_PATH", plist_path),
                patch.object(codex_resume, "PLIST_PATH", scheduled_path),
                patch.object(codex_resume, "RECURRING_STATE_PATH", state_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "codex-resume.log"),
                patch.object(codex_resume, "launchctl") as launchctl,
                patch.object(codex_resume.claude_limits, "claude_cli", return_value="claude"),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(codex_resume.main(["--recurring", "15"]), 0)
                with plist_path.open("rb") as agent_file:
                    plist = plistlib.load(agent_file)
                state_path.write_text(json.dumps({"checked": "2026-10-21T10:00:00+02:00", "resumed": {}}))
                recurring_status = io.StringIO()
                with (redirect_stdout(recurring_status),
                      patch.object(codex_resume, "PLIST_PATH", Path(temporary) / "none.plist"),
                      patch.object(codex_resume, "stuck_overview", return_value=[]) as overview):
                    codex_resume.status()
                    state_path.write_text("{")
                    codex_resume.status()
                overview.assert_called_once()
                self.assertEqual(codex_resume.main(["--recurring", "off"]), 0)
                self.assertEqual(codex_resume.main(["--recurring", "off"]), 0)
                self.assertTrue(scheduled_path.exists())

            self.assertEqual(plist["Label"], codex_resume.RECURRING_LABEL)
            self.assertNotEqual(plist["Label"], codex_resume.LABEL)
            self.assertEqual(plist["StartInterval"], 15 * 60)
            self.assertTrue(plist["RunAtLoad"])
            self.assertEqual(plist["ProgramArguments"],
                             [sys.executable, str(codex_resume.SCRIPT_PATH), "--recurring-check"])
            self.assertFalse(plist_path.exists())
            self.assertEqual(launchctl.call_args_list, [
                call("bootstrap", codex_resume.agent_domain(), str(plist_path)),
                call("bootout", f"{codex_resume.agent_domain()}/{codex_resume.RECURRING_LABEL}"),
            ])
            lines = output.getvalue().splitlines()
            self.assertIn("Every 15 minutes", lines[0])
            self.assertEqual(lines[1:], ["Recurring check stopped.", "No recurring check is set up."])
            recurring = [
                "",
                "─ Recurring check ──────────────────────────────────────────",
                "  Every       15 minutes",
                "  Sends       continue to up to 3 stopped chats per Codex usage window, newest first, once the usage "
                "limits allow; one tier per window, with each leading ! placing a chat in a later tier",
                "  Start week  off",
                "  Codex       limits not checked yet",
                "  Claude      limits not checked yet",
            ]
            not_scheduled = ["", "─ Scheduled resume ─────────────────────────────────────────", "  None."]
            self.assertEqual(recurring_status.getvalue().splitlines(), [
                *recurring,
                f"  Last check  {shown('2026-10-21T10:00:00+02:00')}",
                "",
                "─ Chats stopped by a usage limit (0) ───────────────────────",
                "  None.",
                *not_scheduled,
                *recurring,
                f"  Stopped     checks stop until this is fixed: cannot read {state_path} "
                "(Expecting property name enclosed in double quotes: line 1 column 2 (char 1)); fix or delete it",
                *not_scheduled,
            ])

    def test_morning_is_stored_with_the_recurring_check_and_shown(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "recurring.plist"
            with (patch.object(codex_resume, "RECURRING_PLIST_PATH", plist_path),
                  patch.object(codex_resume, "RECURRING_STATE_PATH", Path(temporary) / "recurring.json"),
                  patch.object(codex_resume, "LOG_PATH", Path(temporary) / "codex-resume.log"),
                  patch.object(codex_resume, "PLIST_PATH", Path(temporary) / "none.plist"),
                  patch.object(codex_resume, "launchctl"),
                  patch.object(codex_resume, "recurring_check") as check,
                  redirect_stdout(io.StringIO()) as output):
                self.assertEqual(codex_resume.main(["--recurring", "15", "--morning", "09.00"]), 0)
                with plist_path.open("rb") as agent_file:
                    arguments = plistlib.load(agent_file)["ProgramArguments"]
                self.assertEqual(arguments[2:], ["--recurring-check", "--morning", "09:00"])
                self.assertEqual(codex_resume.main(arguments[2:]), 0)
                check.assert_called_once_with(morning="09:00", start_weekly_window=False)
                with patch.object(codex_resume, "stuck_overview", return_value=[]) as overview:
                    codex_resume.status()
                self.assertEqual(overview.call_args.args[4], "09:00")
            night = ("At night, from 23.00, waiting chats are split between an early window and one from 04.00, "
                     "and a single chat waits for that one, so a new window is free at about 09.00.")
            self.assertIn(night, output.getvalue().splitlines())
            self.assertIn(f"  Mornings    09:00. {night}", output.getvalue().splitlines())
        for arguments in (["--morning", "09:00", "--status"], ["--recurring", "off", "--morning", "09:00"],
                          ["--recurring", "15", "--morning", "9"]):
            with self.subTest(arguments=arguments):
                with (patch.object(codex_resume, "launchctl") as launchctl,
                      redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit)):
                    codex_resume.main(arguments)
                launchctl.assert_not_called()
                self.assertIn("--morning", errors.getvalue())

    def test_recurring_takes_off_or_at_least_five_minutes(self):
        for value in ("4", "0", "-5", "5.5", "never", ""):
            with self.subTest(value=value):
                with (patch.object(codex_resume, "launchctl") as launchctl,
                      redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit)):
                    codex_resume.main(["--recurring", value])
                launchctl.assert_not_called()
                self.assertIn("--recurring takes 'off' or a number of minutes, at least 5", errors.getvalue())

    def test_weekly_start_survives_launch_agent_setup_with_morning_and_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plist = root / "recurring.plist"
            with (patch.object(codex_resume, "RECURRING_PLIST_PATH", plist),
                  patch.object(codex_resume, "RECURRING_STATE_PATH", root / "recurring.json"),
                  patch.object(codex_resume, "LOG_PATH", root / "log"),
                  patch.object(codex_resume, "PLIST_PATH", root / "scheduled.plist"),
                  patch.object(codex_resume, "launchctl"),
                  patch.object(codex_resume, "stuck_overview", return_value=[]),
                  patch.object(codex_resume, "recurring_check") as check,
                  redirect_stdout(io.StringIO()) as output):
                base = ["--recurring", "15", "--morning", "09.00"]
                codex_resume.main([*base, "--start-weekly-window"])
                installed = plistlib.loads(plist.read_bytes())
                self.assertEqual(installed["StartInterval"], 900)
                args = installed["ProgramArguments"][2:]
                self.assertEqual(args, ["--recurring-check", "--morning", "09:00", "--start-weekly-window"])
                codex_resume.main(args)
                check.assert_called_once_with(morning="09:00", start_weekly_window=True)
                codex_resume.status()
                self.assertIn("Start week  ask the latest local chat", output.getvalue())
                codex_resume.main(base)
                self.assertNotIn("--start-weekly-window", plistlib.loads(plist.read_bytes())["ProgramArguments"])

    def test_weekly_start_requires_recurring_minutes(self):
        for args in (["--now"], ["--recurring", "off"], ["--limits"], ["--time", "15.00"], ["--reset"]):
            with (self.subTest(args=args), patch.object(codex_resume, "remove_agent"),
                  patch.object(codex_resume, "schedule"), patch.object(codex_resume, "latest_chat"),
                  redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit)):
                codex_resume.main([*args, "--start-weekly-window"])
            self.assertIn("--start-weekly-window requires --recurring MINUTES", errors.getvalue())

    def test_recurring_check_logs_errors_with_a_stamp(self):
        with (patch.object(codex_resume, "recurring_check", side_effect=RuntimeError("app server is down")),
              patch.object(codex_resume, "log_stamp", return_value="[stamp] "),
              redirect_stderr(io.StringIO()) as errors):
            self.assertEqual(codex_resume.main(["--recurring-check"]), 1)
        self.assertEqual(errors.getvalue(), "[stamp] Recurring check stopped: app server is down\n")

    def test_queue_sends_the_message_once_the_app_takes_it(self):
        calls = self.fake_queue([self.queued("q1"), self.queued("other", cursor="c2"), self.queued("q1"),
                                 self.queued("other")])
        with redirect_stdout(io.StringIO()) as output:
            self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, None))
        add = calls[0]
        self.assertEqual(add[0], "thread/queue/add")
        self.assertEqual(add[1]["threadId"], "01a1-mine")
        self.assertEqual(add[1]["input"], [{"type": "text", "text": "continue", "text_elements": []}])
        self.assertTrue(add[1]["clientUserMessageId"])
        self.assertEqual([call[1].get("cursor") for call in calls[1:]], [None, None, "c2", None])
        self.assertEqual(output.getvalue().splitlines(), [
            "Queued the message in chat 'Find current project status'; waiting for the app to take it.",
            "The app took the message from the queue.",
            "Codex is replying.",
        ])
        # Only the app sends queued messages, so it is opened if it is not running.
        self.open_app.assert_called_once()
        # Taken at once, so the chat was loaded and is not opened.
        self.open_chat.assert_not_called()

    def test_queue_opens_the_chat_once_when_the_app_does_not_take_the_message(self):
        self.fake_queue([self.queued("q1"), self.queued("q1"), self.queued("q1"), self.queued()])
        with (patch.object(codex_resume, "QUEUE_OPEN_CHAT_SECONDS", 0), redirect_stdout(io.StringIO()) as output):
            self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, None))
        self.open_chat.assert_called_once()
        self.assertEqual(self.open_chat.call_args.args[0], self.LOCAL_CHAT)
        self.assertEqual(output.getvalue().splitlines()[-2], "The app took the message from the queue.")

    def test_queued_messages_are_followed_together_and_each_line_names_its_chat(self):
        listings = {"a": [True, False], "b": [True, True, False]}
        polled = []

        def still_queued(chat, item):
            polled.append(chat["id"])
            return listings[chat["id"]].pop(0)

        entries = self.entries("a", "b")
        replies = {"a": "The reply finished.", "b": None}
        with (patch.object(codex_resume, "still_queued", side_effect=still_queued),
              patch.object(codex_resume, "reply_result", side_effect=lambda entry: replies[entry["chat"]["id"]]),
              patch.object(codex_resume, "REPLY_RESULT_SECONDS", 0),
              patch.object(codex_resume.time, "sleep"),
              redirect_stdout(io.StringIO()) as output):
            codex_resume.watch_queued(entries)
        # Both are checked on every round until taken, rather than one after the other.
        self.assertEqual(polled, ["a", "b", "a", "b", "b"])
        self.assertEqual(output.getvalue().splitlines(), [
            "[t] 'a': The app took the message from the queue.",
            "[t] 'a': The reply finished.",
            "[t] 'b': The app took the message from the queue.",
            "[t] 'b': Codex is replying.",
        ])

    def watch(self, entries, still_queued, left=None, **patches):
        """Run watch_queued on a fake clock that sleeping moves on; return what it printed."""
        clock = [0.0]
        with ExitStack() as stack:
            for name, value in {"still_queued": MagicMock(side_effect=still_queued),
                                "reply_result": MagicMock(return_value="The reply finished."), **patches}.items():
                stack.enter_context(patch.object(codex_resume, name, value))
            stack.enter_context(patch.object(codex_resume.time, "sleep",
                                             side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))
            stack.enter_context(patch.object(codex_resume.time, "monotonic", side_effect=lambda: clock[0]))
            output = stack.enter_context(redirect_stdout(io.StringIO()))
            try:
                codex_resume.watch_queued(entries, left)
            finally:
                self.watched = output.getvalue()

    def entries(self, *names):
        return [{"chat": {"id": name, "name": name}, "item": "q", "path": None, "offset": 0,
                 "queued_at": datetime.now().astimezone(), "stamp": lambda: "[t] "} for name in names]

    def test_watch_retries_unreadable_queues_and_reports_the_unknown_after_the_rest(self):
        down = RuntimeError("The Codex app server did not answer in time.")
        answers = {"a": [down, False]}

        def still_queued(chat, item):
            if chat["id"] == "b":
                raise down
            return answers["a"].pop(0)

        with self.assertRaisesRegex(RuntimeError, "^A message was queued in chat 'b', but whether the app took it "
                                                  "is unknown: The Codex app server did not answer in time. Check "
                                                  "the chat before retrying.$"):
            self.watch(self.entries("a", "b"), still_queued)
        self.assertEqual(self.watched.splitlines(), ["[t] 'a': The app took the message from the queue.",
                                                     "[t] 'a': The reply finished."])

    def test_watch_tries_opening_again_until_you_stop_using_the_app(self):
        opened = MagicMock(side_effect=[False, False, True])
        listings = [True] * 4 + [False]
        self.watch(self.entries("a"), lambda chat, item: listings.pop(0), open_chat=opened,
                   QUEUE_OPEN_CHAT_SECONDS=0)
        # Why it was not opened is logged once, and it is not opened again once it was.
        self.assertEqual([call.kwargs["announce"] for call in opened.call_args_list], [True, False, False])
        self.assertIn("The app took the message from the queue.", self.watched)

    def test_watch_opens_chats_one_at_a_time_since_the_app_only_sends_in_the_chat_it_shows(self):
        shown = []

        def open_chat(chat, stamp, announce=True, retried=False):
            shown.append(chat["id"])
            return True

        # Like the app: a queued message is only taken in the chat it shows, a round after it was opened.
        polls = {}

        def still_queued(chat, item):
            if shown and shown[-1] == chat["id"]:
                polls[chat["id"]] = polls.get(chat["id"], 0) + 1
                return polls[chat["id"]] < 2
            return True

        self.watch(self.entries("a", "b", "c"), still_queued, open_chat=MagicMock(side_effect=open_chat))
        self.assertEqual(shown, ["a", "b", "c"])
        for name in "abc":
            self.assertIn(f"[t] '{name}': The app took the message from the queue.", self.watched.splitlines())
        self.assertNotIn("has not taken", self.watched)

    def test_watch_gives_each_opened_chat_its_own_pickup_time_and_then_opens_the_next(self):
        opened = MagicMock(return_value=True)
        # 'a' is never taken; 'b' is taken once it is shown.
        self.watch(self.entries("a", "b"), lambda chat, item: chat["id"] == "a" or opened.call_count < 2,
                   open_chat=opened)
        self.assertEqual([call.args[0]["id"] for call in opened.call_args_list], ["a", "b"])
        lines = self.watched.splitlines()
        self.assertEqual(lines[0], "[t] 'a': The app has not taken the message within 2 minutes; it stays "
                                   "queued, and the app sends it once the chat is open.")
        self.assertIn("[t] 'b': The app took the message from the queue.", lines)

    def test_watch_leaves_chats_it_could_not_open_for_the_next_check_and_opens_those_at_once(self):
        opened = MagicMock(return_value=False)
        left = []
        earlier = [{**entry, "earlier": True} for entry in self.entries("a")]
        self.watch(earlier + self.entries("b"), lambda chat, item: True, left, open_chat=opened)
        self.assertEqual([entry["chat"]["id"] for entry in left], ["a", "b"])
        # The one an earlier check queued is tried at once, and the next check is said to try again.
        self.assertEqual(opened.call_args_list[0].args[0]["id"], "a")
        self.assertTrue(opened.call_args_list[0].kwargs["retried"])
        lines = self.watched.splitlines()
        self.assertEqual(lines, ["[t] 'b': The app has not taken the message within 2 minutes; it stays queued, and "
                                 "the next check opens it unless you are using the app, and the app sends it once "
                                 "the chat is open."])
        # Taken meanwhile, as when you opened the chat, it is followed and not left again.
        left = []
        self.watch([{**entry, "earlier": True} for entry in self.entries("a")], lambda chat, item: False, left)
        self.assertEqual((left, self.watched.splitlines()[0]),
                         ([], "[t] 'a': The app took the message from the queue."))

    def test_recurring_check_keeps_messages_left_queued_and_follows_them_at_the_next_check(self):
        with patch.object(codex_resume, "chat_names", return_value={}):
            _, output, state = self.recurring(["a", "b"], left_queued={"b"})
            self.assertEqual([(record["chat"], record["marked"]) for record in state["unopened"]], [("b", True)])
            self.assertEqual(self.renames, [("b", ">b")])
            self.assertIn("[stamp] Chat 'b' waits to be opened; renamed it '>b'.", output)
            # The next check follows it even with no chat stuck, so it can be opened then; still queued, it is
            # kept without renaming it again.
            _, _, state = self.recurring([], state=state, now="2026-10-21T10:15:00+02:00", left_queued={"b"})
            entry = self.watch.call_args.args[0][0]
            self.assertEqual((entry["chat"]["id"], entry["earlier"]), ("b", True))
            self.assertEqual((len(state["unopened"]), self.renames), (1, []))
        # Once the app takes it, the mark goes, also after a stop put ! marks before it.
        with patch.object(codex_resume, "chat_names", return_value={"b": "!>b"}):
            _, _, after = self.recurring([], state=state, now="2026-10-21T10:30:00+02:00")
        self.assertEqual((after["unopened"], self.renames), ([], [("b", "!b")]))
        # A usage window after it was queued, it is given up and loses the mark.
        with patch.object(codex_resume, "chat_names", return_value={"b": ">b"}):
            _, output, state = self.recurring([], state=state, now="2026-10-21T15:00:00+02:00", left_queued={"b"})
        self.assertEqual((self.watch.call_args.args[0], state["unopened"], self.renames), ([], [], [("b", "b")]))
        self.assertIn("'>b': The message has stayed queued for 5 hours; the check stops opening the chat", output)

    def test_reply_result_waits_while_the_session_log_is_missing(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(codex_resume, "chat_log", return_value=None):
            entry = {**self.entries("a")[0], "path": Path(temporary) / "compressed-meanwhile.jsonl"}
            self.assertIsNone(codex_resume.reply_result(entry))

    def test_chat_is_opened_in_the_background_unless_codex_is_in_use(self):
        def done(code=0, stderr=""):
            return subprocess.CompletedProcess([], code, "", stderr)

        for in_use, results, expected in (
            ("Codex is frontmost, and the Mac had input 10 seconds ago", [],
             "[t] The app has not taken the message yet and you may be using it (Codex is frontmost, and the Mac "
             "had input 10 seconds ago), so the chat was not opened yet; the app sends the message once you open "
             "the chat.\n"),
            (None, [done()], "[t] The app has not taken the message yet; opened the chat in the background so "
                              "it loads it.\n"),
            (None, [done(code=1, stderr="LSOpenURLs failed\n")],
             "[t] Could not open the chat (LSOpenURLs failed); the app sends the message once you open it.\n"),
        ):
            with self.subTest(expected=expected):
                with (
                    patch.object(codex_resume, "codex_in_use", return_value=in_use),
                    patch.object(codex_resume.subprocess, "run", side_effect=results) as run,
                    redirect_stdout(io.StringIO()) as output,
                ):
                    REAL_OPEN_CHAT(self.LOCAL_CHAT, lambda: "[t] ")
                self.assertEqual(output.getvalue(), expected)
                self.assertEqual([call.args[0] for call in run.call_args_list],
                                 [["/usr/bin/open", "-g", "codex://threads/01a1-mine"]] * len(results))

    def test_codex_counts_as_in_use_only_when_frontmost_unlocked_and_recently_used(self):
        def probes(locked=False, idle=10, front="com.openai.codex", asn=b"ASN:0x0-0x2c02c:\n", lid_closed=False,
                   has_lid=True,
                   info='[ NULL ]  ASN:0x0-0x41041: (in front) \n    bundleID="{}"\n    bundle path=[ NULL ] \n'):
            users = [{"kCGSSessionOnConsoleKey": True, **({"CGSSessionScreenIsLocked": True} if locked else {})}]
            outputs = {
                "Root": plistlib.dumps({"IOConsoleUsers": users}),
                # ioreg prints nothing when no object has the key, as on a Mac mini.
                "AppleClamshellState": plistlib.dumps([{"AppleClamshellState": lid_closed}]) if has_lid else b"",
                "IOHIDSystem": plistlib.dumps([{"HIDIdleTime": int(idle * 1e9)}]),
                "front": asn,
                "info": info.format(front).encode(),
            }
            return lambda *command: next(value for key, value in outputs.items() if key in command)

        for case, fake, external, expected in (
            ("frontmost, unlocked and used", probes(), False, "Codex is frontmost, and the Mac had input 10 seconds ago"),
            ("screen locked", probes(locked=True), False, None),
            ("lid closed without an external display", probes(lid_closed=True), False, None),
            ("lid closed with an external display", probes(lid_closed=True), True,
             "Codex is frontmost, and the Mac had input 10 seconds ago"),
            ("no lid, frontmost and used", probes(has_lid=False), False,
             "Codex is frontmost, and the Mac had input 10 seconds ago"),
            ("no lid, idle five minutes", probes(has_lid=False, idle=300), False, None),
            ("idle five minutes", probes(idle=300), False, None),
            ("another app frontmost", probes(front="com.microsoft.VSCode"), False, None),
            ("no frontmost app read", probes(asn=b""), False,
             "the frontmost app could not be read, and the Mac had input 10 seconds ago"),
            ("state unreadable", MagicMock(side_effect=subprocess.CalledProcessError(1, "ioreg")), False,
             "the Mac's state could not be read: Command 'ioreg' returned non-zero exit status 1."),
        ):
            with self.subTest(case), patch.object(codex_resume, "probe", side_effect=fake), \
                    patch.object(codex_resume, "external_display", return_value=external):
                self.assertEqual(codex_resume.codex_in_use(), expected)

    def test_queue_reports_how_the_reply_it_started_ended(self):
        limit = {"type": "task_complete", "error": {"message": "You've hit your usage limit."}}
        for events, expected in (
            ((limit,), "The reply ended with an error: You've hit your usage limit."),
            (("task_complete",), "The reply finished."),
            (("turn_aborted",), "The reply was stopped."),
            ((), "Codex is replying."),
        ):
            with self.subTest(expected=expected):
                self.fake_queue([self.queued()], on_add=lambda: self.write_session_log("task_started", *events))
                # An earlier reply's end must not be mistaken for this one's.
                self.write_session_log("task_started", "task_complete")
                with redirect_stdout(io.StringIO()) as output:
                    self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, None))
                self.assertEqual(output.getvalue().splitlines()[-1], expected)

    def test_queue_reports_only_the_new_reply_when_the_log_was_compressed(self):
        home = self.with_chats()
        compressed = home / "sessions/2026/10/20/rollout-2026-10-20T10-00-00-01a1-mine.jsonl.zst"
        compressed.parent.mkdir(parents=True)
        compressed.write_bytes(b"compressed")

        def unpack_and_reply():
            # The app unpacks the log, with its earlier replies, before writing the new one.
            compressed.unlink()
            earlier = datetime.now().astimezone() - timedelta(days=30)
            self.write_session_log("task_started", "task_complete", stamped=earlier)
            self.write_session_log("task_started", {"type": "task_complete", "error": {"message": "Usage limit."}})

        self.fake_queue([self.queued()], on_add=unpack_and_reply, home=home)
        with redirect_stdout(io.StringIO()) as output:
            self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, None))
        self.assertEqual(output.getvalue().splitlines()[-1], "The reply ended with an error: Usage limit.")
        self.assertFalse(codex_resume.written_since({"timestamp": "unreadable"}, datetime.now().astimezone()))
        self.assertFalse(codex_resume.written_since({}, datetime.now().astimezone()))

    def test_queue_leaves_a_reply_in_progress_alone(self):
        calls = self.fake_queue([self.queued("q1")])
        self.write_session_log("task_started", "task_complete", "task_started")
        with redirect_stdout(io.StringIO()) as output:
            self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, None, lambda: "[t] "))
        self.assertEqual(calls, [])
        self.assertEqual(output.getvalue(),
                         "[t] Codex is already replying in chat 'Find current project status'; not sending 'continue'.\n")
        with redirect_stdout(io.StringIO()) as output:
            self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, "After this"))
        self.assertEqual([call[0] for call in calls], ["thread/queue/add"])
        self.assertIn("queued the message, and the app sends it when the reply ends", output.getvalue())
        # A crashed app can leave a reply looking unfinished, so a queued message still opens the app.
        self.open_app.assert_called_once()

    def test_reply_in_a_reverted_chats_new_log_counts_as_in_progress(self):
        self.fake_queue([self.queued()])
        self.write_session_log("task_started", "task_complete", age=3600)
        reverted = codex_resume.CODEX_HOME / "sessions/2026/10/20/rollout-2026-10-20T11-00-00-01a1-mine_01a2-new.jsonl"
        reverted.write_text(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n")
        other = codex_resume.CODEX_HOME / "sessions/2026/10/20/rollout-2026-10-20T11-00-00-01a1-mine2.jsonl"
        other.write_text("")
        self.assertEqual(codex_resume.chat_log(self.LOCAL_CHAT), reverted)
        self.assertTrue(codex_resume.replying(self.LOCAL_CHAT))

    def test_reply_counts_as_in_progress_only_when_started_unended_and_recent(self):
        self.fake_queue([self.queued()])
        self.assertFalse(codex_resume.replying(self.LOCAL_CHAT))
        for events, age, expected in (
            (("task_started",), 0, True),
            (("task_started", "task_complete"), 0, False),
            (("task_started", "turn_aborted"), 0, False),
            (("task_started",), codex_resume.REPLY_STALE_SECONDS + 60, False),
        ):
            with self.subTest(events=events, age=age):
                self.fake_queue([self.queued()])
                self.write_session_log(*events, age=age)
                self.assertEqual(codex_resume.replying(self.LOCAL_CHAT), expected)

    def test_queue_message_left_untaken_stays_queued(self):
        calls = self.fake_queue([self.queued("q1")])
        with (
            patch.object(codex_resume, "QUEUE_PICKUP_SECONDS", 0),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertIsNone(codex_resume.resume_through_queue(self.LOCAL_CHAT, "Resume now", lambda: "[t] "))
        self.assertEqual(calls[0][1]["input"][0]["text"], "Resume now")
        self.assertEqual([call[0] for call in calls], ["thread/queue/add", "thread/queue/list"])
        self.assertEqual(output.getvalue().splitlines()[-1],
                         "[t] The app has not taken the message within 0 minutes; it stays queued, "
                         "and the app sends it once the chat is open.")

    def test_app_is_opened_in_the_background_only_when_it_is_not_running(self):
        def done(stdout="", code=0, stderr=""):
            return subprocess.CompletedProcess([], code, stdout, stderr)

        running = 'ASN:0x0-0x1b59b58-"ChatGPT":\n'
        for results, expected in (
            ([done(running)], ""),
            ([done(), done()], "[t] Opened the Codex app in the background.\n"),
            ([done(), done(code=1, stderr="LSOpenURLs failed\n")],
             "[t] Could not open the Codex app (LSOpenURLs failed); it sends the message once it runs.\n"),
            ([OSError("no lsappinfo")],
             "[t] Could not open the Codex app (no lsappinfo); it sends the message once it runs.\n"),
        ):
            with self.subTest(expected=expected):
                with (
                    patch.object(codex_resume.subprocess, "run", side_effect=results) as run,
                    redirect_stdout(io.StringIO()) as output,
                ):
                    REAL_OPEN_APP(lambda: "[t] ")
                self.assertEqual(output.getvalue(), expected)
                self.assertEqual(run.call_args_list[0].args[0],
                                 ["/usr/bin/lsappinfo", "find", "bundleid=com.openai.codex"])
                if len(run.call_args_list) > 1:
                    self.assertEqual(run.call_args_list[1].args[0], ["/usr/bin/open", "-g", "-b", "com.openai.codex"])

    def test_queue_rejection_and_uncertainty_are_reported(self):
        calls = self.fake_queue([self.queued()], add_error=codex_resume.AppServerRejectedError("thread not found"))
        with redirect_stdout(io.StringIO()) as output, self.assertRaisesRegex(
                codex_resume.NotQueuedError, "Could not queue the message, so nothing was sent: thread not found"):
            codex_resume.resume_through_queue(self.LOCAL_CHAT, "Resume now")
        self.assertEqual([call[0] for call in calls], ["thread/queue/add"])
        self.assertEqual(output.getvalue(), "")
        self.open_app.assert_not_called()
        timeout = RuntimeError("The Codex app server did not answer in time.")
        for kind, setup in (
            ("may have been queued", {"listings": [self.queued()], "add_error": timeout}),
            ("whether the app took it is unknown", {"listings": [timeout]}),
        ):
            for message in (None, "Resume now"):
                with self.subTest(kind=kind, message=message):
                    self.fake_queue(**setup)
                    with redirect_stdout(io.StringIO()), \
                            self.assertRaisesRegex(RuntimeError, f"{kind}.*Check the chat before retrying") as error:
                        codex_resume.resume_through_queue(self.LOCAL_CHAT, message)
                    self.assertNotIsInstance(error.exception, codex_resume.NotQueuedError)

    def test_scheduled_queue_uncertainty_is_logged_and_unloads(self):
        timeout = RuntimeError("The Codex app server did not answer in time.")
        for message in (None, "Resume now"):
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                self.fake_queue([timeout], home=self.with_chats())
                plist_path = Path(temporary) / "job.plist"
                plist_path.write_text("scheduled")
                with (
                    patch.object(codex_resume, "PLIST_PATH", plist_path),
                    patch.object(codex_resume, "wait_until_scheduled_time"),
                    patch.object(codex_resume, "launchctl") as launchctl,
                    redirect_stdout(io.StringIO()) as log,
                    redirect_stderr(io.StringIO()) as errors,
                ):
                    self.assertEqual(codex_resume.main(
                        [*(["--message", message] if message else []), "--chat", "01a1-mine",
                         "--scheduled", datetime.now().astimezone().isoformat()]), 1)
                launchctl.assert_called_once()
                self.assertFalse(plist_path.exists())
                self.assertRegex(log.getvalue(), r"^\[\d\d\.\d\d\.\d{4} kl\. \d\d\.\d\d\.\d\d\] Queued the message")
                self.assertIn("whether the app took it is unknown", errors.getvalue())

    def limits(self, primary_used, secondary_used):
        return {"rateLimits": {
            "primary": {"usedPercent": primary_used, "windowDurationMins": 300,
                        "resetsAt": int(datetime.fromisoformat("2026-10-19T11:51:00+02:00").timestamp())},
            "secondary": {"usedPercent": secondary_used, "windowDurationMins": 10080,
                          "resetsAt": int(datetime.fromisoformat("2026-10-25T02:55:00+02:00").timestamp())},
        }}

    def test_reset_waits_for_the_latest_used_up_limit(self):
        five_hour = datetime.fromisoformat("2026-10-19T11:52:00+02:00")
        weekly = datetime.fromisoformat("2026-10-25T02:56:00+02:00")
        for used, expected in (((100, 76), five_hour), ((40, 100), weekly), ((100, 100), weekly)):
            with self.subTest(used=used):
                with patch.object(codex_resume, "app_server_request", return_value=self.limits(*used)):
                    windows = codex_resume.usage_limits()
                self.assertEqual(codex_resume.reset_time(windows), expected)
        with patch.object(codex_resume, "app_server_request", return_value=self.limits(98, 76)):
            windows = codex_resume.usage_limits()
        with self.assertRaisesRegex(RuntimeError, "No Codex usage limit is used up") as error:
            codex_resume.reset_time(windows)
        self.assertIn("5-hour: 98% used, resets ", str(error.exception))
        self.assertIn(
            f"weekly: 76% used, resets {datetime.fromisoformat('2026-10-25T02:55:00+02:00').astimezone():%d.%m.%Y kl. %H.%M}",
            str(error.exception))

    def test_reset_schedules_the_job_with_message_and_chat(self):
        self.with_chats()
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            output = io.StringIO()
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                patch.object(codex_resume, "launchctl"),
                patch.object(codex_resume, "app_server_request", return_value=self.limits(100, 76)),
                redirect_stdout(output),
            ):
                self.assertEqual(codex_resume.main(
                    ["--reset", "--message", "Resume now", "--chat", "01a1"]), 0)
            with plist_path.open("rb") as agent_file:
                arguments = plistlib.load(agent_file)["ProgramArguments"]
        scheduled = datetime.fromisoformat(arguments[-1])
        self.assertEqual(scheduled - datetime.fromisoformat("2026-10-19T11:51:00+02:00"), timedelta(minutes=1))
        self.assertEqual(arguments[4:-2], ["--message", "Resume now", "--chat", "01a1-mine"])
        self.assertIn("5-hour: 100% used", output.getvalue())

    def test_recurring_reset_is_stored_shown_and_needs_five_minutes(self):
        self.with_chats()
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            output = io.StringIO()
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                patch.object(codex_resume, "launchctl"),
                patch.object(codex_resume, "app_server_request", return_value=self.limits(100, 76)),
                redirect_stdout(output),
            ):
                self.assertEqual(codex_resume.main(["--reset", "30", "--chat", "01a1"]), 0)
                codex_resume.main(["--status"])
            with plist_path.open("rb") as agent_file:
                arguments = plistlib.load(agent_file)["ProgramArguments"]
        self.assertEqual(arguments[4:-2], ["--chat", "01a1-mine", "--every", "30", "--used-up", "300"])
        lines = output.getvalue().splitlines()
        self.assertRegex(lines[lines.index("─ Recurring check ──────────────────────────────────────────") - 2], r"^Codex resume scheduled for \S+ kl\. \S+, or earlier if the limit resets "
                                   r"first \(checked every 30 minutes\) in chat 'Find current project status'\.$")
        self.assertRegex(lines[-3], r"^  At          \S+ kl\. \S+, or earlier if the limit resets first "
                                    r"\(checked every 30 minutes\)$")
        self.assertEqual(lines[-2:], [
            "  Chat        'Find current project status'",
            "  Message     continue (not sent if Codex is already replying)",
        ])
        for minutes in ("4", "0x"):
            with self.subTest(minutes=minutes), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    codex_resume.main(["--reset", minutes])
                self.assertEqual(error.exception.code, 2)

    RESETS_AT = "2026-10-20T14:25:00+02:00"
    SHOWN_RESET = "20.10.2026 kl. 14.25"

    def reset_limits(self, five_hour, weekly=40, allowed=True):
        resets = int(datetime.fromisoformat(self.RESETS_AT).timestamp())
        return {"ordinaryUsageAllowed": allowed, "rateLimits": {
            "primary": {"usedPercent": five_hour, "windowDurationMins": 300, "resetsAt": resets},
            "secondary": {"usedPercent": weekly, "windowDurationMins": 10080, "resetsAt": None},
        }}

    def run_recurring_reset(self, readings, minutes_to_reset, used_up="300", asleep_minutes=0):
        """Run a scheduled --reset 30 job on a fake clock that advances while sleeping; the first wait
        overruns by asleep_minutes, as when the Mac sleeps."""
        clock = [datetime.fromisoformat("2026-10-20T12:00:00+02:00")]
        deadline = clock[0] + timedelta(minutes=minutes_to_reset)

        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0].astimezone(tz)

        overrun = [timedelta(minutes=asleep_minutes)]

        def sleep(seconds):
            clock[0] += timedelta(seconds=seconds) + (overrun.pop() if overrun else timedelta())

        checks = []

        def read(method, params=None):
            self.assertEqual(method, "account/rateLimits/read")
            checks.append(clock[0])
            reading = readings.pop(0)
            if isinstance(reading, Exception):
                raise reading
            return reading

        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            plist_path.write_text("scheduled")
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "datetime", FakeDatetime),
                patch.object(codex_resume.time, "sleep", side_effect=sleep),
                patch.object(codex_resume, "app_server_request", side_effect=read),
                patch.object(codex_resume, "log_stamp", return_value=""),
                patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
                patch.object(codex_resume, "resume_through_queue") as queue,
                patch.object(codex_resume, "launchctl"),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(codex_resume.main(
                    ["--every", "30", "--used-up", used_up, "--scheduled", deadline.isoformat()]), 0)
        self.assertEqual(readings, [])
        return ([(moment - deadline).total_seconds() / 60 for moment in checks], queue.call_count,
                output.getvalue().splitlines())

    def test_recurring_reset_sends_once_an_early_reset_leaves_the_limit_unused(self):
        checks, sends, lines = self.run_recurring_reset(
            [self.reset_limits(100), RuntimeError("no answer"), self.reset_limits(0)], minutes_to_reset=200)
        self.assertEqual(checks, [-170, -140, -110])
        self.assertEqual(sends, 1)
        limits = "5-hour: {}% used, resets " + self.SHOWN_RESET + "; weekly: 40% used, resets not set"
        self.assertEqual(lines, [
            f"Not sending yet ({limits.format(100)}); next check at 20.10.2026 kl. 13.00.",
            "Not sending yet (the limits could not be read: no answer); next check at 20.10.2026 kl. 13.30.",
            f"The limit has reset early and its new allowance is unused ({limits.format(0)}); sending.",
        ])

    def test_recurring_reset_stops_when_the_new_allowance_is_already_in_use(self):
        for final in (False, True):
            with self.subTest(final=final):
                readings = [self.reset_limits(0, allowed=False), self.reset_limits(100), self.reset_limits(12)]
                checks, sends, lines = self.run_recurring_reset(readings, minutes_to_reset=70 if final else 200)
                self.assertEqual(checks, [-40, -10, 0.05] if final else [-170, -140, -110])
                self.assertEqual(sends, 0)
                self.assertIn("usage not allowed", lines[0])
                self.assertRegex(lines[-1], r"^The limit has reset, but its new allowance is already in use "
                                            r"\(5-hour: 12% used.*\); not sending\.$")

    def test_recurring_reset_says_when_a_check_ran_late(self):
        checks, sends, lines = self.run_recurring_reset(
            [self.reset_limits(12)], minutes_to_reset=70, asleep_minutes=150)
        # Waits nap 30 seconds at a time, so the check planned 40 minutes before the reset runs as soon as
        # the Mac wakes, 0.5 + 150 minutes after the job started 70 minutes before it.
        self.assertEqual(checks, [80.5])
        self.assertEqual(sends, 0)
        self.assertRegex(lines[-1], r"already in use \(5-hour: 12% used.*; "
                                    r"2 h 0 min late; the Mac was probably asleep or off\); not sending\.$")

    def test_recurring_reset_judges_only_the_limits_that_were_used_up(self):
        # The weekly limit ran out mid-window; the 5-hour window's earlier use is not a new session.
        checks, sends, lines = self.run_recurring_reset(
            [self.reset_limits(30, weekly=100), self.reset_limits(30, weekly=0)],
            minutes_to_reset=200, used_up="10080")
        self.assertEqual(sends, 1)
        self.assertIn("reset early and its new allowance is unused", lines[-1])

    def test_recurring_reset_sends_at_the_reset_unless_its_allowance_is_in_use(self):
        for reading, expected in (
            (self.reset_limits(100), "The reset time has arrived (5-hour: 100% used"),
            (RuntimeError("no answer"), "The reset time has arrived (the limits could not be read: no answer)"),
            (self.reset_limits(0), "The limit has reset and its new allowance is unused"),
        ):
            with self.subTest(expected=expected):
                checks, sends, lines = self.run_recurring_reset(
                    [self.reset_limits(100), self.reset_limits(100), reading], minutes_to_reset=70)
                self.assertEqual(checks, [-40, -10, 0.05])
                self.assertEqual(sends, 1)
                self.assertEqual(lines[1], f"Not sending yet (5-hour: 100% used, resets {self.SHOWN_RESET}; weekly: "
                                           "40% used, resets not set); last check at the reset, 20.10.2026 kl. 13.10.")
                self.assertTrue(lines[-1].startswith(expected), lines[-1])

    def window_limits(self, used, resets, allowed=True):
        return {"ordinaryUsageAllowed": allowed, "rateLimits": {
            "primary": {"usedPercent": used, "windowDurationMins": 300,
                        "resetsAt": None if resets is None else int(resets.timestamp())},
            "secondary": {"usedPercent": 10, "windowDurationMins": 10080,
                          "resetsAt": int(datetime.fromisoformat("2026-10-25T02:55:00+02:00").timestamp())},
        }}

    def test_start_window_sends_only_when_no_five_hour_window_is_running(self):
        now = datetime.fromisoformat("2026-10-20T00:00:00+02:00")
        for used, resets, allowed, fragment in (
            (55, now + timedelta(hours=2), False,
             f"already running (55% used, resets {(now + timedelta(hours=2)).astimezone():%d.%m.%Y kl. %H.%M})"),
            (1, now + timedelta(hours=4, minutes=59), True, "already running"),
            (0, now + timedelta(hours=3), True, "already running"),
            (0, now + timedelta(hours=5), True, None),
            (0, now + timedelta(hours=4, minutes=59), True, None),
            (80, now - timedelta(minutes=5), True, None),
            (0, None, True, None),
            (0, now + timedelta(hours=5), False, "a usage limit is used up"),
        ):
            with self.subTest(used=used, resets=resets, allowed=allowed):
                with patch.object(codex_resume, "app_server_request",
                                  return_value=self.window_limits(used, resets, allowed)):
                    reason = codex_resume.start_window_skip_reason(now)
                if fragment is None:
                    self.assertIsNone(reason)
                else:
                    self.assertIn(fragment, reason)

    def test_start_window_skips_or_sends_scheduled_and_now_runs(self):
        for reason, sends in (("a 5-hour window is already running", False), (None, True)):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temporary:
                plist_path = Path(temporary) / "job.plist"
                plist_path.write_text("scheduled")
                output = io.StringIO()
                with (
                    patch.object(codex_resume, "PLIST_PATH", plist_path),
                    patch.object(codex_resume, "wait_until_scheduled_time"),
                    patch.object(codex_resume, "start_window_skip_reason", return_value=reason),
                    patch.object(codex_resume, "latest_chat", return_value=self.LOCAL_CHAT),
                    patch.object(codex_resume, "resume_through_queue") as queue,
                    patch.object(codex_resume, "launchctl") as launchctl,
                    redirect_stdout(output),
                ):
                    self.assertEqual(codex_resume.main(
                        ["--start-window", "--scheduled", datetime.now().astimezone().isoformat()]), 0)
                    self.assertEqual(codex_resume.main(["--now", "--start-window"]), 0)
                self.assertEqual(queue.call_count, 2 if sends else 0)
                self.assertFalse(plist_path.exists())
                launchctl.assert_called_once()
                expected = ("No 5-hour window is running; sending to start one." if sends
                            else "Not sending: a 5-hour window is already running.")
                lines = output.getvalue().splitlines()
                self.assertRegex(lines[0], r"^\[\d\d\.\d\d\.\d{4} kl\. \d\d\.\d\d\.\d\d\] " + re.escape(expected) + "$")
                if sends:
                    self.assertEqual(lines[-2:], [
                        expected, "Resuming in the latest chat, 'Find current project status'.",
                    ])
                else:
                    self.assertEqual(lines[-1], expected)
                self.assertEqual(len(lines), 3 if sends else 2)

    def test_start_window_is_stored_shown_and_needs_time_or_now(self):
        with tempfile.TemporaryDirectory() as temporary:
            plist_path = Path(temporary) / "job.plist"
            output = io.StringIO()
            with (
                patch.object(codex_resume, "PLIST_PATH", plist_path),
                patch.object(codex_resume, "LOG_PATH", Path(temporary) / "log"),
                patch.object(codex_resume, "next_occurrence",
                             return_value=datetime.fromisoformat("2026-10-20T00:00:00+02:00")),
                patch.object(codex_resume, "launchctl"),
                patch.object(codex_resume, "start_window_skip_reason") as check,
                redirect_stdout(output),
            ):
                codex_resume.main(["--time", "00:00", "--start-window"])
                codex_resume.main(["--status"])
            check.assert_not_called()
            with plist_path.open("rb") as agent_file:
                arguments = plistlib.load(agent_file)["ProgramArguments"]
        self.assertEqual(arguments[-3:], ["--start-window", "--scheduled", "2026-10-20T00:00:00+02:00"])
        self.assertEqual(output.getvalue().splitlines(), [
            "Codex resume scheduled for 20.10.2026 kl. 00.00 in the latest chat on this Mac, "
            "only if no 5-hour window is running.",
            "",
            "─ Recurring check ──────────────────────────────────────────",
            "  Not set up. Start it with --recurring <minutes>.",
            "",
            "─ Scheduled resume ─────────────────────────────────────────",
            "  At          20.10.2026 kl. 00.00",
            "  Chat        latest chat on this Mac",
            "  Message     continue (not sent if Codex is already replying)",
            "  Only if     no 5-hour window is running",
        ])
        for action in (["--reset"], ["--status"], ["--list"]):
            with self.subTest(action=action), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    codex_resume.main([*action, "--start-window"])
                self.assertEqual(error.exception.code, 2)

    REPLY = datetime.fromisoformat("2026-12-20T14:14:10+01:00")

    def quota_events(self, *readings, taken_at=REPLY, path=None):
        """Record the quota starts of a reply that began at REPLY, with one (minutes, used, reset) list or error
        per limits reading; return the events in the log."""
        taken = [{"chat": {"id": "secret-chat-id", "name": "Secret chat title"}, "path": path, "offset": 0,
                  "queued_at": self.REPLY - timedelta(seconds=5), "taken_at": taken_at, "stamp": lambda: "[t] "}]
        limits = [reading if isinstance(reading, Exception) else [
            {"name": "", "minutes": minutes, "used": used, "resets": datetime.fromisoformat(resets)}
            for minutes, used, resets in reading] for reading in readings]
        with (tempfile.TemporaryDirectory() as state,
              patch.dict(os.environ, {"DOTFILES_STATE_HOME": state}),
              patch.object(codex_resume, "chat_log", return_value=path),
              patch.object(codex_resume, "usage_limits", side_effect=limits) as self.limit_reads,
              patch.object(codex_resume.time, "sleep"),
              redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors):
            REAL_RECORD_QUOTA_STARTS(taken)
            log = Path(state) / "machine-events/events.jsonl"
            self.logged = log.read_text() if log.exists() else ""
        self.printed, self.errors = output.getvalue(), errors.getvalue()
        return [(event["type"], event["time"], event["data"]) for event in map(json.loads, self.logged.splitlines())]

    # As Codex reported them on 20.12.2026: the window began 14 seconds after the reply did.
    STARTED = (300, 1, "2026-12-20T19:14:24+01:00")
    WEEK_RUNNING = (10080, 40, "2026-12-26T23:11:29+01:00")

    def test_a_message_that_starts_a_5_hour_quota_is_recorded(self):
        self.assertEqual(self.quota_events([self.STARTED, self.WEEK_RUNNING]), [
            ("codex.quota.5h.started", "2026-12-20T13:14:24Z", {"resets_at": "2026-12-20T18:14:24Z"})])
        self.assertNotIn("ecret", self.logged)
        self.assertEqual(self.printed,
                         "[t] Started a new 5-hour quota, which resets 20.12.2026 kl. 19.14.\n")

    def test_a_message_that_starts_both_quotas_records_each_as_its_own_type(self):
        self.assertEqual(self.quota_events([self.STARTED, (10080, 1, "2026-12-27T14:14:24+01:00")]), [
            ("codex.quota.5h.started", "2026-12-20T13:14:24Z", {"resets_at": "2026-12-20T18:14:24Z"}),
            ("codex.quota.weekly.started", "2026-12-20T13:14:24Z", {"resets_at": "2026-12-27T13:14:24Z"})])

    def test_quotas_already_running_when_the_reply_began_are_not_recorded(self):
        self.assertEqual(self.quota_events([(300, 9, "2026-12-20T19:12:00+01:00"), self.WEEK_RUNNING]), [])
        self.assertEqual(self.limit_reads.call_count, 1)

    def test_an_unused_quota_whose_reset_moves_with_the_clock_is_not_recorded(self):
        # As after a reply the weekly limit stopped: nothing was used, so no 5-hour window began.
        readings = [[(300, 0, f"2026-12-20T19:14:{second}+01:00")] for second in (12, 27, 42, 57)]
        self.assertEqual(self.quota_events(*readings), [])

    def test_a_new_quota_still_at_0_percent_is_recorded_once_its_reset_stands_still(self):
        readings = [[(300, 0, f"2026-12-20T19:14:{second}+01:00")] for second in (12, 24, 24)]
        self.assertEqual([event[1] for event in self.quota_events(*readings)], ["2026-12-20T13:14:24Z"])

    def test_a_message_taken_between_checks_is_dated_by_its_session_log(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log.jsonl"
            log.write_text(json.dumps({"timestamp": "2026-12-20T13:14:10.500Z", "type": "event_msg",
                                       "payload": {"type": "task_started"}}) + "\n")
            late = self.REPLY + timedelta(minutes=14)
            self.assertEqual(len(self.quota_events([self.STARTED], taken_at=late, path=log)), 1)
        self.assertEqual(self.quota_events([self.STARTED], taken_at=late), [])

    def test_unreadable_limits_are_logged_without_failing_the_resume(self):
        self.assertEqual(self.quota_events(RuntimeError("app server is down")), [])
        self.assertEqual(self.errors, "[t] Could not record whether a new quota started: app server is down\n")

    def test_only_messages_the_app_took_can_start_a_quota(self):
        self.watch(self.entries("a", "b"), lambda chat, item: chat["id"] == "b")
        (taken,), _ = self.record_quota_starts.call_args
        self.assertEqual([entry["chat"]["id"] for entry in taken], ["a"])

    # 04.01.2027 kl. 19.12 and 03.02.2027 kl. 19.12 in Oslo.
    GRANTED, EXPIRES = 1799086320, 1801678320

    def credit(self, name="secret-reset-id", expires=EXPIRES, status="available", granted=GRANTED):
        return {"id": name, "grantedAt": granted, "expiresAt": expires, "status": status,
                "resetType": "codexRateLimits", "title": "Secret title", "description": "Secret text"}

    def banked_events(self, *checks, breaks=None):
        """Run one check per (time, credits, summary or error to answer with); return each check's new events."""
        found = []
        with (tempfile.TemporaryDirectory() as folder,
              patch.dict(os.environ, {"DOTFILES_STATE_HOME": folder}),
              patch.object(codex_resume, "RECURRING_STATE_PATH", Path(folder) / "recurring.json"),
              patch.object(codex_resume, "log_stamp", return_value="[t] "),
              redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors):
            log = Path(folder) / "machine-events/events.jsonl"
            for number, (at, answer) in enumerate(checks):
                if isinstance(answer, list):
                    answer = {"availableCount": len(answer), "credits": answer}
                reply = answer if isinstance(answer, Exception) else [{"rateLimitResetCredits": answer}]
                failing = (patch.object(codex_resume.machine_events, "record", side_effect=OSError("disk is full"))
                           if number == breaks else nullcontext())
                before = log.read_text() if log.exists() else ""
                with patch.object(codex_resume, "app_server_request", side_effect=reply) as request, failing:
                    REAL_RECORD_BANKED_RESETS(datetime.fromisoformat(at))
                request.assert_called_once_with("account/rateLimits/read")
                self.logged = log.read_text() if log.exists() else ""
                found.append([(event["type"], event["time"], event["data"]["expires_at"])
                              for event in map(json.loads, self.logged[len(before):].splitlines())])
        self.printed, self.errors = output.getvalue(), errors.getvalue()
        return found

    BANKED = ("codex.reset.banked", "2027-01-04T18:12:00Z", "2027-02-03T18:12:00Z")
    EXPIRING = ("codex.reset.expiring", "2027-02-02T18:12:00Z", "2027-02-03T18:12:00Z")

    def test_a_banked_reset_is_recorded_once_when_granted_and_once_a_day_before_it_expires(self):
        self.assertEqual(self.banked_events(
            ("2027-01-04T19:00:00+01:00", []),
            ("2027-01-04T19:15:00+01:00", [self.credit()]),
            ("2027-01-04T19:30:00+01:00", [self.credit()]),
            ("2027-02-02T19:11:00+01:00", [self.credit()]),
            ("2027-02-02T19:26:00+01:00", [self.credit()]),
            ("2027-02-02T19:41:00+01:00", [self.credit()]),
        ), [[], [self.BANKED], [], [], [self.EXPIRING], []])
        self.assertNotIn("ecret", self.logged)
        self.assertEqual(self.printed, "[t] Codex banked a new reset, which expires 03.02.2027 kl. 19.12.\n"
                                       "[t] A banked reset expires 03.02.2027 kl. 19.12.\n")
        self.assertEqual(self.errors, "")

    def test_resets_granted_at_the_same_moment_are_each_recorded(self):
        self.assertEqual(self.banked_events(
            ("2027-01-04T19:15:00+01:00", [self.credit("a"), self.credit("b")])), [[self.BANKED] * 2])

    def test_used_expired_and_lasting_resets_get_no_expiry_warning(self):
        for name, at, credit in (("used", "2027-02-02T20:00:00+01:00", self.credit(status="redeemed")),
                                 ("expired", "2027-02-03T19:12:00+01:00", self.credit()),
                                 ("lasting", "2027-02-02T20:00:00+01:00", self.credit(expires=None))):
            with self.subTest(name):
                self.assertEqual([[event[0] for event in check] for check in self.banked_events((at, [credit]))],
                                 [["codex.reset.banked"]])

    def test_a_reset_missing_from_one_answer_is_not_recorded_again(self):
        at = "2027-01-04T19:15:00+01:00"
        self.assertEqual(self.banked_events((at, [self.credit()]), (at, []), (at, [self.credit()])),
                         [[self.BANKED], [], []])

    def test_unreadable_banked_resets_are_logged_once_until_a_read_works(self):
        at = "2027-01-04T19:15:00+01:00"
        self.assertEqual(self.banked_events(
            (at, []), (at, {"availableCount": 1, "credits": None}), (at, None),
            (at, [self.credit()])), [[], [], [], [self.BANKED]])
        self.assertEqual(self.errors, "[t] Could not read the banked resets: "
                                      "Codex reported how many there are but no details\n")

    def test_a_banked_reset_that_could_not_be_logged_is_recorded_at_the_next_check(self):
        at = "2027-01-04T19:15:00+01:00"
        self.assertEqual(self.banked_events((at, [self.credit()]), (at, [self.credit()]), breaks=0),
                         [[], [self.BANKED]])
        self.assertEqual(self.errors, "[t] Could not record the banked resets: disk is full\n")

    def test_every_recurring_check_looks_for_banked_resets(self):
        self.recurring([])
        self.record_banked_resets.assert_called_once_with(datetime.fromisoformat("2026-10-21T10:00:00+02:00"))

    def claude_events(self, *checks):
        """Run one check per (time, five_hour, seven_day) or (time, raw reply) against a fake Claude Code, where a
        limit is (precise percentage, reset) or None; return each check's new events."""
        found = []
        with (tempfile.TemporaryDirectory() as folder,
              patch.dict(os.environ, {"DOTFILES_STATE_HOME": folder}),
              patch.object(codex_resume, "RECURRING_STATE_PATH", Path(folder) / "recurring.json"),
              patch.object(codex_resume, "log_stamp", return_value="[t] "),
              redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors):
            log, cli, reply = (Path(folder) / name for name in ("machine-events/events.jsonl", "claude", "reply"))
            # Answers only a limits request, so a message would leave it silent.
            cli.write_text(f'#!/bin/sh\ngrep -q get_usage && cat "{reply}"\n')
            cli.chmod(0o755)
            for at, *limits in checks:
                if len(limits) == 2:
                    five_hour, seven_day = (limit and {"utilization": int(limit[0]), "utilization_precise": limit[0],
                                                       "resets_at": limit[1]} for limit in limits)
                    limits = [json.dumps({"type": "control_response", "response": {"subtype": "success", "response": {
                        "rate_limits": {"five_hour": five_hour, "seven_day": seven_day}}}})]
                reply.write_text(limits[0] + "\n")
                before = log.read_text() if log.exists() else ""
                with patch.object(codex_resume.claude_limits, "claude_cli", return_value=str(cli)):
                    REAL_RECORD_CLAUDE_QUOTAS(datetime.fromisoformat(at))
                after = log.read_text() if log.exists() else ""
                found.append([(event["type"], event["time"], event["data"]["resets_at"])
                              for event in map(json.loads, after[len(before):].splitlines())])
        self.printed, self.errors = output.getvalue(), errors.getvalue()
        return found

    # As Claude reported them on 01.01.2027, when the week had reset at 05.00 in Oslo.
    CLAUDE_5H, CLAUDE_WEEK = (48, "2027-01-01T09:00:00+00:00"), (6.4, "2027-01-08T04:00:00+00:00")
    CLAUDE_5H_EVENT = ("claude.quota.5h.started", "2027-01-01T04:00:00Z", "2027-01-01T09:00:00Z")
    CLAUDE_WEEK_EVENT = ("claude.quota.weekly.started", "2027-01-01T04:00:00Z", "2027-01-08T04:00:00Z")

    def test_each_new_claude_quota_is_recorded_once(self):
        self.assertEqual(self.claude_events(
            ("2027-01-01T07:05:00+01:00", self.CLAUDE_5H, self.CLAUDE_WEEK),
            ("2027-01-01T07:20:00+01:00", (50, "2027-01-01T09:00:01+00:00"), self.CLAUDE_WEEK),
            ("2027-01-01T10:20:00+01:00", (1, "2027-01-01T14:10:00+00:00"), self.CLAUDE_WEEK),
        ), [[self.CLAUDE_5H_EVENT, self.CLAUDE_WEEK_EVENT], [],
            [("claude.quota.5h.started", "2027-01-01T09:10:00Z", "2027-01-01T14:10:00Z")]])
        self.assertEqual(self.printed.splitlines()[0],
                         "[t] A new 5-hour Claude quota started, which resets 01.01.2027 kl. 10.00.")
        self.assertEqual(self.errors, "")

    def test_a_claude_quota_that_is_not_running_is_not_recorded(self):
        unused = [(f"2027-01-01T10:{minute}:00+01:00", (0, f"2027-01-01T14:{minute}:00+00:00"), None)
                  for minute in (15, 30, 45)]
        self.assertEqual(self.claude_events(*unused), [[], [], []])
        self.assertEqual(self.claude_events(("2027-01-01T10:15:00+01:00", None, None),
                                            ("2027-01-01T10:15:00+01:00", self.CLAUDE_5H, None)), [[], []])

    def test_barely_used_and_unused_claude_weeks_are_recorded(self):
        self.assertEqual(self.claude_events(("2027-01-01T05:03:00+01:00", None, (0.2, self.CLAUDE_WEEK[1]))),
                         [[self.CLAUDE_WEEK_EVENT]])
        self.assertEqual(self.claude_events(("2027-01-01T05:03:00+01:00", None, (0, self.CLAUDE_WEEK[1])),
                                            ("2027-01-01T05:18:00+01:00", None, (0, self.CLAUDE_WEEK[1]))),
                         [[], [self.CLAUDE_WEEK_EVENT]])

    def test_unreadable_claude_limits_are_logged_once_until_a_read_works(self):
        at = "2027-01-01T07:05:00+01:00"
        signed_out = json.dumps({"type": "control_response", "response": {"subtype": "success", "response": {
            "rate_limits_available": False, "rate_limits": None}}})
        self.assertEqual(self.claude_events((at, signed_out), (at, signed_out), (at, None, None), (at, "nonsense"),
                                            (at, self.CLAUDE_5H, None)), [[], [], [], [], [self.CLAUDE_5H_EVENT]])
        self.assertEqual(self.errors, "[t] Could not read Claude's limits: Claude Code has no limits to show; "
                                      "it may need claude auth login\n"
                                      "[t] Could not read Claude's limits: Claude Code did not answer the limits "
                                      "request\n")

    def failing_reads(self, agent, *checks, minutes=15, breaks=None):
        """Run one check per (time, error or None) for an agent's limits; return each check's new events."""
        found = []
        with (tempfile.TemporaryDirectory() as folder,
              patch.dict(os.environ, {"DOTFILES_STATE_HOME": folder}),
              patch.object(codex_resume, "RECURRING_STATE_PATH", Path(folder) / "recurring.json"),
              patch.object(codex_resume, "recurring_minutes", return_value=minutes),
              patch.object(codex_resume, "log_stamp", return_value="[t] "),
              patch.object(codex_resume.claude_limits, "claude_cli", return_value="claude"),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors):
            log = Path(folder) / "machine-events/events.jsonl"
            for number, (at, error) in enumerate(checks):
                before = log.read_text() if log.exists() else ""
                failure = RuntimeError(error) if error else None
                answers = {"codex": {"rateLimitResetCredits": {"availableCount": 0, "credits": []}}, "claude": {}}
                target, name, run = {
                    "codex": (codex_resume, "app_server_request", REAL_RECORD_BANKED_RESETS),
                    "claude": (codex_resume.claude_limits, "read_windows", REAL_RECORD_CLAUDE_QUOTAS)}[agent]
                broken = (patch.object(codex_resume.machine_events, "record", side_effect=OSError("disk is full"))
                          if number == breaks else nullcontext())
                with patch.object(target, name, side_effect=failure, return_value=answers[agent]), broken:
                    run(datetime.fromisoformat(at))
                self.logged = log.read_text() if log.exists() else ""
                found.append([(event["type"], event["time"], event["data"])
                              for event in map(json.loads, self.logged[len(before):].splitlines())])
            self.summary = codex_resume.limit_read_summary(agent)
        self.errors = errors.getvalue()
        return found

    def test_limits_that_cannot_be_read_for_an_hour_are_recorded_once_until_a_read_works(self):
        for agent in ("codex", "claude"):
            with self.subTest(agent):
                hour = [(f"2027-01-02T1{at}:00+01:00", "Secret sign-in text")
                        for at in ("0:00", "0:15", "0:30", "0:45", "1:00", "1:15")]
                again = [(f"2027-01-02T1{at}:00+01:00", "Secret sign-in text")
                         for at in ("1:45", "2:00", "2:15", "2:30", "2:45")]
                events = self.failing_reads(agent, *hour, ("2027-01-02T11:30:00+01:00", None), *again)
                kind = f"{agent}.limits.unavailable"
                self.assertEqual(events, [
                    [], [], [], [], [(kind, "2027-01-02T10:00:00Z", {"failing_since": "2027-01-02T09:00:00Z"})], [],
                    [], [], [], [], [], [(kind, "2027-01-02T11:45:00Z", {"failing_since": "2027-01-02T10:45:00Z"})]])
                self.assertNotIn("ecret", self.logged)
                self.assertEqual(self.errors,
                                 f"[t] Could not read {agent.title()}'s limits: Secret sign-in text\n" * 2)
                self.assertEqual(self.summary,
                                 "limits not readable since 02.01.2027 kl. 11.45: Secret sign-in text")

    def test_failed_reads_around_a_sleep_do_not_count_the_sleep(self):
        self.assertEqual(self.failing_reads("claude", ("2027-01-02T01:00:00+01:00", "offline"),
                                            ("2027-01-02T09:00:00+01:00", "offline"),
                                            ("2027-01-02T09:15:00+01:00", None)), [[], [], []])
        self.assertEqual(self.summary, "limits read at the last check")

    def test_a_limits_warning_that_could_not_be_recorded_is_recorded_at_the_next_check(self):
        checks = [(f"2027-01-02T1{at}:00+01:00", "offline") for at in ("0:00", "1:00", "2:00")]
        self.assertEqual([len(events) for events in self.failing_reads("claude", *checks, minutes=60, breaks=1)],
                         [0, 0, 1])

    def test_status_says_when_limits_were_not_checked_or_claude_code_is_missing(self):
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(codex_resume, "RECURRING_STATE_PATH", Path(folder) / "recurring.json"),
              patch.object(codex_resume.claude_limits, "claude_cli", return_value=None)):
            self.assertEqual(codex_resume.limit_read_summary("codex"), "limits not checked yet")
            self.assertEqual(codex_resume.limit_read_summary("claude"),
                             "quotas not logged, as Claude Code is not installed")

    def mac_status(self, codex=None, claude=None, minutes=15, sections=None):
        """The status written after a check at NOON read these limits; an error stands for a failed read."""
        now = datetime.fromisoformat("2027-01-02T12:00:00+01:00")
        with (tempfile.TemporaryDirectory() as folder,
              patch.dict(os.environ, {"DOTFILES_STATE_HOME": folder}),
              patch.object(codex_resume, "RECURRING_STATE_PATH", Path(folder) / "recurring.json"),
              patch.object(codex_resume, "recurring_minutes", return_value=minutes),
              patch.object(codex_resume, "recurring_options", return_value=("09:00", True)),
              patch.object(codex_resume, "stuck_chats", return_value=[{"id": "a", "name": "Secret chat"}] * 2),
              patch.object(codex_resume, "app_server_request", side_effect=[codex]),
              patch.object(codex_resume.claude_limits, "claude_cli", return_value=claude and "claude"),
              patch.object(codex_resume.claude_limits, "read_windows", side_effect=[claude]),
              patch.object(codex_resume.mac_status, "agent_awake_section",
                           side_effect=sections or [{"installed": True, "keeping_awake": True}]),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors):
            (Path(folder) / "recurring.json").write_text(json.dumps(
                {"resumed": {}, "checked": "2027-01-02T11:45:00+01:00"}))
            REAL_RECORD_BANKED_RESETS(now)
            REAL_RECORD_CLAUDE_QUOTAS(now)
            REAL_WRITE_MAC_STATUS(now)
            written = (Path(folder) / "machine-events/status.json").read_text()
        self.assertNotIn("ecret", written)
        self.errors = errors.getvalue()
        return json.loads(written)

    def test_the_mac_status_shows_the_check_and_both_agents_limits(self):
        reset = datetime.fromisoformat("2027-01-02T14:00:00+01:00")
        codex = {"rateLimits": {
            # Unused: the reset is a full window ahead and moves with the clock.
            "primary": {"usedPercent": 0, "windowDurationMins": 300, "resetsAt": seconds("2027-01-02T17:00:00+01:00")},
            "secondary": {"usedPercent": 78, "windowDurationMins": 10080,
                          "resetsAt": seconds("2027-01-08T02:13:00+01:00")}},
                 "rateLimitResetCredits": {"availableCount": 0, "credits": []}}
        status = self.mac_status(codex, {"five_hour": {"start": reset - timedelta(hours=5), "resets": reset,
                                                       "used": 48.4}})
        self.assertEqual(status["codex_resume"], {
            "recurring": True, "every_minutes": 15, "morning": "09:00", "start_weekly_window": True,
            "last_check_at": "2027-01-02T10:45:00Z", "waiting_chats": 2})
        self.assertEqual(status["limits"], {
            "codex": {"state": "ok", "checked_at": "2027-01-02T11:00:00Z", "windows": {
                "5h": {"used_percent": 0, "resets_at": None},
                "weekly": {"used_percent": 78, "resets_at": "2027-01-08T01:13:00Z"}}},
            "claude": {"state": "ok", "checked_at": "2027-01-02T11:00:00Z", "windows": {
                "5h": {"used_percent": 48, "resets_at": "2027-01-02T13:00:00Z"}, "weekly": None}}})
        self.assertEqual(status["agent_awake"], {"installed": True, "keeping_awake": True})

    def test_the_mac_status_says_what_could_not_be_read_without_the_reason(self):
        status = self.mac_status(RuntimeError("Secret sign-in text"), None, sections=OSError("Secret path"))
        self.assertEqual([(agent, limits["state"]) for agent, limits in status["limits"].items()],
                         [("codex", "unreadable"), ("claude", "not_installed")])
        self.assertIsNone(status["agent_awake"])
        self.assertIsNotNone(status["maintenance"])
        self.assertIn("[", self.errors)
        self.assertIn("Could not read agent_awake for the Mac status: Secret path\n", self.errors)

    def test_turning_the_recurring_check_off_updates_the_mac_status(self):
        with (patch.object(codex_resume, "remove_agent", side_effect=[True, False]),
              redirect_stdout(io.StringIO())):
            codex_resume.main(["--recurring", "off"])
            self.write_mac_status.assert_called_once()
            codex_resume.main(["--recurring", "off"])
            self.write_mac_status.assert_called_once()

    def test_the_mac_status_is_replaced_before_and_after_a_check_even_when_it_fails(self):
        order = []
        self.write_mac_status.side_effect = lambda now: order.append("status")

        def check(*arguments):
            order.append("check")
            raise RuntimeError("app server is down")

        with (tempfile.TemporaryDirectory() as folder,
              patch.object(codex_resume, "RECURRING_STATE_PATH", Path(folder) / "recurring.json"),
              patch.object(codex_resume, "check_stuck_chats", side_effect=check)):
            with self.assertRaises(RuntimeError):
                codex_resume.recurring_check()
        self.assertEqual(order, ["status", "check", "status"])

    def test_claude_quotas_are_skipped_without_claude_code(self):
        with (patch.object(codex_resume.claude_limits, "claude_cli", return_value=None),
              redirect_stderr(io.StringIO()) as errors):
            REAL_RECORD_CLAUDE_QUOTAS(datetime.fromisoformat("2027-01-01T07:05:00+01:00"))
        self.assertEqual(errors.getvalue(), "")

    def test_every_recurring_check_looks_for_claude_quotas(self):
        self.recurring([])
        self.record_claude_quotas.assert_called_once_with(datetime.fromisoformat("2026-10-21T10:00:00+02:00"))


if __name__ == "__main__":
    unittest.main()
