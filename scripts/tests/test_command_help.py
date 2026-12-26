"""Tests that every dotfiles command has safe --help output, and that zsh completes and highlights its flags."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
ALIASES = REPO / "bash" / "aliases"
COMPLETIONS = REPO / "zsh" / "conf.d" / "completions.zsh"
FLAG_HIGHLIGHT = REPO / "zsh" / "conf.d" / "flag-highlight.zsh"
ZSH_COMMANDS = ("history-delete",)
SCRIPT_FUNCTION = re.compile(
    r'^([\w-]+)\(\) \{ (?:bash|python3) "\$HOME/\.dotfiles/(?:scripts|macos)/[^"]+"'
    r'(?: --[\w-]+)* "\$@"; \}$', re.M)
# Tools a help request must never run.
TOOLS = ("bun", "corepack", "fnm", "git", "node", "npm", "npx", "pnpm",
         "softwareupdate", "mas", "brew", "sudo", "osascript", "defaults", "docker")


def script_commands():
    return sorted(SCRIPT_FUNCTION.findall(ALIASES.read_text()))


def completed_commands():
    match = re.search(r"^typeset -ga dotfiles_commands=\(([^)]*)\)", COMPLETIONS.read_text(), re.M)
    return sorted(match.group(1).split()) if match else []


class Sandbox:
    """An isolated HOME linking this repository, a project folder, and failing stand-ins for TOOLS."""

    def __init__(self, root):
        self.root = Path(root)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".dotfiles").symlink_to(REPO, target_is_directory=True)
        (self.home / ".aliases").symlink_to(ALIASES)
        self.project = self.root / "project"
        (self.project / "node_modules" / "left").mkdir(parents=True)
        (self.project / "notes.txt").write_text("kept\n")
        self.calls = self.root / "tool-calls"
        tools = self.root / "bin"
        tools.mkdir()
        for tool in TOOLS:
            path = tools / tool
            path.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{self.calls}"\nexit 1\n')
            path.chmod(0o755)
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join([str(tools), str(Path(sys.executable).parent), "/usr/bin", "/bin"]),
            "TERM": "xterm",
            "LANG": "en_US.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def files(self):
        return sorted(str(p.relative_to(self.project)) for p in self.project.rglob("*"))

    def tool_calls(self):
        return self.calls.read_text() if self.calls.exists() else ""


class CommandHelpTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("zsh"), "zsh is required")
    def test_sudo_expands_aliases_without_forwarding_zsh_modifiers(self):
        cases = (
            ("sudo ll", ["ls", "-lA"]),
            ('sudo cp "source file" "destination file"', ["cp", "source file", "destination file"]),
            ("sudo literal '*'", ["ls", "*"]),
            ("sudo -n /usr/bin/true", ["-n", "/usr/bin/true"]),
            ("sudo --help", ["--help"]),
            ("sudo", []),
        )
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            (sandbox.root / "bin/sudo").write_text(
                '#!/bin/sh\nfor arg do printf "%s\\n" "$arg"; done\nexit 23\n'
            )
            for command, expected in cases:
                with self.subTest(command=command):
                    result = subprocess.run(
                        [shutil.which("zsh"), "-f"],
                        input='alias sudo="sudo "\n'
                              'alias cp="nocorrect cp"\n'
                              'alias literal="noglob nocorrect ls"\n'
                              'source "$HOME/.aliases"\n'
                              'source "$HOME/.aliases"\n'
                              + command + "\n",
                        cwd=sandbox.project, env=sandbox.env,
                        capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 23, result.stderr)
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_every_script_command_is_completed(self):
        self.assertGreater(len(script_commands()), 10)
        self.assertTrue({
            "dotfiles-update", "dotfiles-install", "dotfiles-defaults",
            "dotfiles-audit", "dotfiles-profile",
        }.issubset(script_commands()))
        self.assertEqual(completed_commands(), sorted([*script_commands(), *ZSH_COMMANDS]))

    def test_help_prints_usage_without_running_tools_or_changing_files(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            before = sandbox.files()
            for command in script_commands():
                for flag in ("--help", "-h"):
                    with self.subTest(command=command, flag=flag):
                        result = subprocess.run(
                            ["/bin/bash", "-c", f'source "$HOME/.aliases"\n{command} {flag}'],
                            cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True,
                            stdin=subprocess.DEVNULL, timeout=30,
                        )
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertRegex(result.stdout, r"(?i)^usage: ")
                        # _gnu_generic only finds flags on indented lines that start with a dash.
                        self.assertRegex(result.stdout, r"(?m)^\s+(-\w, )?--help\b")
                        self.assertEqual(sandbox.tool_calls(), "")
                        self.assertEqual(sandbox.files(), before)

    def test_search_help_is_offline_and_rg_remains_native(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            native = sandbox.root / "bin/rg"
            native.write_text(f'#!/bin/sh\necho "native rg" >> "{sandbox.calls}"\nexit 23\n')
            native.chmod(0o755)
            help_result = subprocess.run(
                ["/bin/bash", "-c", 'source "$HOME/.aliases"; search --help'],
                cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertIn("  --no-clean", help_result.stdout)
            self.assertRegex(help_result.stdout, r"(?m)^  -M(?: WIDTH)?, --max-columns WIDTH\b")
            self.assertEqual(sandbox.tool_calls(), "")
            native_result = subprocess.run(
                ["/bin/bash", "-c", 'source "$HOME/.aliases"; rg native-check'],
                cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(native_result.returncode, 23)
            self.assertEqual(sandbox.tool_calls(), "native rg\n")

    def test_symlink_creates_absolute_folder_link_and_refuses_existing_destinations(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            source = sandbox.project / "source folder"
            source.mkdir()
            (source / "data").write_text("original")
            destination = sandbox.project / "link folder"

            def run(*args):
                return subprocess.run(
                    ["/bin/bash", "-c", 'source "$HOME/.aliases"; symlink "$@"',
                     "symlink", *args],
                    cwd=sandbox.project, env=sandbox.env,
                    capture_output=True, text=True, timeout=10,
                )

            result = run("source folder", "link folder")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(destination.is_symlink())
            self.assertEqual(os.readlink(destination), str(source.resolve()))
            self.assertEqual((destination / "data").read_text(), "original")

            (sandbox.project / "existing").mkdir()
            (sandbox.project / "existing-file").write_text("keep")
            (sandbox.project / "broken").symlink_to("missing")
            for name in ("link folder", "existing", "existing-file", "broken"):
                with self.subTest(destination=name):
                    result = run("source folder", name)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Error:", result.stderr)
            self.assertEqual(list((sandbox.project / "existing").iterdir()), [])
            self.assertEqual((sandbox.project / "existing-file").read_text(), "keep")
            self.assertEqual(os.readlink(sandbox.project / "broken"), "missing")
            self.assertEqual(os.readlink(destination), str(source.resolve()))

            for name in ("missing", "existing-file", ""):
                with self.subTest(source=name):
                    result = run(name, "new-link")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Error:", result.stderr)
                    self.assertFalse((sandbox.project / "new-link").is_symlink())

            result = run("source folder", "missing-parent/link")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Error:", result.stderr)

    def test_help_renderer_failures_are_reported_without_running_tools_or_changing_files(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            python = sandbox.root / "bin/python3"
            python.write_text('#!/bin/sh\nprintf "Help renderer failed\\n" >&2\nexit 7\n')
            python.chmod(0o755)
            before = sandbox.files()
            for command in script_commands():
                with self.subTest(command=command):
                    result = subprocess.run(
                        ["/bin/bash", "-c", f'source "$HOME/.aliases"\n{command} --help'],
                        cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True,
                        stdin=subprocess.DEVNULL, timeout=30,
                    )
                    self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
                    self.assertIn("Help renderer failed", result.stderr)
                    self.assertEqual(sandbox.tool_calls(), "")
                    self.assertEqual(sandbox.files(), before)

    def run_wipe(self, sandbox, *args):
        return subprocess.run(
            ["/bin/bash", "-c", 'source "$HOME/.aliases"\nwipe "$@"', "wipe", *args],
            cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True, timeout=30,
        )

    def test_wipe_shows_help_or_rejects_unknown_options_without_deleting(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            (sandbox.project / "build").mkdir()
            before = sandbox.files()
            for args in (("build", "--help"), ("build", "-h"), ("--dir", "build", "-h")):
                with self.subTest(args=args):
                    result = self.run_wipe(sandbox, *args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertRegex(result.stdout, r"^Usage: wipe ")
                    self.assertEqual(sandbox.files(), before)
            for args in (("build", "--dirs"), ("--dir", "build"), ("build", "--dir", "extra")):
                with self.subTest(args=args):
                    result = self.run_wipe(sandbox, *args)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("Usage: wipe", result.stderr)
                    self.assertEqual(sandbox.files(), before)

    def test_dotfiles_update_shows_help_or_rejects_unknown_options_without_updating(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)

            def run(*args):
                return subprocess.run(
                    ["/bin/bash", "-c", 'shopt -s expand_aliases\nsource "$HOME/.aliases"\ndotfiles-update "$@"',
                     "dotfiles-update", *args],
                    cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True,
                    stdin=subprocess.DEVNULL, timeout=30,
                )

            for flag in ("--help", "-h"):
                with self.subTest(flag=flag):
                    result = run(flag)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertRegex(result.stdout, r"^Usage: dotfiles-update")
            result = run("--nodefaults")
            self.assertEqual(result.returncode, 2)
            self.assertIn("unknown option: --nodefaults", result.stderr)
            self.assertEqual(sandbox.tool_calls(), "")
            self.assertFalse((sandbox.home / ".config" / "dotfiles" / "profile").exists())

    def test_wipe_deletes_matching_folders_outside_node_modules(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            (sandbox.project / "build").mkdir()
            (sandbox.project / "app" / "build").mkdir(parents=True)
            (sandbox.project / "node_modules" / "build").mkdir()
            result = self.run_wipe(sandbox, "build")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sandbox.files(), [
                "app", "node_modules", "node_modules/build", "node_modules/left", "notes.txt"])

    def test_dotfiles_install_runs_setup_in_order_and_stops_on_failure(self):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            expected = [
                f"{sandbox.home}/.dotfiles/scripts/machine-profile.sh",
                f"{sandbox.home}/.dotfiles/install --no-audit",
                f"{sandbox.home}/.dotfiles/macos/install.sh --no-defaults",
            ]
            mock = sandbox.root / "bin" / "bash"
            mock.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" >> "$INSTALL_CALLS"\n'
                '[ "$*" != "$INSTALL_FAIL" ] || exit 7\n'
            )
            mock.chmod(0o755)
            for failure in ("", *expected):
                with self.subTest(failure=failure):
                    if sandbox.calls.exists():
                        sandbox.calls.unlink()
                    result = subprocess.run(
                        ["/bin/bash", str(REPO / "scripts/dotfiles-install.sh")],
                        cwd=sandbox.project,
                        env={**sandbox.env, "INSTALL_CALLS": str(sandbox.calls), "INSTALL_FAIL": failure},
                        capture_output=True, text=True, timeout=30,
                    )
                    self.assertEqual(result.returncode, 7 if failure else 0, result.stderr)
                    count = expected.index(failure) + 1 if failure else len(expected)
                    self.assertEqual(sandbox.tool_calls().splitlines(), expected[:count])


@unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
class CompletionTests(unittest.TestCase):
    # Replaces compadd to print the offered matches, and binds ^X to clear the line and print an end marker,
    # as in zsh-capture-completion.
    ZSHRC = r"""
