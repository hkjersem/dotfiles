"""Read-only filesystem reports, using isolated temporary trees."""

import argparse
import contextlib
import ctypes
import errno
import importlib.util
import io
import json
import os
import re
from pathlib import Path
import subprocess
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref


SCRIPT = Path(__file__).resolve().parents[1] / "files.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("files_command", SCRIPT)
FILES = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = FILES
SPEC.loader.exec_module(FILES)
import file_sizes as NATIVE


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.cache = tempfile.TemporaryDirectory()
        self.addCleanup(self.cache.cleanup)
        environment = patch.dict(os.environ, {
            "XDG_CACHE_HOME": str(Path(self.cache.name).resolve()),
            "COREPACK_HOME": str(self.root / "corepack"), "CARGO_HOME": str(self.root / ".cargo"),
            "MISE_CACHE_DIR": str(self.root / "mise-cache"), "MISE_DATA_DIR": str(self.root / "mise-data"),
        })
        environment.start()
        self.addCleanup(environment.stop)
        (self.root / "a.txt").write_bytes(b"same")
        (self.root / "b.TXT").write_bytes(b"same")
        (self.root / "different.txt").write_bytes(b"else")
        (self.root / ".hidden").write_bytes(b"h")
        (self.root / "zero").touch()
        (self.root / "empty").mkdir()
        (self.root / "sub" / "nested").mkdir(parents=True)
        (self.root / "sub" / "large.bin").write_bytes(b"x" * 2048)
        (self.root / "sub" / "nested" / "small.py").write_bytes(b"py")
        (self.root / "link").symlink_to(self.root / "sub", target_is_directory=True)
        (self.root / "broken").symlink_to(self.root / "missing")

    def run_report(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = FILES.main([*args, str(self.root)])
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertEqual(stderr.getvalue(), "")
        return stdout.getvalue()

    def run_caches(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(Path, "home", return_value=self.root), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = FILES.main(["caches", *args])
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertEqual(stderr.getvalue(), "")
        return stdout.getvalue()

    @contextlib.contextmanager
    def cloud_metadata(self, *paths):
        flagged = set(paths)
        original_stat, original_scan = Path.lstat, os.scandir

        def metadata(path, info):
            fields = {name: getattr(info, name) for name in dir(info) if name.startswith("st_")}
            # SF_DATALESS from macOS sys/stat.h, independent of the command's constant.
            fields["st_flags"] = 0x40000000 if Path(path) in flagged else info.st_flags
            return SimpleNamespace(**fields)

        @contextlib.contextmanager
        def children(path):
            if Path(path) in flagged:
                raise AssertionError("cloud-only folder traversed")
            with original_scan(path) as entries:
                yield iter(SimpleNamespace(
                    name=child.name, path=child.path,
                    stat=lambda *, follow_symlinks, child=child: metadata(
                        child.path, child.stat(follow_symlinks=follow_symlinks)),
                ) for child in entries)

        with patch.object(FILES.os, "scandir", side_effect=children), \
                patch.object(Path, "lstat", lambda path: metadata(path, original_stat(path))):
            yield

    def test_cloud_only_labels_and_local_filter_do_not_hide_downloaded_icloud_files(self):
        folder = self.root / "Library/Mobile Documents/com~apple~CloudDocs"
        folder.mkdir(parents=True)
        remote, local = folder / "remote.txt", folder / "local.txt"
        remote.write_bytes(b"same")
        local.write_bytes(b"same")
        with self.cloud_metadata(remote):
            for command in ("large", "changed"):
                with self.subTest(command=command):
                    text = self.run_report(command, "-r", "--limit", "0")
                    self.assertIn("remote.txt [cloud-only]", text)
                    self.assertIn("local.txt", text)
                    self.assertGreater(text.index("1 cloud-only entry"), text.index("remote.txt [cloud-only]"))
                    self.assertIn("(exclude with --local-only)", text)
                    self.assertNotIn("folders are not traversed", text)
                    verbose = self.run_report(command, "-r", "--verbose", "--limit", "0")
                    self.assertIn("Cloud-only contents are not downloaded", verbose)
                    self.assertIn("cloud-only folders are not traversed", verbose)
                    filtered = self.run_report(command, "-r", "--local-only", "--limit", "0")
                    self.assertNotIn("remote.txt", filtered)
                    self.assertIn("local.txt", filtered)
            text = self.run_report("count", "-r")
            self.assertIn("1 cloud-only entry", text)
            filtered = self.run_report("count", "-r", "--local-only")
            self.assertRegex(filtered, r"Files\s+8\b")
            with patch.object(FILES, "digest", wraps=FILES.digest) as digest:
                text = self.run_report("duplicates", "-r")
            self.assertNotIn(remote, [call.args[0].path for call in digest.call_args_list])
            self.assertIn("local.txt", text)
            self.assertNotIn("Cloud-only files are not hashed", text)
            verbose = self.run_report("duplicates", "-r", "--verbose")
            self.assertIn("Cloud-only files are not hashed", verbose)

    def test_sizes_local_filter_and_cached_cloud_folder_labels(self):
        remote, folder = self.root / "sub/large.bin", self.root / "cloud-folder"
        folder.mkdir()
        with self.cloud_metadata(remote, folder):
            for command in ("count", "empty", "leftovers"):
                text = self.run_report(command, "-r")
                self.assertIn("Incomplete report", text)
                self.assertIn("Cloud-only folder contents were not inspected", text)
                if command == "empty":
                    self.assertNotRegex(text, r"Folder\s+cloud-folder")
            text = self.run_report("sizes", "--logical", "--limit", "0")
            self.assertRegex(text, r"Unknown\s+cloud-folder \[cloud-only\]")
            with patch.object(FILES, "scan_sizes", side_effect=AssertionError("rescan")):
                cached = self.run_report("sizes", "--logical", "--cached", "--limit", "0")
            self.assertIn("cloud-folder [cloud-only]", cached)
            filtered = self.run_report("sizes", "--logical", "--local-only", "--limit", "0")
            self.assertRegex(filtered, r"2 B\s+sub\b")
            self.assertNotIn("cloud-folder", filtered)
            self.assertNotIn("Unknown", filtered)

    def test_local_only_keeps_sparse_files_and_leftover_age_ignores_excluded_cloud_files(self):
        sparse = self.root / "sparse.bin"
        with sparse.open("wb") as file:
            file.truncate(1024 * 1024)
        candidate = self.root / "tmp.Old123"
        candidate.mkdir()
        remote = candidate / "cloud.txt"
        remote.write_text("remote")
        for path in (candidate, sparse):
            os.utime(path, (0, 0))
        with self.cloud_metadata(remote):
            text = self.run_report("large", "--local-only")
            self.assertIn("sparse.bin", text)
            self.assertNotIn("[cloud-only]", text)
            self.assertNotIn("tmp.Old123", self.run_report("leftovers", "--older-than", "7d"))
            filtered = self.run_report("leftovers", "--older-than", "7d", "--local-only")
            self.assertIn("tmp.Old123", filtered)
            self.assertRegex(filtered, r"0 B\s+Folder\s+tmp.Old123")

    def test_cloud_download_policy_failure_is_explicit_and_does_not_scan(self):
        libc = Mock()
        libc.setiopolicy_np.return_value = -1
        with patch.object(FILES.ctypes, "CDLL", return_value=libc), \
                patch.object(FILES.ctypes, "get_errno", return_value=errno.EPERM), \
                patch.object(FILES, "report") as report, \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(FILES.main(["large", str(self.root)]), 1)
        libc.setiopolicy_np.assert_called_once_with(3, 0, 1)
        report.assert_not_called()
        self.assertIn("Operation not permitted", stderr.getvalue())

    def test_leftovers_hides_tool_managed_matches(self):
        for name in ("node_modules/tool/tmp.Js1234", "Library/Caches/tool/tmp.State1",
                     ".cache/tool/tmp.Js1234", ".local/share/fnm/lib/tmp.Js1234",
                     ".vscode/extensions/tool/tmp.State1"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("keep")
        (self.root / "tmp.Project1").write_text("candidate")
        default = self.run_report("leftovers", "-r", "--limit", "0")
        self.assertIn("tmp.Project1", default)
        self.assertIn("5 tool-managed matches hidden", default)
        self.assertNotIn("tmp.Js1234", default)
        self.assertNotIn("tmp.State1", default)
        verbose = self.run_report("leftovers", "-r", "--verbose", "--limit", "0")
        self.assertIn("node_modules/tool/tmp.Js1234", verbose)
        self.assertIn(".vscode/extensions/tool/tmp.State1", verbose)
        self.assertNotIn("matches hidden", verbose)

    def test_leftovers_does_not_report_old_agent_configuration(self):
        project = self.root / "Developer/project"
        project.mkdir(parents=True)
        for name in (".claude", ".cursor", ".gemini", ".copilot"):
            config = project / name
            config.mkdir()
            settings = config / "settings.json"
            settings.write_text("{}")
            os.utime(settings, (0, 0))
            os.utime(config, (0, 0))
        for name in (".cursorrules", ".aider.conf.yml", ".aider.chat.history.md"):
            config = project / name
            config.write_text("keep")
            os.utime(config, (0, 0))
        candidate = project / "task.agent.log"
        candidate.write_text("log")
        os.utime(candidate, (0, 0))
        for options in ((), ("--older-than", "7d"), ("--older-than", "7d", "--verbose")):
            with self.subTest(options=options):
                text = self.run_report("leftovers", "-r", "--limit", "0", *options)
                self.assertIn("Developer/project/task.agent.log", text)
                for name in (".claude", ".cursor", ".gemini", ".copilot", ".cursorrules", ".aider"):
                    self.assertNotIn(name, text)

    def test_leftovers_reports_claude_desktop_sessions_and_skips_app_temporary_names(self):
        session = (self.root / "Library/Application Support/Claude/local-agent-mode-sessions"
                   / "account/session/agent/local_ditto_session/.claude")
        session.mkdir(parents=True)
        (session / "settings.json").write_text("{}")
        spotlight = self.root / "Library/Developer/CoreSimulator/Devices/device/data/tmp.Abc123"
        spotlight.parent.mkdir(parents=True)
        spotlight.write_text("index")
        for name in ("tmp.spotlight.loc", "tmp.js", "tmp.backup.tar", "tmp.backup", "tmp.config"):
            (self.root / name).write_text("not mktemp")
        (self.root / "tmp.Xk3Jq9Lm").mkdir()
        text = self.run_report("leftovers", "-r", "--limit", "0")
        self.assertIn("local-agent-mode-sessions/account/session/agent/local_ditto_session/.claude", text)
        self.assertIn("Claude desktop agent session data", text)
        self.assertIn("tmp.Xk3Jq9Lm", text)
        for name in ("tmp.spotlight.loc", "tmp.js", "tmp.backup", "tmp.config", "CoreSimulator"):
            self.assertNotIn(name, text)
        self.assertIn("1 tool-managed matches hidden", text)
        self.assertIn("CoreSimulator/Devices/device/data/tmp.Abc123",
                      self.run_report("leftovers", "-r", "--limit", "0", "--verbose"))

    def test_leftovers_lists_sizes_categories_without_duplicate_subtrees_or_symlinks(self):
        config = self.root / "tmp.Workspace1"
        (config / "tmp.Inner1").mkdir(parents=True)
        payload = config / "tmp.Inner1/data"
        payload.write_bytes(b"x" * 100_000)
        log = self.root / "task.agent.log"
        log.write_text("log")
        nested = self.root / "sub/wt-old"
        nested.mkdir()
        (nested / "data").write_text("workspace")
        (self.root / ".git").mkdir()
        (self.root / ".git/tmp.hidden").write_text("metadata")
        (self.root / "tmp.Link12").symlink_to(config)
        before = payload.read_bytes()
        with patch.object(Path, "open", side_effect=AssertionError("file contents read")), \
                patch.object(FILES.subprocess, "run", side_effect=AssertionError("tool executed")):
            text = self.run_report("leftovers", "--limit", "0")
        self.assertIn("Temporary/workspace name match", text)
        self.assertIn("Agent log", text)
        self.assertIn("Folder", text)
        self.assertIn("File", text)
        self.assertIn(f"{payload.stat().st_blocks * 512 / 1024:.1f} KiB", text)
        self.assertLess(text.index("tmp.Workspace1"), text.index("task.agent.log"))
        for absent in ("tmp.Inner1", "tmp.Link12", "wt-old", "tmp.hidden", "a.txt"):
            self.assertNotIn(absent, text)
        recursive = self.run_report("leftovers", "-r", "--limit", "0")
        self.assertIn("sub/wt-old", recursive)
        self.assertIn("Temporary/workspace name match", recursive)
        self.assertNotIn("tmp.hidden", recursive)
        self.assertEqual(payload.read_bytes(), before)
        self.assertTrue((self.root / "tmp.Link12").is_symlink())

    def test_leftovers_reports_enonic_data_but_skips_node_storage(self):
        enonic = self.root / ".enonic"
        snapshots = enonic / "sandboxes/navno/home/snapshots/tmp.Old123"
        snapshots.mkdir(parents=True)
        os.utime(snapshots, (0, 0))
        node = enonic / "sandboxes/navno/home/repo/blob/com.enonic.cms.default/node/tmp.Old123"
        node.mkdir(parents=True)
        original_scandir = os.scandir

        def guarded_scandir(path):
            if Path(path).name == "node":
                raise AssertionError("Enonic node storage traversed")
            return original_scandir(path)

        with patch.object(FILES.os, "scandir", side_effect=guarded_scandir):
            text = self.run_report("leftovers", "-r", "--verbose", "--older-than", "7d")
        self.assertIn(".enonic/sandboxes/navno/home/snapshots/tmp.Old123", text)
        self.assertNotIn("com.enonic.cms.default/node", text)

    def test_leftovers_age_checks_descendants_and_honours_exclusions(self):
        candidate = self.root / "tmp.Old123"
        (candidate / "deep").mkdir(parents=True)
        recent = candidate / "deep/recent"
        recent.write_text("new")
        for path in (recent, candidate / "deep", candidate):
            os.utime(path, (0, 0))
        os.utime(recent, (1_700_000_000, 1_700_000_000))
        with patch.object(FILES.time, "time", return_value=1_700_000_001):
            self.assertNotIn("tmp.Old123", self.run_report("leftovers", "--older-than", "7d"))
            text = self.run_report("leftovers", "--older-than", "7d",
                                   "--exclude", "tmp.Old123/deep/recent")
        self.assertIn("tmp.Old123", text)
        self.assertIn("1970", text)
        self.assertNotIn("tmp.Old123", self.run_report("leftovers", "--exclude", "tmp.*"))

    def test_leftovers_age_treats_entries_removed_during_scan_as_recent(self):
        candidate = self.root / "tmp.Old123"
        (candidate / "deep/gone").mkdir(parents=True)
        (candidate / "deep/file").write_text("old")
        for path in (candidate / "deep/file", candidate / "deep/gone", candidate / "deep", candidate):
            os.utime(path, (0, 0))
        original = os.scandir

        def removed(target):
            @contextlib.contextmanager
            def listing(path):
                if Path(path) == candidate / "deep/gone" and target == "folder":
                    raise FileNotFoundError(2, "No such file or directory", str(path))
                with original(path) as children:
                    entries = []
                    for child in children:
                        if child.name == "file" and target == "file":
                            child = Mock(path=child.path, stat=Mock(side_effect=FileNotFoundError(2, "gone")))
                            child.name = "file"
                        entries.append(child)
                    yield iter(entries)
            return listing

        with patch.object(FILES.time, "time", return_value=1_700_000_001):
            self.assertIn("tmp.Old123", self.run_report("leftovers", "--older-than", "7d"))
            for target in ("file", "folder"):
                with self.subTest(target=target), \
                        patch.object(FILES.os, "scandir", side_effect=removed(target)):
                    text = self.run_report("leftovers", "--older-than", "7d")
                self.assertNotIn("tmp.Old123", text)
                self.assertNotIn("Warnings", text)

    def test_leftovers_warns_unknown_age_and_does_not_treat_permission_failure_as_old(self):
        (self.root / "tmp.Denied1").mkdir()
        with patch.object(FILES, "latest_mtime", side_effect=PermissionError("denied")):
            text = self.run_report("leftovers")
            self.assertIn("Unknown", text)
            self.assertIn("Warnings", text)
            self.assertIn("denied", text)
            filtered = self.run_report("leftovers", "--older-than", "7d")
        self.assertIn("No matches.", filtered)
        self.assertIn("Warnings", filtered)

    def test_caches_counts_root_and_nested_allocations_and_sorts(self):
        npm = self.root / ".npm"
        npm.mkdir()
        (npm / "root").write_bytes(b"x" * 100_000)
        (npm / "nested").mkdir()
        (npm / "nested" / "data").write_bytes(b"nested")
        bun = self.root / ".bun/install/cache"
        bun.mkdir(parents=True)
        (bun / "small").write_bytes(b"x")
        expected = sum(path.lstat().st_blocks * 512 for path in
                       [npm / "root", npm / "nested/data"])
        before = {path: path.read_bytes() for path in [npm / "root", npm / "nested/data", bun / "small"]}
        with patch.object(FILES.subprocess, "run", side_effect=AssertionError("external command")):
            text = self.run_caches()
        self.assertRegex(text, rf"{re.escape(FILES.human_size(expected))}\s+npm\s+~/\.npm")
        self.assertLess(text.index("npm"), text.index("Bun"))
        self.assertNotIn("Gradle", text)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertIn("Preview cleanup: clean-caches --dry-run", text)
        self.assertNotIn("Hard links", text)
        text = self.run_caches("--limit", "1")
        self.assertIn("Showing 1 of 2", text)
        self.assertNotIn("Bun", text)
        self.assertNotIn("Showing", self.run_caches("--limit", "0"))

    def test_caches_warns_for_denied_folders_and_symlinks(self):
        npm = self.root / ".npm"
        (npm / "nested").mkdir(parents=True)
        (npm / "kept").write_bytes(b"keep")
        (self.root / ".gradle/caches").mkdir(parents=True)
        (self.root / ".bun/install").mkdir(parents=True)
        (self.root / ".bun/install/cache").symlink_to(self.root / ".gradle/caches")
        original = FILES.directory_entries

        def denied(path):
            if Path(path) in (npm / "nested", self.root / ".gradle/caches"):
                raise PermissionError(13, "Permission denied", str(path))
            return original(path)

        with patch.object(FILES, "directory_entries", side_effect=denied):
            text = self.run_caches()
            verbose = self.run_caches("--verbose")
        self.assertRegex(text, r"Unknown\s+npm")
        self.assertRegex(text, r"Unknown\s+Gradle")
        self.assertRegex(text, r"Unknown\s+Bun")
        self.assertIn("Incomplete report", text)
        self.assertIn("Permission denied", text)
        self.assertIn("Symlink cache skipped", text)
        self.assertIn("Use --verbose for paths", text)
        self.assertNotIn(".npm/nested", text)
        self.assertIn(".npm/nested", verbose)

    def test_caches_honours_xdg_uv_location_and_empty_report(self):
        text = self.run_caches()
        self.assertIn("No known cache folders found", text)
        self.assertNotIn("clean-caches", text)
        uv = Path(self.cache.name).resolve() / "uv"
        uv.mkdir()
        (uv / "cached").write_bytes(b"cache")
        text = self.run_caches()
        self.assertIn(str(uv), text)
        self.assertIn("uv", text)
        pnpm = Path(self.cache.name).resolve() / "pnpm"
        pnpm.mkdir()
        (pnpm / "metadata").write_bytes(b"metadata")
        text = self.run_caches()
        self.assertIn(str(pnpm), text)
        self.assertIn("pnpm cache", text)
        self.assertIn("not how much cleanup would free", text)

    def test_caches_help_does_not_inspect_or_run_tools(self):
        with patch.object(FILES, "cache_locations", side_effect=AssertionError("scan")), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                FILES.main(["caches", "--help"])
        self.assertEqual(caught.exception.code, 0)
        for args in (["caches", "."], ["caches", "--clean"], ["caches", "-r"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    FILES.main(args)
                self.assertEqual(caught.exception.code, 2)

    def test_configured_caches_query_shared_discovery_and_merge_identical_locations(self):
        from lib import cache_cleaners
        npm = self.root / ".npm"
        npm.mkdir()
        payload = npm / "data"
        payload.write_bytes(b"keep downloads")
        calls = []

        def native(command, **kwargs):
            calls.append(command)
            self.assertEqual(command, ["uv", "cache", "dir"])
            self.assertEqual(kwargs["cwd"], self.root)
            return subprocess.CompletedProcess(command, 0, str(npm), "")

        with patch.object(cache_cleaners, "selected_cleaners", side_effect=lambda name:
                          [cache_cleaners.BY_NAME["uv"]] if name == "uv" else []), \
                patch.object(cache_cleaners.shutil, "which", return_value="/mock/uv"), \
                patch.object(cache_cleaners.subprocess, "run", side_effect=native):
            text = self.run_caches("--include-configured")
        self.assertEqual(text.count("~/.npm"), 1)
        self.assertIn("known location", text)
        self.assertIn("configured: uv via uv", text)
        self.assertIn("                configured: uv via uv\n", text)
        self.assertIn("─ Notes ", text)
        self.assertIn("Parent folders include nested rows", text)
        self.assertIn("Configured location queries", text)
        self.assertEqual(calls, [["uv", "cache", "dir"]])
        self.assertEqual(payload.read_bytes(), b"keep downloads")

    def test_failed_configured_query_keeps_known_inventory_and_exits_nonzero(self):
        from lib import cache_cleaners
        npm = self.root / ".npm"
        npm.mkdir()
        (npm / "data").write_bytes(b"keep")

        def discover(name):
            if name == "npm":
                raise OSError("query failed")
            return []

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(Path, "home", return_value=self.root), \
                patch.object(cache_cleaners, "selected_cleaners", side_effect=discover), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = FILES.main(["caches", "--include-configured"])
        self.assertEqual(code, 1)
        self.assertIn("~/.npm", stdout.getvalue())
        self.assertIn("query failed", stdout.getvalue())
        self.assertIn("inventory is incomplete", stderr.getvalue())
        self.assertEqual((npm / "data").read_bytes(), b"keep")

    def test_corepack_and_cargo_overrides_are_report_only_and_preserve_sources_and_binaries(self):
        cargo = self.root / "custom-cargo"
        corepack = self.root / "custom-corepack"
        mise = self.root / "mise-data"
        files = [cargo / "registry/src/edited.rs", cargo / "git/checkouts/edited.rs",
                 cargo / "bin/tool", corepack / "v1/pnpm/tool",
                 mise / "downloads/go/archive", mise / "installs/go/bin/go"]
        for path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"keep edits and tools")
        with patch.dict(os.environ, {"CARGO_HOME": str(cargo), "COREPACK_HOME": str(corepack)}), \
                patch.object(FILES.subprocess, "run", side_effect=AssertionError("tool ran")):
            text = self.run_caches()
        self.assertIn("~/custom-cargo/registry", text)
        self.assertIn("~/custom-cargo/git", text)
        self.assertIn("~/custom-corepack/v1", text)
        self.assertIn("Installed package-manager versions", text)
        self.assertIn("Report only: may include edited source", text)
        self.assertIn("~/mise-data/downloads", text)
        self.assertIn("outside mise cache prune", text)
        self.assertNotIn("~/mise-data/installs", text)
        self.assertNotIn("~/custom-cargo/bin", text)
        self.assertTrue(all(path.read_bytes() == b"keep edits and tools" for path in files))

    def test_clean_excludes_nested_pytest_cache(self):
        (self.root / "sub/.pytest_cache").mkdir()
        (self.root / "sub/.pytest_cache/marker").write_bytes(b"cache")
        self.assertIn(".pytest_cache/marker", self.run_report("large", "-r", "--limit", "0"))
        self.assertNotIn(".pytest_cache/marker", self.run_report("large", "-r", "--clean", "--limit", "0"))

    def test_counts_include_hidden_and_links_without_following_them(self):
        for args, files, folders in (((), 5, 2), (("-r",), 7, 3)):
            with self.subTest(args=args):
                text = self.run_report("count", *args)
                self.assertRegex(text, rf"Files\s+{files}\b")
                self.assertRegex(text, rf"Folders\s+{folders}\b")
                self.assertRegex(text, r"Symlinks\s+2\b")
                self.assertRegex(text, r"Other\s+0\b")

    def test_folders_use_terminal_listing_colours_without_trailing_slash(self):
        for command in ("sizes", "empty"):
            for no_color in ("", "1"):
                with self.subTest(command=command, no_color=no_color), \
                        patch.dict(os.environ, {"LSCOLORS": "Gxfxcxdxbxegedabagacad", "NO_COLOR": no_color}), \
                        contextlib.redirect_stdout(io.StringIO()) as stdout, \
                        patch.object(FILES.sys.stdout, "isatty", return_value=True):
                    self.assertEqual(FILES.main([command, str(self.root)]), 0)
                text = stdout.getvalue()
                if no_color:
                    self.assertNotIn("\033[", text)
                else:
                    self.assertIn("\033[1;36mempty\033[0m", text)
                self.assertNotIn("empty/", text)
                if command == "empty":
                    self.assertRegex(text, r"File\s+zero\n")
                    self.assertIn("Folder", text)

    def test_sizes_cache_reuses_full_snapshot_without_inspecting_target(self):
        self.run_report("sizes", "--logical", "--limit", "1")
        (self.root / "new-folder").mkdir()
        (self.root / "sub" / "large.bin").write_bytes(b"changed")
        with patch.object(FILES, "scan_sizes", side_effect=AssertionError("rescan")), \
                patch.object(Path, "is_dir", side_effect=AssertionError("target inspected")):
            text = self.run_report("sizes", "--logical", "--cached", "--limit", "0")
        self.assertRegex(text, r"2\.0 KiB\s+sub")
        self.assertRegex(text, r"0 B\s+empty")
        self.assertNotIn("new-folder", text)
        self.assertIn("cached:", text)
        text = self.run_report("sizes", "--logical", "--limit", "0")
        self.assertIn("new-folder", text)
        self.assertNotIn("cached:", text)
        self.assertRegex(self.run_report("sizes", "--logical", "--cached"), r"9 B\s+sub")

    def test_cache_missing_expired_and_different_options_fail_without_rescan(self):
        self.run_report("sizes")
        for options in (["--direct"], ["-r"], ["--logical"], ["--clean"], ["--clean-git"], ["--local-only"],
                        ["--exclude", "sub"]):
            with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(FILES.main(["sizes", "--cached", *options, str(self.root)]), 1)
            self.assertIn("run without --cached", stderr.getvalue())
        args = FILES.parser().parse_args(["sizes", str(self.root)])
        path = FILES.size_cache_path(self.root, args)
        snapshot = json.loads(path.read_text())
        with patch.object(FILES.time, "time", return_value=snapshot["created"] + 86400), \
                patch.object(FILES, "scan_sizes", side_effect=AssertionError("rescan")), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(FILES.main(["sizes", "--cached", str(self.root)]), 1)
        self.assertIn("expired", stderr.getvalue())
        path.write_text("invalid JSON")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(FILES.main(["sizes", "--cached", str(self.root)]), 1)

    def test_cache_preserves_permission_warnings(self):
        original = FILES.directory_entries

        def denied(path):
            if Path(path) == self.root / "sub":
                raise PermissionError(1, "Operation not permitted", str(path))
            return original(path)

        with patch.object(FILES, "directory_entries", side_effect=denied):
            self.run_report("sizes")
        text = self.run_report("sizes", "--cached")
        self.assertIn("Incomplete report", text)
        self.assertIn("Operation not permitted", text)
        self.assertRegex(text, r"Unknown\s+sub")

    def test_sizes_cleans_only_expired_regular_snapshot_files(self):
        self.run_report("sizes")
        args = FILES.parser().parse_args(["sizes", str(self.root)])
        fresh = FILES.size_cache_path(self.root, args)
        directory = fresh.parent
        expired = directory / ("a" * 64 + ".json")
        expired.write_text("{}")
        unrelated = directory / "notes.json"
        unrelated.write_text("keep")
        target = Path(self.cache.name) / "outside.json"
        target.write_text("keep")
        link = directory / ("b" * 64 + ".json")
        link.symlink_to(target)
        nested = directory / ("c" * 64 + ".json")
        nested.mkdir()
        for path in (expired, unrelated, nested, target):
            os.utime(path, (0, 0))
        for cached in (True, False):
            with self.subTest(cached=cached):
                expired.write_text("{}")
                os.utime(expired, (0, 0))
                self.run_report("sizes", *(["--cached"] if cached else []))
                self.assertFalse(expired.exists())
                self.assertTrue(fresh.exists())
                self.assertTrue(unrelated.exists())
                self.assertTrue(link.is_symlink())
                self.assertEqual(target.read_text(), "keep")
                self.assertTrue(nested.is_dir())

    def test_cache_cleanup_errors_are_not_silenced(self):
        self.run_report("sizes")
        args = FILES.parser().parse_args(["sizes", str(self.root)])
        path = FILES.size_cache_path(self.root, args)
        os.utime(path, (0, 0))
        with patch.object(Path, "unlink", side_effect=PermissionError("cleanup denied")), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(FILES.main(["sizes", "--cached", str(self.root)]), 1)
        self.assertIn("cleanup denied", stderr.getvalue())

    def test_slow_sizes_shows_progress_and_clears_before_report(self):
        events = []
        clock = iter(index * 0.3 for index in range(1000))
        with contextlib.redirect_stdout(io.StringIO()), \
                patch.object(FILES.time, "monotonic", side_effect=lambda: next(clock)), \
                patch.object(FILES.sys.stdout, "isatty", return_value=True), \
                patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                patch.object(FILES.output, "progress", side_effect=lambda text: events.append(text)), \
                patch.object(FILES.output, "progress_done", side_effect=lambda: events.append("cleared")), \
                patch.object(FILES.output, "context", side_effect=lambda *args: events.append("report")):
            self.assertEqual(FILES.main(["sizes", str(self.root)]), 0)
        self.assertTrue(any("entries inspected" in text for text in events), events)
        self.assertEqual(events[-2:], ["cleared", "report"])

    def test_slow_scans_show_progress_for_every_path_report(self):
        for command in FILES.COMMANDS.keys() - {"caches"}:
            events = []
            clock = iter(index * 0.3 for index in range(1000))
            with self.subTest(command=command), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(FILES.time, "monotonic", side_effect=lambda: next(clock)), \
                    patch.object(FILES.sys.stdout, "isatty", return_value=True), \
                    patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                    patch.object(FILES.output, "progress", side_effect=lambda text: events.append(text)), \
                    patch.object(FILES.output, "progress_done", side_effect=lambda: events.append("cleared")), \
                    patch.object(FILES.output, "context", side_effect=lambda *args: events.append("report")):
                self.assertEqual(FILES.main([command, "-r", str(self.root)]), 0)
            self.assertTrue(any(event.startswith("Scanning:") for event in events), events)
            self.assertEqual(events[-2:], ["cleared", "report"])

    def test_hashing_updates_progress_with_bytes_and_clears_on_interruption(self):
        events = []
        clock = iter(index * 0.3 for index in range(1000))
        with contextlib.redirect_stdout(io.StringIO()), \
                patch.object(FILES.time, "monotonic", side_effect=lambda: next(clock)), \
                patch.object(FILES.sys.stdout, "isatty", return_value=True), \
                patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                patch.object(FILES.output, "progress", side_effect=lambda text: events.append(text)), \
                patch.object(FILES.output, "progress_done"):
            self.assertEqual(FILES.main(["duplicates", "-r", str(self.root)]), 0)
        self.assertTrue(any(event.startswith("Hashing: 4 bytes read") for event in events), events)

        def interrupted(entry, progress):
            progress.update(entry.path, 4, phase="Hashing", unit="bytes read")
            raise KeyboardInterrupt

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch.object(FILES.time, "monotonic", side_effect=lambda: next(clock)), \
                patch.object(FILES.sys.stdout, "isatty", return_value=True), \
                patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                patch.object(FILES, "digest", side_effect=interrupted), \
                patch.object(FILES.output, "progress"), \
                patch.object(FILES.output, "progress_done") as done:
            self.assertEqual(FILES.main(["duplicates", str(self.root)]), 130)
        self.assertGreaterEqual(done.call_count, 1)

    def test_fast_or_redirected_sizes_has_no_progress(self):
        for terminal, step in ((True, 0), (False, 3)):
            with self.subTest(terminal=terminal):
                clock = iter(index * step for index in range(1000))
                with contextlib.redirect_stdout(io.StringIO()), \
                        patch.object(FILES.sys.stdout, "isatty", return_value=terminal), \
                        patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                        patch.object(FILES.time, "monotonic", side_effect=lambda: next(clock)), \
                        patch.object(FILES.output, "progress") as progress, \
                        patch.object(FILES.output, "progress_done") as done:
                    self.assertEqual(FILES.main(["sizes", str(self.root)]), 0)
                progress.assert_not_called()
                done.assert_not_called()

    def test_progress_delay_refresh_throttle_and_terminal_requirements(self):
        with patch.object(FILES.sys.stdout, "isatty", return_value=True), \
                patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                patch.object(FILES.time, "monotonic", side_effect=[0, 1.99, 2, 2.1, 2.3]), \
                patch.object(FILES.output, "progress") as progress, \
                patch.object(FILES.output, "progress_done") as done:
            status = FILES.ScanProgress(self.root, True)
            for count in range(4):
                status.update(self.root / "sub", count)
            status.close()
        self.assertEqual(progress.call_count, 2)
        self.assertIn("1 entries inspected | sub", progress.call_args_list[0].args[0])
        self.assertIn("3 entries inspected | sub", progress.call_args_list[1].args[0])
        done.assert_called_once()

    def test_progress_clears_on_error_and_interruption(self):
        for error, code in ((OSError("I/O failure"), 1), (KeyboardInterrupt(), 130)):
            def failing_scan(*args, **kwargs):
                kwargs["progress"].update(self.root, 12)
                raise error

            with self.subTest(error=type(error).__name__), \
                    contextlib.redirect_stderr(io.StringIO()), \
                    patch.object(FILES.sys.stdout, "isatty", return_value=True), \
                    patch.object(FILES.sys.stderr, "isatty", return_value=True), \
                    patch.object(FILES.time, "monotonic", side_effect=[0, 3]), \
                    patch.object(FILES, "scan_sizes", side_effect=failing_scan), \
                    patch.object(FILES.output, "progress") as progress, \
                    patch.object(FILES.output, "progress_done") as done:
                self.assertEqual(FILES.main(["sizes", str(self.root)]), code)
            progress.assert_called_once()
            done.assert_called_once()

    def test_large_sort_minimum_limit_and_relative_path_exclusions(self):
        text = self.run_report("large", "-r", "--logical", "--min", "1K")
        self.assertIn("2.0 KiB", text)
        self.assertIn("sub/large.bin", text)
        self.assertNotIn("a.txt", text)
        text = self.run_report("large", "-r", "--logical", "--limit", "1")
        self.assertIn("sub/large.bin", text)
        self.assertIn("Showing 1 of 7", text)
        text = self.run_report("large", "-r", "--logical", "--limit", "0",
                               "--exclude", "sub/*", "--exclude", "*.TXT")
        self.assertNotIn("sub/large.bin", text)
        self.assertNotIn("small.py", text)
        self.assertNotIn("b.TXT", text)
        self.assertIn("a.txt", text)
        self.assertNotIn("Showing", text)

    def test_large_defaults_to_allocated_bytes_and_supports_logical_bytes(self):
        allocated = self.root / "allocated.bin"
        allocated.write_bytes(os.urandom(2 * 1024 * 1024))
        sparse = self.root / "sparse.bin"
        with sparse.open("wb") as file:
            file.truncate(16 * 1024 * 1024)
        self.assertGreater(allocated.stat().st_blocks, sparse.stat().st_blocks)

        allocated_report = self.run_report("large", "-r", "--limit", "0")
        self.assertIn("Allocated file bytes", allocated_report)
        self.assertNotIn("Shared APFS blocks", allocated_report)
        self.assertLess(allocated_report.index("allocated.bin"), allocated_report.index("sparse.bin"))
        verbose_report = self.run_report("large", "-r", "--verbose", "--limit", "0")
        self.assertIn("Shared APFS blocks", verbose_report)
        self.assertNotIn("sparse.bin", self.run_report("large", "-r", "--min", "4M"))

        logical_report = self.run_report("large", "-r", "--logical", "--limit", "0")
        self.assertIn("Logical file lengths", logical_report)
        self.assertLess(logical_report.index("sparse.bin"), logical_report.index("allocated.bin"))
        self.assertIn("sparse.bin", self.run_report("large", "-r", "--logical", "--min", "4M"))

    def test_clean_prunes_shared_targets_but_preserves_types_and_git(self):
        (self.root / "node_modules" / "nested").mkdir(parents=True)
        (self.root / "node_modules" / "nested" / "dependency.js").write_bytes(b"dependency")
        (self.root / "sub" / "dist").mkdir()
        (self.root / "sub" / "dist" / "generated.js").touch()
        (self.root / "project.tsbuildinfo").touch()
        (self.root / ".eslintcache").touch()
        (self.root / "build").write_bytes(b"not a directory")
        (self.root / "folder.tsbuildinfo").mkdir()
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_bytes(b"ref")
        text = self.run_report("count", "-r")
        self.assertRegex(text, r"Files\s+13\b")
        self.assertRegex(text, r"Folders\s+8\b")
        text = self.run_report("count", "-r", "--clean")
        self.assertRegex(text, r"Files\s+9\b")
        self.assertRegex(text, r"Folders\s+5\b")
        self.assertIn("clean: generated artifacts excluded", text)
        text = self.run_report("large", "-r", "--clean", "--limit", "0")
        self.assertIn(".git/HEAD", text)
        self.assertIn("build", text)
        self.assertNotIn("dependency.js", text)
        self.assertNotIn("project.tsbuildinfo", text)
        text = self.run_report("count", "-r", "--clean", "--exclude", ".git")
        self.assertRegex(text, r"Files\s+8\b")
        self.assertRegex(text, r"Folders\s+4\b")
        for command in FILES.COMMANDS.keys() - {"caches"}:
            with self.subTest(command=command):
                self.assertIn("clean: generated artifacts excluded",
                              self.run_report(command, "-r", "--clean"))

    def test_clean_targets_match_the_lists_bash_scripts_use(self):
        bash = subprocess.run(
            ["/bin/bash", "-c", 'source "$1" || exit; printf "%s\\n" "${CLEAN_DIR_TARGETS[@]}"; '
             'printf -- "--\\n"; printf "%s\\n" "${CLEAN_FILE_TARGETS[@]}"',
             "test", str(SCRIPT.parent / "lib" / "clean-targets.sh")],
            capture_output=True, text=True, check=True).stdout
        folders, files = bash.split("--\n")
        targets = FILES.clean_targets()
        self.assertEqual(targets, {"d": folders.split(), "f": files.split()})
        self.assertIn("node_modules", targets["d"])
        self.assertIn("*.tsbuildinfo", targets["f"])
        with patch("lib.filesystem.CLEAN_TARGETS", Path(self.root) / "missing.txt"), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            code = FILES.main(["count", "--clean", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("could not load shared clean targets", stderr.getvalue())

    def test_clean_git_implies_clean_and_preserves_other_git_files(self):
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_bytes(b"ref")
        (self.root / "sub" / ".git").write_bytes(b"gitdir: elsewhere")
        (self.root / ".gitignore").write_bytes(b"ignored.txt\n")
        (self.root / "ignored.txt").write_bytes(b"keep")
        (self.root / ".github").mkdir()
        (self.root / ".github" / "workflow.yml").write_bytes(b"keep")
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "dependency.js").write_bytes(b"keep")
        text = self.run_report("large", "-r", "--limit", "0")
        self.assertIn(".git/HEAD", text)
        self.assertIn("sub/.git", text)
        text = self.run_report("large", "-r", "--clean-git", "--limit", "0")
        self.assertNotIn(".git/HEAD", text)
        self.assertNotIn("sub/.git", text)
        for kept in (".gitignore", ".github/workflow.yml", "ignored.txt"):
            self.assertIn(kept, text)
        self.assertNotIn("node_modules/dependency.js", text)
        self.assertIn("clean: generated artifacts excluded", text)
        self.assertIn("clean-git: .git entries excluded", text)
        text = self.run_report("large", "-r", "--clean", "--clean-git", "--limit", "0")
        self.assertNotIn("dependency.js", text)
        self.assertNotIn(".git/HEAD", text)
        self.assertNotIn("sub/.git", text)
        self.assertIn("clean: generated artifacts excluded", text)
        self.assertIn("clean-git: .git entries excluded", text)
        text = self.run_report("count", "--clean-git")
        self.assertRegex(text, r"Files\s+7\b")
        self.assertRegex(text, r"Folders\s+3\b")
        for command in FILES.COMMANDS.keys() - {"caches"}:
            with self.subTest(command=command):
                self.assertIn("clean-git: .git entries excluded",
                              self.run_report(command, "-r", "--clean-git"))

    def test_clean_skips_enonic_node_storage_but_keeps_snapshots_and_git(self):
        snapshots = self.root / "sub/.enonic/sandboxes/navno/home/snapshots"
        snapshots.mkdir(parents=True)
        (snapshots / "snapshot.zip").write_bytes(b"x" * 100)
        stored = self.root / "sub/.enonic/sandboxes/navno/home/repo/blob/com.enonic.cms.navno-nynorsk/node"
        stored.mkdir(parents=True)
        (stored / "content.bin").write_bytes(b"x" * 100)
        audit = self.root / "sub/.enonic/sandboxes/navno/home/repo/blob/system.auditlog/node/00"
        audit.mkdir(parents=True)
        (audit / "audit.bin").write_bytes(b"x" * 100)
        binary = self.root / "sub/.enonic/sandboxes/navno/home/repo/blob/system-repo/binary"
        binary.mkdir(parents=True)
        (binary / "attachment.bin").write_bytes(b"x" * 10)
        (self.root / ".git").mkdir()
        (self.root / ".git/HEAD").write_bytes(b"ref")

        unfiltered = self.run_report("large", "-r", "--limit", "0")
        self.assertIn("sub/.enonic", unfiltered)
        original_scandir = os.scandir

        def guarded_scandir(path):
            if Path(path).name == "node":
                raise AssertionError("Enonic node storage traversed")
            return original_scandir(path)

        for flag in ("--clean", "--clean-git"):
            with self.subTest(flag=flag), \
                    patch.object(FILES.os, "scandir", side_effect=guarded_scandir):
                filtered = self.run_report("large", "-r", flag, "--limit", "0")
            self.assertIn("sub/.enonic/sandboxes/navno/home/snapshots/snapshot.zip", filtered)
            self.assertIn("repo/blob/system-repo/binary/attachment.bin", filtered)
            self.assertNotIn("/node", filtered)
            self.assertNotIn("content.bin", filtered)
            self.assertNotIn("audit.bin", filtered)
            self.assertEqual(".git/HEAD" in filtered, flag == "--clean")
            sizes = self.run_report("sizes", "-r", flag, "--logical", "--limit", "0")
            self.assertRegex(sizes, r"110 B\s+sub/\.enonic\n")
            self.assertNotIn("/node", sizes)
        sizes = self.run_report("sizes", "-r", "--limit", "0")
        self.assertIn("sub/.enonic", sizes)

    def test_changed_uses_modification_not_creation_time_and_filters_age(self):
        for path in self.root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                os.utime(path, (0, 0))
        os.utime(self.root / "a.txt", (1_700_000_000, 1_700_000_000))
        os.utime(self.root / "b.TXT", (1_699_000_000, 1_699_000_000))
        with patch.object(FILES.time, "time", return_value=1_700_000_001):
            text = self.run_report("changed", "-r", "--since", "7d")
        self.assertIn("a.txt", text)
        self.assertIn("november 2023, kl.", text)
        self.assertNotIn("b.TXT", text)
        text = self.run_report("changed")
        self.assertLess(text.index("a.txt"), text.index("b.TXT"))

    def test_sizes_direct_and_recursive_file_totals(self):
        text = self.run_report("sizes", "--logical")
        self.assertRegex(text, r"2\.0 KiB\s+sub")
        self.assertRegex(text, r"0 B\s+empty")
        self.assertNotRegex(text, r"(?m)^\s+\S+ B\s+link$")
        (self.root / "sub" / "nested" / "big").write_bytes(b"y" * 2048)
        text = self.run_report("sizes", "--logical")
        self.assertRegex(text, r"4\.0 KiB\s+sub\n")
        self.assertNotIn("sub/nested", text)
        text = self.run_report("sizes", "--logical", "--direct")
        self.assertRegex(text, r"2\.0 KiB\s+sub\n")
        self.assertNotIn("sub/nested", text)
        text = self.run_report("sizes", "--logical", "-r")
        self.assertRegex(text, r"4\.0 KiB\s+sub\n")
        self.assertRegex(text, r"2\.0 KiB\s+sub/nested\n")
        text = self.run_report("sizes", "--logical", "-r", "--direct")
        self.assertRegex(text, r"2\.0 KiB\s+sub\n")
        self.assertRegex(text, r"2\.0 KiB\s+sub/nested\n")
        text = self.run_report("sizes", "--logical", "-r", "--exclude", "nested")
        self.assertRegex(text, r"2\.0 KiB\s+sub")

    def test_empty_checks_actual_contents_not_filtered_contents(self):
        (self.root / "only-excluded").mkdir()
        (self.root / "only-excluded" / "ignored").touch()
        text = self.run_report("empty", "-r", "--exclude", "ignored")
        self.assertRegex(text, r"File\s+zero")
        self.assertRegex(text, r"Folder\s+empty")
        self.assertNotIn("only-excluded", text)
        self.assertNotIn("sub", text.split("─ Empty", 1)[1])

    def test_types_aggregate_case_insensitively(self):
        text = self.run_report("types", "-r")
        self.assertRegex(text, r"3\s+12 B\s+\.txt")
        self.assertRegex(text, r"2\s+1 B\s+\(no extension\)")
        self.assertRegex(text, r"1\s+2\.0 KiB\s+\.bin")

    def test_duplicates_hash_only_candidates_and_do_not_count_hardlinks(self):
        os.link(self.root / "a.txt", self.root / "hardlink")
        with patch.object(FILES, "digest", wraps=FILES.digest) as digest:
            text = self.run_report("duplicates", "-r")
        self.assertEqual(digest.call_count, 3)
        self.assertIn("1 duplicate groups", text)
        self.assertIn("potential saving: 4 B", text)
        self.assertIn("a.txt", text)
        self.assertIn("b.TXT", text)
        self.assertNotIn("different.txt", text)
        self.assertNotIn("hardlink", text)
        self.assertNotIn("zero", text)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"same")
        self.assertEqual((self.root / "b.TXT").read_bytes(), b"same")
        (self.root / "b.TXT").unlink()
        text = self.run_report("duplicates")
        self.assertIn("0 duplicate groups", text)
        self.assertIn("potential saving: 0 B", text)

    def test_duplicate_exclusions_recursion_and_limit(self):
        (self.root / "sub" / "copy.bin").write_bytes(b"x" * 2048)
        text = self.run_report("duplicates")
        self.assertIn("1 duplicate groups", text)
        text = self.run_report("duplicates", "-r", "--limit", "1")
        self.assertIn("2 duplicate groups", text)
        self.assertIn("sub/copy.bin", text)
        self.assertIn("Showing 1 of 2", text)
        self.assertNotIn("a.txt", text)
        text = self.run_report("duplicates", "-r", "--exclude", "sub")
        self.assertIn("1 duplicate groups", text)
        self.assertNotIn("copy.bin", text)

    def test_changed_file_or_symlink_swap_fails_duplicate_report(self):
        entry = FILES.Entry(self.root / "a.txt", Path("a.txt"), (self.root / "a.txt").stat())
        (self.root / "a.txt").write_bytes(b"changed")
        with self.assertRaisesRegex(OSError, "changed"):
            FILES.digest(entry)
        (self.root / "a.txt").unlink()
        (self.root / "a.txt").symlink_to(self.root / "b.TXT")
        with self.assertRaises(OSError):
            FILES.digest(entry)

    def test_duplicates_reject_changes_during_and_after_hashing(self):
        entry = FILES.Entry(self.root / "a.txt", Path("a.txt"), (self.root / "a.txt").stat())
        original_fstat = os.fstat
        calls = 0

        def mutate_during_read(fd):
            nonlocal calls
            calls += 1
            if calls == 2:
                entry.path.write_bytes(b"changed")
            return original_fstat(fd)

        with patch.object(FILES.os, "fstat", side_effect=mutate_during_read):
            with self.assertRaisesRegex(OSError, "changed during hashing"):
                FILES.digest(entry)
        entry.path.write_bytes(b"same")
        original_digest = FILES.digest

        def mutate_after_read(candidate, progress=None):
            value = original_digest(candidate, progress)
            if candidate.relative.name == "different.txt":
                entry.path.write_bytes(b"changed")
            return value

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(FILES, "digest", side_effect=mutate_after_read), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = FILES.main(["duplicates", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("file changed during scan", stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")

    def test_interruption_reports_failure(self):
        with patch.object(FILES, "walk", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            code = FILES.main(["count", str(self.root)])
        self.assertEqual(code, 130)
        self.assertIn("interrupted", stderr.getvalue())

    def test_read_error_is_explicit_and_no_partial_totals_are_printed(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(FILES.os, "scandir", side_effect=PermissionError("denied")), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = FILES.main(["count", str(self.root)])
        self.assertEqual(result, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("Error: denied", stderr.getvalue())

    def test_sizes_warns_and_continues_when_child_folder_is_denied(self):
        original = FILES.directory_entries

        def denied(path):
            if Path(path) == self.root / "sub":
                raise PermissionError(1, "Operation not permitted", str(path))
            return original(path)

        with patch.object(FILES, "directory_entries", side_effect=denied):
            text = self.run_report("sizes")
        self.assertRegex(text, r"Unknown\s+sub")
        self.assertRegex(text, r"0 B\s+empty")
        self.assertIn("Incomplete report", text)
        self.assertIn("Operation not permitted", text)

    def test_denied_nested_folders_warn_across_reports_without_claiming_empty(self):
        original = os.scandir
        original_native = FILES.directory_entries

        def denied(path):
            if Path(path) == self.root / "sub" / "nested":
                raise PermissionError(13, "Permission denied", str(path))
            return original(path)

        def denied_native(path):
            if Path(path) == self.root / "sub" / "nested":
                raise PermissionError(13, "Permission denied", str(path))
            return original_native(path)

        for command in FILES.COMMANDS.keys() - {"caches"}:
            with self.subTest(command=command), \
                    patch.object(FILES.os, "scandir", side_effect=denied), \
                    patch.object(FILES, "directory_entries", side_effect=denied_native):
                text = self.run_report(command, "-r", "--verbose")
            self.assertIn("Incomplete report", text)
            self.assertIn("sub/nested", text)
            if command == "sizes":
                self.assertRegex(text, r"Unknown\s+sub\n")
                self.assertRegex(text, r"Unknown\s+sub/nested\n")
            if command == "empty":
                self.assertNotRegex(text, r"Folder\s+sub/nested")
            if command == "count":
                self.assertRegex(text, r"Files\s+6\b")

    def test_warning_paths_are_verbose_only_across_reports(self):
        original, original_native = os.scandir, FILES.directory_entries
        denied_path = self.root / "sub/nested"

        def denied(path):
            if Path(path) == denied_path:
                raise PermissionError(errno.EPERM, "Operation not permitted", str(path))
            return original(path)

        def denied_native(path):
            if Path(path) == denied_path:
                raise PermissionError(errno.EPERM, "Operation not permitted", str(path))
            return original_native(path)

        for command in FILES.COMMANDS.keys() - {"caches"}:
            with self.subTest(command=command), \
                    patch.object(FILES.os, "scandir", side_effect=denied), \
                    patch.object(FILES, "directory_entries", side_effect=denied_native):
                compact = self.run_report(command, "-r").split("─ Warnings")[1]
                verbose = self.run_report(command, "-r", "--verbose").split("─ Warnings")[1]
                self.assertIn("1 entry could not be inspected", compact)
                self.assertIn("1: Operation not permitted", compact)
                self.assertIn("Use --verbose for paths", compact)
                self.assertNotIn("sub/nested", compact)
                self.assertIn("sub/nested", verbose)

    def test_entries_removed_during_scan_are_skipped_without_warnings(self):
        original = os.scandir

        @contextlib.contextmanager
        def vanishing(path):
            if Path(path) == self.root / "sub/nested":
                raise FileNotFoundError(2, "No such file or directory", str(path))
            with original(path) as children:
                entries = []
                for child in children:
                    if child.name == "large.bin":
                        child = Mock(path=child.path, stat=Mock(side_effect=FileNotFoundError(2, "gone")))
                        child.name = "large.bin"
                    entries.append(child)
                yield iter(entries)

        original_native = FILES.directory_entries

        def vanishing_native(path):
            if Path(path) == self.root / "sub/nested":
                raise FileNotFoundError(2, "No such file or directory", str(path))
            for name, kind, logical_size, allocated_size, error in original_native(path):
                yield (name, kind, logical_size, allocated_size,
                       errno.ENOENT if name == "large.bin" else error)

        with patch.object(FILES.os, "scandir", side_effect=vanishing), \
                patch.object(FILES, "directory_entries", side_effect=vanishing_native):
            large = self.run_report("large", "-r", "--limit", "0")
            sizes = self.run_report("sizes", "--logical")
        self.assertIn("a.txt", large)
        for text in (large, sizes):
            self.assertNotIn("large.bin", text)
            self.assertNotIn("small.py", text)
            self.assertNotIn("Warnings", text)
        self.assertRegex(sizes, r"0 B\s+sub\n")

    def test_streaming_reports_keep_only_shown_entries_alive(self):
        many = self.root / "many"
        many.mkdir()
        for index in range(200):
            (many / f"file{index:03}.txt").write_bytes(b"x" * (index + 1))
        live = weakref.WeakSet()
        peak = 0

        class Tracked(FILES.Entry):
            __slots__ = ("__weakref__",)

            def __init__(self, *args):
                nonlocal peak
                super().__init__(*args)
                live.add(self)
                peak = max(peak, len(live))

        for args in (("large", "--logical", "--limit", "5"), ("changed", "--limit", "5"),
                     ("count",), ("types",), ("leftovers",)):
            with self.subTest(args=args):
                peak = 0
                with patch.object(FILES, "Entry", Tracked):
                    text = self.run_report(*args, "-r")
                # Retaining every scanned entry would keep over 200 alive at once.
                self.assertGreater(peak, 0)
                self.assertLess(peak, 20)
                if args[0] == "large":
                    self.assertIn("many/file199.txt", text)
                    self.assertRegex(text, r"Showing 5 of 2\d\d;")

    def test_denied_metadata_skips_only_that_entry(self):
        original = os.scandir

        @contextlib.contextmanager
        def denied(path):
            with original(path) as children:
                entries = []
                for child in children:
                    if child.name == "large.bin":
                        child = Mock(path=child.path, name=child.name,
                                     stat=Mock(side_effect=PermissionError(13, "Permission denied")))
                        child.name = "large.bin"
                    entries.append(child)
                yield iter(entries)

        original_native = FILES.directory_entries

        def denied_native(path):
            for name, kind, logical_size, allocated_size, error in original_native(path):
                yield (name, kind, logical_size, allocated_size,
                       errno.EACCES if name == "large.bin" else error)

        with patch.object(FILES.os, "scandir", side_effect=denied), \
                patch.object(FILES, "directory_entries", side_effect=denied_native):
            text = self.run_report("sizes", "-r", "--verbose")
            file_text = self.run_report("large", "-r")
        self.assertRegex(text, r"Unknown\s+sub")
        self.assertIn("sub/large.bin", text)
        self.assertIn("Permission denied", text)
        self.assertIn("Incomplete report", file_text)
        self.assertIn("Permission denied", file_text)

    def test_denied_duplicate_read_skips_file_and_keeps_other_matches(self):
        (self.root / "copy.txt").write_bytes(b"same")
        original = FILES.digest

        def denied(entry, progress=None):
            if entry.relative.name == "a.txt":
                raise PermissionError(13, "Permission denied", str(entry.path))
            return original(entry, progress)

        with patch.object(FILES, "digest", side_effect=denied):
            text = self.run_report("duplicates")
        self.assertIn("1 duplicate groups", text)
        self.assertIn("b.TXT", text)
        self.assertIn("copy.txt", text)
        self.assertIn("Incomplete report", text)
        self.assertIn("Permission denied", text)

    def test_non_permission_io_errors_still_fail(self):
        with patch.object(FILES, "directory_entries", side_effect=OSError("I/O failure")), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            code = FILES.main(["sizes", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("I/O failure", stderr.getvalue())

    def test_invalid_arguments_and_help_never_scan(self):
        for args in (["--help"], ["large", "--help"], ["count", "--help"]):
            with self.subTest(args=args), patch.object(FILES, "walk", side_effect=AssertionError("scan")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    FILES.main(args)
                self.assertEqual(caught.exception.code, 0)
        for args in ([], ["unknown"], ["large", "--min", "wat"], ["changed", "--since", "week"],
                     ["changed", "--since", "15m2h"], ["changed", "--since", "1h1h"],
                     ["large", "--limit", "-1"], ["count", "--rec"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    FILES.main(args)
                self.assertEqual(caught.exception.code, 2)

    def test_ages_combine_units_largest_first_in_python_and_bash(self):
        age_sh = SCRIPT.parent / "lib" / "age.sh"

        def bash_seconds(value):
            result = subprocess.run(
                ["/bin/bash", "-c", 'source "$1" && is_age "$2" && parse_age_seconds "$2"',
                 "test", str(age_sh), value], capture_output=True, text=True)
            return int(result.stdout) if result.returncode == 0 else None

        for value, seconds in (("2h15m", 8100), ("1w2d3h4m", 788640), ("1d12h", 129600),
                               ("0m", 0), ("30m", 1800), ("99999999m", 5999999940)):
            with self.subTest(value=value):
                self.assertEqual(FILES.age_arg(value), seconds)
                self.assertEqual(bash_seconds(value), seconds)
        for value in ("", "15m2h", "1h1h", "2h15", "2h 15m", "7", "1y", "-1d"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    FILES.age_arg(value)
                self.assertIsNone(bash_seconds(value))

    def test_cli_escapes_control_characters_and_refuses_symlink_root(self):
        (self.root / "line\nbreak").touch()
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "empty", str(self.root)],
            capture_output=True, text=True, check=True,
        )
        self.assertIn(r"line\nbreak", result.stdout)
        self.assertNotIn("line\nbreak", result.stdout)
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "count", str(self.root / "link")],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("symlink roots", result.stderr)

    def test_native_size_scan_matches_known_bytes_for_links_sparse_and_unusual_names(self):
        os.link(self.root / "sub" / "large.bin", self.root / "sub" / "hardlink")
        with (self.root / "sub" / "sparse").open("wb") as file:
            file.write(b"x")
            file.truncate(100_000)
        (self.root / "sub" / "æøå\nname").write_bytes(b"hello")
        os.mkfifo(self.root / "sub" / "pipe")
        (self.root / "sub" / "alias").symlink_to(self.root / "sub" / "nested")
        (self.root / "sub" / "outside").symlink_to(self.root)
        with patch.object(FILES.os, "scandir", side_effect=AssertionError("not a native scan")), \
                patch.object(FILES.os, "stat", side_effect=AssertionError("per-file stat")):
            totals = FILES.scan_sizes(self.root, True, False, [], logical=True)
        self.assertEqual(totals, {Path("sub"): 104_103, Path("sub/nested"): 2, Path("empty"): 0})

    def test_sizes_default_to_allocated_bytes_and_keep_logical_option(self):
        sparse = self.root / "sub" / "sparse"
        with sparse.open("wb") as file:
            file.write(b"x")
            file.truncate(100_000)
        allocated = logical = 0
        for folder, _, names in os.walk(self.root / "sub"):
            for name in names:
                info = (Path(folder) / name).lstat()
                if stat.S_ISREG(info.st_mode):
                    allocated += info.st_blocks * 512
                    logical += info.st_size
        self.assertLess(allocated, logical)
        self.assertRegex(self.run_report("sizes"), rf"{FILES.human_size(allocated)}\s+sub")
        self.assertRegex(self.run_report("sizes", "--logical"),
                         rf"{FILES.human_size(logical)}\s+sub")

    def test_native_multiple_batches_return_every_entry_once(self):
        folder = self.root / "batch"
        folder.mkdir()
        for index in range(2000):
            (folder / f"file-{index:04}").write_bytes(b"seven!!")
        original = NATIVE.LIBC.getattrlistbulk
        with patch.object(NATIVE.LIBC, "getattrlistbulk", wraps=original) as bulk:
            entries = list(NATIVE.directory_entries(folder))
        self.assertGreater(bulk.call_count, 2)
        self.assertEqual(len(entries), 2000)
        self.assertEqual({name for name, *_ in entries}, {f"file-{index:04}" for index in range(2000)})
        self.assertTrue(all(kind == "f" and logical_size == 7 and allocated_size > 0 and not error
                            for _, kind, logical_size, allocated_size, error in entries))

    def test_native_reader_matches_stat_and_does_not_follow_symlinks(self):
        expected = {}
        with os.scandir(self.root) as children:
            for entry in children:
                info = entry.stat(follow_symlinks=False)
                kind = "f" if stat.S_ISREG(info.st_mode) else "d" if stat.S_ISDIR(info.st_mode) else "other"
                expected[entry.name] = (kind, info.st_size if kind == "f" else 0,
                                        info.st_blocks * 512 if kind == "f" else 0, 0)
        self.assertEqual({name: (kind, logical_size, allocated_size, error)
                          for name, kind, logical_size, allocated_size, error
                          in NATIVE.directory_entries(self.root)}, expected)
        with self.assertRaises(OSError):
            list(NATIVE.directory_entries(self.root / "link"))

    def test_native_error_closes_directory_and_surfaces_errno(self):
        original_close = os.close
        with patch.object(NATIVE.LIBC, "getattrlistbulk", side_effect=lambda *args: (
                ctypes.set_errno(errno.EACCES) or -1)), \
                patch.object(NATIVE.os, "close", wraps=original_close) as close:
            with self.assertRaises(PermissionError):
                list(NATIVE.directory_entries(self.root))
        close.assert_called_once()

    def test_native_rejects_missing_metadata_and_malformed_records(self):
        # Fixed fields follow sys/attr.h: length, returned bitmap, errno, name ref, type, bytes.
        def record(common=NATIVE.COMMON, file_attributes=NATIVE.FILE_SIZES, error=0,
                   size=17, allocated_size=16):
            return (struct.pack("=7IiII2q", 64, common, 0, 0, file_attributes, 0, error,
                                28, 2, 1, size, allocated_size)
                    + b"x\0" + b"\0" * 6)

        for payload, expected in ((record(file_attributes=0), errno.ENOTSUP),
                                  (record(common=NATIVE.COMMON & ~8), errno.ENOTSUP),
                                  (record(common=NATIVE.COMMON & ~1), errno.EIO),
                                  (record(size=-1), errno.EIO),
                                  (record(allocated_size=-1), errno.EIO),
                                  (b"\0" * 64, errno.EIO)):
            def read(fd, attributes, buffer, length, options):
                ctypes.memmove(buffer, payload, len(payload))
                return 1

            with self.subTest(expected=expected), patch.object(NATIVE.LIBC, "getattrlistbulk", side_effect=read):
                with self.assertRaises(OSError) as caught:
                    list(NATIVE.directory_entries(self.root))
            self.assertEqual(caught.exception.errno, expected)

        payload = record(common=NATIVE.COMMON & ~8, file_attributes=0, error=errno.EACCES)
        calls = 0

        def read_denied(fd, attributes, buffer, length, options):
            nonlocal calls
            calls += 1
            ctypes.memmove(buffer, payload, len(payload))
            return 1 if calls == 1 else 0

        with patch.object(NATIVE.LIBC, "getattrlistbulk", side_effect=read_denied):
            self.assertEqual(list(NATIVE.directory_entries(self.root)), [("x", "f", 0, 0, errno.EACCES)])


if __name__ == "__main__":
    unittest.main()
