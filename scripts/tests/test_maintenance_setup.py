"""Isolated tests for cooldown configuration and plugin maintenance."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parents[2]
MOCK_TOOL = r'''
import json
import os
from pathlib import Path
import sys
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["SETUP_TEST_LOG"], "a") as log:
    log.write(json.dumps([name, args]) + "\n")
if name + " " + " ".join(args) == os.environ.get("SETUP_TEST_FAIL"):
    sys.exit("Simulated maintenance failure")
if name == "pnpm" and args[:2] == ["config", "get"]:
    path = Path(os.environ["SETUP_TEST_STATE"])
    print(path.read_text() if path.exists() else "undefined")
elif name == "pnpm" and args[:2] == ["config", "set"]:
    Path(os.environ["SETUP_TEST_STATE"]).write_text(args[3])
elif name == "git" and args[:1] == ["clone"]:
    Path(args[-1]).mkdir(parents=True)
'''


@unittest.skipUnless(shutil.which("zsh"), "zsh is required")
class FzfConfigTests(unittest.TestCase):
    def test_widget_labels_preserve_runtime_match_counts(self):
        with tempfile.TemporaryDirectory(prefix="fzf-config-test-") as directory:
            home = Path(directory)
            plugin = home / ".oh-my-zsh/custom/plugins/fzf-tab/fzf-tab.plugin.zsh"
            plugin.parent.mkdir(parents=True)
            plugin.write_text("")
            result = subprocess.run(
                ["zsh", "-f", "-c", """
                    fzf() { print -r -- ':'; }
                    bindkey() { :; }
                    source "$1"
                    print -r -- "$FZF_CTRL_T_OPTS"
                    print -r -- "$FZF_ALT_C_OPTS"
                    print -r -- "$FZF_CTRL_R_OPTS"
                """, "test", str(REPO / "zsh/conf.d/fzf.zsh")],
                env=dict(os.environ, HOME=directory, ZDOTDIR=directory,
                         FZF_INFO="must not expand while sourcing"),
                text=True, capture_output=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            options = shlex.split(result.stdout)
            commands = [options[index + 1] for index, option in enumerate(options)
                        if option == "--info-command"]
            self.assertEqual(len(commands), 3)
            for label, command in zip(("files", "directories", "history"), commands):
                with self.subTest(label=label):
                    rendered = subprocess.run(
                        ["/bin/sh", "-c", command],
                        env=dict(os.environ, FZF_INFO="12/340"),
                        text=True, capture_output=True, timeout=10,
                    )
                    self.assertEqual(rendered.returncode, 0, rendered.stderr)
                    self.assertEqual(rendered.stdout, f"{label} | 12/340")


@unittest.skipUnless(shutil.which("zsh"), "zsh is required")
class ZloginTests(unittest.TestCase):
    def test_gui_path_uses_fnm_default_instead_of_shell_folder(self):
        with tempfile.TemporaryDirectory(prefix="zlogin-test-") as directory:
            log = Path(directory) / "launchctl.log"
            subprocess.run(
                ["zsh", "-f", "-c", """
                    launchctl() { print -r -- "$*" >> "$LAUNCHCTL_LOG"; }
                    zcompile() { :; }
                    path=(/opt/tool/bin /state/fnm_multishells/7_8/bin
                          /state/fnm_multishells/7_8/bin-extra /opt/homebrew/bin)
                    source "$1"
                """, "test", str(REPO / "zsh/zlogin")],
                env={"HOME": directory, "LAUNCHCTL_LOG": str(log),
                     "FNM_MULTISHELL_PATH": "/state/fnm_multishells/7_8",
                     "FNM_DIR": "/share/fnm", "MANPATH": "/man"},
                text=True, capture_output=True, timeout=10, check=True,
            )
            # zlogin exports in a disowned background job; MANPATH is written last.
            deadline = time.monotonic() + 10
            while "MANPATH" not in (log.read_text() if log.exists() else ""):
                self.assertLess(time.monotonic(), deadline, "launchctl was not called")
                time.sleep(0.05)
            self.assertEqual(log.read_text().splitlines(), [
                "setenv PATH /opt/tool/bin:/share/fnm/aliases/default/bin:"
                "/state/fnm_multishells/7_8/bin-extra:/opt/homebrew/bin",
                "setenv MANPATH /man",
            ])


class InstallConfigTests(unittest.TestCase):
    def test_install_stops_when_home_dotfiles_is_another_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, other, home, bin_dir = (root / name for name in ("clone", "other", "home", "bin"))
            for folder in (base, other, home, bin_dir):
                folder.mkdir()
            shutil.copyfile(REPO / "install", base / "install")
            # A git that fails shows the script got past the guard without running Dotbot.
            (bin_dir / "git").write_text("#!/bin/sh\nexit 3\n")
            (bin_dir / "git").chmod(0o755)
            dotfiles = home / ".dotfiles"
            cases = {
                "another checkout": lambda: dotfiles.mkdir(),
                "link elsewhere": lambda: dotfiles.symlink_to(other),
                "broken link": lambda: dotfiles.symlink_to(root / "missing"),
                "link to this clone": lambda: dotfiles.symlink_to(base),
                "absent": lambda: None,
            }
            for name, make in cases.items():
                with self.subTest(name):
                    make()
                    result = subprocess.run(
                        ["/bin/bash", str(base / "install"), "--no-audit"],
                        env=dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:/usr/bin:/bin"),
                        text=True, capture_output=True, timeout=30,
                    )
                    blocked = name not in ("link to this clone", "absent")
                    self.assertEqual(result.returncode, 1 if blocked else 3, result.stderr)
                    self.assertEqual("is another checkout" in result.stderr, blocked, result.stderr)
                    self.assertEqual([path.name for path in home.iterdir()],
                                     [] if name == "absent" else [".dotfiles"])
                    if dotfiles.is_symlink():
                        dotfiles.unlink()
                    elif dotfiles.exists():
                        dotfiles.rmdir()

    def link_with_dotbot(self, home, base):
        base.mkdir(parents=True)
        shutil.copyfile(REPO / "install.conf.yaml", base / "install.conf.yaml")
        sources = [line.split(":", 1)[1].strip()
                   for line in (REPO / "install.conf.yaml").read_text().splitlines()
                   if line.startswith("    ~/")]
        sources = [source for source in sources if source]
        for source in sources:
            target = base / source
            target.parent.mkdir(parents=True, exist_ok=True)
            if (REPO / source).is_dir():
                target.mkdir()
            else:
                target.write_text("")
        result = subprocess.run(
            [sys.executable, str(REPO / "dotbot/bin/dotbot"), "-d", str(base),
             "-c", str(base / "install.conf.yaml"), "--only", "link"],
            env=dict(os.environ, HOME=str(home)), cwd=base,
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        links = [*home.iterdir(), *(home / ".ssh").iterdir()]
        for source in sources:
            self.assertTrue(any(link.is_symlink() and link.resolve() == base / source
                                for link in links), source)

    def test_dotbot_links_repo_cloned_at_home_dotfiles(self):
        with tempfile.TemporaryDirectory(prefix="dotbot-link-test-") as directory:
            home = Path(directory).resolve()
            self.link_with_dotbot(home, home / ".dotfiles")
            self.assertFalse((home / ".dotfiles").is_symlink())

    def test_dotbot_links_home_dotfiles_to_clone_elsewhere(self):
        with tempfile.TemporaryDirectory(prefix="dotbot-link-test-") as directory:
            home = Path(directory).resolve()
            base = home / "Developer/dotfiles"
            self.link_with_dotbot(home, base)
            self.assertTrue((home / ".dotfiles").is_symlink())
            self.assertEqual((home / ".dotfiles").resolve(), base)


class MaintenanceSetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="maintenance-setup-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for tool in ("grep", "sed", "awk", "head", "tr", "xargs", "dirname", "mv"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.log = self.root / "calls.jsonl"
        self.state = self.root / "pnpm-setting"
        self.env = dict(os.environ, HOME=str(self.home), PATH=str(self.bin),
                        XDG_CONFIG_HOME=str(self.home / ".config"),
                        SETUP_TEST_LOG=str(self.log), SETUP_TEST_STATE=str(self.state))
        for key in ("BASH_ENV", "ENV", "SETUP_TEST_FAIL"):
            self.env.pop(key, None)
        self.npmrc = self.home / ".npmrc"
        self.bunfig = self.home / ".bunfig.toml"

    def install_mock(self, name):
        path = self.bin / name
        path.write_text("#!" + sys.executable + "\n" + MOCK_TOOL)
        path.chmod(0o755)

    def run_script(self, name):
        if self.log.exists():
            self.log.unlink()
        return subprocess.run(
            ["/bin/bash", str(REPO / "scripts" / name)],
            cwd=self.root, env=self.env, text=True, capture_output=True, timeout=10,
        )

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_only_npm_is_configured_when_optional_managers_are_absent(self):
        result = self.run_script("ensure-pm-config.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.npmrc.read_text(), "min-release-age=3\n")
        self.assertFalse(self.bunfig.exists())
        self.assertFalse(self.calls())

    def test_existing_cooldowns_are_idempotent(self):
        self.install_mock("pnpm")
        self.install_mock("bun")
        self.npmrc.write_text("registry=https://registry.example.invalid\nmin-release-age=3\n")
        self.bunfig.write_text('[install]\nminimumReleaseAge = 259200\ncache = true\n')
        self.state.write_text("4320")
        before = (self.npmrc.read_bytes(), self.bunfig.read_bytes())
        for _ in range(2):
            result = self.run_script("ensure-pm-config.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.npmrc.read_bytes(), self.bunfig.read_bytes()), before)
            self.assertEqual(self.calls(), [["pnpm", ["config", "get", "minimumReleaseAge", "--global"]]])

    def test_npm_setting_does_not_match_comments_or_longer_values(self):
        for content in ("# min-release-age=3\n", "min-release-age=30\n"):
            with self.subTest(content=content):
                self.npmrc.write_text(content)
                result = self.run_script("ensure-pm-config.sh")
                self.assertEqual(result.returncode, 0, result.stderr)
                active = [line for line in self.npmrc.read_text().splitlines()
                          if line.startswith("min-release-age=")]
                self.assertEqual(active, ["min-release-age=3"])

    def test_changed_settings_preserve_unrelated_configuration(self):
        self.install_mock("pnpm")
        self.install_mock("bun")
        self.npmrc.write_text("registry=https://registry.example.invalid\nmin-release-age=1\n")
        self.bunfig.write_text('[install]\nminimumReleaseAge = 60\ntrustedDependencies = ["keep"]\n'
                               '[other]\nminimumReleaseAge = 17\n')
        result = self.run_script("ensure-pm-config.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state.read_text(), "4320")
        self.assertIn("registry=https://registry.example.invalid", self.npmrc.read_text())
        self.assertEqual(self.bunfig.read_text(),
                         '[install]\nminimumReleaseAge = 259200\ntrustedDependencies = ["keep"]\n'
                         '[other]\nminimumReleaseAge = 17\n')

    def test_bun_setting_can_be_created_inserted_or_appended(self):
        self.install_mock("bun")
        for content in (None, "[install]", '[other]\nvalue = "keep"\n'):
            with self.subTest(content=content):
                if self.bunfig.exists():
                    self.bunfig.unlink()
                if content is not None:
                    self.bunfig.write_text(content)
                result = self.run_script("ensure-pm-config.sh")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("[install]\nminimumReleaseAge = 259200\n", self.bunfig.read_text())
                if content and content.startswith("[other]"):
                    self.assertTrue(self.bunfig.read_text().startswith(content))

    def test_pnpm_failure_stops_before_success_or_bun_changes(self):
        self.install_mock("pnpm")
        self.install_mock("bun")
        for command in ("get minimumReleaseAge", "set minimumReleaseAge 4320"):
            with self.subTest(command=command):
                self.env["SETUP_TEST_FAIL"] = "pnpm config " + command + " --global"
                result = self.run_script("ensure-pm-config.sh")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Simulated maintenance failure", result.stderr)
                self.assertNotIn("pnpm: set", result.stdout)
                self.assertFalse(self.bunfig.exists())

    def test_plugins_clone_when_missing_and_pull_when_present(self):
        self.install_mock("git")
        result = self.run_script("install-zsh-plugins.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([args[1] for _, args in self.calls()], [
            "https://github.com/robbyrussell/oh-my-zsh.git", "https://github.com/Aloxaf/fzf-tab.git",
        ])
        self.assertTrue(all(args[0] == "clone" for _, args in self.calls()))
        result = self.run_script("install-zsh-plugins.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(all(args[0] == "-C" and args[-1] == "pull" for _, args in self.calls()))

    def test_plugin_failure_stops_before_later_clones(self):
        self.install_mock("git")
        omz = self.home / ".oh-my-zsh"
        plugin = omz / "custom/plugins/fzf-tab"
        for command in (
            "git clone https://github.com/robbyrussell/oh-my-zsh.git " + str(omz),
            "git clone https://github.com/Aloxaf/fzf-tab.git " + str(plugin),
            "git -C " + str(plugin) + " pull",
        ):
            with self.subTest(command=command):
                self.env["SETUP_TEST_FAIL"] = command
                result = self.run_script("install-zsh-plugins.sh")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Simulated maintenance failure", result.stderr)
                self.assertEqual(len(self.calls()), 1)
                if not omz.exists():
                    omz.mkdir()
                else:
                    plugin.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    unittest.main()
