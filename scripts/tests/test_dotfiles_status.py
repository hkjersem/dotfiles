"""Tests for scripts/dotfiles-status.py in a disposable HOME."""

import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/dotfiles-status.py"
PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable


class DotfilesStatusTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dotfiles-status-test-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "TZ": "UTC"}

    def write(self, relative, text, changed=1766750400):  # 2025-12-26 12:00 UTC
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (changed, changed))
        os.utime(path.parent, (changed, changed))
        return path

    def run_status(self, *args, **env):
        return subprocess.run([PYTHON, str(SCRIPT), *args], capture_output=True, text=True, timeout=30,
                              env={**self.env, **env})

    def row(self, text, path):
        (line,) = [line for line in text.splitlines() if line.endswith(f"  {path}")]
        return re.split(r"\s{2,}", line.strip())

    def test_lists_existing_files_with_size_date_and_backup_plan(self):
        self.write(".config/dotfiles/profile", "personal\n")
        self.write("Library/Logs/codex-resume.log", "x" * 2500)
        result = self.run_status()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.row(result.stdout, "~/.config/dotfiles/profile")[1:4], ["9 B", "26.12.2025", "planned"])
        self.assertEqual(self.row(result.stdout, "~/Library/Logs/codex-resume.log")[1:4],
                         ["2.4 KiB", "26.12.2025", "no"])
        self.assertNotIn("folder-contexts", result.stdout)
        self.assertNotIn("personal\n", result.stdout)

    def test_all_adds_missing_files_and_how_to_recreate_them(self):
        result = self.run_status("--all")
        self.assertEqual(self.row(result.stdout, "~/.config/dotfiles/profile")[1:4], ["-", "missing", "planned"])
        self.assertIn("Recreate with codex-resume --recurring", result.stdout)

    def test_folders_count_nested_files_and_their_newest_change(self):
        self.write(".cache/agent-awake/holds/a", "x" * 30, changed=1766750400 + 86400)
        self.write(".cache/agent-awake/wake/b", "x" * 12)
        os.utime(self.home / ".cache/agent-awake/holds", (0, 0))
        os.utime(self.home / ".cache/agent-awake", (0, 0))
        self.assertEqual(self.row(self.run_status().stdout, "~/.cache/agent-awake")[1:3], ["42 B", "27.12.2025"])

    def test_follows_xdg_state_home_for_files_whose_scripts_do(self):
        self.write("elsewhere/dotfiles/runs.jsonl", "{}\n")
        result = self.run_status(XDG_STATE_HOME=str(self.home / "elsewhere"))
        self.assertIn("~/elsewhere/dotfiles/runs.jsonl", result.stdout)

    @unittest.skipIf(os.geteuid() == 0, "root can read every folder")
    def test_unreadable_folder_is_reported_and_the_rest_still_listed(self):
        self.write(".config/dotfiles/profile", "personal\n")
        folder = self.write(".cache/agent-awake/a", "x").parent
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)
        result = self.run_status()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Warning: cannot read ~/.cache/agent-awake", result.stderr)
        self.assertIn("unreadable", self.row(result.stdout, "~/.cache/agent-awake"))
        self.assertIn("~/.config/dotfiles/profile", result.stdout)

    def test_tail_shows_the_last_lines_and_follows_new_ones(self):
        log = self.write("Library/Logs/codex-resume.log", "".join(f"line {n}\n" for n in range(1, 31)))
        process = subprocess.Popen([PYTHON, str(SCRIPT), "--tail", "codex-resume"], env=self.env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # A hung tail would block the reads below; the alarm turns that into a failure.
        previous = signal.signal(signal.SIGALRM, lambda *_: process.kill())
        signal.alarm(30)
        try:
            shown = [process.stdout.readline() for _ in range(20)]
            with log.open("a") as handle:
                handle.write("new line\n")
            followed = process.stdout.readline()
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            process.kill()
            process.communicate()
        self.assertEqual((shown[0], shown[-1]), ("line 11\n", "line 30\n"))
        self.assertEqual(followed, "new line\n")

    def test_tail_lists_names_and_rejects_unknown_or_missing_logs(self):
        names = [line.split()[0] for line in self.run_status("--tail").stdout.splitlines()]
        self.assertEqual(names, ["runs", "events", "codex-resume", "agent-awake"])
        unknown = self.run_status("--tail", "nope")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("codex-resume", unknown.stderr)
        missing = self.run_status("--tail", "runs")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("~/.local/state/dotfiles/runs.jsonl does not exist yet", missing.stderr)


if __name__ == "__main__":
    unittest.main()