unsetopt PROMPT_SP
PS1= RPROMPT=
autoload -Uz compinit && compinit -u -d "$ZDOTDIR/.zcompdump"
source {aliases_zsh}
source "$HOME/.dotfiles/zsh/conf.d/history.zsh"
HISTFILE= SAVEHIST=0
source {completions}
compadd() {{
  [[ ${{@[1,(i)(-|--)]}} == *-(O|A|D)\ * ]] && {{ builtin compadd "$@"; return; }}
  typeset -a hits; builtin compadd -A hits "$@"
  (( $#hits )) && print -l -- ${{hits/#/HIT:}}
}}
finish() {{ BUFFER=; print -n -- $'\n<END>\n'; }}
zle -C capture-complete complete-word _main_complete
zle -N finish
bindkey '^I' capture-complete
bindkey '^X' finish
"""
    DRIVER = r"""
zmodload zsh/zpty
zpty z zsh -i
suffix=$1
shift
for command in "$@"; do
  zpty -w -n z "$command$suffix"$'\t\x18'
  print -r -- "CMD:$command"
  while zpty -r z line; do
    [[ $line == *'<END>'* ]] && break
    print -r -- "${line//$'\r'/}"
  done
done
zpty -d z
"""

    def complete(self, commands, suffix=" --", native_git=False, files=None, cwd="."):
        """Return the completions zsh offers after each command and suffix.

        files maps project-relative paths to text, or to a dict written as JSON.
        """
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            for name, content in (files or {}).items():
                path = sandbox.project / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content if isinstance(content, str) else json.dumps(content))
            if native_git:
                (sandbox.root / "bin/git").unlink()
                sandbox.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
                for args in (
                    ("-c", "init.templateDir=", "init", "-q"),
                    ("-c", "user.name=Completion", "-c", "user.email=completion@example.invalid",
                     "-c", "core.hooksPath=/dev/null", "commit", "--allow-empty", "-qm", "Fixture"),
                ):
                    subprocess.run(["git", *args], cwd=sandbox.project, env=sandbox.env,
                                   check=True, capture_output=True)
            zdotdir = sandbox.root / "zdotdir"
            zdotdir.mkdir()
            (zdotdir / ".zshrc").write_text(self.ZSHRC.format(
                aliases_zsh=REPO / "zsh" / "conf.d" / "aliases.zsh", completions=COMPLETIONS))
            driver = sandbox.root / "driver.zsh"
            driver.write_text(self.DRIVER)
            result = subprocess.run(
                ["zsh", "-f", str(driver), suffix, *commands], cwd=sandbox.project / cwd,
                env={**sandbox.env, "ZDOTDIR": str(zdotdir)}, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(sandbox.tool_calls(), "")
        offered, current = {}, None
        for line in result.stdout.splitlines():
            if line.startswith("CMD:"):
                current = offered.setdefault(line[4:], set())
            elif "HIT:" in line and current is not None:
                current.add(line.split("HIT:", 1)[1].strip())
        return offered

    def test_history_delete_flags_are_completed(self):
        offered = self.complete(["history-delete"])
        self.assertEqual(offered["history-delete"], {"--help"})

    def test_git_amend_date_completes_flags_and_shared_duration_units(self):
        flags = self.complete(["git"], " amend-date --", native_git=True)["git"]
        self.assertEqual(flags, {"--help", "--shift", "--relative"})
        for suffix in (" amend-date ", " amend-date --shift ", " amend-date --relative "):
            with self.subTest(suffix=suffix):
                offered = self.complete(["git"], suffix, native_git=True)["git"]
                self.assertTrue({"24h", "7d", "2w"}.issubset(offered), offered)
                if suffix == " amend-date ":
                    self.assertIn("verify", offered)
                numbered = self.complete(["git"], suffix + "1", native_git=True)["git"]
                self.assertTrue({"1m", "1h", "1d", "1w"}.issubset(numbered), numbered)
                commits = self.complete(["git"], suffix + "1d ", native_git=True)["git"]
                self.assertIn("HEAD", commits)
                self.assertTrue(any(re.fullmatch(r"[0-9a-f]{7,40}", item) for item in commits), commits)
        self.assertFalse(self.complete(["git"], " amend-date verify ", native_git=True)["git"])

    def test_profile_names_are_completed_only_for_the_first_argument(self):
        for suffix, expected in (
            (" ", {"personal", "work"}),
            (" p", {"personal"}),
            (" w", {"work"}),
            (" personal ", set()),
        ):
            with self.subTest(suffix=suffix):
                offered = self.complete(["dotfiles-profile"], suffix)["dotfiles-profile"]
                self.assertEqual(offered & {"personal", "work"}, expected)

    def test_work_context_completes_kinds_after_set_and_folders_elsewhere(self):
        files = {"folder/keep.txt": "", "notes.txt": ""}
        for suffix, expected, absent in (
            (" --set ", {"personal", "work"}, {"folder", "notes.txt"}),
            (" -s w", {"work"}, {"personal"}),
            (" --set work ", {"folder"}, {"notes.txt", "work"}),
            (" ", {"folder"}, {"notes.txt", "work"}),
        ):
            with self.subTest(suffix=suffix):
                offered = self.complete(["work-context"], suffix, files=files)["work-context"]
                self.assertTrue(expected.issubset(offered), offered)
                self.assertFalse(absent & offered, offered)
        flags = self.complete(["work-context"])["work-context"]
        self.assertTrue({"--set", "--unset", "--apply", "--list"}.issubset(flags), flags)

    def test_status_completes_log_names_after_tail_and_flags_elsewhere(self):
        self.assertEqual(self.complete(["dotfiles-status"], " --tail ")["dotfiles-status"],
                         {"runs", "events", "codex-resume", "agent-awake"})
        self.assertEqual(self.complete(["dotfiles-status"], " --")["dotfiles-status"], {"--all", "--tail", "--help"})

    def test_pm_completes_package_scripts_without_running_project_commands(self):
        manifest = {"scripts": {
            "build": "node build.js",
            "lint:check": "eslint .",
            "refresh-base-images": "node scripts/refresh-base-images.mjs",
        }}
        for suffix, expected in (
            (" run ", set(manifest["scripts"])),
            (" run ref", {"refresh-base-images"}),
        ):
            with self.subTest(suffix=suffix):
                offered = self.complete(["pm"], suffix, files={"package.json": manifest})["pm"]
                self.assertEqual(offered, expected)

    PNPM_WORKSPACE = {
        "package.json": {"packageManager": "pnpm@10.29.0",
                         "devDependencies": {"typescript": "^5.9.0"}},
        "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
        "packages/web/package.json": {"name": "web",
                                      "dependencies": {"react": "^19.0.0", "@navikt/ds-react": "^8.0.0"}},
        "packages/api/package.json": {"name": "api", "peerDependencies": {"zod": "^4.0.0"}},
    }

    def test_pmu_completes_dependencies_from_the_whole_workspace(self):
        everything = {"typescript", "react", "@navikt/ds-react", "zod"}
        for cwd in (".", "packages/web"):
            with self.subTest(cwd=cwd):
                offered = self.complete(["pmu"], " ", files=self.PNPM_WORKSPACE, cwd=cwd)["pmu"]
                self.assertEqual(offered, everything)

    def test_pmr_completes_dependencies_it_would_remove_from_here(self):
        for cwd, suffix, expected in (
            (".", " ", {"typescript", "react", "@navikt/ds-react", "zod"}),
            (".", " react ", {"typescript", "@navikt/ds-react", "zod"}),
            ("packages/web", " ", {"react", "@navikt/ds-react"}),
        ):
            with self.subTest(cwd=cwd, suffix=suffix):
                offered = self.complete(["pmr"], suffix, files=self.PNPM_WORKSPACE, cwd=cwd)["pmr"]
                self.assertEqual(offered, expected)

    def test_npm_workspace_dependencies_follow_each_wrapper_scope(self):
        files = {
            "package.json": {"workspaces": ["packages/*"], "dependencies": {"express": "^5.0.0"}},
            "package-lock.json": "{}",
            "packages/cli/package.json": {"name": "cli", "devDependencies": {"vitest": "^4.0.0"}},
        }
        self.assertEqual(self.complete(["pmu"], " ", files=files, cwd="packages/cli")["pmu"],
                         {"express", "vitest"})
        self.assertEqual(self.complete(["pmr"], " ", files=files)["pmr"], {"express"})
        self.assertEqual(self.complete(["npm-release-age"], " ex", files=files)["npm-release-age"],
                         {"express"})

    def test_pmu_offers_dependencies_only_where_it_takes_a_package(self):
        packages = {"typescript", "react", "@navikt/ds-react", "zod"}
        for suffix in (" react ", " --actions ", " --cooldown "):
            with self.subTest(suffix=suffix):
                offered = self.complete(["pmu"], suffix, files=self.PNPM_WORKSPACE)["pmu"]
                self.assertFalse(offered & packages, offered)
        offered = self.complete(["pmu"], " --cooldown 7d ", files=self.PNPM_WORKSPACE)["pmu"]
        self.assertEqual(offered, packages)

    def test_pm_completion_does_not_import_project_modules(self):
        # A project json.py without load() would shadow the standard module and hide every script.
        files = {"package.json": {"scripts": {"build": "make"}}, "json.py": "raise SystemExit(1)\n"}
        self.assertEqual(self.complete(["pm"], " run ", files=files)["pm"], {"build"})

    def test_cheat_sheet_completes_topics_commands_and_scoped_names(self):
        offered = self.complete(["dotfiles-help"], " ")["dotfiles-help"]
        self.assertTrue({"packages", "cleanup", "agents", "pml", "files"}.issubset(offered), offered)
        self.assertEqual(self.complete(["dotfiles-help"], " pack")["dotfiles-help"], {"packages"})
        packages = {"pm", "pmx", "pmi", "pmr", "pmu", "pml", "pmc", "pma", "pmh"}
        self.assertEqual(self.complete(["pmh"], " ")["pmh"], packages)
        self.assertEqual(self.complete(["dotfiles-help"], " packages ")["dotfiles-help"], packages)
        self.assertEqual(self.complete(["pmh"], " pml")["pmh"], {"pml"})
        flags = self.complete(["dotfiles-help", "pmh"])
        for command in flags:
            self.assertEqual(flags[command], {"--help", "--list", "--packages", "--agent-guide"})
        self.assertEqual(
            self.complete(["dotfiles-help"], " --agent-guide ")["dotfiles-help"],
            {"codex-resume", "prune-branches", "audit-repo", "roadmaps", "dotfiles-due", "pmu", "pma"},
        )

    def test_cheat_sheet_completes_git_aliases_and_shell_shortcuts(self):
        self.assertEqual(self.complete(["dotfiles-help"], " git unst")["dotfiles-help"], {"unstage"})
        shell = self.complete(["dotfiles-help"], " shell ")["dotfiles-help"]
        self.assertTrue({"..", "cpwd", "rr", "emptytrash"}.issubset(shell), shell)
        self.assertFalse({"pml", "unstage"} & shell, shell)
        self.assertEqual(self.complete(["dotfiles-help"], " zsh Ctrl-R")["dotfiles-help"], {"Ctrl-R"})
        self.assertEqual(self.complete(["dotfiles-help"], " zsh z")["dotfiles-help"], {"z", "zi"})
        self.assertEqual(self.complete(["dotfiles-help"], " zsh zi")["dotfiles-help"], {"zi"})

    def test_cheat_sheet_completes_unambiguous_cleanup_choices(self):
        offered = self.complete(["dotfiles-help"], " cleanup")["dotfiles-help"]
        self.assertIn("cleanup", offered)
        self.assertIn("shell cleanup", self.complete(["dotfiles-help"], " ")["dotfiles-help"])
        self.assertEqual(self.complete(["dotfiles-help"], " shell cleanup ")["dotfiles-help"], {"cleanup"})

    def test_cheat_sheet_preserves_multiple_query_words_and_handles_no_matches(self):
        for suffix, expected in (
            (" cleanup wipe ", {"wipe"}),
            (" agents codex-resume ", {"codex-resume"}),
            (" disk space ", {"files", "dotfiles-help"}),
            (" nonexistent query ", set()),
        ):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.complete(["dotfiles-help"], suffix)["dotfiles-help"], expected)

    def test_search_completes_only_common_flags(self):
        expected = {
            "--help", "--ignore-case", "--glob", "--max-columns", "--line-number",
            "--no-trim", "--no-clean",
        }
        self.assertEqual(self.complete(["search"], " --")["search"], expected)
        flags = self.complete(["search"], " -")["search"]
        self.assertEqual(flags, {"-h", "-i", "-g", "-M", "-n", "--no-trim", "--no-clean"})

    def test_files_subcommands_and_flags_are_completed(self):
        names = {"count", "large", "changed", "sizes", "empty", "types", "duplicates", "caches", "leftovers"}
        for suffix, expected in ((" ", names), (" c", {"count", "changed", "caches"})):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.complete(["files"], suffix)["files"] & names, expected)
        flags = self.complete(["files"], " large --")["files"]
        self.assertIn("--recursive", flags)
        self.assertIn("--min", flags)
        self.assertIn("--logical", flags)
        self.assertIn("--clean", flags)
        self.assertIn("--clean-git", flags)
        self.assertIn("--help", flags)
        self.assertFalse(flags & names)
        self.assertIn("--direct", self.complete(["files"], " sizes --")["files"])
        self.assertIn("--logical", self.complete(["files"], " sizes --")["files"])
        self.assertIn("--cached", self.complete(["files"], " sizes --")["files"])
        self.assertEqual(self.complete(["files"], " caches --")["files"],
                         {"--help", "--limit", "--verbose", "--include-configured"})
        self.assertEqual(self.complete(["clean-agents"], " --")["clean-agents"],
                         {"--help", "--inspect", "--agent", "--verbose", "--dry-run",
                          "--only", "--keep-version", "--chats", "--older-than", "--include-session",
                          "--project", "--exact", "--exclude-project", "--context", "--protection",
                          "--missing-folder", "--folders"})
        self.assertEqual(self.complete(["clean-agents"], " --chats --context ")["clean-agents"],
                         {"work", "personal"})
        self.assertEqual(self.complete(["clean-agents"], " --agent ")["clean-agents"],
                         {"all", "copilot", "claude", "codex"})
        self.assertEqual(self.complete(["clean-agents"], " --only ")["clean-agents"],
                         {"copilot-packages", "copilot-chats", "codex-chats"})
        self.assertIn("30d", self.complete(["clean-agents"], " --chats --older-than ")["clean-agents"])
        self.assertEqual(self.complete(["clean-agents"], " --chats --older-than 2")["clean-agents"],
                         {"2m", "2h", "2d", "2w"})
        chat_flags = self.complete(["clean-agents"], " --chats --")["clean-agents"]
        self.assertTrue({"--agent", "--older-than"}.issubset(chat_flags), chat_flags)
        self.assertFalse({"--only", "--dry-run", "--inspect", "--keep-version"} & chat_flags, chat_flags)
        for name in names - {"caches"}:
            with self.subTest(command=name):
                offered = self.complete(["files"], f" {name} --")["files"]
                self.assertTrue({"--local-only", "--verbose"}.issubset(offered), offered)
        self.assertIn("--older-than", self.complete(["files"], " leftovers --")["files"])

    def test_files_exclude_flag_can_be_completed_repeatedly(self):
        offered = self.complete(["files"], " sizes --exclude Library --ex")["files"]
        self.assertIn("--exclude", offered)

    def test_wipe_clean_sort_flag_and_values_are_completed(self):
        self.assertIn("--sort", self.complete(["wipe-clean"], " --")["wipe-clean"])
        self.assertIn("--older-than", self.complete(["wipe-clean"], " --")["wipe-clean"])
        self.assertEqual(self.complete(["wipe-clean"], " --sort ")["wipe-clean"] & {"path", "size"},
                         {"path", "size"})

    def test_cache_cleaner_names_and_pruning_flags_are_completed(self):
        self.assertEqual(self.complete(["clean-caches"], " --")["clean-caches"],
                         {"--only", "--deep", "--orphaned", "--dry-run", "--sort", "--help"})
        self.assertIn("size", self.complete(["clean-caches"], " --sort ")["clean-caches"])
        names = self.complete(["clean-caches"], " --only ")["clean-caches"]
        self.assertTrue({"npm", "uv", "gradle", "go-modules"}.issubset(names), names)
        flags = self.complete(["prune-branches"], " --")["prune-branches"]
        self.assertTrue({"--include-detached", "--older-than"}.issubset(flags), flags)

    def test_docker_cleaner_is_listed_and_completes_selection(self):
        offered = self.complete(["dotfiles-help"], " cleanup ")["dotfiles-help"]
        self.assertIn("clean-docker", offered)
        self.assertEqual(self.complete(["clean-docker"], " --")["clean-docker"],
                         {"--only", "--older-than", "--context", "--builder", "--inspect", "--dry-run", "--help"})
        self.assertEqual(self.complete(["clean-docker"], " --only ")["clean-docker"],
                         {"build-cache", "dangling-images", "unused-images", "stopped-containers"})

    def test_duration_values_offer_examples_and_units_for_typed_numbers(self):
        cases = (("prune-branches", " --stale-after "),
                 ("prune-branches", " --older-than "),
                 ("wipe-clean", " --older-than "),
                 ("clean-docker", " --older-than "),
                 ("files", " leftovers --older-than "),
                 ("files", " changed --since "),
                 ("pmu", " --cooldown "),
                 ("pmu", " --cooldown="),
                 ("audit-repo", " --since "))
        for command, suffix in cases:
            with self.subTest(command=command, suffix=suffix):
                offered = self.complete([command], suffix)[command]
                self.assertTrue({"24h", "7d", "2w"}.issubset(offered), offered)
                self.assertEqual("0" in offered, command == "pmu", offered)
                numbered = self.complete([command], suffix + "14")[command]
                self.assertTrue({"14m", "14h", "14d", "14w"}.issubset(numbered), numbered)
                self.assertEqual(self.complete([command], suffix + "1d12")[command], {"1d12h", "1d12m"})
                self.assertFalse(self.complete([command], suffix + "15m2")[command])

    def test_flags_are_completed_from_help(self):
        offered = self.complete(script_commands())
        self.assertEqual(
            offered["pmu"], {"--dry-run", "--yes", "--force", "--major", "--cooldown", "--actions", "--help"})
        self.assertEqual(offered["wipe"], {"--file", "--dir", "--help"})
        self.assertEqual(offered["pml"], {"--undo", "--help"})
        self.assertEqual(offered["dotfiles-update"], {"--skip-os-updates", "--no-defaults", "--help"})
        self.assertEqual(offered["dotfiles-install"], {"--no-defaults", "--help"})
        self.assertEqual(offered["dotfiles-defaults"], {"--dns", "--help"})
        self.assertEqual(offered["dotfiles-audit"], {"--help"})
        self.assertEqual(offered["dotfiles-profile"], {"--choose", "--help"})
        self.assertEqual(offered["agent-awake"], {"--install", "--uninstall", "--status", "--battery", "--help"})
        for command in script_commands():
            with self.subTest(command=command):
                self.assertIn("--help", offered.get(command, set()))


@unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
class FlagHighlightTests(unittest.TestCase):
    # Stands in for zsh-syntax-highlighting, which is not part of this repository, and prints
    # the text of each highlighted region per buffer.
    DRIVER = r"""
source "$1"; compdef() { :; }; source "$2"; source "$3"
source "$HOME/.dotfiles/zsh/conf.d/history.zsh"
# zsh-syntax-highlighting runs highlighters with this option.
setopt warn_create_global
_zsh_highlight_add_highlight() { print -r -- "MARK:$4:${BUFFER[$1+1,$2]}"; }
shift 3
for BUFFER in "$@"; do
  print -r -- "BUFFER"
  _zsh_highlight_highlighter_dotfiles_flags_paint
done
"""

    def marked(self, *buffers):
        """Return the highlighted text in each buffer."""
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root)
            driver = sandbox.root / "driver.zsh"
            driver.write_text(self.DRIVER)
            result = subprocess.run(
                ["zsh", "-f", str(driver), str(REPO / "zsh" / "conf.d" / "aliases.zsh"), str(COMPLETIONS),
                 str(FLAG_HIGHLIGHT), *buffers],
                cwd=sandbox.project, env=sandbox.env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(sandbox.tool_calls(), "")
        marks = []
        for line in result.stdout.splitlines():
            if line == "BUFFER":
                marks.append([])
            elif line.startswith("MARK:"):
                style, text = line[5:].split(":", 1)
                self.assertEqual(style, "unknown-token")
                marks[-1].append(text)
        self.assertEqual(len(marks), len(buffers))
        return dict(zip(buffers, marks))

    def test_flags_listed_in_help_are_not_marked(self):
        buffers = [f"{command} -h --help" for command in [*script_commands(), *ZSH_COMMANDS]]
        self.assertEqual(self.marked(*buffers), {buffer: [] for buffer in buffers})

    def test_history_delete_unknown_flags_are_marked(self):
        self.assertEqual(self.marked("history-delete --nope"), {"history-delete --nope": ["--nope"]})

    def test_flags_missing_from_help_are_marked(self):
        self.assertEqual(self.marked(
            "pmu --dry-run -x --cooldown=3d --nope",
            "pmu -ny",
            "wipe build --dirs",
            "X=1 nocorrect pmu -n --zz",
            "echo pmu --x; pmu --x",
            "pmu -n\nwipe x --nah",
            "dotfiles-update --skip-os-updates --nope",
            "dotfiles-defaults --dns --nope",
            "dotfiles-install --nope",
            "dotfiles-audit --nope",
            "dotfiles-profile --choose --nope",
        ), {
            "pmu --dry-run -x --cooldown=3d --nope": ["-x", "--nope"],
            "pmu -ny": ["-ny"],
            "wipe build --dirs": ["--dirs"],
            "X=1 nocorrect pmu -n --zz": ["--zz"],
            "echo pmu --x; pmu --x": ["--x"],
            "pmu -n\nwipe x --nah": ["--nah"],
            "dotfiles-update --skip-os-updates --nope": ["--nope"],
            "dotfiles-defaults --dns --nope": ["--nope"],
            "dotfiles-install --nope": ["--nope"],
            "dotfiles-audit --nope": ["--nope"],
            "dotfiles-profile --choose --nope": ["--nope"],
        })

    def test_argparse_bundles_are_accepted_but_not_prefixes(self):
        self.assertEqual(self.marked("nosync -rh", "nosync -rx", "nosync --insp", "codex-resume --rec 15"), {
            "nosync -rh": [],
            "nosync -rx": ["-rx"],
            "nosync --insp": ["--insp"],
            "codex-resume --rec 15": ["--rec"],
        })

    def test_pass_through_commands_other_commands_and_operands_are_not_marked(self):
        buffers = ["pmi -D --anything", "pmr --anything", "ls --nope", "pmu -- --zz",
                   'codex-resume --message "a\\\nb" --nope']
        self.assertEqual(self.marked(*buffers), {buffer: [] for buffer in buffers})


if __name__ == "__main__":
    unittest.main()
