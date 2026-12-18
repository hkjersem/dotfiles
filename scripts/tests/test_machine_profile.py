"""Offline tests for machine profiles, tool updates, and setup/update/audit."""

import json
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
MOCK_TOOL = r'''
import json
import os
from pathlib import Path
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["PROFILE_TEST_LOG"], "a") as log:
    log.write(json.dumps([name, args, os.environ.get("DOTFILES_PROFILE")]) + "\n")
if name + " " + " ".join(args) == os.environ.get("PROFILE_TEST_FAIL"):
    sys.exit("mock failure")
root = Path(os.environ["PROFILE_TEST_ROOT"])
nav = root / "bin/nav-pilot"
formulae = ["bat", "coreutils", "fnm", "fzf", "git-filter-repo", "jq", "mas",
            "python@3.15", "ripgrep", "tree"]
if name == "brew":
    if args == ["--cellar"]:
        print(root / "Cellar")
    elif args == ["--prefix"]:
        print(root)
    elif args[:2] == ["bundle", "install"]:
        if os.environ.get("DOTFILES_PROFILE") == "work" and not nav.exists():
            target = root / "Cellar/nav-pilot/1.0/bin/nav-pilot"
            target.parent.mkdir(parents=True)
            target.write_text(Path(sys.argv[0]).read_text())
            target.chmod(0o755)
            nav.symlink_to(target)
        if os.environ.get("DOTFILES_PROFILE") == "work" and not (root / "bin/gcloud").exists():
            target = root / "share/google-cloud-sdk/bin/gcloud"
            target.parent.mkdir(parents=True)
            target.write_text(Path(sys.argv[0]).read_text())
            target.chmod(0o755)
            (root / "bin/gcloud").symlink_to(target)
    elif args[:2] == ["bundle", "list"]:
        print("\n".join(["bat", "coreutils", "fnm", "fzf", "git-filter-repo",
                         "jq", "mas", "python", "ripgrep", "tree"]))
        if os.environ.get("DOTFILES_PROFILE") == "work":
            print("navikt/tap/nav-pilot")
    elif args == ["list", "--versions", "python"]:
        print("python@3.15 3.15.0")
    elif args[:1] == ["list"]:
        print("\n".join(formulae + (["nav-pilot"] if nav.exists() else [])))
    elif args == ["leaves"]:
        print("\n".join(formulae + (["navikt/tap/nav-pilot"] if nav.exists() else [])))
elif name == "npm" and args[:2] == ["list", "-g"]:
    print("corepack@1.0.0")
'''


class MachineProfileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="machine-profile-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.dotfiles = self.home / ".dotfiles"
        self.dotfiles.mkdir()
        for relative in (
            "Brewfile", "install.conf.yaml", "scripts/audit.sh",
            "scripts/machine-profile.sh", "scripts/lib/tool-updates.sh",
            "scripts/lib/command-line-tools.sh", "scripts/lib/output.sh",
            "macos/install.sh", "macos/applications.sh", "macos/update.sh",
            "zsh/conf.d/omz.zsh",
        ):
            target = self.dotfiles / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / relative, target)
        (self.dotfiles / "scripts/audit-skills.sh").write_text("# unrelated to profile tests\n")
        self.profile = self.home / ".config/dotfiles/profile"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # Isolate command discovery from the real machine's optional tools.
        for tool in ("cat", "mkdir", "mktemp", "mv", "rm", "realpath", "dirname",
                     "basename", "grep", "sed", "awk", "tr", "ls", "readlink", "sort",
                     "uname", "cmp"):
            self.bin.joinpath(tool).symlink_to(shutil.which(tool))
        self.mock = "#!" + sys.executable + "\n" + MOCK_TOOL
        for tool in ("brew", "npm", "fnm", "pnpm", "bash", "zsh", "python3", "softwareupdate",
                     "xcode-select"):
            self.write_mock(self.bin / tool)
        # The updater's cleanup must not delete even isolated fixture data.
        (self.bin / "rm").unlink()
        self.write_mock(self.bin / "rm")
        self.log = self.root / "calls.jsonl"
        self.env = dict(os.environ)
        for key in ("BASH_ENV", "ENV", "DOTFILES_PROFILE"):
            self.env.pop(key, None)
        self.env.update(HOME=str(self.home), PATH=str(self.bin),
                        PROFILE_TEST_ROOT=str(self.root),
                        PROFILE_TEST_LOG=str(self.log),
                        # Keep this Mac's agent-awake installation out of the audit.
                        AGENT_AWAKE_PLIST=str(self.root / "absent.plist"),
                        AGENT_AWAKE_HELPER=str(self.root / "helper.sh"))

    def write_mock(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.mock)
        path.chmod(0o755)

    def run_script(self, relative, *args, env=None):
        return subprocess.run(
            ["/bin/bash", str(self.dotfiles / relative), *args],
            env=env or self.env, cwd=self.root, input="", text=True,
            capture_output=True, timeout=60,
        )

    def set_profile(self, value):
        self.profile.parent.mkdir(parents=True, exist_ok=True)
        self.profile.write_text(value + "\n")

    def run_tool_update(self, tool, env=None):
        return subprocess.run(
            ["/bin/bash", "-c",
             'source "$1/scripts/machine-profile.sh" && ensure_machine_profile '
             '&& source "$1/scripts/lib/tool-updates.sh" && update_installed_tool "$2"',
             "test", str(self.dotfiles), tool],
            env=env or self.env, cwd=self.root, input="", text=True,
            capture_output=True, timeout=60,
        )

    def calls(self, tool=None):
        entries = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return [entry for entry in entries if tool is None or entry[0] == tool]

    def install_nav(self, brew_managed=False):
        if brew_managed:
            target = self.root / "Cellar/nav-pilot/1.0/bin/nav-pilot"
            self.write_mock(target)
            (self.bin / "nav-pilot").symlink_to(target)
        else:
            self.write_mock(self.bin / "nav-pilot")

    def declared_tools(self, profile):
        result = subprocess.run(
            ["/usr/bin/ruby", "--disable-gems", "-e",
             "def brew(name); puts name; end; def cask(name); puts name; end; load ARGV[0]",
             str(self.dotfiles / "Brewfile")],
            env=dict(self.env, DOTFILES_PROFILE=profile), text=True,
            capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_profile_set_show_and_change(self):
        for value in ("personal", "work", "personal"):
            result = self.run_script("scripts/machine-profile.sh", value)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.profile.read_text(), value + "\n")
            self.assertEqual(self.profile.stat().st_mode & 0o777, 0o600)
            result = self.run_script("scripts/machine-profile.sh")
            self.assertEqual(result.stdout.strip(), "Machine profile: " + value)
        self.assertFalse(self.calls("brew"))
        self.assertFalse(self.calls("nav-pilot"))

    def test_noninteractive_missing_profile_fails_before_side_effects(self):
        for script in ("scripts/machine-profile.sh", "macos/install.sh",
                       "macos/applications.sh", "macos/update.sh"):
            with self.subTest(script=script):
                result = self.run_script(script)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("set a machine profile first", result.stderr)
                self.assertFalse(self.profile.exists())
                self.assertFalse(self.calls())

    def test_invalid_inputs_do_not_replace_saved_profile(self):
        self.set_profile("work")
        for args in (("other",), ("work", "personal")):
            result = self.run_script("scripts/machine-profile.sh", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.profile.read_text(), "work\n")

    def test_invalid_saved_profile_is_not_executed_or_defaulted(self):
        for value in ("", "work personal", "work\npersonal",
                      '$(touch "$HOME/executed")'):
            with self.subTest(value=value):
                self.set_profile(value)
                result = self.run_script("macos/update.sh")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid machine profile", result.stderr)
                self.assertFalse(self.home.joinpath("executed").exists())
                self.assertFalse(self.calls())

    def test_profile_write_error_is_explicit(self):
        self.home.joinpath(".config").write_text("not a directory")
        result = self.run_script("scripts/machine-profile.sh", "work")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not save", result.stderr)

    def test_first_interactive_run_retries_and_persists_choice(self):
        try:
            master, slave = pty.openpty()
        except OSError as error:
            self.skipTest(f"Pseudo-terminal unavailable: {error}")
        try:
            process = subprocess.Popen(
                ["/bin/bash", str(self.dotfiles / "scripts/machine-profile.sh")],
                env=self.env, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            )
            os.write(master, b"invalid\npersonal\n")
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertIn("Is this a personal or work machine? [personal/work]", stderr)
            self.assertIn("Please enter personal or work", stderr)
            self.assertIn("Machine profile: personal", stdout)
            self.assertEqual(self.profile.read_text(), "personal\n")
            self.assertEqual(self.run_script("scripts/machine-profile.sh").returncode, 0)
        finally:
            os.close(master)
            os.close(slave)

    def test_brewfile_only_declares_work_tools_for_work(self):
        for profile in ("work", "personal", ""):
            declared = self.declared_tools(profile)
            self.assertEqual("navikt/tap/nav-pilot" in declared, profile == "work")
            self.assertEqual("gcloud-cli" in declared, profile == "work")
            self.assertIn("fnm", declared)

    def test_brewfile_does_not_duplicate_existing_gcloud(self):
        self.write_mock(self.bin / "gcloud")
        self.assertNotIn("gcloud-cli", self.declared_tools("work"))
        self.assertFalse(self.calls("gcloud"))

    def test_native_gcloud_updates_on_both_profiles(self):
        self.write_mock(self.bin / "gcloud")
        for profile in ("personal", "work"):
            self.set_profile(profile)
            if self.log.exists():
                self.log.unlink()
            result = self.run_tool_update("gcloud")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([call[1] for call in self.calls("gcloud")],
                             [["components", "update", "--quiet"]])

    def test_updater_can_skip_os_updates_without_skipping_apps_or_tools(self):
        self.set_profile("personal")
        for tool in ("mas", "sudo"):
            self.write_mock(self.bin / tool)
        with (self.bin / "softwareupdate").open("a") as mock:
            mock.write('\nprint("A restart is required to complete installation.")\n')
        for skip in (False, True):
            with self.subTest(skip_os_updates=skip):
                if self.log.exists():
                    self.log.unlink()
                args = ["--no-defaults"]
                if skip:
                    args.append("--skip-os-updates")
                result = self.run_script("macos/update.sh", *args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(
                    [call[1] for call in self.calls("softwareupdate")],
                    [] if skip else [["-i", "-a"]],
                )
                self.assertEqual("A restart is required" in result.stdout, not skip)
                self.assertFalse(self.calls("sudo"))
                self.assertEqual([call[1] for call in self.calls("mas")], [["upgrade"]])
                self.assertIn(
                    ["brew", ["doctor", "check_clt_minimum_version", "check_clt_up_to_date"], "personal"],
                    self.calls(),
                )
                self.assertIn(["brew", ["upgrade", "--yes"], "personal"], self.calls())
                self.assertIn(
                    ["bash", [str(self.dotfiles / "scripts/audit.sh")], "personal"], self.calls(),
                )

    def test_personal_gcloud_is_updated_by_full_updater(self):
        self.set_profile("personal")
        self.write_mock(self.bin / "gcloud")
        result = self.run_script("macos/update.sh", "--no-defaults")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([call[1] for call in self.calls("gcloud")],
                         [["components", "update", "--quiet"]])
        self.assertEqual(result.stdout.count("Tools & integrations"), 1)

    def test_updater_recovers_when_homebrew_removes_cached_bash(self):
        self.set_profile("personal")
        fallback = self.root / "fallback"
        self.write_mock(fallback / "bash")
        with (self.bin / "brew").open("a") as mock:
            mock.write(
                '\nif args == ["cleanup"]:\n'
                '    (root / "bin/bash").unlink()\n'
            )

        result = self.run_script(
            "macos/update.sh", "--no-defaults",
            env=dict(self.env, PATH=f"{self.bin}:{fallback}"),
        )

        self.assertFalse((self.bin / "bash").exists())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        bash_scripts = [call[1][0] for call in self.calls("bash")]
        for script in ("install-node.sh", "install-zsh-plugins.sh", "audit.sh"):
            self.assertIn(str(self.dotfiles / "scripts" / script), bash_scripts)

    def test_personal_software_heading_is_shared_by_multiple_updates(self):
        self.set_profile("personal")
        self.install_nav()
        self.write_mock(self.bin / "gcloud")
        result = self.run_script("macos/update.sh", "--no-defaults")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("Tools & integrations"), 1)
        self.assertTrue(self.calls("nav-pilot"))
        self.assertTrue(self.calls("gcloud"))

    def test_brew_gcloud_uses_greedy_cask_upgrade_on_either_profile(self):
        for location in ("share/google-cloud-sdk/bin/gcloud",
                         "Caskroom/gcloud-cli/1.0/bin/gcloud",
                         "Caskroom/google-cloud-sdk/1.0/bin/gcloud"):
            target = self.root / location
            self.write_mock(target)
            link = self.bin / "gcloud"
            if link.is_symlink():
                link.unlink()
            link.symlink_to(target)
            for profile in ("personal", "work"):
                with self.subTest(location=location, profile=profile):
                    self.set_profile(profile)
                    if self.log.exists():
                        self.log.unlink()
                    result = self.run_tool_update("gcloud")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(["brew", ["upgrade", "--cask", "--greedy", "gcloud-cli"],
                                   profile], self.calls())
                    self.assertFalse(self.calls("gcloud"))

    def test_missing_gcloud_skips_personal_but_errors_for_work(self):
        for profile in ("personal", "work"):
            self.set_profile(profile)
            result = self.run_tool_update("gcloud")
            self.assertEqual(result.returncode, 0 if profile == "personal" else 1)
            if profile == "work":
                self.assertIn("gcloud is missing", result.stderr)
            self.assertFalse(self.calls())

    def test_gcloud_failures_are_reported(self):
        self.set_profile("personal")
        self.write_mock(self.bin / "gcloud")
        result = self.run_tool_update("gcloud", env=dict(
            self.env, PROFILE_TEST_FAIL="gcloud components update --quiet"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Error: gcloud component update failed", result.stderr)
        (self.bin / "gcloud").unlink()
        target = self.root / "share/google-cloud-sdk/bin/gcloud"
        self.write_mock(target)
        (self.bin / "gcloud").symlink_to(target)
        result = self.run_tool_update("gcloud", env=dict(
            self.env, PROFILE_TEST_FAIL="brew upgrade --cask --greedy gcloud-cli"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Error: Homebrew gcloud upgrade failed", result.stderr)

    def test_updater_installs_only_on_work_profile(self):
        for profile in ("personal", "work"):
            with self.subTest(profile=profile):
                self.set_profile(profile)
                if self.log.exists():
                    self.log.unlink()
                result = self.run_script("macos/update.sh", "--no-defaults",
                                         env=dict(self.env, DOTFILES_PROFILE="wrong"))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(all(call[2] == profile for call in self.calls("brew")))
                self.assertEqual((self.bin / "nav-pilot").exists(), profile == "work")
                self.assertEqual((self.bin / "gcloud").exists(), profile == "work")
                self.assertEqual([call[1] for call in self.calls("nav-pilot")],
                                 [["sync", "--apply"]] if profile == "work" else [])
                self.assertEqual(result.stdout.count("Tools & integrations"), 1)

    def test_missing_optional_clis_skip_on_both_profiles(self):
        for profile in ("personal", "work"):
            self.set_profile(profile)
            for tool in ("claude", "copilot", "codex"):
                with self.subTest(profile=profile, tool=tool):
                    result = self.run_tool_update(tool)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertFalse(self.calls())

    def test_native_clis_update_on_both_profiles(self):
        tools = ("claude", "copilot", "codex")
        for tool in tools:
            self.write_mock(self.bin / tool)
        for profile in ("personal", "work"):
            with self.subTest(profile=profile):
                self.set_profile(profile)
                if self.log.exists():
                    self.log.unlink()
                result = self.run_script("macos/update.sh", "--no-defaults")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                for tool in tools:
                    self.assertEqual([call[1] for call in self.calls(tool)], [["update"]])
                for label in ("Claude Code", "GitHub Copilot CLI", "Codex"):
                    self.assertIn(label, result.stdout)

    def test_brew_clis_skip_native_update_except_copilot(self):
        for profile in ("personal", "work"):
            self.set_profile(profile)
            for location in ("Cellar", "Caskroom"):
                for tool in ("claude", "copilot", "codex"):
                    with self.subTest(profile=profile, location=location, tool=tool):
                        target = self.root / location / tool / "1.0/bin" / tool
                        self.write_mock(target)
                        executable = self.bin / tool
                        if executable.is_symlink():
                            executable.unlink()
                        executable.symlink_to(target)
                        if self.log.exists():
                            self.log.unlink()
                        result = self.run_tool_update(tool)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        expected = [["update"]] if tool == "copilot" else []
                        self.assertEqual([call[1] for call in self.calls(tool)], expected)
                        if tool != "copilot":
                            self.assertEqual(result.stdout, "")

    def assert_failed_step_reported(self, result, label):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Done. Enjoy", result.stdout)
        self.assertIn("Not counted as a completed update", result.stdout)
        self.assertIn(label, result.stdout.split("Not counted as a completed update", 1)[1])
        self.assertIn(["bash", [str(self.dotfiles / "scripts/audit.sh")], "personal"],
                      self.calls())

    def test_cli_update_failure_is_reported_after_later_updates(self):
        self.set_profile("personal")
        tools = ("claude", "copilot", "codex")
        labels = ("Claude Code", "Copilot CLI", "Codex")
        for tool in tools:
            self.write_mock(self.bin / tool)
        for tool, label in zip(tools, labels):
            with self.subTest(tool=tool):
                if self.log.exists():
                    self.log.unlink()
                result = self.run_script(
                    "macos/update.sh", "--no-defaults",
                    env=dict(self.env, PROFILE_TEST_FAIL=tool + " update"),
                )
                self.assertIn("update failed", result.stderr)
                self.assert_failed_step_reported(result, label)
                for other in tools:
                    self.assertEqual([call[1] for call in self.calls(other)], [["update"]])

    def test_existing_native_nav_upgrades_and_syncs_on_both_profiles(self):
        self.install_nav()
        for profile in ("personal", "work"):
            self.set_profile(profile)
            if self.log.exists():
                self.log.unlink()
            result = self.run_tool_update("nav-pilot")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([call[1] for call in self.calls("nav-pilot")],
                             [["upgrade"], ["sync", "--apply"]])

    def test_personal_brew_nav_updates_via_brew_then_syncs(self):
        self.set_profile("personal")
        self.install_nav(brew_managed=True)
        result = self.run_script("macos/update.sh", "--no-defaults")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        self.assertIn(["brew", ["upgrade", "--yes"], "personal"], calls)
        self.assertEqual([call[1] for call in self.calls("nav-pilot")], [["sync", "--apply"]])
        self.assertLess(calls.index(["brew", ["upgrade", "--yes"], "personal"]),
                        calls.index(["nav-pilot", ["sync", "--apply"], "personal"]))

    def test_missing_work_nav_is_not_silently_ignored(self):
        self.set_profile("work")
        result = self.run_tool_update("nav-pilot")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Nav Pilot is missing", result.stderr)

    def test_missing_personal_nav_is_not_installed(self):
        self.set_profile("personal")
        result = self.run_tool_update("nav-pilot")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.calls())

    def test_brew_failure_is_reported_after_later_updates(self):
        self.set_profile("personal")
        self.install_nav(brew_managed=True)
        for failure in (
            f"brew bundle install --file={self.dotfiles}/Brewfile --quiet",
            "brew upgrade --yes",
        ):
            with self.subTest(failure=failure):
                if self.log.exists():
                    self.log.unlink()
                result = self.run_script("macos/update.sh", "--no-defaults",
                                         env=dict(self.env, PROFILE_TEST_FAIL=failure))
                self.assertIn("mock failure", result.stderr)
                self.assert_failed_step_reported(result, " ".join(failure.split()[:2]))
                self.assertEqual([call[1] for call in self.calls("nav-pilot")],
                                 [["sync", "--apply"]])

    def test_profile_tool_failure_still_updates_later_tools(self):
        self.set_profile("personal")
        self.install_nav()
        self.write_mock(self.bin / "gcloud")
        result = self.run_script("macos/update.sh", "--no-defaults",
                                 env=dict(self.env, PROFILE_TEST_FAIL="nav-pilot upgrade"))
        self.assert_failed_step_reported(result, "profile tools")
        self.assertEqual([call[1] for call in self.calls("gcloud")],
                         [["components", "update", "--quiet"]])

    def test_cooldown_failure_stops_updater_before_package_updates(self):
        self.set_profile("personal")
        script = str(self.dotfiles / "scripts/ensure-pm-config.sh")
        result = self.run_script(
            "macos/update.sh", "--no-defaults",
            env=dict(self.env, PROFILE_TEST_FAIL="bash " + script),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mock failure", result.stderr)
        self.assertNotIn("Done. Enjoy", result.stdout)
        self.assertEqual(self.calls()[-1][:2], ["bash", [script]])

    def test_zsh_plugin_failure_is_reported_after_later_updates(self):
        self.set_profile("personal")
        failure = "bash " + str(self.dotfiles / "scripts/install-zsh-plugins.sh")
        result = self.run_script(
            "macos/update.sh", "--no-defaults",
            env=dict(self.env, PROFILE_TEST_FAIL=failure),
        )
        self.assertIn("mock failure", result.stderr)
        self.assert_failed_step_reported(result, "Zsh plugins")

    def test_skills_failure_stops_skills_chain_but_not_updater(self):
        self.set_profile("personal")
        (self.dotfiles / "agents/skills").mkdir(parents=True)
        self.write_mock(self.bin / "npx")
        for failure in (
            f"bash {self.dotfiles}/scripts/sync-agent-skills.sh --quiet",
            "npx -y skills update -g",
            f"bash {self.dotfiles}/scripts/sync-agent-skills.sh --update",
            f"bash {self.dotfiles}/scripts/audit-skills.sh --fix-symlinks --fix-lockfile --quiet",
        ):
            with self.subTest(failure=failure):
                if self.log.exists():
                    self.log.unlink()
                result = self.run_script(
                    "macos/update.sh", "--no-defaults",
                    env=dict(self.env, PROFILE_TEST_FAIL=failure),
                )
                self.assertIn("mock failure", result.stderr)
                self.assert_failed_step_reported(result, "skills")
                skills_calls = [call for call in self.calls()
                                if "skills" in " ".join(call[1])
                                and "sync-copilot" not in " ".join(call[1])]
                last = skills_calls[-1]
                self.assertEqual(last[0] + " " + " ".join(last[1]), failure)
                self.assertIn(["bash", [str(self.dotfiles / "scripts/sync-agent-instructions.sh"),
                                        "--quiet"], "personal"], self.calls())

    def test_upgrade_and_sync_failures_are_reported(self):
        self.set_profile("personal")
        self.install_nav()
        for failure in ("nav-pilot upgrade", "nav-pilot sync --apply"):
            if self.log.exists():
                self.log.unlink()
            result = self.run_tool_update("nav-pilot",
                                          env=dict(self.env, PROFILE_TEST_FAIL=failure))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Error: Nav Pilot", result.stderr)
            if failure.endswith("upgrade"):
                self.assertEqual([call[1] for call in self.calls("nav-pilot")], [["upgrade"]])

    def test_audit_is_read_only_and_personal_note_is_not_a_warning(self):
        missing = self.run_script("scripts/audit.sh")
        self.assertIn("Machine profile is not set", missing.stdout)
        self.assertFalse(self.profile.exists())
        self.set_profile("personal")
        self.install_nav(brew_managed=True)
        self.write_mock(self.bin / "gcloud")
        result = self.run_script("scripts/audit.sh")
        section = result.stdout.split("Machine profile", 1)[1].split("Symlinks", 1)[0]
        self.assertIn("Nav Pilot is installed on this personal machine", section)
        self.assertIn("gcloud is installed on this personal machine", section)
        self.assertNotIn("  ! ", section)
        self.assertNotIn("  ✗ ", section)
        self.assertNotIn("nav-pilot (installed but not", result.stdout)
        self.assertFalse(self.calls("nav-pilot"))
        self.assertFalse(self.calls("gcloud"))
        self.assertEqual(self.profile.read_text(), "personal\n")

    def test_audit_checks_the_agent_awake_helper_only_where_it_is_installed(self):
        self.assertNotIn("agent-awake", self.run_script("scripts/audit.sh").stdout)
        Path(self.env["AGENT_AWAKE_PLIST"]).write_text("installed")
        repository = self.dotfiles / "scripts/agent-awake-daemon.sh"
        repository.write_text("version 2\n")
        helper = Path(self.env["AGENT_AWAKE_HELPER"])
        for installed, expected in (("version 1\n", ["  ! Root helper outdated (run agent-awake --install)"]),
                                    ("version 2\n", ["  ✓ All checks passed"])):
            with self.subTest(installed=installed):
                helper.write_text(installed)
                section = self.run_script("scripts/audit.sh").stdout.split("─ agent-awake ", 1)[1]
                self.assertEqual(section.split("\n─", 1)[0].splitlines()[1:], expected)

    def test_audit_recognizes_homebrew_python_alias(self):
        result = self.run_script("scripts/audit.sh")
        section = result.stdout.split("Brew Formulae", 1)[1].split("Oh-my-zsh Plugins", 1)[0]

        self.assertIn("All checks passed", section)
        self.assertNotIn("python (in Brewfile but not installed)", section)
        self.assertNotIn("python@3.15 (installed but not in Brewfile)", section)

    def test_audit_warns_when_a_custom_plugin_overrides_a_built_in_one(self):
        omz = self.home / ".oh-my-zsh"
        (omz / "plugins/zsh-autosuggestions").mkdir(parents=True)
        for override, expected in ((False, "✓ zsh-autosuggestions (built-in)"),
                                   (True, "! zsh-autosuggestions (a copy in ~/.oh-my-zsh/custom/plugins "
                                          "overrides the built-in one)")):
            with self.subTest(override=override):
                if override:
                    (omz / "custom/plugins/zsh-autosuggestions").mkdir(parents=True)
                result = self.run_script("scripts/audit.sh")
                section = result.stdout.split("Oh-my-zsh Plugins", 1)[1].split("\n─", 1)[0]
                self.assertIn(expected, section)

    def test_audit_only_shows_profile_when_expected_tools_are_present(self):
        for profile in ("personal", "work"):
            with self.subTest(profile=profile):
                self.set_profile(profile)
                if profile == "work":
                    self.install_nav(brew_managed=True)
                    self.write_mock(self.bin / "gcloud")
                result = self.run_script("scripts/audit.sh")
                section = result.stdout.split("Machine profile", 1)[1].split("Symlinks", 1)[0]
                lines = [line for line in section.splitlines() if line.startswith("  ")]
                self.assertEqual(lines, ["  • Profile: " + profile])
                self.assertFalse(self.calls("nav-pilot"))
                self.assertFalse(self.calls("gcloud"))

    def test_audit_reports_copilot_homes_only_where_copilot_is_installed(self):
        self.set_profile("work")
        (self.home / ".copilot").mkdir()
        self.assertNotIn("Copilot homes", self.run_script("scripts/audit.sh").stdout)
        for relative in ("scripts/sync-copilot-clean-home.py", "scripts/lib/copilot_homes.py",
                         "scripts/lib/command_help.py", "scripts/lib/output.py", "scripts/lib/run_cadence.py",
                         "agents/mcp/personal.json"):
            target = self.dotfiles / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / relative, target)
        self.bin.joinpath("python3").unlink()
        self.bin.joinpath("python3").symlink_to(sys.executable)
        self.write_mock(self.bin / "copilot")
        section = self.run_script("scripts/audit.sh").stdout.split("─ Copilot homes ", 1)[1].split("\n─", 1)[0]
        self.assertIn("  ! ~/.local/share/dotfiles/copilot-clean is missing (run dotfiles-update)", section)
        (self.dotfiles / "scripts/lib/copilot_homes.py").write_text("raise SystemExit('broken')\n")
        section = self.run_script("scripts/audit.sh").stdout.split("─ Copilot homes ", 1)[1].split("\n─", 1)[0]
        self.assertIn("  ✗ Copilot home check failed: broken", section)

    def test_audit_warns_when_work_nav_is_missing(self):
        self.set_profile("work")
        result = self.run_script("scripts/audit.sh")
        section = result.stdout.split("Machine profile", 1)[1].split("Symlinks", 1)[0]
        self.assertIn("Nav Pilot is missing", section)
        self.assertIn("gcloud is missing", section)
        self.assertIn("  ! ", section)
        self.assertNotIn("  ✗ ", section)
        self.assertFalse((self.bin / "nav-pilot").exists())

    def test_audit_reports_invalid_profile_without_replacing_it(self):
        self.set_profile("invalid")
        result = self.run_script("scripts/audit.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Machine profile could not be loaded", result.stdout)
        self.assertEqual(self.profile.read_text(), "invalid\n")


if __name__ == "__main__":
    unittest.main()
