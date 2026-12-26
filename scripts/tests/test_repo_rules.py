"""Static checks for repository rules that agents have broken before."""

import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[2]
THIS_FILE = PurePosixPath("scripts/tests") / Path(__file__).name

DOCUMENTED_SCRIPTS = (
    "scripts/*.sh", "scripts/*.py", "scripts/*.zsh", "scripts/lib/*.mjs", "macos/*.sh",
    ":(exclude)scripts/tests/*",
)
ALIAS_FILES = ("bash/aliases", "bash/bashrc", "zsh/zshrc", "zsh/zlogin", "zsh/conf.d/*.zsh")
BASH_FILES = ("install", "*.sh", "bash/aliases", "bash/bashrc")



def declaration_with(flag):
    return re.compile(
        r"(?:^|[;&|({]|\b(?:then|do|else)\s)\s*(?:declare|local|typeset)"
        r"(?:\s+-[a-zA-Z]+)*\s+-[a-zA-Z]*" + flag
    )


BASH4_ONLY = {
    "associative array": declaration_with("A"),
    "nameref": declaration_with("n"),
    "global declare": declaration_with("g"),
    "mapfile/readarray": re.compile(r"\b(mapfile|readarray)\b"),
    "case modification": re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?(,,?|\^\^?)[^}]*\}"),
    "parameter transformation": re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?@[QEPAaKUuLk]\}"),
    "negative array index": re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\[-[0-9]+\]\}"),
    "[[ -v ]]": re.compile(r"\[\[\s+!?\s*-v\s"),
    "append-both redirect": re.compile(r"&>>"),
    "pipe stderr": re.compile(r"\|&"),
    "coproc": re.compile(r"\bcoproc\b"),
    "wait -n": re.compile(r"\bwait\s+-n\b"),
}
HARDCODED_HOME = re.compile(r"/Users/[A-Za-z0-9._-]+")
# Files the dotfiles keep on a Mac. Paths Python builds from parts are joined first; see joined_paths.
LOCAL_FILE = re.compile(
    r"""(?:(?<=/)|^|(?<=["'=\s]))("""
    r"""\.config/dotfiles/[\w.-]+|\.local/(?:state/(?:dotfiles/)?[\w.-]+|share/dotfiles)|\.cache/(?:dotfiles|agent-[\w-]+)"""
    r"""|\.\w+_local(?:_\w+)?\b|Library/LaunchAgents/[\w.-]+|Library/Logs/[\w.-]+"""
    r"""|Library/Application\ Support/codex-resume|/var/log/[\w-]+\.log)""")
# State that belongs to another tool, which clean-caches looks for.
OTHER_TOOLS_FILES = {".local/state/mise"}
DOTFILES_REF = re.compile(r"(?:\$HOME|\$\{HOME\}|~)/\.dotfiles/([A-Za-z0-9_./-]+)")


def repo_files(*patterns):
    """Tracked and unignored untracked files, so new files are checked before commit."""
    result = subprocess.run(
        ["git", "ls-files", "-z", "-co", "--exclude-standard", "--", *patterns],
        cwd=REPO, capture_output=True, check=True,
    )
    paths = sorted({PurePosixPath(p) for p in result.stdout.decode().split("\0") if p})
    return [p for p in paths if (REPO / p).is_file() and not re.fullmatch(r"handoff-.*\.md", str(p))]


