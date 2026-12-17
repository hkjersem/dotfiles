"""Saved-chat review uses metadata only and never modifies provider storage."""

import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_clean_agents import AGENTS
from lib import agent_chats


NOW = datetime(2026, 11, 9, 12, tzinfo=timezone.utc).timestamp()
DAY = 86400


class ChatReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        environment = patch.dict(os.environ, {"HOME": str(self.home)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def database(self, provider, name, schema, rows):
        home = self.home / ("." + provider)
        home.mkdir(exist_ok=True)
        path = home / name
        with contextlib.closing(sqlite3.connect(path)) as db:
            with db:
                db.execute(schema)
                for sql, values in rows:
                    db.execute(sql, values)
        return path

    def copilot(self, rows):
        return self.database(
            "copilot", "session-store.db",
            "CREATE TABLE sessions (id TEXT, cwd TEXT, summary TEXT, updated_at TEXT)",
            [("INSERT INTO sessions VALUES (?,?,?,?)", row) for row in rows],
        )

    def invoke(self, *args):
        return self.invoke_mode(*args, "--verbose")

    def invoke_mode(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                patch.object(AGENTS, "prevent_cloud_downloads"), \
                patch.object(agent_chats.time, "time", return_value=NOW), \
                patch.object(AGENTS, "confirm_cleanup", side_effect=AssertionError("prompted")), \
                patch.object(AGENTS, "require_offline", side_effect=AssertionError("activity mutation gate")), \
                patch.object(AGENTS.subprocess, "run", side_effect=AssertionError("provider command")):
            code = AGENTS.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def snapshot(self):
        return {str(path.relative_to(self.home)): path.read_bytes() if path.is_file() else None
                for path in self.home.rglob("*")}

    def restoration_marker(self, number, session, agent="copilot", claim=""):
        directory = self.home / ".local/state/agent-sessions"
        directory.mkdir(parents=True, exist_ok=True)
        name = f"00000000-0000-4000-8000-{number:012d}"
        path = directory / (name + (f".{claim}" if claim else ""))
        path.write_text(f"/project\n{agent}\n\n4242\nSTART\n{session}\n{agent}\n")
        return path

    def test_protection_preview_retains_all_observed_ids_without_reading_transcripts(self):
        first = "0f6a2b4c-1d3e-4f50-8a9b-0c1d2e3f4a5b"
        followed = "1a2b3c4d-5e6f-4a70-8b9c-0d1e2f3a4b5c"
        untracked = "2a2b3c4d-5e6f-4a70-8b9c-0d1e2f3a4b5c"
        self.copilot([(first, "", "First", "2026-01-01"),
                      (followed, "", "Followed", "2026-01-01"),
                      (untracked, "", "Untracked", "2026-01-01")])
        marker = self.restoration_marker(1, first)
        (marker.parent / (marker.name + ".current")).write_text(followed + "\n")
        transcript = self.home / ".copilot/session-state" / first / "events.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("PRIVATE MESSAGE SENTINEL")
        before = self.snapshot()
        with patch.object(agent_chats, "process_snapshot", return_value={"4242": SimpleNamespace(started="START")}), \
                patch("lib.agent_sessions.session_name", side_effect=AssertionError("title reader called")):
            code, text, error = self.invoke("--chats", "--older-than", "30d", "--agent", "copilot", "--protection")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(text.count("Protection: live terminal record"), 2)
        self.assertIn("Protection: unresolved; no tracked record found", text)
        self.assertIn("Terminal-record protection: 2 observed; 1 unresolved.", text)
        self.assertIn("Report only: activity, schedules, queues and dependencies are not verified here.", text)
        self.assertNotIn("PRIVATE MESSAGE SENTINEL", text)
        self.assertEqual(before, self.snapshot())

    def test_protection_preview_protects_claims_and_expired_records_by_provider(self):
        session = "0f6a2b4c-1d3e-4f50-8a9b-0c1d2e3f4a5b"
        self.copilot([(session, "", "Copilot", "2026-01-01")])
        self.restoration_marker(1, session, claim="9999")
        old = self.restoration_marker(2, session, agent="claude")
        os.utime(old, (NOW - 90 * DAY,) * 2)
        project = self.home / ".claude/projects/project"
        project.mkdir(parents=True)
        (project / (session + ".jsonl")).touch()
        os.utime(project / (session + ".jsonl"), (NOW - 90 * DAY,) * 2)
        with patch.object(agent_chats, "process_snapshot", return_value={}):
            code, text, _ = self.invoke("--chats", "--older-than", "30d", "--protection")
        self.assertEqual(code, 0)
        self.assertIn("Protection: claimed restoration record", text)
        self.assertIn("Protection: terminal restoration record", text)
        self.assertIn("Terminal-record protection: 2 observed; 0 unresolved.", text)

    def test_invalid_or_unidentified_restoration_records_make_preview_incomplete(self):
        session = "0f6a2b4c-1d3e-4f50-8a9b-0c1d2e3f4a5b"
        self.copilot([(session, "", "Known", "2026-01-01")])
        marker = self.restoration_marker(1, session)
        (marker.parent / (marker.name + ".current")).write_text("invalid\n")
        self.restoration_marker(2, "").write_text("broken\n")
        with patch.object(agent_chats, "process_snapshot", return_value={}):
            code, text, _ = self.invoke("--chats", "--agent", "copilot", "--protection")
        self.assertEqual(code, 1)
        self.assertIn("Unresolved restoration identity", text)
        self.assertIn("Invalid restoration record", text)
        self.assertIn("Protection: terminal restoration record", text)
        self.assertIn("Report only: activity, schedules, queues and dependencies are not verified here.", text)

    def test_protection_flag_requires_chats(self):
        with self.assertRaises(SystemExit) as result, contextlib.redirect_stderr(io.StringIO()):
            AGENTS.main(["--inspect", "--protection"])
        self.assertEqual(result.exception.code, 2)

    def test_preview_without_terminal_records_never_reports_safe_candidates(self):
        self.copilot([("old", "", "Known", "2026-01-01")])
        with patch.object(agent_chats, "process_snapshot", side_effect=AssertionError("unexpected ps")):
            code, text, _ = self.invoke_mode("--chats", "--agent", "copilot", "--protection")
        self.assertEqual(code, 0)
        self.assertIn("Terminal-record protection: 0 observed; 1 unresolved.", text)
        self.assertIn("Report only: activity, schedules, queues and dependencies are not verified here.", text)
        self.assertIn("clean-agents --chats --agent copilot --protection --verbose", text)

    def test_process_snapshot_failure_marks_preview_incomplete_but_retains_record(self):
        session = "0f6a2b4c-1d3e-4f50-8a9b-0c1d2e3f4a5b"
        self.copilot([(session, "", "Known", "2026-01-01")])
        self.restoration_marker(1, session)
        with patch.object(agent_chats, "process_snapshot", side_effect=OSError("ps unavailable")):
            code, text, _ = self.invoke("--chats", "--agent", "copilot", "--protection")
        self.assertEqual(code, 1)
        self.assertIn("Terminal process status unavailable", text)
        self.assertIn("Protection: terminal restoration record", text)

    def test_symlinked_restoration_observation_is_not_followed(self):
        session = "0f6a2b4c-1d3e-4f50-8a9b-0c1d2e3f4a5b"
        self.copilot([(session, "", "Known", "2026-01-01")])
        marker = self.restoration_marker(1, session)
        (marker.parent / (marker.name + ".current")).symlink_to(self.home / "private")
        (self.home / "private").write_text("PRIVATE MESSAGE SENTINEL")
        with patch.object(agent_chats, "process_snapshot", return_value={}):
            code, text, _ = self.invoke("--chats", "--agent", "copilot", "--protection")
        self.assertEqual(code, 1)
        self.assertIn("Restoration metadata unavailable", text)
        self.assertIn("Protection: terminal restoration record", text)
        self.assertNotIn("PRIVATE MESSAGE SENTINEL", text)

    def test_age_cutoff_is_strict_and_unknown_dates_stay_separate(self):
        cutoff = NOW - 30 * DAY
        iso = lambda value: datetime.fromtimestamp(value, timezone.utc).isoformat()
        self.copilot([
            ("older", "/project/old", "Old title", iso(cutoff - 1)),
            ("boundary", "/project/exact", "Boundary title", iso(cutoff)),
            ("recent", "/project/new", "Recent title", iso(NOW)),
            ("unknown", "/project/unknown", "Unknown title", None),
            ("invalid", "", "Invalid date title", "not a date"),
        ])
        before = self.snapshot()
        code, text, error = self.invoke("--chats", "--older-than", "30d", "--agent", "copilot")
        self.assertEqual((code, error), (0, ""))
        dated, unknown = text.split("Unknown activity date", 1)
        self.assertIn("Old title", dated)
        self.assertNotIn("Boundary title", text)
        self.assertNotIn("Recent title", text)
        self.assertIn("Unknown title", unknown)
        self.assertIn("Invalid date title", unknown)
        self.assertIn("Matching: 1 dated; unknown: 2 (not age-filtered); discovered: 5.", text)
        self.assertEqual(self.snapshot(), before)

    def test_project_filters_select_folders_and_build_matching_verbose_command(self):
        old = datetime.fromtimestamp(NOW - 60 * DAY, timezone.utc).isoformat()
        self.copilot([
            ("root", "/project", "Root title", old),
            ("nested", "/project/app", "Nested title", old),
            ("skipped", "/project/vendor", "Vendor title", old),
            ("sibling", "/projects", "Sibling title", old),
            ("folderless", "", "Folderless title", old),
        ])
        code, text, error = self.invoke("--chats", "--agent", "copilot", "--project", "/project",
                                        "--exclude-project", "/project/vendor")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("project: /project and below │ excluding: /project/vendor and below", text)
        for title in ("Root title", "Nested title"):
            self.assertIn(title, text)
        for title in ("Vendor title", "Sibling title", "Folderless title"):
            self.assertNotIn(title, text)
        code, text, _ = self.invoke_mode("--chats", "--agent", "copilot", "--project", "/project", "--exact")
        self.assertEqual(code, 0)
        self.assertIn("--project /project --exact", text)
        code, text, _ = self.invoke("--chats", "--agent", "copilot", "--project", "/project", "--exact")
        self.assertIn("Root title", text)
        self.assertNotIn("Nested title", text)

    def test_workspace_metadata_adds_unindexed_chats_and_uses_newer_date(self):
        self.copilot([("indexed", "/old-path", "Old summary", "2026-01-01 00:00:00")])
        for session in ("indexed", "unindexed"):
            directory = self.home / ".copilot/session-state" / session
            directory.mkdir(parents=True)
            (directory / "workspace.yaml").write_text(
                'cwd: "/workspace"\nname: "Workspace title"\n'
                'updated_at: 2026-11-09T12:00:00Z\nuser_named: true\n',
            )
            (directory / "events.jsonl").write_text("PRIVATE MESSAGE SENTINEL")
            (directory / "inuse.123.lock").touch()
        code, text, error = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("ID: unindexed", text)
        self.assertIn("/workspace", text)
        self.assertIn("named; activity marker (unverified)", text)
        self.assertNotIn("PRIVATE MESSAGE", text)
        code, text, _ = self.invoke("--chats", "--older-than", "30d", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertIn("No matching chats", text)

    def test_copilot_app_records_merge_by_id_and_include_app_only_sessions(self):
        self.copilot([("shared", "/project", "CLI title", "2026-01-01")])
        self.database(
            "copilot", "data.db",
            "CREATE TABLE sessions (id TEXT, title TEXT, updated_at TEXT, session_type TEXT, "
            "archived_at TEXT, is_running INTEGER, execution_location TEXT, message TEXT)",
            [("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
              ("shared", "App title", "2026-11-09T12:00:00Z", "cli_session", None, 1, "local", "private body")),
             ("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
              ("app-only", "App only", "2026-01-01", "agent", "2026-02-01", 0, "local", "private body"))],
        )
        before = self.snapshot()
        code, text, error = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("discovered: 2", text)
        self.assertEqual(text.count("ID: shared"), 1)
        self.assertIn("ID: app-only", text)
        self.assertIn("app registered", text)
        self.assertIn("app reports running", text)
        self.assertIn("archived", text)
        self.assertNotIn("private body", text)
        self.assertEqual(self.snapshot(), before)
        code, older, _ = self.invoke("--chats", "--older-than", "30d", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertNotIn("ID: shared", older)
        self.assertIn("ID: app-only", older)

    def test_copilot_incompatible_app_database_is_incomplete(self):
        self.copilot([("safe", "", "Known", "2026-01-01")])
        self.database("copilot", "data.db", "CREATE TABLE sessions (id TEXT)", [])
        code, text, _ = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual(code, 1)
        self.assertIn("Unsupported sessions metadata schema", text)
        self.assertIn("ID: safe", text)

    def test_copilot_operation_locks_are_not_conversations(self):
        locks = self.home / ".copilot/session-state/.session-operation-locks"
        locks.mkdir(parents=True)
        (locks / "session.lock").touch()
        code, text, _ = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertIn("discovered: 0", text)
        self.assertNotIn("ID: .session-operation-locks", text)

    def test_copilot_nonlocal_or_unknown_app_locations_do_not_merge_with_runtime(self):
        self.copilot([("shared", "", "Runtime", "2026-01-01"),
                      ("uncertain", "", "Runtime", "2026-01-01")])
        self.database("copilot", "data.db",
                      "CREATE TABLE sessions (id TEXT, updated_at TEXT, execution_location TEXT)",
                      [("INSERT INTO sessions VALUES (?,?,?)", ("shared", "2026-01-02", "remote")),
                       ("INSERT INTO sessions VALUES (?,?,?)", ("uncertain", "2026-01-02", None))])
        code, text, _ = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertIn("discovered: 4", text)
        self.assertEqual(text.count("ID: shared"), 2)
        self.assertEqual(text.count("ID: uncertain"), 2)
        self.assertIn("app non-local", text)
        self.assertIn("app location unknown", text)

    def test_copilot_cloud_markers_override_local_location(self):
        self.copilot([("shared", "", "Runtime", "2026-01-01")])
        self.database("copilot", "data.db",
                      "CREATE TABLE sessions (id TEXT, updated_at TEXT, execution_location TEXT, "
                      "is_cloud_worker INTEGER, session_type TEXT)",
                      [("INSERT INTO sessions VALUES (?,?,?,?,?)",
                        ("shared", "2026-01-02", "local", 1, "project"))])
        code, text, _ = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertIn("discovered: 2", text)
        self.assertIn("1 app project session", text)
        self.assertIn("app non-local", text)

    def test_copilot_app_database_is_inventoried_without_runtime_storage(self):
        self.database("copilot", "data.db",
                      "CREATE TABLE sessions (id TEXT, updated_at TEXT, execution_location TEXT)",
                      [("INSERT INTO sessions VALUES (?,?,?)", ("app-only", "2026-01-02", "local"))])
        code, text, _ = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertIn("discovered: 1", text)
        self.assertIn("ID: app-only", text)

    def test_invalid_app_activity_date_does_not_make_a_merged_session_appear_old(self):
        self.copilot([("shared", "", "Runtime", "2026-01-01")])
        self.database("copilot", "data.db",
                      "CREATE TABLE sessions (id TEXT, updated_at TEXT, execution_location TEXT)",
                      [("INSERT INTO sessions VALUES (?,?,?)", ("shared", "invalid", "local"))])
        code, text, _ = self.invoke("--chats", "--older-than", "30d", "--agent", "copilot")
        self.assertEqual(code, 0)
        self.assertIn("Unknown activity date", text)
        self.assertIn("ID: shared", text)
        self.assertIn("Matching: 0 dated; unknown: 1", text)

    def test_workspace_multiline_title_does_not_consume_following_metadata(self):
        directory = self.home / ".copilot/session-state/unindexed"
        directory.mkdir(parents=True)
        for marker in (">-", "|", "|+", ">"):
            with self.subTest(marker=marker):
                (directory / "workspace.yaml").write_text(
                    'cwd: "/workspace"\nname: ' + marker + '\n'
                    '  A title spanning\n  multiple lines\n\n'
                    'updated_at: 2026-01-01T12:00:00Z\nuser_named: true\n',
                )
                code, text, error = self.invoke("--chats", "--agent", "copilot")
                self.assertEqual((code, error), (0, ""))
                self.assertIn("A title spanning multiple lines", text)
                self.assertIn("/workspace", text)
                self.assertNotIn("Unknown activity date", text)

    def test_claude_index_and_mtime_fallback_do_not_open_transcripts(self):
        project = self.home / ".claude/projects/-ambiguous-project-name"
        project.mkdir(parents=True)
        (project / "sessions-index.json").write_text(json.dumps({"entries": [
            {"sessionId": "indexed", "modified": "2026-01-01T12:00:00Z",
             "projectPath": "/correct/project-path", "summary": "Indexed title"},
        ]}))
        for session in ("indexed", "fallback"):
            transcript = project / (session + ".jsonl")
            transcript.write_text("NOT JSON: private content must never be read")
            os.utime(transcript, (NOW - 60 * DAY, NOW - 60 * DAY))
        original = agent_chats.metadata_file

        def guarded(path):
            self.assertNotEqual(path.suffix, ".jsonl", "transcript body was opened")
            return original(path)

        before = self.snapshot()
        with patch.object(agent_chats, "metadata_file", side_effect=guarded):
            code, text, error = self.invoke("--chats", "--older-than", "30d", "--agent", "claude")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("Indexed title", text)
        self.assertIn("/correct/project-path", text)
        self.assertIn("ID: fallback", text)
        self.assertIn("transcript mtime (fallback)", text)
        self.assertIn("project metadata unavailable", text)
        self.assertNotIn("private content", text)
        self.assertEqual(self.snapshot(), before)

    def test_codex_includes_archived_pinned_threads_and_ms_activity(self):
        self.database("codex", "state_5.sqlite",
                      "CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, "
                      "archived INTEGER, updated_at_ms INTEGER, name TEXT, is_pinned INTEGER)",
                      [("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                        ("old", "/codex/project", "Original title", 100, 1,
                         int((NOW - 31 * DAY) * 1000), "Named thread", 1)),
                       ("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                        ("recent", "/codex/project", "Recent title", 100, 0, int(NOW * 1000), None, 0))])
        before = self.snapshot()
        code, text, error = self.invoke("--chats", "--older-than", "30d", "--agent", "codex")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("Named thread", text)
        self.assertIn("archived; pinned", text)
        self.assertIn("ID: old", text)
        self.assertNotIn("Recent title", text)
        self.assertEqual(self.snapshot(), before)

    def test_codex_subagent_threads_are_identified_without_exposing_source_details(self):
        self.database("codex", "state_5.sqlite",
                      "CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, "
                      "archived INTEGER, source TEXT)",
                      [("INSERT INTO threads VALUES (?,?,?,?,?,?)",
                        ("child", "", "Child", 100, 0,
                         '{"subagent":{"thread_spawn":{"parent_thread_id":"private-parent"}}}')),
                       ("INSERT INTO threads VALUES (?,?,?,?,?,?)", ("root", "", "Root", 100, 0, "vscode"))])
        code, text, _ = self.invoke("--chats", "--agent", "codex")
        self.assertEqual(code, 0)
        self.assertIn("subagent thread", text)
        self.assertIn("1 subagent thread", text)
        self.assertNotIn("private-parent", text)
        self.assertIn("app", text.lower())

    def test_codex_subagent_parent_status_comes_from_source_or_rollout_metadata_only(self):
        from compression import zstd
        sessions = self.home / ".codex/sessions"
        sessions.mkdir(parents=True)
        outside = self.home / "outside.jsonl"

        def rollout(name, session, parent, compressed=False, target=None, data=None):
            meta = json.dumps({"type": "session_meta", "payload": {"id": session, "parent_thread_id": parent}})
            data = data or (meta + "\n" + json.dumps({"type": "message", "payload": "private message"}) + "\n").encode()
            path = target or sessions / name
            path.write_bytes(zstd.compress(data) if compressed else data)
            return str(sessions / name.removesuffix(".zst"))

        guardian = '{"subagent":{"other":"guardian"}}'
        rows = [("live", "/p", "Live", 0, None, "vscode"), ("gone", "/p", "Gone", 1, None, "vscode"),
                ("spawned", "/p", "Spawned", 0, None,
                 '{"subagent":{"thread_spawn":{"parent_thread_id":"live"}}}'),
                ("orphan", "/p", "Orphan", 0, None,
                 '{"subagent":{"thread_spawn":{"parent_thread_id":"deleted"}}}'),
                ("reviewer", "/p", "Reviewer", 0, rollout("r.jsonl.zst", "reviewer", "gone", True), guardian),
                ("watcher", "/p", "Watcher", 0, rollout("w.jsonl", "watcher", "live"), guardian),
                ("review", "/p", "Review", 0, rollout("v.jsonl", "review", None), '{"subagent":"review"}'),
                ("other-id", "/p", "Other", 0, rollout("o.jsonl", "someone-else", "gone"), guardian),
                ("escaped", "/p", "Escaped", 0, None, guardian),
                ("old-child", "/p", "Old child", 1, None, guardian),
                ("corrupt", "/p", "Corrupt", 0, rollout("c.jsonl.zst", "", "", data=b"not a zstd frame"), guardian),
                ("carriage", "/p", "Carriage", 0, rollout("cr.jsonl", "", "", data=json.dumps(
                    {"type": "session_meta", "payload": {"id": "carriage", "parent_thread_id": "gone"}}).encode()
                    + b"\rgarbage\n"), guardian),
                ("bad-tail", "/p", "Bad tail", 0, rollout("b.jsonl", "", "", data=json.dumps(
                    {"type": "session_meta", "payload": {"id": "bad-tail", "parent_thread_id": "gone"}}).encode()
                    + b"\n\xff\xfe\n"), guardian),
                ("unterminated", "/p", "Unterminated", 0, rollout("u.jsonl", "", "", data=json.dumps(
                    {"type": "session_meta", "payload": {"id": "unterminated", "parent_thread_id": "gone"}}).encode()),
                 guardian),
                ("long", "/p", "Long", 0, rollout("l.jsonl", "", "", data=json.dumps(
                    {"type": "session_meta", "payload": {"id": "long", "parent_thread_id": "gone",
                                                         "base_instructions": "x" * 200}}).encode() + b"\n"),
                 guardian)]
        rollout("x.jsonl", "escaped", "gone", target=outside)
        os.symlink(outside, sessions / "escaped.jsonl")
        rows[8] = rows[8][:4] + (str(sessions / "escaped.jsonl"),) + rows[8][5:]
        self.database("codex", "state_5.sqlite",
                      "CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, "
                      "archived INTEGER, rollout_path TEXT, source TEXT, is_pinned INTEGER DEFAULT 0)",
                      [("INSERT INTO threads (id, cwd, title, updated_at, archived, rollout_path, source) "
                        "VALUES (?,?,?,100,?,?,?)", row) for row in rows]
                      + [("INSERT INTO threads VALUES (?,?,?,100,0,NULL,?,1)",
                          ("pinned", "/p", "Pinned", '{"subagent":{"thread_spawn":{"parent_thread_id":"gone"}}}'))])
        with patch.object(agent_chats, "ROLLOUT_METADATA_LIMIT", 120):
            flags = {chat.session: chat.flags for chat in agent_chats.codex_chats(self.home / ".codex", [])}
        self.assertEqual(flags.pop("long"), "subagent thread; parent unreadable")
        self.assertEqual(flags.pop("pinned"), "pinned; subagent thread; parent archived")
        self.assertEqual({flags.pop(name) for name in ("corrupt", "carriage", "unterminated")}, {"subagent thread; parent unreadable"})
        self.assertEqual(flags.pop("bad-tail"), "subagent thread; parent archived")
        self.assertEqual({session: flags[session] for session in flags if session not in ("live", "gone")}, {
            "spawned": "subagent thread; parent active", "orphan": "subagent thread; parent missing",
            "reviewer": "subagent thread; parent archived", "watcher": "subagent thread; parent active",
            "review": "subagent thread; parent not recorded", "other-id": "subagent thread; parent unreadable",
            "escaped": "subagent thread; parent unreadable", "old-child": "archived; subagent thread"})
        code, text, _ = self.invoke("--chats", "--agent", "codex")
        self.assertEqual(code, 0)
        self.assertIn("14 subagent threads (9 kept by cleanup)", text)
        self.assertIn("Cleanup: keeps it (pinned)", text)
        self.assertIn("Cleanup: keeps it (subagent of an active thread)", text)
        self.assertIn("Cleanup: may archive it once older than the cutoff", text)
        self.assertNotIn("private message", text)
        code, text, _ = self.invoke_mode("--chats", "--agent", "codex", "--folders")
        self.assertRegex(text, r"Subagents\s+Folder")
        self.assertRegex(text, r"16  .*14, 9 kept\s+/p")

    def test_summary_explicitly_reports_uncovered_app_and_cloud_histories(self):
        code, text, _ = self.invoke_mode("--chats", "--agent", "claude")
        self.assertEqual(code, 0)
        self.assertIn("Claude app", text)
        self.assertIn("cloud", text.lower())

    def test_sqlite_wal_rows_visible_without_creating_source_shm(self):
        database = self.copilot([])
        writer = sqlite3.connect(database)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO sessions VALUES ('wal', '/wal', 'WAL title', '2026-01-01')")
        writer.commit()
        snapshot_home = self.home / "readonly-copilot"
        snapshot_home.mkdir()
        for source in (database, Path(str(database) + "-wal")):
            shutil.copyfile(source, snapshot_home / source.name)
        self.assertFalse((snapshot_home / "session-store.db-shm").exists())
        before = self.snapshot()
        with patch.dict(os.environ, {"COPILOT_HOME": str(snapshot_home)}):
            code, text, error = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("WAL title", text)
        self.assertEqual(self.snapshot(), before)

    def test_provider_override_and_selection_do_not_scan_other_providers(self):
        override = self.home / "custom-claude/projects/project"
        override.mkdir(parents=True)
        (override / "chat.jsonl").write_text("private")
        self.copilot([("other", "", "Other provider", None)])
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(override.parents[1])}):
            code, text, error = self.invoke("--chats", "--agent", "claude")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("ID: chat", text)
        self.assertNotIn("Other provider", text)

    def test_bad_schema_and_symlink_are_explicit_incomplete_reports(self):
        path = self.database("codex", "state_5.sqlite", "CREATE TABLE unrelated (id TEXT)", [])
        code, text, error = self.invoke("--chats", "--agent", "codex")
        self.assertEqual((code, error), (1, ""))
        self.assertIn("Unsupported threads metadata schema", text)
        path.unlink()
        outside = self.home / "outside.sqlite"
        outside.write_text("do not read")
        path.symlink_to(outside)
        code, text, _ = self.invoke("--chats", "--agent", "codex")
        self.assertEqual(code, 1)
        self.assertIn("Symlink skipped", text)
        self.assertEqual(outside.read_text(), "do not read")

    def test_missing_and_corrupt_metadata_are_not_reported_as_success(self):
        home = self.home / ".codex/sessions"
        home.mkdir(parents=True)
        (home / "saved.jsonl").write_text("private")
        code, text, _ = self.invoke("--chats", "--agent", "codex")
        self.assertEqual(code, 1)
        self.assertIn("no supported state database", text)
        (home.parent / "state_5.sqlite").write_text("corrupt")
        code, text, _ = self.invoke("--chats", "--agent", "codex")
        self.assertEqual(code, 1)
        self.assertIn("Incomplete inspection", text)

    def test_changing_database_does_not_produce_a_successful_empty_report(self):
        database = self.copilot([("changing", "", "Original title", "2026-01-01")])
        original = agent_chats.shutil.copyfileobj

        def copy_and_change(source, target):
            original(source, target)
            with contextlib.closing(sqlite3.connect(database)) as db:
                with db:
                    db.execute("UPDATE sessions SET summary='Changed title'")

        with patch.object(agent_chats.shutil, "copyfileobj", side_effect=copy_and_change):
            code, text, error = self.invoke("--chats", "--agent", "copilot")
        self.assertEqual((code, error), (1, ""))
        self.assertIn("Metadata changed while reading", text)
        self.assertIn("Incomplete inspection", text)

    def test_invalid_claude_index_is_an_explicit_failure(self):
        project = self.home / ".claude/projects/project"
        project.mkdir(parents=True)
        (project / "sessions-index.json").write_text('{"entries":"invalid"}')
        code, text, error = self.invoke("--chats", "--agent", "claude")
        self.assertEqual((code, error), (1, ""))
        self.assertIn("entries is not a list", text)

    def test_dates_do_not_interpret_missing_zero_nan_or_bool_as_old(self):
        for value in (None, "", 0, False, float("nan"), float("inf"), "not-a-date"):
            with self.subTest(value=value):
                self.assertIsNone(agent_chats.timestamp(value))
        self.assertEqual(agent_chats.timestamp("2026-11-09 12:00:00"), NOW)
        self.assertEqual(agent_chats.timestamp("2026-11-09T13:00:00+01:00"), NOW)

    def test_chat_flags_cannot_reach_package_cleanup(self):
        for flags in (("--chats", "--only", "copilot-packages"),
                      ("--chats", "--keep-version", "1.0.1"),
                      ("--chats", "--dry-run"), ("--inspect", "--older-than", "30d"),
                      ("--chats", "--older-than", "-1d")):
            with self.subTest(flags=flags), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    self.invoke(*flags)
                self.assertEqual(error.exception.code, 2)

    def test_claude_cleanup_setting_reports_user_values_and_defaults(self):
        self.assertIn("after 30 days (cleanupPeriodDays); desktop sessions are kept.",
                      agent_chats.claude_cleanup_setting())
        (self.home / ".claude").mkdir()
        (self.home / ".claude/settings.json").write_text(
            json.dumps({"cleanupPeriodDays": 7, "desktopSessionCleanupPeriodDays": 90}))
        self.assertIn("after 7 days (cleanupPeriodDays), desktop sessions after 90 days.",
                      agent_chats.claude_cleanup_setting())
        (self.home / ".claude/settings.json").write_text("{")
        self.assertIn("unreadable", agent_chats.claude_cleanup_setting())

    def test_default_summary_counts_filter_and_unknowns_without_dumping_chats(self):
        self.copilot([
            ("old", "/private-project", "Private title", "2026-01-01"),
            ("recent", "/recent", "Recent title", "2026-11-09T12:00:00Z"),
            ("unknown", "", "Unknown title", None),
        ])
        before = self.snapshot()
        code, text, error = self.invoke_mode("--chats", "--older-than", "30d", "--agent", "copilot")
        self.assertEqual((code, error), (0, ""))
        self.assertRegex(text, r"(?m)^  copilot\s+3\s+1\s+1\s+0$")
        self.assertNotIn("Private title", text)
        self.assertNotIn("/private-project", text)
        self.assertNotIn("ID:", text)
        self.assertIn("Matching: 1 dated; unknown: 1 (not age-filtered); discovered: 3.", text)
        self.assertIn("clean-agents --chats --older-than 30d --agent copilot --verbose", text)
        self.assertIn("Clean up: clean-agents --only copilot-chats|codex-chats", text)
        self.assertEqual(self.snapshot(), before)

    def test_summary_counts_fallbacks_and_observed_signals_among_matches(self):
        directory = self.home / ".claude/projects/project"
        directory.mkdir(parents=True)
        path = directory / "fallback.jsonl"
        path.write_text("private transcript")
        os.utime(path, (NOW - 40 * DAY, NOW - 40 * DAY))
        self.database("codex", "state_5.sqlite",
                      "CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, "
                      "archived INTEGER, is_pinned INTEGER)",
                      [("INSERT INTO threads VALUES (?,?,?,?,?,?)",
                        ("old", "", "Archived title", int(NOW - 40 * DAY), 1, 1)),
                       ("INSERT INTO threads VALUES (?,?,?,?,?,?)",
                        ("recent", "", "Recent title", int(NOW), 1, 1))])
        code, text, error = self.invoke_mode("--chats", "--older-than", "30d")
        self.assertEqual((code, error), (0, ""))
        self.assertRegex(text, r"(?m)^  claude\s+1\s+1\s+0\s+1$")
        self.assertRegex(text, r"(?m)^  codex\s+2\s+1\s+0\s+0$")
        self.assertIn("Observed among matches: 1 archived, 1 pinned.", text)
        self.assertNotIn("Archived title", text)
        self.assertNotIn("ID:", text)
        verbose_code, verbose, _ = self.invoke_mode("--chats", "--older-than", "30d", "--verbose")
        self.assertEqual(verbose_code, 0)
        self.assertIn("Archived title", verbose)
        self.assertIn("ID: old", verbose)
        self.assertIn("transcript mtime (fallback)", verbose)
        self.assertIn("Matching: 2 dated; unknown: 0 (not age-filtered); discovered: 3.", verbose)
        self.assertGreater(verbose.index("─ Summary"), verbose.index("ID: old"))

    def test_default_summary_retains_incomplete_warning_and_nonzero_exit(self):
        self.database("codex", "state_5.sqlite", "CREATE TABLE unknown (id TEXT)", [])
        code, text, error = self.invoke_mode("--chats", "--agent", "codex")
        self.assertEqual((code, error), (1, ""))
        self.assertIn("Unsupported threads metadata schema", text)
        summary = text.split("─ Summary", 1)[1]
        self.assertIn("Incomplete inspection: 1 metadata warning(s); counts may be partial.", summary)


if __name__ == "__main__":
    unittest.main()
