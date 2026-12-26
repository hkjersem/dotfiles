"""Offline Copilot package cleanup using disposable fixtures."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_output import piped_stdin
import uuid


SCRIPT = Path(__file__).resolve().parents[1] / "clean-agents.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("clean_agents_packages", SCRIPT)
AGENTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AGENTS)
from lib import agent_storage as STORAGE  # noqa: E402


class PackagePlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd() / f".test-agent-packages-{uuid.uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        environment = patch.dict(os.environ, {"HOME": str(self.root)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)

    def package(self, version, family="darwin-arm64", base=".copilot"):
        path = self.root / base / "pkg" / family / version
        path.mkdir(parents=True)
        (path / "package.json").write_text(json.dumps({
            "name": "@github/copilot", "version": version,
        }))
        (path / "index.js").write_text("export const fixture = true;\n")
        return path

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                patch.object(AGENTS, "prevent_cloud_downloads"), \
                patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            code = AGENTS.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file() and not path.is_symlink()}

    def test_numeric_retention_and_actual_fixture_bytes_reported_without_changes(self):
        oldest = self.package("1.0.8")
        self.package("1.0.9")
        self.package("1.0.10")
        before = self.snapshot()
        size = sum(path.stat().st_blocks * 512 for path in oldest.iterdir())
        code, text, error = self.invoke("--dry-run")
        self.assertEqual((code, error), (0, ""))
        self.assertTrue(text.startswith("Dry run"))
        folder = "~/" + str(oldest.relative_to(self.root))
        self.assertIn(f"{AGENTS.human_size(size)}  {folder}", text)
        self.assertIn(f"Selected: 1; allocated size: {AGENTS.human_size(size)}.", text)
        self.assertIn("newest / rollback", text)
        self.assertIn("Close all Copilot sessions", text)
        self.assertIn("not a reclaim estimate", text)
        self.assertEqual(self.snapshot(), before)

    def test_each_architecture_and_root_keeps_its_own_two_versions(self):
        for family in ("universal", "darwin-arm64"):
            for version in ("1.0.1", "1.0.2", "1.0.3"):
                self.package(version, family)
        self.package("0.0.1", base="override")
        with patch.dict(os.environ, {"COPILOT_PKG_CACHE_HOME": str(self.root / "override")}):
            code, text, _ = self.invoke("--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(text.count("newest / rollback"), 5)
        self.assertEqual(text.count("Older recognised package."), 2)

    def test_persistent_session_lock_directory_does_not_block_package_cleanup(self):
        oldest = self.package("1.0.1")
        kept = [self.package(version) for version in ("1.0.2", "1.0.3")]
        locks = oldest.parent / ".session-operation-locks"
        locks.mkdir()
        for version in ("0.0.9", "1.0.1", "1.0.3"):
            (locks / (version + ".lock")).touch()
        before = self.snapshot()
        code, text, error = self.invoke("--dry-run")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("Selected: 1;", text)
        self.assertNotIn("Incomplete inspection", text)
        self.assertEqual(self.snapshot(), before)
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=True):
            code, _, error = self.invoke("--only", "copilot-packages")
        self.assertEqual((code, error), (0, ""))
        self.assertFalse(oldest.exists())
        self.assertTrue(all(path.is_dir() for path in kept))
        self.assertEqual(sorted(path.name for path in locks.iterdir()),
                         ["0.0.9.lock", "1.0.1.lock", "1.0.3.lock"])

    def test_unknown_or_linked_session_lock_entries_block_cleanup(self):
        package = self.package("1.0.1")
        locks = package.parent / ".session-operation-locks"
        locks.mkdir()
        for name, kind in (("unknown", "file"), ("1.0.1.lock", "nonempty"),
                           ("1.0.1.lock", "directory"), ("1.0.1.lock", "symlink")):
            with self.subTest(kind=kind):
                path = locks / name
                if kind == "directory":
                    path.mkdir()
                elif kind == "symlink":
                    path.symlink_to(package / "index.js")
                else:
                    path.write_text("unexpected" if kind == "nonempty" else "")
                with patch.object(AGENTS, "confirm_cleanup", side_effect=AssertionError("prompted")):
                    code, text, _ = self.invoke("--only", "copilot-packages")
                self.assertEqual(code, 1)
                self.assertIn("Incomplete inspection", text)
                self.assertTrue(package.is_dir())
                if kind == "directory":
                    path.rmdir()
                else:
                    path.unlink()

    def test_open_session_lock_blocks_mutation_before_confirmation(self):
        oldest = self.package("1.0.1")
        for version in ("1.0.2", "1.0.3"):
            self.package(version)
        locks = oldest.parent / ".session-operation-locks"
        locks.mkdir()
        (locks / "1.0.1.lock").touch()
        before = self.snapshot()
        with patch.object(AGENTS.subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, "42 1 Mon Nov 9 09:00:00 2026 /usr/bin/python3\n", ""),
                subprocess.CompletedProcess([], 0, "p42\n", "")]) as run, \
                patch.object(AGENTS, "confirm_cleanup", side_effect=AssertionError("prompted")):
            code, _, error = self.invoke("--only", "copilot-packages")
        self.assertEqual(code, 1)
        self.assertIn("package files are open", error)
        self.assertEqual(run.call_args.args[0][-2:], ["+D", str(locks.parent.parent)])
        self.assertEqual(self.snapshot(), before)

    def test_explicit_and_environment_pins_dist_and_stale_markers_are_protected(self):
        paths = {version: self.package(version) for version in
                 ("1.0.1", "1.0.2", "1.0.3", "1.0.4", "1.0.5", "1.0.6")}
        (paths["1.0.3"] / "inuse.999999999.lock").touch()
        before = self.snapshot()
        with patch.dict(os.environ, {"COPILOT_CLI_VERSION": "1.0.2",
                                    "COPILOT_CLI_RESOLVED_DIST_DIR": str(paths["1.0.4"])}):
            code, text, _ = self.invoke("--dry-run", "--keep-version", "1.0.1",
                                        "--keep-version", "9.0.0")
        self.assertEqual(code, 0)
        self.assertEqual(text.count("explicit version protection"), 2)
        self.assertIn("distribution override", text)
        self.assertIn("in-use marker (ownership unverified)", text)
        self.assertIn("Protection unmatched", text)
        self.assertNotIn("Older recognised package.", text)
        self.assertEqual(self.snapshot(), before)

    def test_active_copilot_blocks_mutation_before_confirmation(self):
        for version in ("1.0.1", "1.0.2", "1.0.3"):
            self.package(version)
        before = self.snapshot()
        with patch.object(AGENTS.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, "123 1 Mon Nov 9 09:00:00 2026 /Applications/copilot\n", "")), \
                patch.object(AGENTS, "confirm_cleanup", side_effect=AssertionError("prompted")):
            code, text, error = self.invoke("--only", "copilot-packages")
        self.assertEqual(code, 1)
        self.assertIn("Close all Copilot", error)
        self.assertIn("123 /Applications/copilot", error)
        self.assertEqual(self.snapshot(), before)

    def test_only_copilot_runtimes_inside_package_roots_block(self):
        package = self.package("1.0.1")
        outside = (f"{self.root}/Library/Caches/copilot-sdk/cli/1.0.126-4/copilot-runtime",
                   "/Applications/Visual Studio Code.app/Contents/Resources/app/prebuilds/copilot-runtime")
        inside = f"{package}/copilot-runtime"

        def run(argv, **_):
            if argv[0] == "/bin/ps":
                return subprocess.CompletedProcess(argv, 0, "".join(
                    f"{pid} 1 Mon Nov 9 09:00:00 2026 {command}\n"
                    for pid, command in enumerate(commands, start=40)), "")
            return subprocess.CompletedProcess(argv, 1, "", "")

        commands = outside
        with patch.object(AGENTS.subprocess, "run", side_effect=run):
            AGENTS.require_offline()
        commands = outside + (inside,)
        with patch.object(AGENTS.subprocess, "run", side_effect=run), \
                self.assertRaisesRegex(OSError, "running: 42 .*/1.0.1/copilot-runtime$"):
            AGENTS.require_offline()

    def test_unknown_identity_layout_staging_and_symlinks_are_not_proposed(self):
        path = self.package("1.0.1")
        (path / "package.json").write_text('{"name":"other","version":"1.0.1"}')
        (path.parent / ".extracting-1.0.2").mkdir()
        (path.parent.parent / "other-arch").mkdir()
        linked = self.package("1.0.3")
        (linked / "external").symlink_to(self.root)
        code, text, _ = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        for message in ("Unrecognised package identity", "update staging", "Unknown package layout",
                        "Symlink skipped", "Incomplete inspection"):
            self.assertIn(message, text)
        self.assertNotIn("Older recognised package.", text)
        self.assertTrue(path.exists())

    def test_changed_tree_is_unknown_not_a_retention_candidate(self):
        path = self.package("1.0.1")
        original = AGENTS.tree_metadata
        calls = 0

        def metadata(target):
            nonlocal calls
            calls += 1
            if calls == 2:
                (target / "new-update-file").write_text("concurrent update")
            return original(target)

        with patch.object(AGENTS, "tree_metadata", side_effect=metadata):
            code, text, _ = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("Package changed during inspection", text)
        self.assertNotIn("Older recognised package.", text)
        self.assertTrue((path / "new-update-file").exists())

    def test_relative_override_fails_closed_and_help_never_inspects(self):
        with patch.dict(os.environ, {"COPILOT_CACHE_HOME": "relative"}):
            code, _, error = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("absolute paths", error)
        with patch.object(AGENTS, "package_inventory", side_effect=AssertionError("inspected")), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as result:
            AGENTS.main(["--help"])
        self.assertEqual(result.exception.code, 0)

    def test_missing_roots_deduplication_and_unknown_selection(self):
        code, text, error = self.invoke("--dry-run")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("No recognised packages found", text)
        self.package("1.0.1")
        home = str(self.root / ".copilot")
        with patch.dict(os.environ, {"COPILOT_PKG_CACHE_HOME": home, "COPILOT_CACHE_HOME": home,
                                    "COPILOT_HOME": home, "COPILOT_CLI_VERSION": "next",
                                    "COPILOT_CLI_DIST_DIR": "relative"}):
            code, text, _ = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        self.assertEqual(text.count("newest / rollback"), 1)
        self.assertIn("Unknown COPILOT_CLI_VERSION", text)
        self.assertIn("Relative Copilot distribution override", text)

    def test_symlinked_root_is_unknown_and_manifest_is_not_opened(self):
        path = self.package("1.0.1")
        (self.root / ".copilot").rename(self.root / "actual")
        (self.root / ".copilot").symlink_to(self.root / "actual", target_is_directory=True)
        with patch.object(AGENTS, "read_manifest", side_effect=AssertionError("link followed")):
            code, text, _ = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("Symlink skipped", text)
        self.assertNotIn("Older recognised package.", text)
        self.assertTrue(path.exists())

    def test_malformed_manifest_and_missing_entrypoint_are_unknown(self):
        malformed = self.package("1.0.1")
        missing = self.package("1.0.2")
        (malformed / "package.json").write_text("[")
        (missing / "index.js").unlink()
        code, text, _ = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("Invalid package manifest", text)
        self.assertIn("Missing package entry point", text)
        self.assertNotIn("Older recognised package.", text)

    def test_inspection_stays_separate_from_package_planning(self):
        with patch.object(AGENTS, "package_inventory", side_effect=AssertionError("packages read")), \
                patch.object(AGENTS, "report_agents") as report:
            code, _, _ = self.invoke("--inspect", "--agent", "claude")
        self.assertEqual(code, 0)
        report.assert_called_once()
        for args in (["--inspect", "--dry-run"], ["--inspect", "--keep-version", "1.0.1"],
                     ["--dry-run", "--agent", "codex"], ["--dry-run", "--keep-version", "../other"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                AGENTS.main(args)
            self.assertEqual(result.exception.code, 2)

    def test_apply_and_cancel_remove_only_older_fixture_packages(self):
        oldest = self.package("1.0.1")
        kept = [self.package(version) for version in ("1.0.2", "1.0.3")]
        conversation = self.root / ".copilot/session-state/keep.txt"
        conversation.parent.mkdir()
        conversation.write_text("keep chat")
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=False):
            code, _, error = self.invoke("--only", "copilot-packages")
        self.assertEqual((code, error), (0, ""))
        self.assertTrue(oldest.exists())
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=True):
            code, text, error = self.invoke("--only", "copilot-packages")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("Older package removed", text)
        self.assertFalse(oldest.exists())
        self.assertTrue(all(path.is_dir() for path in kept))
        self.assertEqual(conversation.read_text(), "keep chat")

    def test_package_runs_are_recorded_only_when_confirmed_or_nothing_is_older(self):
        log = self.root / ".local/state/dotfiles/runs.jsonl"

        def outcomes():
            return [json.loads(line)["outcome"] for line in log.read_text().splitlines()] if log.exists() else []

        for version in ("1.0.1", "1.0.2", "1.0.3"):
            self.package(version)
        for args, confirm in ((("--dry-run",), True), (("--only", "copilot-packages"), False)):
            with patch.object(AGENTS, "require_offline"), \
                    patch.object(AGENTS, "confirm_cleanup", return_value=confirm):
                self.assertEqual(self.invoke(*args)[0], 0)
            self.assertEqual(outcomes(), [])
        # Keeping an older version with --keep-version still counts as a run.
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=True):
            self.assertEqual(self.invoke("--only", "copilot-packages", "--keep-version", "1.0.1")[0], 0)
        self.assertEqual(outcomes(), ["empty"])
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=True):
            self.assertEqual(self.invoke("--only", "copilot-packages")[0], 0)
        self.assertEqual(outcomes(), ["empty", "completed"])

    def test_changed_plan_or_new_user_after_confirmation_prevents_deletion(self):
        oldest = self.package("1.0.1")
        for version in ("1.0.2", "1.0.3"):
            self.package(version)
        def confirm():
            (oldest / "new-file").write_text("update")
            return True
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", side_effect=confirm):
            code, _, error = self.invoke("--only", "copilot-packages")
        self.assertEqual(code, 1)
        self.assertIn("changed after preview", error)
        self.assertTrue(oldest.exists())
        with patch.object(AGENTS, "require_offline", side_effect=[
                None, OSError("package files are open")]), \
                patch.object(AGENTS, "confirm_cleanup", return_value=True):
            code, _, error = self.invoke("--only", "copilot-packages")
        self.assertEqual(code, 1)
        self.assertIn("files are open", error)
        self.assertTrue(oldest.exists())

    def test_open_files_and_failed_process_queries_fail_closed(self):
        self.package("1.0.1")
        for results, message in (
            ([subprocess.CompletedProcess([], 0, "42 1 Mon Nov 9 09:00:00 2026 /usr/bin/python3\n", ""),
              subprocess.CompletedProcess([], 0, "p777\n", "")], "package files are open"),
            ([subprocess.CompletedProcess([], 0, "42 1 Mon Nov 9 09:00:00 2026 /usr/bin/python3\n", ""),
              subprocess.CompletedProcess([], 1, "p777\n", "")], "package files are open"),
            ([subprocess.CompletedProcess([], 0, "42 1 Mon Nov 9 09:00:00 2026 /usr/bin/python3\n", ""),
              subprocess.CompletedProcess([], 1, "", "permission denied")], "verify open"),
            ([subprocess.CompletedProcess([], 0, "", "")], "empty ps output"),
            ([subprocess.CompletedProcess([], 0, "invalid", "")], "unrecognised ps output"),
            ([subprocess.CompletedProcess([], 1, "", "permission denied")], "permission denied"),
        ):
            with self.subTest(message=message), \
                    patch.object(AGENTS.subprocess, "run", side_effect=results):
                with self.assertRaisesRegex(OSError, message):
                    AGENTS.require_offline()
        with patch.object(AGENTS.subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, "42 1 Mon Nov 9 09:00:00 2026 /usr/bin/python3\n", ""),
                subprocess.CompletedProcess([], 1, "", "")]):
            AGENTS.require_offline()

    def test_confirmation_reads_one_answer_from_stdin(self):
        for answer, expected in (("y", True), ("n", False), ("", False)):
            with self.subTest(answer=answer), piped_stdin(answer) as stdin, \
                    patch.object(AGENTS.sys, "stdin", stdin), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(AGENTS.confirm_cleanup("Remove?"), expected)
            self.assertIn("Remove? [y/N]", stdout.getvalue())
    def test_apply_preserves_pins_and_markers_but_removes_unprotected_version(self):
        packages = {version: self.package(version) for version in
                    ("1.0.1", "1.0.2", "1.0.3", "1.0.4", "1.0.5")}
        (packages["1.0.2"] / ".hold").touch()
        with patch.object(AGENTS, "require_offline"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=True):
            code, _, error = self.invoke("--only", "copilot-packages", "--keep-version", "1.0.1")
        self.assertEqual((code, error), (0, ""))
        self.assertFalse(packages["1.0.3"].exists())
        self.assertTrue(all(packages[v].is_dir() for v in ("1.0.1", "1.0.2", "1.0.4", "1.0.5")))

    def test_replaced_entry_during_removal_does_not_follow_external_link(self):
        package = self.package("1.0.1")
        outside = self.root / "source.txt"
        outside.write_text("keep source")
        plan = AGENTS.removal_plan(package)
        (package / "index.js").unlink()
        (package / "index.js").symlink_to(outside)
        with self.assertRaisesRegex(OSError, "changed after preview"):
            AGENTS.remove_package(plan)
        self.assertEqual(outside.read_text(), "keep source")
        self.assertTrue(package.exists())


NODE = shutil.which("node")


class StorageInspectionTests(unittest.TestCase):
    """Metadata-only --inspect reports over isolated agent homes."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def run_agents(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        home = self.root
        overrides = {name: str(home / agent) for name, agent in (
            ("COPILOT_HOME", "copilot"), ("CLAUDE_CONFIG_DIR", "claude"), ("CODEX_HOME", "codex"))}
        with patch.object(Path, "home", return_value=home), patch.dict(os.environ, overrides), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = AGENTS.main(["--inspect", *args])
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertEqual(stderr.getvalue(), "")
        return stdout.getvalue()

    def test_inspects_copilot_clean_home_as_well(self):
        (self.root / "copilot/session-state").mkdir(parents=True)
        clean = self.root / ".local/share/dotfiles/copilot-clean"
        (clean / "logs").mkdir(parents=True)
        (clean / "logs/process.log").write_bytes(b"x" * 9000)
        text = self.run_agents("--agent", "copilot")
        self.assertEqual(text.count("─ Copilot"), 2)
        self.assertIn(str(clean), text)
        self.assertRegex(text, r"Logs\s+logs")

    def test_inspects_overrides_and_nested_allocations_without_reading_contents(self):
        home = self.root / "copilot"
        nested = home / "session-state/id/artifacts"
        nested.mkdir(parents=True)
        payload = nested / "private.txt"
        payload.write_bytes(b"private conversation" * 1000)
        package = home / "pkg/old-version"
        package.mkdir(parents=True)
        (package / "binary").write_bytes(b"x" * 9000)
        for name in ("data.db", "data.db-wal"):
            (home / name).write_bytes(b"not even a database")
        (home / "session-state/link").symlink_to(self.root)
        with patch.object(Path, "open", side_effect=AssertionError("file content read")), \
                patch.object(subprocess, "run", side_effect=AssertionError("provider invoked")):
            text = self.run_agents("--agent", "copilot")
        expected = STORAGE.human_size(payload.stat().st_blocks * 512)
        self.assertRegex(text, rf"{re.escape(expected)}\s+Conversation artifacts\s+session-state")
        db_size = sum((home / name).stat().st_blocks * 512 for name in ("data.db", "data.db-wal"))
        self.assertRegex(text, rf"{re.escape(STORAGE.human_size(db_size))}\s+Shared databases\s+2 files")
        self.assertIn("Installed packages", text)
        self.assertIn(str(home.resolve()), text)
        self.assertNotIn("private conversation", text)
        self.assertNotIn("─ Claude", text)
        self.assertNotIn("─ Codex", text)
        self.assertIn("not reclaim estimates", text)

    def test_counts_compressed_archives_and_preserves_unscanned_data(self):
        archived = self.root / "codex/archived_sessions"
        archived.mkdir(parents=True)
        rollout = archived / "rollout.jsonl.zst"
        rollout.write_bytes(b"compressed transcript")
        worktree = self.root / "codex/worktrees/source.txt"
        worktree.parent.mkdir()
        worktree.write_text("source")
        projects = self.root / "claude/projects/project"
        projects.mkdir(parents=True)
        (projects / "memory").mkdir()
        memory = projects / "memory/note.md"
        memory.write_text("remember")
        for folder in ("uploads", "shell-snapshots", "image-cache"):
            directory = self.root / "claude" / folder
            directory.mkdir()
            (directory / "artifact").write_bytes(b"keep this")
        before = {p: p.read_bytes() for p in (rollout, worktree, memory)}
        text = self.run_agents("--verbose")
        self.assertRegex(text, rf"{re.escape(STORAGE.human_size(rollout.stat().st_blocks * 512))}"
                              r"\s+Archived rollouts\s+archived_sessions")
        self.assertIn("projects/ includes auto memory", text)
        for folder, label in (("uploads", "Uploaded attachments"), ("shell-snapshots", "Shell snapshots"),
                              ("image-cache", "Legacy image cache")):
            size = STORAGE.human_size((self.root / "claude" / folder / "artifact").stat().st_blocks * 512)
            self.assertRegex(text, rf"{re.escape(size)}\s+{label}")
        self.assertNotIn("worktrees/source.txt", text)
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_reports_symlinked_homes_ancestors_and_categories_as_unknown(self):
        actual = self.root / "actual"
        (actual / "session-state").mkdir(parents=True)
        (actual / "session-state/private").write_text("secret")
        (self.root / "copilot").symlink_to(actual, target_is_directory=True)
        claude = self.root / "claude"
        claude.mkdir()
        (claude / "projects").symlink_to(actual, target_is_directory=True)
        with patch.object(STORAGE, "scan_sizes", side_effect=AssertionError("symlink scanned")):
            text = self.run_agents("--verbose")
        self.assertIn("Storage", text)
        self.assertRegex(text, r"Unknown\s+Transcripts \+ memory")
        self.assertIn("Symlink skipped", text)
        with self.assertRaisesRegex(OSError, "Symlink skipped"):
            STORAGE.storage_info(self.root.resolve() / "copilot/session-state")

    def test_marks_partial_scan_unknown_and_keeps_other_categories(self):
        root = self.root.resolve()
        sessions = root / "copilot/session-state"
        packages = root / "copilot/pkg"
        sessions.mkdir(parents=True)
        packages.mkdir()
        original = STORAGE.scan_sizes

        def partial(path, *args, **kwargs):
            if path == sessions:
                kwargs["warnings"][path / "denied"] = PermissionError("fixture denied")
                return {Path("."): 1234}
            return original(path, *args, **kwargs)

        with patch.object(STORAGE, "scan_sizes", side_effect=partial):
            text = self.run_agents("--agent", "copilot", "--verbose")
        self.assertRegex(text, r"Unknown\s+Conversation artifacts")
        self.assertRegex(text, r"0 B\s+Installed packages")
        self.assertIn("fixture denied", text)
        self.assertIn("Incomplete report", text)
        self.assertNotIn("1.2 KiB", text)

    def test_help_is_side_effect_free_and_rejects_cleanup_flags(self):
        with patch.object(AGENTS, "report_agents", side_effect=AssertionError("storage inspected")), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                AGENTS.main(["--help"])
        self.assertEqual(result.exception.code, 0)
        for options in ([], ["--inspect", "--agent", "opencode"], ["--inspect", "--dry-run"],
                        ["--only", "copilot"], ["--older-than", "30d"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                AGENTS.main(options)
            self.assertEqual(result.exception.code, 2)


class ChatCleanupTests(unittest.TestCase):
    OLD = "2026-01-01T00:00:00.000Z"

    def setUp(self):
        self.root = Path.cwd() / f".test-agent-chats-{uuid.uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        environment = patch.dict(os.environ, {"HOME": str(self.root)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        self.state = self.root / ".copilot/session-state"
        self.state.mkdir(parents=True)

    def chat(self, number, client="github/cli", last="github/cli", updated=OLD, extra="", files=(), events=b"{}\n",
             cwd=None, state=None):
        session = f"00000000-0000-4000-8000-{number:012d}"
        folder = (state or self.state) / session
        folder.mkdir()
        lines = ([f"cwd: {cwd or f'/work/{number}'}"] if cwd != "" else []) + [
            f"updated_at: {updated}", f"client_name: {client}"]
        if last:
            lines.append(f"last_client_name: {last}")
        (folder / "workspace.yaml").write_text("\n".join(lines) + "\n" + extra)
        (folder / "events.jsonl").write_bytes(events)
        os.utime(folder / "events.jsonl", (1767225600, 1767225600))
        for name in files:
            (folder / name).write_text("")
        return session

    def work_mac(self):
        """Switch this fixture to a work Mac with a clean home; returns the clean home's session-state."""
        profile = self.root / ".config/dotfiles/profile"
        profile.parent.mkdir(parents=True, exist_ok=True)
        profile.write_text("work\n")
        clean = self.root / ".local/share/dotfiles/copilot-clean/session-state"
        clean.mkdir(parents=True)
        return clean

    def record(self, number, session, home=None):
        """A terminal restoration record; without a home it predates homes, as older records do."""
        directory = self.root / ".local/state/agent-sessions"
        directory.mkdir(parents=True, exist_ok=True)
        lines = ["/project", "copilot", "", "4242", "START", session, "copilot"] + (["", str(home)] if home else [])
        (directory / f"00000000-0000-4000-9000-{number:012d}").write_text("\n".join(lines) + "\n")

    def plan(self, include=()):
        warnings = []
        selected, kept = AGENTS.chat_cleanup.copilot_plan(1770000000, set(include), warnings)
        self.assertEqual(warnings, [])
        return {c.session for c in selected}, {c.session: c.reasons for c in kept}

    def invoke(self, *args, confirm=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                patch.object(AGENTS, "prevent_cloud_downloads"), \
                patch.object(AGENTS, "confirm_cleanup", return_value=confirm), \
                patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            code = AGENTS.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_plan_selects_only_old_inactive_cli_chats(self):
        eligible = self.chat(1)
        legacy = self.chat(2, last="")
        self.chat(3, updated="2099-01-01T00:00:00.000Z")
        recent_journal = self.chat(4)
        os.utime(self.state / recent_journal / "events.jsonl", None)
        editor = self.chat(5, last="vscode")
        autopilot = self.chat(6, client="github/autopilot", last="")
        vscode_files = self.chat(7, files=("vscode.metadata.json",))
        locked = self.chat(8, files=("inuse.123.lock",))
        held = self.chat(9, files=(".hold",))
        selected, kept = self.plan()
        self.assertEqual(selected, {eligible, legacy})
        self.assertEqual(set(kept), {editor, autopilot, vscode_files, locked, held})
        self.assertTrue(all(reason.startswith("not CLI-only") for reason in kept[editor] + kept[autopilot]))
        self.assertEqual(kept[locked], ("in use (lock present)",))

    def test_kept_table_explains_chats_counted_under_several_reasons(self):
        self.chat(1, last="vscode")
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d")
        self.assertEqual(code, 0)
        self.assertNotIn("counted under each", stdout)
        self.chat(2, last="vscode", files=("inuse.1.lock",))
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d")
        self.assertRegex(stdout, r"\n +2  not CLI-only\n +1  in use \(lock present\)\n")
        self.assertIn("A chat kept for several reasons is counted under each.", stdout)

    def test_named_and_scheduled_chats_need_include_session_but_locks_do_not_lift(self):
        named = self.chat(1, extra="user_named: true\n")
        # The marker straddles the reader's 1 MiB chunk boundary.
        marker = b'{"type":"session.schedule_created"}\n'
        scheduled = self.chat(2, events=b"x" * ((1 << 20) - 10) + marker)
        locked_named = self.chat(3, extra="user_named: true\n", files=("inuse.1.lock",))
        _, kept = self.plan()
        self.assertEqual(kept[named], ("named",))
        self.assertEqual(kept[scheduled], ("schedule events",))
        selected, kept = self.plan({named, scheduled, locked_named})
        self.assertEqual(selected, {named, scheduled})
        self.assertEqual(kept[locked_named], ("in use (lock present)",))

    def test_app_registered_chats_are_kept(self):
        import sqlite3
        registered = self.chat(1)
        db = sqlite3.connect(self.root / ".copilot/data.db")
        db.execute("create table sessions (id text)")
        db.execute("insert into sessions values (?)", (registered,))
        db.commit()
        db.close()
        _, kept = self.plan()
        self.assertEqual(kept[registered], ("registered in the Copilot app",))

    def test_dry_run_previews_without_runtime_or_changes(self):
        session = self.chat(1)
        before = sorted(p.name for p in self.state.iterdir())
        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=AssertionError("runtime called")):
            code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d")
        self.assertEqual(code, 0)
        self.assertIn("Selected: 1; kept: 0.", stdout)
        self.assertIn("/work/1", stdout)
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), before)
        self.assertTrue((self.state / session).is_dir())

    def test_project_limits_selected_and_kept_chats_to_that_folder(self):
        own, nested = self.chat(1), self.chat(2, cwd="/work/1/app")
        self.chat(3, cwd="/work/10")
        self.chat(4, cwd="/work/2")
        self.chat(5, cwd="/work/1", last="vscode")
        self.chat(6, cwd="/work/2", last="vscode")
        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=AssertionError("runtime called")):
            code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                          "--project", "/work/1", "--verbose")
        self.assertEqual(code, 0)
        self.assertIn("project: /work/1 and below", stdout)
        self.assertIn("Selected: 2; kept: 1.", stdout)
        self.assertIn(own, stdout)
        self.assertIn(nested, stdout)
        self.assertNotIn("/work/10", stdout)
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                      "--project", "/work/1", "--exact", "--verbose")
        self.assertEqual(code, 0)
        self.assertIn("Selected: 1; kept: 1.", stdout)
        self.assertIn(own, stdout)
        self.assertNotIn(nested, stdout)
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                      "--exclude-project", "/work/1", "--verbose")
        self.assertEqual(code, 0)
        self.assertIn("excluding: /work/1 and below", stdout)
        self.assertIn("Selected: 2; kept: 1.", stdout)
        self.assertNotIn(own, stdout)
        self.assertNotIn(nested, stdout)
        self.assertIn("/work/10", stdout)

    def test_chats_newer_than_the_cutoff_are_counted_within_the_filters(self):
        recent = "2099-01-01T00:00:00.000Z"
        self.chat(1, updated=recent)
        self.chat(2, cwd="/work/1/app", updated=recent, client="vscode")
        self.chat(3, cwd="/work/2", updated=recent)
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                      "--project", "/work/1")
        self.assertEqual(code, 0)
        self.assertIn("No older chats qualify. 2 matching chat(s) are newer than the cutoff.", stdout)
        self.assertIn("Selected: 0; kept: 0; newer than the cutoff: 2.", stdout)
        Chat = AGENTS.chat_cleanup.codex_chats.__globals__["Chat"]
        chats = [Chat("codex", name, "/p", name, 4070908800.0, "fixture", flags)
                 for name, flags in (("new", ""), ("archived", "archived"))]
        with patch.object(AGENTS.chat_cleanup, "codex_chats", return_value=chats):
            code, stdout, _ = self.invoke("--dry-run", "--only", "codex-chats", "--older-than", "1d")
        self.assertEqual(code, 0)
        self.assertIn("Selected: 0; kept: 0; newer than the cutoff: 1.", stdout)

    def test_work_mac_plans_and_deletes_each_home_through_its_own_runtime(self):
        clean = self.work_mac()
        label = AGENTS.chat_cleanup.copilot_homes.label
        work_old, clean_old = self.chat(1), self.chat(2, state=clean)
        self.chat(3, state=clean, updated="2099-01-01T00:00:00.000Z")
        clean_busy = self.chat(4, state=clean, files=("inuse.1.lock",))
        shared, legacy = self.chat(5), self.chat(6)
        self.chat(5, state=clean)
        self.chat(6, state=clean)
        # A record for the same ID protects only the chat in the record's home; an older record means ~/.copilot.
        self.record(1, shared, home=clean.parent)
        self.record(2, legacy)
        warnings = []
        selected, kept = AGENTS.chat_cleanup.copilot_plan(1770000000, set(), warnings)
        self.assertEqual(warnings, [])
        self.assertEqual({(label(c.home), c.session) for c in selected},
                         {("work", work_old), ("work", shared), ("clean", clean_old), ("clean", legacy)})
        self.assertEqual({(label(c.home), c.session): c.reasons for c in kept},
                         {("clean", clean_busy): ("in use (lock present)",),
                          ("clean", shared): ("terminal restoration record",),
                          ("work", legacy): ("terminal restoration record",)})
        code, stdout, _ = self.invoke("--chats", "--agent", "copilot", "--older-than", "1d", "--verbose")
        self.assertEqual(code, 0, stdout)
        self.assertIn("By home: work 3 matching of 3, clean 4 matching of 5.", stdout)
        self.assertEqual(stdout.count("Home: clean"), 4)
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d")
        self.assertEqual(code, 0, stdout)
        self.assertRegex(stdout, r"Activity +Home +Project")
        self.assertIn("By home: work 2 selected, 1 kept, clean 2 selected, 2 kept.", stdout)
        calls = []

        def rpc(runtime, action, ids, home):
            calls.append((action, label(home), tuple(sorted(ids))))
            if action == "delete":
                for session in ids:
                    shutil.rmtree(home / "session-state" / session)
            return {"inUse": [], "freedBytes": {}}

        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=rpc), \
                patch.object(AGENTS, "newest_runtime", return_value=self.root):
            code, stdout, _ = self.invoke("--only", "copilot-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 0, stdout)
        work_ids, clean_ids = tuple(sorted((work_old, shared))), tuple(sorted((clean_old, legacy)))
        self.assertEqual(sorted(calls), [("check", "clean", clean_ids), ("check", "work", work_ids),
                                         ("delete", "clean", clean_ids), ("delete", "work", work_ids)])
        self.assertTrue((clean / shared).is_dir() and (self.state / legacy).is_dir())
        self.assertFalse((self.state / shared).exists() or (clean / legacy).exists())
        copies = {trash.name.rsplit(" ", 2)[0]: sorted(child.name for child in trash.iterdir())
                  for trash in (self.root / ".Trash").iterdir()}
        self.assertEqual(copies, {"clean-agents copilot": list(work_ids),
                                  "clean-agents copilot-clean": list(clean_ids)})
        self.assertIn("back to ~/.local/share/dotfiles/copilot-clean/session-state.", stdout)
        self.assertIn("back to ~/.copilot/session-state.", stdout)

    def test_later_home_is_rechecked_before_its_chats_are_deleted(self):
        clean = self.work_mac()
        work_old, clean_old = self.chat(1), self.chat(2, state=clean)
        calls = []

        def rpc(runtime, action, ids, home):
            calls.append((action, AGENTS.chat_cleanup.copilot_homes.label(home)))
            if action == "delete":
                for session in ids:
                    shutil.rmtree(home / "session-state" / session)
                # While the work home is cleaned up, the clean home's chat gains a terminal record.
                self.record(1, clean_old, home=clean.parent)
            return {"inUse": [], "freedBytes": {}}

        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=rpc), \
                patch.object(AGENTS, "newest_runtime", return_value=self.root):
            code, stdout, _ = self.invoke("--only", "copilot-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 1, stdout)
        self.assertEqual(calls, [("check", "work"), ("check", "clean"), ("delete", "work")])
        self.assertFalse((self.state / work_old).exists())
        self.assertTrue((clean / clean_old).is_dir())
        self.assertIn("clean home chats changed or could not be rechecked", stdout)

    def test_include_session_refuses_an_id_found_in_both_homes(self):
        clean = self.work_mac()
        named = self.chat(1, extra="user_named: true\n")
        self.chat(1, state=clean, extra="user_named: true\n")
        code, stdout, stderr = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                           "--include-session", named)
        self.assertEqual(code, 1, stdout)
        self.assertIn("more than one Copilot home", stderr)
        self.assertNotIn("ID: ", stdout)
        code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d", "--verbose")
        self.assertEqual(code, 0, stdout)
        self.assertIn(f"clean  {named}", stdout)

    def test_personal_profile_and_exported_home_keep_one_home(self):
        clean = self.work_mac()
        work_old = self.chat(1)
        self.chat(2, state=clean)
        exported = self.root / "exported/session-state"
        exported.mkdir(parents=True)
        other = self.chat(3, state=exported)
        for profile, env, expected in (("personal", {}, work_old),
                                       ("work", {"COPILOT_HOME": str(exported.parent)}, other)):
            (self.root / ".config/dotfiles/profile").write_text(profile + "\n")
            for args in (("--dry-run", "--only", "copilot-chats", "--older-than", "1d", "--verbose"),
                         ("--chats", "--agent", "copilot", "--older-than", "1d", "--verbose")):
                with self.subTest(profile=profile, args=args), patch.dict(os.environ, env):
                    code, stdout, _ = self.invoke(*args)
                    self.assertEqual(code, 0, stdout)
                    self.assertEqual(re.findall(r"00000000-0000-4000-8000-\d+", stdout), [expected])
                    self.assertNotIn("By home", stdout)
                    self.assertNotIn("Home", stdout)

    def test_context_selects_chats_by_start_folder_for_every_agent(self):
        import sqlite3
        clean = self.work_mac()
        work_repo, personal_repo = self.root / "repos/work", self.root / "repos/mine"
        for repo in (work_repo, personal_repo):
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(work_repo), "config", "dotfiles.context", "work"], check=True)
        (self.root / ".config/dotfiles/folder-contexts").write_text("work /gone/work\n")
        in_work_repo = self.chat(1, cwd=str(work_repo))
        clean_work = self.chat(2, state=clean, cwd=str(work_repo))
        personal = self.chat(3, state=clean, cwd=str(personal_repo))
        gone_work = self.chat(4, cwd="/gone/work/app")
        # A deleted folder no rule covers, and a chat without a folder, match neither context.
        self.chat(5, cwd="/gone/other")
        self.chat(6, cwd="")

        def selected(*args):
            code, stdout, _ = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                          "--verbose", *args)
            self.assertEqual(code, 0, stdout)
            return set(re.findall(r"ID: (\S+)", stdout)), stdout

        found, stdout = selected("--context", "work")
        self.assertEqual(found, {in_work_repo, clean_work, gone_work})
        self.assertIn("context: work folders", stdout)
        self.assertEqual(selected("--context", "personal")[0], {personal})
        self.assertEqual(selected("--context", "work", "--project", "/gone")[0], {gone_work})
        project = self.root / ".claude/projects/p"
        project.mkdir(parents=True)
        (project / "sessions-index.json").write_text(json.dumps({"entries": [
            {"sessionId": "claude-work", "modified": self.OLD, "projectPath": str(work_repo),
             "summary": "Claude work"},
            {"sessionId": "claude-other", "modified": self.OLD, "projectPath": "/gone/other",
             "summary": "Claude other"}]}))
        (self.root / ".codex").mkdir()
        with contextlib.closing(sqlite3.connect(self.root / ".codex/state_5.sqlite")) as db, db:
            db.execute("CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, archived INTEGER)")
            db.executemany("INSERT INTO threads VALUES (?,?,?,?,0)",
                           [("codex-work", "/gone/work", "Codex work", 1767225600),
                            ("codex-personal", str(personal_repo), "Codex personal", 1767225600)])
        code, stdout, _ = self.invoke("--chats", "--older-than", "1d", "--context", "work", "--verbose")
        self.assertEqual(code, 0, stdout)
        for title in ("Claude work", "Codex work"):
            self.assertIn(title, stdout)
        for title in ("Claude other", "Codex personal"):
            self.assertNotIn(title, stdout)
        self.assertIn("clean-agents --chats --older-than 1d --context work --verbose",
                      self.invoke("--chats", "--older-than", "1d", "--context", "work")[1])

    def test_missing_folder_selects_deleted_and_unrecorded_start_folders(self):
        here = self.root / "repos/here"
        subprocess.run(["git", "init", "-q", str(here)], check=True)
        (self.root / ".config/dotfiles/folder-contexts").parent.mkdir(parents=True, exist_ok=True)
        (self.root / ".config/dotfiles/folder-contexts").write_text("work /gone/work\n")
        self.chat(1, cwd=str(here))
        gone = {self.chat(2, cwd="/gone/other"), self.chat(3, cwd="/gone/other")}
        unrecorded = self.chat(4, cwd="")
        gone_work = self.chat(5, cwd="/gone/work/app")
        self.chat(6, cwd="relative")

        def selected(*args):
            code, stdout, stderr = self.invoke("--dry-run", "--only", "copilot-chats", "--older-than", "1d",
                                               "--verbose", *args)
            return code, set(re.findall(r"ID: (\S+)", stdout)), stdout + stderr

        code, found, stdout = selected("--missing-folder")
        self.assertEqual((code, found), (0, gone | {unrecorded, gone_work}), stdout)
        self.assertIn("missing start folders", stdout)
        self.assertEqual(selected("--missing-folder", "--context", "work")[1], {gone_work})
        real_stat = os.stat

        def denied(path, *args, **kwargs):
            if str(path) in ("/gone/other", "/gone/work/app"):
                raise PermissionError(1, "Operation not permitted", path)
            return real_stat(path, *args, **kwargs)

        # A folder that cannot be checked is never taken for a deleted one.
        with patch("os.stat", side_effect=denied):
            code, found, output = selected("--missing-folder")
        self.assertEqual((code, found), (1, set()))
        self.assertIn("Folder status unavailable", output)
        # --context too: an unreadable folder must not fall back to the rule for deleted folders.
        with patch("os.stat", side_effect=denied):
            code, found, output = selected("--context", "work")
        self.assertEqual((code, found), (1, set()))
        self.assertIn("folder status unavailable", output)

        code, stdout, _ = self.invoke("--chats", "--older-than", "1d", "--folders")
        self.assertEqual(code, 0, stdout)
        rows = [line.split() for line in stdout.splitlines()
                if re.match(r"\s+\d+\s+\d\d\.\d\d\.\d{4}\s", line)]
        self.assertEqual([" ".join(row[4:]) if row[3] != "missing," else " ".join(row[5:]) for row in rows],
                         ["/gone/other", "/gone/work/app", "relative (relative)",
                          str(here).replace(str(self.root), "~"), "(not recorded)"])
        self.assertEqual([row[0] for row in rows], ["2", "1", "1", "1", "1"])
        self.assertEqual([row[3] for row in rows], ["missing", "missing,", "unclassified", "personal", "missing"])
        self.assertIn("missing, work", stdout)
        self.assertIn("Start folders: 5.", stdout)
        self.assertNotIn("ID: ", stdout)
        self.assertIn("clean-agents --chats --missing-folder --verbose",
                      self.invoke("--chats", "--missing-folder")[1])

    def test_incomplete_inspection_changes_nothing(self):
        self.chat(1)
        broken = self.state / "00000000-0000-4000-8000-000000000099"
        (broken / "workspace.yaml").mkdir(parents=True)
        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=AssertionError("runtime called")):
            code, stdout, _ = self.invoke("--only", "copilot-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 1)
        self.assertIn("Nothing changed", stdout)

    def test_apply_deletes_through_runtime_and_drops_copies_only_of_untouched_chats(self):
        deleted, busy, raced, silent = self.chat(1), self.chat(2), self.chat(3), self.chat(4)
        calls = []

        def rpc(runtime, action, ids, home):
            calls.append((action, list(ids)))
            if action == "check":
                return {"inUse": [busy], "freedBytes": {}}
            shutil.rmtree(self.state / deleted)
            # A chat Copilot leaves alone may still have lost files when the deletion failed partway.
            (self.state / silent / "workspace.yaml").unlink()
            return {"inUse": [raced], "freedBytes": {deleted: 10}}

        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=rpc), \
                patch.object(AGENTS, "newest_runtime", return_value=self.root):
            code, stdout, _ = self.invoke("--only", "copilot-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 1)
        self.assertEqual(calls[1], ("delete", [deleted, raced, silent]))
        self.assertFalse((self.state / deleted).exists())
        self.assertTrue((self.state / busy).is_dir() and (self.state / raced).is_dir())
        trash = next((self.root / ".Trash").iterdir())
        self.assertEqual(sorted(p.name for p in trash.iterdir()), [deleted, silent])
        self.assertTrue((trash / deleted / "workspace.yaml").is_file())
        self.assertTrue((trash / silent / "workspace.yaml").is_file())
        self.assertIn(f"{raced}: in use", stdout)
        self.assertIn(f"{silent}: not deleted by Copilot; its copy stays in the Trash", stdout)

    def test_trash_copies_made_in_the_same_second_get_separate_folders(self):
        first, second = self.chat(1), self.chat(2)
        moment = AGENTS.chat_cleanup.datetime(2026, 12, 14, 17, 22, 12)
        with patch.object(AGENTS.chat_cleanup, "datetime") as clock:
            clock.now.return_value = moment
            targets = [AGENTS.chat_cleanup.copy_to_trash(self.root / ".copilot", [session])
                       for session in (first, second, first)]
        self.assertEqual([target.name for target in targets],
                         ["clean-agents copilot 2026-12-14 17.22.12", "clean-agents copilot 2026-12-14 17.22.12 2",
                          "clean-agents copilot 2026-12-14 17.22.12 3"])
        self.assertEqual([[child.name for child in target.iterdir()] for target in targets],
                         [[first], [second], [first]])

    def test_cancel_or_changed_plan_deletes_nothing(self):
        session = self.chat(1)
        rpc = patch.object(AGENTS.chat_cleanup, "copilot_rpc",
                           side_effect=lambda runtime, action, ids, home: {"inUse": [], "freedBytes": {}}
                           if action == "check" else self.fail("deleted"))
        with rpc, patch.object(AGENTS, "newest_runtime", return_value=self.root):
            self.assertEqual(self.invoke("--only", "copilot-chats", "--older-than", "1d")[0], 0)
            original = AGENTS.confirm_cleanup

            def confirm_then_touch(prompt):
                os.utime(self.state / session / "events.jsonl", (1767225700, 1767225700))
                return True
            with patch.object(AGENTS, "confirm_cleanup", side_effect=confirm_then_touch):
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                        patch.object(AGENTS, "prevent_cloud_downloads"):
                    code = AGENTS.main(["--only", "copilot-chats", "--older-than", "1d"])
            self.assertIs(AGENTS.confirm_cleanup, original)
        self.assertEqual(code, 1)
        self.assertIn("changed after preview", stderr.getvalue())
        self.assertTrue((self.state / session).is_dir())
        self.assertFalse((self.root / ".Trash").exists())

    def test_confirmed_chat_cleanup_is_recorded_also_when_filtered(self):
        log = self.root / ".local/state/dotfiles/runs.jsonl"

        def outcomes():
            return [json.loads(line)["outcome"] for line in log.read_text().splitlines()] if log.exists() else []

        def rpc(runtime, action, ids, home):
            if action == "delete":
                for session in ids:
                    shutil.rmtree(self.state / session)
            return {"inUse": [], "freedBytes": {}}

        self.chat(1, cwd="/work/1")
        command = ("--only", "copilot-chats", "--older-than", "1d")
        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=rpc), \
                patch.object(AGENTS, "newest_runtime", return_value=self.root):
            for args, confirm in (((*command, "--dry-run"), True), (command, False)):
                with self.subTest(args=args, confirm=confirm):
                    self.assertEqual(self.invoke(*args, confirm=confirm)[0], 0)
                    self.assertEqual(outcomes(), [])
            result = self.invoke(*command, "--project", "/work/1", confirm=True)
            self.assertEqual(result[0], 0, result[1] + result[2])
            self.assertEqual(outcomes(), ["completed"])
            self.assertFalse(any(self.state.iterdir()))
            self.assertEqual(self.invoke(*command, "--missing-folder")[0], 0)
            self.assertEqual(outcomes(), ["completed", "empty"])
        [first, *_] = map(json.loads, log.read_text().splitlines())
        self.assertEqual(first["item"], "clean-agents copilot-chats")

    def test_codex_archives_only_idle_unqueued_threads(self):
        Chat = AGENTS.chat_cleanup.codex_chats.__globals__["Chat"]
        chats = [Chat("codex", name, "/p", name, 1000.0, "fixture", flags)
                 for name, flags in (("idle", ""), ("loaded", ""), ("queued", ""), ("unknown", ""), ("wedged", ""),
                                     ("pinned", "pinned"), ("child", "subagent thread; parent active"),
                                     ("orphan", "subagent thread; parent archived"),
                                     ("archived", "archived"))]
        requests = []

        class Server:
            def __init__(self, client):
                requests.append(("open", client))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                requests.append(("close", None))

            def paged(self, method, params=None):
                if method == "thread/loaded/list":
                    return ["loaded"]
                if params["threadId"] == "unknown":
                    raise AGENTS.chat_cleanup.RejectedError("not supported")
                return [{"id": "m"}] if params["threadId"] == "queued" else []

            def request(self, method, params=None):
                requests.append((method, params))
                if params["threadId"] == "wedged":
                    raise RuntimeError("The Codex app server did not answer thread/archive in time.")
                return {}

        with patch.object(AGENTS.chat_cleanup, "codex_chats", return_value=chats), \
                patch.object(AGENTS.chat_cleanup, "AppServer", Server):
            code, stdout, _ = self.invoke("--only", "codex-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 1)
        self.assertEqual(requests, [("open", "clean-agents"), ("thread/archive", {"threadId": "idle"}),
                                    ("thread/archive", {"threadId": "orphan"}),
                                    ("thread/archive", {"threadId": "wedged"}), ("close", None)])
        self.assertIn("subagent of an active thread", stdout)
        self.assertIn("Stopped", stdout)
        self.assertIn("Archived               2 thread(s)", stdout)
        for reason in ("loaded: loaded in Codex", "queued: queued messages", "unknown: queue unknown"):
            self.assertIn(reason, stdout)
        with patch.object(AGENTS.chat_cleanup, "codex_chats", return_value=[chats[0], chats[4]]), \
                patch.object(AGENTS.chat_cleanup, "AppServer", Server):
            code, _, _ = self.invoke("--only", "codex-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 1, "a stopped run must not report success")

    def test_chat_cleanup_arguments_are_validated(self):
        for args, message in ((["--only", "copilot-chats"], "requires --older-than"),
                              (["--only", "codex-chats", "--older-than", "1d", "--include-session", "x"],
                               "--include-session requires"),
                              (["--only", "codex-chats", "--older-than", "1d", "--keep-version", "1.0.105"],
                               "--keep-version applies"),
                              (["--inspect", "--project", "/work"], "--project requires"),
                              (["--inspect", "--context", "work"], "--context requires"),
                              (["--inspect", "--missing-folder"], "--missing-folder requires"),
                              (["--folders"], "--folders requires"),
                              (["--chats", "--folders", "--verbose"], "alternative views"),
                              (["--chats", "--only", "codex-chats"], "use --chats --agent codex"),
                              (["--chats", "--exact"], "--exact requires"),
                              (["--exclude-project", "/work"], "--exclude-project requires")):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as stderr:
                AGENTS.main(args)
            self.assertIn(message, stderr.getvalue())

    def test_failed_delete_call_keeps_every_copy(self):
        gone, kept = self.chat(1), self.chat(2)

        def rpc(runtime, action, ids, home):
            if action == "check":
                return {"inUse": [], "freedBytes": {}}
            shutil.rmtree(self.state / gone)
            raise OSError("Copilot runtime timed out")

        with patch.object(AGENTS.chat_cleanup, "copilot_rpc", side_effect=rpc), \
                patch.object(AGENTS, "newest_runtime", return_value=self.root):
            code, stdout, _ = self.invoke("--only", "copilot-chats", "--older-than", "1d", confirm=True)
        self.assertEqual(code, 1)
        self.assertIn("timed out", stdout)
        trash = next((self.root / ".Trash").iterdir())
        self.assertEqual(sorted(p.name for p in trash.iterdir()), [gone, kept])
        self.assertTrue((self.state / kept).is_dir())

    @unittest.skipUnless(NODE, "node is required")
    def test_session_helper_deletes_only_ids_the_runtime_reports_idle(self):
        # Copilot 1.0.114 renamed forStdio to forSpawnedStdio and moved the connection to `runtime` with a `mode`.
        sdks = {
            "forStdio": ("options.connection", lambda runtime: {
                "path": str(runtime / "index.js"), "home": str(self.root / "clean"), "workingDirectory": tempfile.gettempdir(), "useLoggedInUser": False}),
            "forSpawnedStdio": ("options.runtime", lambda runtime: {
                "path": str(runtime / "index.js"), "home": str(self.root / "clean"), "workingDirectory": tempfile.gettempdir(), "mode": "coding-agent",
                "useLoggedInUser": False}),
        }
        busy, idle = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
        os.environ["PATH"] = os.path.dirname(NODE)
        for factory, (connection, expected) in sdks.items():
            with self.subTest(factory=factory):
                runtime = self.root / factory
                (runtime / "copilot-sdk").mkdir(parents=True)
                log = self.root / f"{factory}.json"
                (runtime / "copilot-sdk/index.js").write_text(f"""
import fs from "node:fs";
const calls = [];
const save = () => fs.writeFileSync({json.dumps(str(log))}, JSON.stringify(calls));
export const RuntimeConnection = {{ {factory}: options => options }};
export class CopilotClient {{
  constructor(options) {{
    const spawned = {connection};
    calls.push(["connect", {{ path: spawned.path, home: process.env.COPILOT_HOME,
      workingDirectory: spawned.workingDirectory ?? options.workingDirectory, mode: options.mode,
      useLoggedInUser: options.github?.useLoggedInUser ?? options.useLoggedInUser }}]);
  }}
  async start() {{}}
  async stop() {{ save(); }}
  rpc = {{ sessions: {{
    checkInUse: async ({{ sessionIds }}) => {{ calls.push(["check", sessionIds]); return {{ inUse: [sessionIds[0]] }}; }},
    bulkDelete: async ({{ sessionIds }}) => {{ calls.push(["delete", sessionIds]);
      return {{ freedBytes: Object.fromEntries(sessionIds.map(id => [id, 1])) }}; }},
  }} }};
}}
""")
                reply = AGENTS.chat_cleanup.copilot_rpc(runtime, "delete", [busy, idle], self.root / "clean")
                self.assertEqual(reply, {"inUse": [busy], "freedBytes": {idle: 1}})
                self.assertEqual(json.loads(log.read_text()), [
                    ["connect", expected(runtime)], ["check", [busy, idle]], ["delete", [idle]]])
                AGENTS.chat_cleanup.copilot_rpc(runtime, "check", [idle], self.root / ".copilot")
                self.assertEqual(json.loads(log.read_text())[-1], ["check", [idle]])
        with self.assertRaisesRegex(OSError, "Invalid request"):
            AGENTS.chat_cleanup.copilot_rpc(runtime, "delete", ["../escape"], self.root / ".copilot")