def text_lines(path):
    try:
        text = (REPO / path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    return list(enumerate(text.splitlines(), start=1))


def code_part(line):
    stripped = line.lstrip()
    return "" if stripped.startswith("#") else line



def joined_paths(line):
    """The line with paths built from parts written as one: "a" / "b" and "a", "b" become "a/b"."""
    return re.sub(r"""["']\s*[/,]\s*["']""", "/", line)


def with_state_dir(text):
    """The text with run_cadence's state_dir() written as its folder; agent-awake's function of that name is another."""
    if not re.search(r"from (?:lib\.)?run_cadence import .*\bstate_dir\b", text):
        return text
    return re.sub(r"""\bstate_dir\(\)\s*/\s*(["'])""", r"\1~/.local/state/dotfiles/", text)


def unregistered_local_files(line):
    sys.path.insert(0, str(REPO / "scripts/lib"))
    import local_files
    known = [entry.path.replace("~/", "", 1) for entry in local_files.FILES]
    found = (match.rstrip(".") for match in LOCAL_FILE.findall(joined_paths(line)))
    return [path for path in found if path not in OTHER_TOOLS_FILES
            and not any(f"{path}/".startswith(f"{name}/") or name.startswith(f"{path}/") for name in known)]


def registered_command_scripts():
    """Scripts that a command in bash/aliases runs, when command_help.py describes that command."""
    sys.path.insert(0, str(REPO / "scripts/lib"))
    import command_help
    names = {command.name for command in command_help.COMMANDS}
    scripts = set()
    for match in re.finditer(r"^(?:function\s+)?([\w-]+)\s*\(\)\s*\{(.*)$",
                             (REPO / "bash/aliases").read_text(), re.M):
        if match.group(1) in names:
            scripts.update(re.findall(r"\.dotfiles/((?:scripts|macos)/[\w./-]+)", match.group(2)))
    return scripts

class RepoRulesTests(unittest.TestCase):
    def assert_no_violations(self, violations, rule):
        self.assertEqual(violations, [], f"{rule}:\n" + "\n".join(violations))

    def test_every_script_is_listed_in_structure_doc(self):
        structure = (REPO / "docs/structure.md").read_text()
        commands = registered_command_scripts()
        missing = [str(p) for p in repo_files(*DOCUMENTED_SCRIPTS)
                   if f"`{p}`" not in structure and str(p) not in commands]
        self.assert_no_violations(
            missing, "Add these scripts to docs/structure.md, or register their command in command_help.py")

    def test_local_files_are_registered(self):
        missing = [f"{path}:{number}: {name}"
                   for path in repo_files("scripts/", "macos/", "zsh/", "bash/", "git/", ":(exclude)scripts/tests/*")
                   for number, line in enumerate(
                       with_state_dir("\n".join(line for _, line in text_lines(path))).split("\n"), 1)
                   for name in unregistered_local_files(line)]
        self.assert_no_violations(missing, "Add these files to scripts/lib/local_files.py")

    def test_shell_config_references_existing_repo_files(self):
        broken = []
        for path in repo_files(*ALIAS_FILES):
            for number, line in text_lines(path):
                for match in DOTFILES_REF.finditer(code_part(line)):
                    target = match.group(1).rstrip(".")
                    if not (REPO / target).exists():
                        broken.append(f"{path}:{number}: ~/.dotfiles/{target}")
        self.assert_no_violations(broken, "Shell config points to repository files that do not exist")

    def test_public_command_names_use_hyphens(self):
        found = []
        text = (REPO / "bash/aliases").read_text()
        for number, line in enumerate(text.splitlines(), 1):
            match = re.match(r"\s*(?:alias\s+(?:-g\s+)?(?:--\s+)?([^=\s]+)=|(?:function\s+)?([\w-]+)\s*\(\))", line)
            name = match and (match.group(1) or match.group(2))
            if name and not name.startswith("_") and "_" in name:
                found.append(f"bash/aliases:{number}: {name}")
        self.assert_no_violations(found, "Public command names use hyphens, not underscores")

    def test_bash_scripts_avoid_bash4_only_syntax(self):
        found = []
        for path in repo_files(*BASH_FILES):
            for number, line in text_lines(path):
                code = code_part(line)
                for name, pattern in BASH4_ONLY.items():
                    if pattern.search(code):
                        found.append(f"{path}:{number}: {name}: {line.strip()}")
        self.assert_no_violations(found, "Bash 4+ syntax breaks macOS's bundled Bash 3.2")

    def test_no_hardcoded_home_paths(self):
        found = []
        for path in repo_files():
            if path == THIS_FILE or path.suffix in {".plist", ".zip"}:
                continue
            for number, line in text_lines(path):
                if HARDCODED_HOME.search(line):
                    found.append(f"{path}:{number}: {line.strip()}")
        self.assert_no_violations(found, "Use $HOME or ~ instead of /Users/<name>")

    def test_repo_authored_skill_dotfiles_references_exist(self):
        broken = []
        for path in repo_files("agents/skills/"):
            if path.parent == PurePosixPath("agents/skills"):
                continue
            for number, line in text_lines(path):
                for match in DOTFILES_REF.finditer(line):
                    target = match.group(1).rstrip(".")
                    if not (REPO / target).exists():
                        broken.append(f"{path}:{number}: ~/.dotfiles/{target}")
        self.assert_no_violations(broken, "Skills point to repository files that do not exist")

    def test_repo_authored_skills_have_valid_eval_cases(self):
        violations = []
        skill_files = [
            path for path in repo_files("agents/skills/")
            if path.name == "SKILL.md" and len(path.parts) == 4
        ]
        for skill_file in skill_files:
            skill_dir = Path(*skill_file.parts[:-1])
            eval_file = skill_dir / "evals/evals.json"
            if not (REPO / eval_file).is_file():
                violations.append(f"{skill_dir}: missing evals/evals.json")
                continue
            try:
                data = json.loads((REPO / eval_file).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                violations.append(f"{eval_file}: invalid JSON ({error})")
                continue
            if not isinstance(data, dict) or data.get("skill_name") != skill_dir.name:
                violations.append(f"{eval_file}: skill_name must match {skill_dir.name!r}")
                continue
            evals = data.get("evals")
            if not isinstance(evals, list) or not evals:
                violations.append(f"{eval_file}: evals must be a non-empty list")
                continue
            identifiers = set()
            for case in evals:
                if not isinstance(case, dict):
                    violations.append(f"{eval_file}: each eval must be an object")
                    continue
                identifier = case.get("id")
                valid_identifier = isinstance(identifier, int) and not isinstance(identifier, bool)
                if not valid_identifier or identifier in identifiers:
                    violations.append(f"{eval_file}: eval IDs must be unique integers")
                else:
                    identifiers.add(identifier)
                for field in ("prompt", "expected_output"):
                    if not isinstance(case.get(field), str) or not case[field].strip():
                        violations.append(f"{eval_file}: eval {identifier!r} needs a non-empty {field}")
                assertions = case.get("assertions")
                if not isinstance(assertions, list) or not assertions or any(
                    not isinstance(assertion, str) or not assertion.strip()
                    for assertion in assertions
                ):
                    violations.append(f"{eval_file}: eval {identifier!r} needs non-empty assertions")
                if not isinstance(case.get("guard", False), bool):
                    violations.append(f"{eval_file}: eval {identifier!r} guard must be true or false")
                for field in ("setup", "workdir"):
                    value = case.get(field)
                    if value is None:
                        continue
                    relative = Path(value) if isinstance(value, str) and value.strip() else None
                    if relative is None or relative.is_absolute() or ".." in relative.parts or (
                        field == "setup" and not (REPO / skill_dir / relative).is_file()
                    ):
                        violations.append(
                            f"{eval_file}: eval {identifier!r} {field} must be a relative path"
                            + (" to an existing script" if field == "setup" else "")
                        )
                files = case.get("files", [])
                if not isinstance(files, list) or any(not isinstance(path, str) for path in files):
                    violations.append(f"{eval_file}: eval {identifier!r} files must be paths")
                    continue
                for path in files:
                    relative = Path(path)
                    if relative.is_absolute() or ".." in relative.parts or not (
                        REPO / skill_dir / relative
                    ).is_file():
                        violations.append(f"{eval_file}: eval {identifier!r} file does not exist: {path}")
        self.assert_no_violations(violations, "Every authored skill needs usable, local eval cases")


class RuleCheckSelfTests(unittest.TestCase):
    def test_skill_command_references_allow_existing_targets_and_reject_missing_ones(self):
        with tempfile.TemporaryDirectory(prefix="skill-reference-test-") as temporary:
            root = Path(temporary)
            script = root / "scripts/example.sh"
            script.parent.mkdir()
            script.write_text("#!/bin/bash\n")
            paths = [PurePosixPath(f"agents/skills/{name}/SKILL.md")
                     for name in ("dotfiles", "repo-audit")]
            for path in paths:
                target = root / path
                target.parent.mkdir(parents=True)
                target.write_text("Run `bash ~/.dotfiles/scripts/example.sh`.\n")
            with patch(f"{__name__}.REPO", root), \
                    patch(f"{__name__}.repo_files", return_value=paths):
                check = RepoRulesTests().test_repo_authored_skill_dotfiles_references_exist
                check()
                script.unlink()
                with self.assertRaisesRegex(AssertionError, "scripts/example.sh"):
                    check()

    def test_bash4_patterns_match_known_bad_and_spare_portable_forms(self):
        bad = [
            "declare -A seen=()", "local -a -A x", "if true; then local -n r=$1", "local -n ref=$1", "declare -g X=1",
            "mapfile -t lines < f", "echo ${name,,}", "echo ${name^}", "echo ${arr[0]^^}",
            "echo ${name,,P}", "echo ${name^a}",
            "echo ${v@Q}", "echo ${arr[-1]}", "[[ -v name ]]", "cmd &>> log", "cmd |& tee",
            "coproc worker", "wait -n",
        ]
        good = [
            "declare -a list=()", "local name=$1", "echo ${name:-x}", "echo ${#arr[@]}",
            "echo ${name: -1}", "echo ${!ref}", "[[ -n $v ]]", "cmd &> log", "cmd 2>&1 | tee",
            "wait", "readlink -n", "echo ${x//,/ }", "printf -v out x",
            "lsregister -domain local -domain user", "echo local -n",
        ]
        def matches(line):
            return [name for name, p in BASH4_ONLY.items() if p.search(line)]
        for line in bad:
            self.assertTrue(matches(line), line)
        for line in good:
            self.assertEqual(matches(line), [], line)

    def test_local_file_check_finds_unlisted_files_and_spares_listed_ones(self):
        for line, expected in {
            'x="$HOME/.config/dotfiles/new-setting"': [".config/dotfiles/new-setting"],
            'Path.home() / ".config" / "dotfiles" / "new-setting"': [".config/dotfiles/new-setting"],
            'os.path.join(home, ".config", "dotfiles", "new-setting")': [".config/dotfiles/new-setting"],
            'Path.home() / ".local/state" / "new-tool"': [".local/state/new-tool"],
            "~/.local/state/dotfiles/new.json": [".local/state/dotfiles/new.json"],
            'Path.home() / ".local/state" / "dotfiles" / "new.json"': [".local/state/dotfiles/new.json"],
            "LOG=/var/log/new-tool.log": ["/var/log/new-tool.log"],
            'Path.home() / "Library/Logs/new-tool.log"': ["Library/Logs/new-tool.log"],
            "source ~/.newrc_local": [".newrc_local"],
            'x="$HOME/.config/dotfiles/profile"': [],
            '~/.cache/agent-awake/holds': [],
            "~/.local/state/dotfiles/runs.jsonl.": [],
            '"XDG_STATE_HOME", Path.home() / ".local/state")) / "mise"': [],
            "~/.gitconfig_local_work": [],
        }.items():
            with self.subTest(line=line):
                self.assertEqual(unregistered_local_files(line), expected)

    def test_state_dir_is_expanded_only_where_it_means_the_dotfiles_folder(self):
        use = 'return state_dir() / "new.json"'
        self.assertIn("~/.local/state/dotfiles/new.json", with_state_dir(f"from run_cadence import state_dir\n{use}"))
        self.assertEqual(with_state_dir(f"def state_dir():\n    pass\n{use}"), f"def state_dir():\n    pass\n{use}")

    def test_comments_are_ignored_but_code_is_not(self):
        self.assertEqual(code_part("  # declare -A old"), "")
        self.assertEqual(code_part("x=1  # note"), "x=1  # note")

    def test_dotfiles_reference_pattern_extracts_repo_path(self):
        cases = {
            'alias a="bash ~/.dotfiles/scripts/audit.sh"': "scripts/audit.sh",
            'source "$HOME/.dotfiles/zsh/conf.d/env.zsh"': "zsh/conf.d/env.zsh",
            "x=${HOME}/.dotfiles/bash/aliases": "bash/aliases",
        }
        for line, expected in cases.items():
            self.assertEqual(DOTFILES_REF.search(line).group(1), expected)

    def test_home_path_pattern(self):
        self.assertTrue(HARDCODED_HOME.search("cd /Users/someone/x"))
        self.assertFalse(HARDCODED_HOME.search("never `/Users/<username>/...`"))


if __name__ == "__main__":
    unittest.main()
