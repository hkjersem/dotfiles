"""Isolated tests for scripts/sync-copilot-clean-home.py."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/sync-copilot-clean-home.py"
DECLARED = json.loads((REPO / "agents/mcp/personal.json").read_text())["mcpServers"]


class CopilotCleanHomeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="copilot-clean-home-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.work = self.home / ".copilot"
        self.clean = self.home / ".local/share/dotfiles/copilot-clean"
        self.global_skills = self.home / ".agents/skills"
        self.work_skills = self.home / ".local/share/dotfiles/work-skills/.agents/skills"
        self.personal_skills = self.home / ".local/share/dotfiles/personal-skills/.agents/skills"
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"}
        self.profile("work")
        self.write(self.work / "settings.json", {
            "theme": "dark", "includeCoAuthoredBy": False, "defaultPermissionMode": "allow-all",
            "allowedUrls": ["https://work.example"],
            "skillDirectories": [str(self.work_skills)],
        })
        self.write(self.work / "hooks/agent-awake.json", {"version": 1})

    def profile(self, value):
        path = self.home / ".config/dotfiles/profile"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{value}\n")

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def read(self, path):
        return json.loads(path.read_text())

    def run_script(self, *args, env=None):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], env={**self.env, **(env or {})},
                                text=True, capture_output=True, timeout=20)
        return result

    def fake(self, name, script):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def check(self, **env):
        result = self.run_script("--check", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line for line in result.stdout.splitlines() if line.startswith("warn\t")]

    def test_sets_up_clean_home_and_keeps_what_the_user_added(self):
        self.personal_skills.mkdir(parents=True)
        self.write(self.clean / "settings.json", {
            "theme": "light", "skillDirectories": [str(self.work_skills), "~/my-skills"],
        })
        self.write(self.clean / "mcp-config.json", {"mcpServers": {
            "mine": {"type": "http", "url": "https://mine.example"},
            "com.microsoft/playwright-mcp": {"type": "stdio", "command": "old"},
        }})
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        settings = self.read(self.clean / "settings.json")
        self.assertEqual(settings["skillDirectories"],
                         [str(self.global_skills), str(self.personal_skills), "~/my-skills"])
        # Without a base the newer file wins a difference; work URLs stay out.
        self.assertEqual((settings["theme"], settings["includeCoAuthoredBy"], settings["defaultPermissionMode"]),
                         ("light", False, "allow-all"))
        self.assertNotIn("allowedUrls", settings)
        self.assertEqual(self.read(self.work / "settings.json")["theme"], "light")
        servers = self.read(self.clean / "mcp-config.json")["mcpServers"]
        self.assertEqual(servers, {"mine": {"type": "http", "url": "https://mine.example"}, **DECLARED})
        self.assertIn("mine: MCP server not in", result.stdout)
        self.assertEqual(self.read(self.clean / "hooks/agent-awake.json"), {"version": 1})
        self.assertEqual(self.check(), [])
        self.assertIn("Copilot clean home: up to date", self.run_script("--quiet").stdout)

    def test_the_latest_preference_change_sticks_in_both_homes(self):
        self.run_script()
        self.assertEqual(self.read(self.clean / "settings.json")["theme"], "dark")
        work, clean = self.work / "settings.json", self.clean / "settings.json"

        def change(path, **values):
            settings = self.read(path)
            for key, value in values.items():
                if value is None:
                    settings.pop(key, None)
                else:
                    settings[key] = value
            self.write(path, settings)

        change(clean, theme="light")
        self.run_script()
        self.assertEqual(self.read(work)["theme"], "light")
        change(work, theme="dim")
        self.run_script()
        self.assertEqual(self.read(clean)["theme"], "dim")
        change(work, includeCoAuthoredBy=None)
        self.run_script()
        self.assertNotIn("includeCoAuthoredBy", self.read(clean))
        change(work, colorMode="old")
        change(clean, colorMode="new")
        os.utime(work, (1, 1))
        self.run_script()
        self.assertEqual((self.read(work)["colorMode"], self.read(clean)["colorMode"]), ("new", "new"))
        self.assertEqual(self.read(work)["allowedUrls"], ["https://work.example"])
        self.assertIn("Copilot clean home: up to date", self.run_script("--quiet").stdout)

    def test_creates_a_private_home_and_tells_how_to_log_in(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.clean.stat().st_mode & 0o777, 0o700)
        self.assertIn("/login", result.stdout)
        self.assertEqual(self.read(self.clean / "settings.json")["skillDirectories"], [str(self.global_skills)])
        self.assertNotIn("/login", self.run_script().stdout)

    def test_dry_run_and_other_macs_change_nothing(self):
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would change: created", result.stdout)
        self.assertFalse(self.clean.exists())
        for profile in ("personal", None):
            with self.subTest(profile=profile):
                if profile:
                    self.profile(profile)
                else:
                    (self.home / ".config/dotfiles/profile").unlink()
                self.assertEqual(self.run_script().returncode, 0)
                self.assertFalse(self.clean.exists())
                self.assertEqual(self.check(), [])

    def test_hook_follows_the_work_home(self):
        self.run_script()
        (self.work / "hooks/agent-awake.json").unlink()
        self.assertIn("agent-awake hooks differ", "\n".join(self.check()))
        self.run_script()
        self.assertFalse((self.clean / "hooks/agent-awake.json").exists())

    def test_symbolic_links_neither_hide_the_work_collection_nor_get_replaced(self):
        alias = self.home / "my-skills"
        alias.symlink_to(self.work_skills)
        self.clean.mkdir(parents=True)
        self.write(self.clean / "settings.json", {"skillDirectories": [str(alias)]})
        self.assertIn("registers the work collection", "\n".join(self.check()))
        self.run_script()
        self.assertNotIn(str(alias), self.read(self.clean / "settings.json")["skillDirectories"])

        managed = self.home / "managed-settings.json"
        (self.work / "settings.json").rename(managed)
        (self.work / "settings.json").symlink_to(managed)
        self.write(self.clean / "settings.json", {**self.read(self.clean / "settings.json"), "theme": "light"})
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("is a symbolic link; not rewriting it", result.stderr)
        self.assertTrue((self.work / "settings.json").is_symlink())
        self.assertNotEqual(self.read(managed).get("theme"), "light")

    def test_invalid_settings_are_reported_and_left_alone(self):
        (self.clean).mkdir(parents=True)
        (self.clean / "settings.json").write_text("{not json")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("settings.json is not valid JSON", result.stderr)
        self.assertEqual((self.clean / "settings.json").read_text(), "{not json")

    def test_check_reports_leaks_between_homes_and_missing_access(self):
        self.assertEqual(self.check(), [f"warn\t~/.local/share/dotfiles/copilot-clean is missing (run dotfiles-update)"])
        self.run_script()
        settings = self.read(self.clean / "settings.json")
        self.write(self.clean / "settings.json", {**settings, "skillDirectories": [str(self.work_skills)]})
        work = self.read(self.work / "settings.json")
        self.write(self.work / "settings.json",
                   {**work, "skillDirectories": [str(self.work_skills), str(self.personal_skills)]})
        self.fake("cplt", "echo '[\"/opt/other\"]'")
        self.fake("copilot", "printf 'Options:\\n  --work  something new\\n'")
        warnings = "\n".join(self.check(
            COPILOT_CUSTOM_INSTRUCTIONS_DIRS=f"/elsewhere,{self.home}/.copilot/.github/instructions/"))
        for expected in ("registers the work collection", "does not register ~/.agents/skills",
                         "~/.copilot registers the personal collection", "cplt cannot read",
                         "copilot --help now lists --work", "includes ~/.copilot/.github/instructions"):
            self.assertIn(expected, warnings)
        self.fake("cplt", f"echo '[\"{self.home}/.local/share/dotfiles\"]'")
        self.fake("copilot", "printf 'Options:\\n  --workspace <dir>\\n'")
        warnings = "\n".join(self.check(COPILOT_CUSTOM_INSTRUCTIONS_DIRS="/elsewhere"))
        for unexpected in ("cplt cannot read", "--work", "COPILOT_CUSTOM_INSTRUCTIONS_DIRS"):
            self.assertNotIn(unexpected, warnings)


if __name__ == "__main__":
    unittest.main()
