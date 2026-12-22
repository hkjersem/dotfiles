"""Offline repository-audit checks with synthetic history and package managers."""

import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
# Every fake tool is this shell wrapper. It logs the call as a NUL-separated record
# (argument count, tool, arguments) and runs real Git directly for calls the fake
# does not answer, since starting Python for each of an audit's ~40 Git calls
# dominated the run time. The routing must match MOCK_TOOL's.
TOOL_WRAPPER = r'''#!/bin/bash
name=${0##*/}
printf '%s\0' "$#" "$name" "$@" >> "$AUDIT_LOG"
if [ "$name" = git ]; then
  failure=
  IFS= read -r failure < "$AUDIT_GIT_FAILURE"
  verify= head=
  for arg in "$@"; do
    [ "$arg" = --verify ] && verify=1
    [ "$arg" = HEAD ] && head=1
  done
  case ${1-} in
    log|shortlog) ;;
    *) if [ "${1-}" != "$failure" ] && [ -z "$verify" -o -z "$head" ]; then
         exec "$AUDIT_REAL_GIT" "$@"
       fi ;;
  esac
fi
exec "$AUDIT_PYTHON" -I -S "$AUDIT_MOCK" "$name" "$@"
'''
MOCK_TOOL = r'''
import json
import os
import subprocess
import sys

name, *args = sys.argv[1:]
with open(os.environ["AUDIT_STATE"]) as stream:
    state = json.load(stream)
if name == "git":
    if args and args[0] == state.get("git_failure"):
        sys.exit("Simulated Git read failure")
    if args[:1] == ["log"]:
        if "--name-only" in args:
            print("\n".join(state.get("changed_files", [])))
        elif any(arg.startswith("--date=format:") for arg in args):
            print("\n".join(state.get("months", [])))
        elif any(arg.startswith("--grep=") for arg in args):
            key = "fire_commits" if any("hotfix" in arg for arg in args) else "bug_commits"
            print("\n".join(state.get(key, [])))
        else:
            print("\n".join(state.get("commits", [])))
    elif args[:1] == ["shortlog"]:
        print(state.get("authors", ""))
    elif "--verify" in args and "HEAD" in args:
        sys.exit(0 if state.get("commits") else 1)
    else:
        sys.exit(subprocess.call([os.environ["AUDIT_REAL_GIT"], *args]))
else:
    operation = args[0] if args else ""
    result = state.get(name + "_" + operation, {})
    print(result.get("stdout", ""))
    if result.get("stderr"):
        print(result["stderr"], file=sys.stderr)
    sys.exit(result.get("status", 0))
'''


class AuditRepoTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="audit-repo-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project with spaces"
        self.project.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".dotfiles").symlink_to(REPO)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state_file = self.root / "state.json"
        self.log = self.root / "calls.log"
        self.git_failure = self.root / "git-failure"
        self.git_failure.write_text("\n")
        mock = self.root / "mock_tool.py"
        mock.write_text(MOCK_TOOL)
        self.state = {
            "commits": ["abc feature", "def feature"],
            "authors": "1 First\n1 Second",
            "npm_audit": {"stdout": json.dumps({"metadata": {"vulnerabilities": {
                "critical": 0, "high": 0, "moderate": 0, "low": 0,
            }}})},
            "npm_outdated": {"stdout": "{}"},
            "pnpm_audit": {"stdout": json.dumps({"metadata": {"vulnerabilities": {
                "critical": 0, "high": 0, "moderate": 0, "low": 0,
            }}})},
            "pnpm_outdated": {"stdout": "{}"},
            "pnpm_config": {"stdout": "4320"},
            "gh_run": {"stdout": "[]"},
        }
        self.git = shutil.which("git")
        self.env = dict(os.environ, HOME=str(self.home),
                        XDG_CONFIG_HOME=str(self.home / ".config"),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        AUDIT_STATE=str(self.state_file), AUDIT_LOG=str(self.log),
                        AUDIT_GIT_FAILURE=str(self.git_failure), AUDIT_MOCK=str(mock),
                        AUDIT_PYTHON=sys.executable, AUDIT_REAL_GIT=self.git)
        for key in ("BASH_ENV", "ENV", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(key, None)
        subprocess.run([self.git, "init", "--quiet", str(self.project)],
                       env=self.env, check=True, capture_output=True)
        for name in ("git", "npm", "pnpm", "bun", "yarn", "node", "corepack", "gh"):
            tool = self.bin / name
            tool.write_text(TOOL_WRAPPER)
            tool.chmod(0o755)

    def write(self, path, content):
        target = self.project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target

    def package(self, pm="npm"):
        self.write("package.json", json.dumps({
            "name": "fixture", "packageManager": pm + "@1.0.0",
            "scripts": {"test": "vitest", "build": "tsc"},
            "devDependencies": {"vitest": "1.0.0"},
        }))
        self.write({"npm": "package-lock.json", "pnpm": "pnpm-lock.yaml",
                    "bun": "bun.lock", "yarn": "yarn.lock"}[pm], "{}")
        self.write("test_example.py", "pass\n")

    def add_remote(self):
        subprocess.run([self.git, "-C", str(self.project), "remote", "add", "origin", "https://example.invalid/x.git"],
                       env=self.env, check=True, capture_output=True)

    def run_audit(self, *args, cwd=None, stage=True):
        self.state_file.write_text(json.dumps(self.state))
        self.git_failure.write_text(self.state.get("git_failure", "") + "\n")
        self.log.write_text("")
        if stage:
            subprocess.run([self.git, "-C", str(self.project), "add", "--all"],
                           env=self.env, check=True, capture_output=True)
        status_args = [self.git, "-C", str(self.project), "status", "--porcelain=v1", "-z"]
        before = subprocess.check_output(status_args, env=self.env)
        result = subprocess.run(
            ["/bin/bash", str(REPO / "scripts/audit-repo.sh"), *args],
            cwd=cwd or self.project, env=self.env, text=True, input="",
            capture_output=True, timeout=30,
        )
        result.stdout = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        self.assertEqual(subprocess.check_output(status_args, env=self.env), before)
        return result

    def calls(self, name):
        fields = self.log.read_text().split("\0")[:-1]
        calls = []
        while fields:
            count, tool = int(fields[0]), fields[1]
            calls.append((tool, fields[2:2 + count]))
            del fields[:2 + count]
        return [args for tool, args in calls if tool == name]

    def test_workspace_listing_hidden_without_additional_worktrees(self):
        result = self.run_audit("--no-package-manager")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("─ Workspaces", result.stdout)
        self.assertNotIn("Run audit-repo --workspaces", result.stdout)

    def test_workspace_report_reuses_registered_worktrees_and_keeps_changes(self):
        self.write("source.txt", "source\n")
        git = [self.git, "-C", str(self.project)]
        subprocess.run([*git, "add", "."], env=self.env, check=True, capture_output=True)
        subprocess.run([*git, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "fixture"], env=self.env, check=True, capture_output=True)
        worktree = self.root / "linked workspace"
        subprocess.run([*git, "worktree", "add", "-qb", "experiment", str(worktree)],
                       env=self.env, check=True, capture_output=True)
        (worktree / "uncommitted.txt").write_text("keep\n")
        (worktree / "node_modules").mkdir()
        (worktree / "node_modules/blob").write_bytes(b"x" * 100_000)
        baseline = self.run_audit("--no-package-manager", stage=False)
        self.assertNotIn("Workspace disk usage", baseline.stdout)
        self.assertIn("─ Workspaces", baseline.stdout)
        self.assertIn("linked\\ workspace", baseline.stdout)
        self.assertIn("experiment", baseline.stdout)
        self.assertIn("Run audit-repo --workspaces for sizes and detailed assessments.", baseline.stdout)
        self.assertFalse(any(args[:2] == ["-C", str(worktree)]
                             for args in self.calls("git")))
        result = self.run_audit("--no-package-manager", "--workspaces", stage=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Workspace disk usage", result.stdout)
        self.assertIn(str(worktree), result.stdout)
        self.assertIn("experiment", result.stdout)
        self.assertIn("uncommitted change(s)", result.stdout)
        self.assertIn("Keep: audited worktree", result.stdout)
        allocated = sum((worktree / name).stat().st_blocks * 512
                        for name in ("source.txt", "uncommitted.txt", "node_modules/blob"))
        self.assertIn(f"{allocated / 1024:.1f} KiB", result.stdout)
        usage = result.stdout.split("─ Workspace disk usage", 1)[1]
        self.assertLess(usage.index(str(worktree)), usage.index(str(self.project)))
        self.assertEqual((worktree / "uncommitted.txt").read_text(), "keep\n")
        self.assertEqual((worktree / "node_modules/blob").stat().st_size, 100_000)
        self.assertFalse(any("fetch" in args for args in self.calls("git")))
        (worktree / "uncommitted.txt").unlink()
        (worktree / "node_modules/blob").unlink()
        (worktree / "node_modules").rmdir()
        self.add_remote()
        for args in (["update-ref", "refs/remotes/origin/master", "HEAD"],
                     ["config", "branch.experiment.remote", "origin"],
                     ["config", "branch.experiment.merge", "refs/heads/experiment"]):
            subprocess.run([*git, *args], env=self.env, check=True, capture_output=True)
        remote = self.run_audit("--workspaces", "--skip-security", stage=False)
        self.assertEqual(remote.returncode, 0, remote.stdout + remote.stderr)
        workspace_section = remote.stdout.split("─ Workspace disk usage", 1)[1]
        self.assertIn("Review: prune-branches candidate;", workspace_section)
        self.assertIn("origin/master", workspace_section)
        self.assertFalse(any("fetch" in args for args in self.calls("git")))

    def test_workspace_report_flags_locked_detached_missing_and_ignored(self):
        self.write(".gitignore", "private/\n")
        git = [self.git, "-C", str(self.project)]
        subprocess.run([*git, "add", "."], env=self.env, check=True, capture_output=True)
        subprocess.run([*git, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "fixture"], env=self.env, check=True, capture_output=True)
        worktree = self.root / "detached\nworkspace"
        subprocess.run([*git, "worktree", "add", "--detach", str(worktree)],
                       env=self.env, check=True, capture_output=True)
        subprocess.run([*git, "worktree", "lock", str(worktree)],
                       env=self.env, check=True, capture_output=True)
        (worktree / "private").mkdir()
        (worktree / "private/value").write_text("local\n")
        result = self.run_audit("--no-package-manager", "--workspaces", stage=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("detached\\nworkspace", result.stdout)
        self.assertIn("(detached)", result.stdout)
        self.assertIn("Keep: locked worktree", result.stdout)
        self.assertIn("ignored local files: private/", result.stdout)
        self.assertIn("repository has no remote", result.stdout)
        worktree.rename(self.root / "moved")
        missing = self.run_audit("--no-package-manager", "--workspaces", stage=False)
        self.assertEqual(missing.returncode, 0, missing.stdout + missing.stderr)
        self.assertIn("Unknown", missing.stdout)
        self.assertIn("registered directory is missing", missing.stdout)

    def test_no_package_manager_skips_execution_but_keeps_local_checks(self):
        for pm in ("npm", "pnpm", "bun", "yarn"):
            with self.subTest(pm=pm):
                self.package(pm)
                manifest = json.loads((self.project / "package.json").read_text())
                manifest["packageManager"] = pm + "@https://example.invalid/manager.tgz"
                manifest["engines"] = {"node": ">=24"}
                self.write("package.json", json.dumps(manifest))
                result = self.run_audit("--no-package-manager")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f"Package manager: {pm}", result.stdout)
                self.assertIn("Security audit skipped (--no-package-manager)", result.stdout)
                self.assertIn("Outdated check skipped (--no-package-manager)", result.stdout)
                self.assertIn("engines.node: >=24", result.stdout)
                self.assertIn("build script: tsc", result.stdout)
                for tool in ("npm", "pnpm", "bun", "yarn", "node", "corepack"):
                    self.assertEqual(self.calls(tool), [], f"{tool} ran:\n{result.stdout}")
                if pm == "pnpm":
                    self.assertIn("pnpm global cooldown skipped (--no-package-manager)", result.stdout)
                self.assertNotIn("No known vulnerabilities", result.stdout)
                self.assertNotIn("All dependencies appear up-to-date", result.stdout)

    def test_no_package_manager_preserves_static_failures_and_cooldowns(self):
        self.package("pnpm")
        self.write("pnpm-workspace.yaml", "minimumReleaseAge: 4320\n")
        manifest = json.loads((self.project / "package.json").read_text())
        manifest["scripts"]["test"] = "exit 1"
        self.write("package.json", json.dumps(manifest))
        result = self.run_audit("--no-package-manager", "--skip-security")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("test script is a placeholder", result.stdout)
        self.assertIn("Release-age cooldown: 3d (pnpm-workspace.yaml)", result.stdout)
        self.assertIn("Summary", result.stdout)
        self.assertEqual(self.calls("pnpm"), [])

    def test_no_package_manager_skips_branch_checks_that_can_execute_git_helpers(self):
        self.add_remote()
        result = self.run_audit("--no-package-manager")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Stale-branch classification skipped (--no-package-manager)", result.stdout)
        for args in self.calls("git"):
            self.assertNotIn("merge-tree", args)
            self.assertNotIn("status", args)
            self.assertNotIn("for-each-ref", args)

    def test_no_package_manager_does_not_lazy_fetch_missing_git_objects(self):
        def git(*args):
            return subprocess.run([self.git, *args], env=self.env, check=True,
                                  capture_output=True, text=True)

        git("-C", str(self.project), "config", "user.name", "Fixture")
        git("-C", str(self.project), "config", "user.email", "fixture@example.invalid")
        self.write("original.txt", "a line of fixture data\n" * 1000)
        git("-C", str(self.project), "add", "--all")
        git("-C", str(self.project), "commit", "--quiet", "-m", "Add fixture")
        git("-C", str(self.project), "mv", "original.txt", "renamed.txt")
        self.write("renamed.txt", "a line of fixture data\n" * 1000 + "changed line\n")
        git("-C", str(self.project), "commit", "--quiet", "--all", "-m", "Rename fixture")
        remote = self.root / "remote.git"
        git("clone", "--quiet", "--bare", str(self.project), str(remote))
        git("--git-dir=" + str(remote), "config", "uploadpack.allowFilter", "true")
        partial = self.root / "partial"
        git("clone", "--quiet", "--filter=blob:none", "--no-checkout", remote.as_uri(), str(partial))
        git("-C", str(partial), "config", "diff.renames", "true")
        objects = partial / ".git/objects"
        before = sorted(path.relative_to(objects).as_posix() for path in objects.rglob("*"))
        trace = self.root / "git-trace"
        env = dict(self.env, GIT_TRACE=str(trace),
                   PATH=str(Path(self.git).parent) + os.pathsep + os.environ["PATH"])
        env.pop("GIT_NO_LAZY_FETCH", None)
        result = subprocess.run(
            ["/bin/bash", str(REPO / "scripts/audit-repo.sh"),
             "--no-package-manager", "--dir", str(partial)],
            env=env, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Could not read Git data", result.stderr)
        self.assertNotRegex(trace.read_text(), r"\bfetch\b")
        self.assertEqual(
            sorted(path.relative_to(objects).as_posix() for path in objects.rglob("*")), before)

    def make_roadmap(self, index="docs/roadmap.md", brief_dir="docs/roadmap"):
        (self.project / index).parent.mkdir(parents=True, exist_ok=True)
        options = ["--root", str(self.project), "--index", index, "--dir", brief_dir]
        script = REPO / "agents/skills/roadmap/scripts/roadmap.py"
        subprocess.run([sys.executable, "-B", str(script), "init", *options],
                       env=self.env, check=True, capture_output=True)
        backlink = os.path.relpath(self.project / index, self.project / brief_dir)
        brief = self.write(f"{brief_dir}/ship.md",
                           "---\ntitle: Ship\nstatus: active\n---\n"
                           f"# Ship\n\n[Roadmap]({backlink})\n")
        subprocess.run([sys.executable, "-B", str(script), "sync", *options],
                       env=self.env, check=True, capture_output=True)
        return self.project / index, brief

    def test_validates_root_and_nested_skill_roadmaps(self):
        self.make_roadmap(index="ROADMAP.md", brief_dir="roadmap")
        self.make_roadmap(index="docs/roadmaps.md")
        (self.project / "docs/roadmap.md").symlink_to("../ROADMAP.md")
        for module in ("pathlib", "roadmaps", "output"):
            self.write(f"{module}.py", "raise AssertionError('repository code was executed')\n")
        result = self.run_audit("--skip-security")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("✓ ROADMAP.md: roadmap layout and briefs are valid", result.stdout)
        self.assertIn("✓ docs/roadmaps.md: roadmap layout and briefs are valid", result.stdout)
        self.assertEqual(result.stdout.count("roadmap layout and briefs are valid"), 2)
        self.assertEqual(result.stderr, "")

    def test_reports_roadmap_validation_errors_without_fixing_them(self):
        index, brief = self.make_roadmap()
        original_index, original_brief = index.read_text(), brief.read_text()
        cases = [
            (original_index, original_brief.replace("status: active", "status: shipped"),
             "status `shipped` is not one of"),
            (original_index, original_brief.replace("status: active",
                                                   "status: active\ndepends_on: [missing]"),
             "depends on unknown item `missing`"),
            (original_index, original_brief.replace("title: Ship", "title: Updated"),
             "generated lists are out of date"),
            (original_index.replace("<!-- roadmap:end -->", ""), original_brief,
             "needs exactly one pair of roadmap markers"),
            (original_index, original_brief + "\n[Missing](missing.md)\n",
             "broken link to missing.md"),
        ]
        for index_text, brief_text, expected in cases:
            with self.subTest(expected=expected):
                index.write_text(index_text)
                brief.write_text(brief_text)
                result = self.run_audit("--skip-security")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(expected, result.stdout)
                self.assertIn("    fix:", result.stdout)
                self.assertNotIn("roadmap layout and briefs are valid", result.stdout)
                self.assertEqual(index.read_text(), index_text)
                self.assertEqual(brief.read_text(), brief_text)

    def test_other_roadmap_formats_are_left_alone(self):
        self.write("docs/roadmap.md", "# Roadmap\n\n- [ ] Ship\n")
        result = self.run_audit("--skip-security")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No skill-managed roadmap found", result.stdout)
        self.assertNotIn("roadmap layout and briefs are valid", result.stdout)

    def test_unreadable_managed_roadmap_fails_validation(self):
        index, brief = self.make_roadmap()
        self.run_audit("--skip-security")
        brief.chmod(0)
        self.addCleanup(brief.chmod, 0o644)
        if os.access(brief, os.R_OK):
            self.skipTest("running with privileges that ignore file permissions")
        result = self.run_audit("--skip-security", stage=False)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("docs/roadmap.md: cannot read the roadmap", result.stdout)
        self.assertNotIn("roadmap layout and briefs are valid", result.stdout)
        brief.chmod(0o644)
        index.chmod(0)
        self.addCleanup(index.chmod, 0o644)
        result = self.run_audit("--skip-security", stage=False)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot read (PermissionError)", result.stdout)
        self.assertNotIn("No skill-managed roadmap found", result.stdout)

    def test_roadmap_env_briefs_are_not_read(self):
        self.make_roadmap()
        try:
            self.write("docs/roadmap/.env.local.md", "").write_bytes(b"\xffSECRET")
        except PermissionError:
            self.skipTest("the sandbox denies .env files, so this case is unverified here")
        result = self.run_audit("--skip-security")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("skipped 1 .env roadmap brief(s) without reading them", result.stdout)
        self.assertIn("roadmap validation is incomplete", result.stdout)
        self.assertNotIn("cannot read the roadmap", result.stdout)
        self.assertNotIn("SECRET", result.stdout + result.stderr)
        self.assertNotIn("roadmap layout and briefs are valid", result.stdout)

    def test_unavailable_roadmap_validator_is_not_a_pass(self):
        python = self.bin / "python3"
        python.write_text("#!/bin/sh\necho 'validator unavailable' >&2\nexit 127\n")
        python.chmod(0o755)
        result = self.run_audit("--skip-security")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No skill-managed roadmap found", result.stdout)
        self.assertNotIn("validator unavailable", result.stdout + result.stderr)
        self.make_roadmap()
        result = self.run_audit("--skip-security")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Could not validate skill-managed roadmaps", result.stdout)
        self.assertIn("validator unavailable", result.stdout)
        self.assertNotIn("roadmap layout and briefs are valid", result.stdout)

    def test_helpers_are_relative_to_script_not_home_checkout(self):
        (self.home / ".dotfiles").unlink()
        result = self.run_audit("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_invalid_arguments_and_nonrepository_fail(self):
        for args in (("--unknown",), ("--dir",), ("--since",), ("--dir=",),
                     ("--dir", str(self.home))):
            with self.subTest(args=args):
                result = self.run_audit(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)

    def test_subdirectory_audits_repository_root(self):
        self.package()
        subdir = self.project / "src"
        subdir.mkdir()
        result = self.run_audit("--skip-security", cwd=subdir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Package manager: npm", result.stdout)
        self.assertFalse(self.calls("npm") and ["audit", "--json"] in self.calls("npm"))

    def test_empty_signal_array_and_single_file_line_count(self):
        self.state.update(commits=[], authors="")
        self.write("test_example.py", "pass\n")
        result = self.run_audit()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("1 tracked files | 1 source files | ~1 lines", result.stdout)
        self.assertIn("Summary", result.stdout)

    def test_unusual_filenames_and_symlinks_are_not_dereferenced(self):
        self.state.update(commits=[], authors="")
        self.write("test odd's\nname.py", "pass\n" * 501)
        self.write("-option.py", "# TODO local\ntmp=$(mktemp /tmp/odd.XXXXXX)\n")
        outside = self.root / "outside.py"
        outside.write_text("TODO external\n" * 900)
        (self.project / "external.py").symlink_to(outside)
        result = self.run_audit()
        self.assertEqual(result.stderr, "")
        self.assertIn("2 tracked files | 2 source files | ~503 lines", result.stdout)
        self.assertIn("1 TODO/FIXME/HACK/XXX", result.stdout)
        self.assertNotIn("900 lines", result.stdout)
        self.assertIn("symlink", result.stdout)
        self.assertEqual(outside.read_text(), "TODO external\n" * 900)

    def test_workspace_label_requires_listed_packages(self):
        self.state.update(commits=[], authors="")
        self.package("pnpm")
        self.write("packages/a/package.json", "{}")
        cases = [
            ("pnpm-workspace.yaml", "packages: []\nminimumReleaseAge: 5760\n", False),
            ("pnpm-workspace.yaml", "minimumReleaseAge: 5760\noverrides:\n  - x\n", False),
            ("pnpm-workspace.yaml", "packages:\n  # comment\n  - 'packages/*'\n", True),
            ("pnpm-workspace.yaml", "packages: ['packages/*']\n", True),
            ("pnpm-workspace.yaml", "packages: # ['packages/*']\nminimumReleaseAge: 5760\n", False),
            ("pnpm-workspace.yaml", "packages: [ # none yet\n]\n", False),
            ("pnpm-workspace.yaml", "packages: [\n  'packages/*',\n]\n", True),
            ("pnpm-workspace.yaml", "packages :\n  - 'packages/*'\n", True),
            ("pnpm-workspace.yaml", '"packages":\r\n  - packages/*\r\n', True),
            ("pnpm-workspace.yaml", "packages:\n---\n", False),
        ]
        for name, content, expected in cases:
            with self.subTest(content=content):
                self.write(name, content)
                result = self.run_audit("--skip-security")
                self.assertEqual("workspace (" in result.stdout, expected, result.stdout[:400])
        (self.project / "pnpm-workspace.yaml").unlink()
        for workspaces, expected in (([], False), (["packages/*"], True), ({"packages": []}, False),
                                     ({"packages": ["packages/*"]}, True), ({"packages": "packages/*"}, False)):
            with self.subTest(workspaces=workspaces):
                manifest = json.loads((self.project / "package.json").read_text())
                manifest["workspaces"] = workspaces
                self.write("package.json", json.dumps(manifest))
                result = self.run_audit("--skip-security")
                self.assertEqual("workspace (" in result.stdout, expected, result.stdout[:400])

    def test_env_files_are_not_read(self):
        self.state.update(commits=[], authors="")
        try:
            self.write(".env.development", "TOKEN=x # TODO\n" * 40)
            self.write("app/.env", "TODO\n")
            self.write("docs/.env.local.md", "[guide](../README.md)\n")
        except PermissionError:
            self.skipTest("the sandbox denies .env files, so this case is unverified here")
        self.write(".environment.ts", "// TODO\n")
        self.write("notes.txt", "TODO\n")
        result = self.run_audit("--skip-security")
        self.assertIn("Skipped 3 tracked .env file(s) without reading them", result.stdout)
        self.assertIn("2 TODO/FIXME/HACK/XXX", result.stdout)
        self.assertIn("~2 lines", result.stdout)
        self.assertIn("Skipped 1 .env Markdown file(s) without reading them", result.stdout)
        self.assertNotIn("link to ../README.md", result.stdout)

    def test_unreadable_files_are_reported_but_not_issues(self):
        self.state.update(commits=[], authors="")
        self.write("notes.txt", "TODO\n")
        self.write("locked.txt", "TODO\nTODO\n")
        self.run_audit("--skip-security")
        locked = self.project / "locked.txt"
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o644)
        if os.access(locked, os.R_OK):
            self.skipTest("running with privileges that ignore file permissions")
        result = subprocess.run(["/bin/bash", str(REPO / "scripts/audit-repo.sh"), "--skip-security"],
                                cwd=self.project, env=self.env, text=True, input="",
                                capture_output=True, timeout=30)
        out = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        self.assertIn("Skipped 1 file(s) without read permission", out)
        self.assertNotIn("Could not count lines", out)
        self.assertEqual(result.stderr, "")
        self.assertIn("1 TODO/FIXME/HACK/XXX", out)
        self.assertIn("Conventional file names, placement and Markdown link casing look right", out)
        self.assertEqual(result.returncode, 0, out)

        readme = self.write("README.md", "[notes](NOTES.txt)\n")
        readme.chmod(0)
        self.addCleanup(readme.chmod, 0o644)
        result = subprocess.run(["/bin/bash", str(REPO / "scripts/audit-repo.sh"), "--skip-security"],
                                cwd=self.project, env=self.env, text=True, input="",
                                capture_output=True, timeout=30)
        out = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        self.assertIn("✗ Could not read 1 documentation file(s)", out)
        self.assertNotIn("Markdown link casing look right", out)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 1, out)

        design = self.write("DESIGN.md", "# Design\n")
        design.chmod(0)
        self.addCleanup(design.chmod, 0o644)
        result = subprocess.run(["/bin/bash", str(REPO / "scripts/audit-repo.sh"), "--skip-security"],
                                cwd=self.project, env=self.env, text=True, input="",
                                capture_output=True, timeout=30)
        out = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        self.assertIn("✗ Could not read 2 documentation file(s)", out)
        self.assertNotIn("has no design tokens", out)
        self.assertEqual(result.stderr, "")

    def test_ci_and_single_author_checks_need_a_remote(self):
        self.state.update(authors="2 Solo")
        self.write("app.py", "pass\n")
        result = self.run_audit("--skip-security")
        self.assertIn("No remote — CI check skipped", result.stdout)
        self.assertNotIn("No CI config found", result.stdout)
        self.assertIn("No remote — knowledge concentration check skipped", result.stdout)
        self.assertNotIn("single-author risk", result.stdout)
        self.add_remote()
        result = self.run_audit("--skip-security")
        self.assertIn("! No CI config found", result.stdout)
        self.assertIn("! Knowledge concentration: Solo wrote 100% of all commits", result.stdout)
        self.write(".github/workflows/ci.yml", "on: push\n")
        result = self.run_audit("--skip-security")
        self.assertIn("GitHub Actions: 1 workflow(s)", result.stdout)

    def test_ci_results_report_the_branch_failure_streak(self):
        self.write("app.py", "pass\n")
        self.write(".github/workflows/ci.yml", "on: push\n")
        # A local-only repository never asks GitHub.
        result = self.run_audit("--skip-security")
        self.assertIn("No remote — CI check skipped", result.stdout)
        self.assertEqual(self.calls("gh"), [])
        self.add_remote()
        branch = subprocess.check_output([self.git, "-C", str(self.project), "symbolic-ref", "--short", "HEAD"],
                                         env=self.env, text=True).strip()

        def run(conclusion, day, title="change", status="completed"):
            return {"status": status, "conclusion": conclusion if status == "completed" else "",
                    "createdAt": f"2026-11-{day:02d}T12:00:00Z", "displayTitle": title}

        for runs, expected, code in (
            ([run("success", 6)], f"✓ Latest CI run on {branch} passed (06.11.2026)", 0),
            ([run("failure", 6, "fix it")], f"✗ Latest CI run on {branch} failed (06.11.2026): fix it", 1),
            ([run("", 7, status="in_progress"), run("failure", 6, "latest"), run("timed_out", 5),
              run("success", 4), run("failure", 3)],
             f"✗ CI failing on {branch}: last 2 runs, since 05.11.2026; latest: latest "
             "(a newer run is in progress)", 1),
            ([run("failure", 20 - index) for index in range(20)],
             f"✗ CI failing on {branch}: last 20+ runs, since 01.11.2026; latest: change", 1),
            ([run("cancelled", 6)], f"• Latest CI run on {branch}: cancelled (06.11.2026)", 0),
            ([], f"• No CI runs on {branch}", 0),
        ):
            with self.subTest(expected=expected):
                self.state["gh_run"] = {"stdout": json.dumps(runs)}
                result = self.run_audit("--skip-security")
                self.assertIn(expected, result.stdout)
                self.assertEqual(result.returncode, code, result.stdout)
        self.assertIn(["run", "list", "--branch", branch, "--limit", "20",
                       "--json", "status,conclusion,createdAt,displayTitle"], self.calls("gh"))

        self.state["gh_run"] = {"stderr": "gh: not logged in", "status": 1}
        result = self.run_audit("--skip-security")
        self.assertIn(f"• CI results unavailable for {branch}", result.stdout)
        self.assertIn("gh: not logged in", result.stdout)
        self.assertNotIn("CI failing", result.stdout)

    def test_offline_skips_ci_results_and_package_managers(self):
        self.package("pnpm")
        self.write(".github/workflows/ci.yml", "on: push\n")
        self.add_remote()
        self.state["gh_run"] = {"stdout": "[]"}
        result = self.run_audit("--offline")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("CI results skipped (--offline)", result.stdout)
        self.assertIn("Security audit skipped (--no-package-manager)", result.stdout)
        for tool in ("gh", "npm", "pnpm", "node", "corepack"):
            self.assertEqual(self.calls(tool), [], f"{tool} ran:\n{result.stdout}")

    def test_documentation_names_placement_and_link_casing(self):
        self.state.update(commits=[], authors="")
        self.write("AGENTS.md", "# Rules\n")
        self.write("LICENSE", "MIT\n")
        self.write(".github/copilot-instructions.md", "# Copilot\n")
        self.write("docs/security.md", "# Threat model\n")
        self.write("docs/guide.md", "# Guide\n")
        self.write("DESIGN.md", "---\nname: Brand\ncolors:\n  primary: \"#000\"\n---\n# Design\n")
        result = self.run_audit("--skip-security")
        self.assertIn("Conventional file names, placement and Markdown link casing look right", result.stdout)

        self.write("docs/agents.md", "# Agent API\n")
        self.write("pkg/Readme.md", "# Package\n")
        self.write("changelog.md", "# Changes\n")
        self.write("copilot-instructions.md", "# Misplaced\n")
        self.write("app/DESIGN.md", "# Architecture\n\nNo tokens.\n")
        self.write("README.md", "[ok](docs/guide.md) [bad](docs/Guide.md#top) [gone](docs/missing.md)\n"
                   "[ref]: ./DOCS/guide.md\n`[code](docs/GUIDE.md)`\n```\n[fenced](docs/GUIDE.md)\n```\n"
                   "[web](https://example.com/Docs/Guide.md)\n")
        result = self.run_audit("--skip-security")
        out = result.stdout
        self.assertNotIn("look right", out)
        self.assertIn("docs/agents.md: agents that look for AGENTS.md here", out)
        self.assertIn("pkg/Readme.md: name it README.md", out)
        self.assertIn("changelog.md: name it CHANGELOG.md", out)
        self.assertIn("copilot-instructions.md: Copilot reads only .github/copilot-instructions.md", out)
        self.assertIn("app/DESIGN.md has no design tokens", out)
        self.assertEqual(out.count("has no design tokens"), 1)
        self.assertIn("README.md: link to docs/Guide.md differs in case from docs/guide.md", out)
        self.assertIn("README.md: link to ./DOCS/guide.md differs in case from docs/guide.md", out)
        self.assertNotIn("GUIDE.md", out)
        self.assertNotIn("missing.md", out)
        self.assertNotIn("security.md", out)
        self.assertEqual(out.count("differs in case"), 2)

    def test_missing_readme_and_agent_instructions(self):
        self.state.update(commits=[], authors="")
        self.write("src/README.md", "# Nested\n")
        out = self.run_audit("--skip-security").stdout
        self.assertIn("No README at the repository root", out)
        self.assertIn("No agent instructions (AGENTS.md); add one", out)
        self.assertNotIn("fit the agents' size limits", out)

        self.write("README.rst", "Project\n")
        self.write(".github/copilot-instructions.md", "# Copilot\n")
        out = self.run_audit("--skip-security").stdout
        self.assertNotIn("No README", out)
        self.assertIn("No AGENTS.md at the root, though .github/copilot-instructions.md shows agents work here", out)

        self.write("AGENTS.md", "# Rules\n")
        out = self.run_audit("--skip-security").stdout
        self.assertNotIn("No AGENTS.md", out)
        self.assertNotIn("No agent instructions", out)
        self.assertIn("Agent instruction files fit the agents' size limits", out)

        (self.project / "README.rst").unlink()
        out = self.run_audit("--skip-security", stage=False).stdout
        self.assertIn("No README at the repository root", out)

    def test_claude_md_must_import_agents_md_beside_it(self):
        self.state.update(commits=[], authors="")
        self.write("README.md", "# Project\n")
        self.write("AGENTS.md", "# Rules\n")
        self.write("CLAUDE.md", "# Claude only\n")
        self.write("pkg/AGENTS.md", "# Package\n")
        self.write("pkg/.claude/CLAUDE.md", "Read @../AGENTS.md first.\n")
        self.write("app/AGENTS.md", "# App\n")
        self.write("app/.claude/CLAUDE.md", "@AGENTS.md\n")
        self.write("lib/AGENTS.md", "# Lib\n")
        self.write("lib/.claude/CLAUDE.md", "# No import\n")
        out = self.run_audit("--skip-security").stdout
        self.assertIn("CLAUDE.md: Claude Code reads it instead of AGENTS.md; add @AGENTS.md", out)
        self.assertIn("lib/.claude/CLAUDE.md: Claude Code reads it instead of lib/AGENTS.md; add @../AGENTS.md", out)
        self.assertIn("app/.claude/CLAUDE.md: Claude Code reads it instead of app/AGENTS.md; add @../AGENTS.md", out)
        self.assertNotIn("pkg/.claude/CLAUDE.md", out)
        self.assertEqual(out.count("reads it instead of"), 3)
        self.assertNotIn("fit the agents' size limits", out)

        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.write("app/.claude/CLAUDE.md", "@../AGENTS.md\n")
        (self.project / "lib/.claude/CLAUDE.md").unlink()
        (self.project / "lib/.claude/CLAUDE.md").symlink_to("../AGENTS.md")
        out = self.run_audit("--skip-security").stdout
        self.assertNotIn("reads it instead of", out)
        self.assertIn("Agent instruction files fit the agents' size limits", out)

    def test_instruction_files_over_the_line_limit(self):
        self.state.update(commits=[], authors="")
        self.write("README.md", "# Project\n")
        self.write("AGENTS.md", "rule\n" * 200)
        self.write("CLAUDE.md", "@AGENTS.md\n" + "rule\n" * 200)
        self.write(".github/copilot-instructions.md", "rule\n" * 250)
        out = self.run_audit("--skip-security").stdout
        self.assertNotIn("AGENTS.md: 200 lines", out)
        self.assertIn("CLAUDE.md: 201 lines; keep instruction files under 200", out)
        self.assertIn(".github/copilot-instructions.md: 250 lines", out)
        self.assertEqual(out.count("; keep instruction files under 200"), 2)

    def test_codex_chain_over_32_kib_is_reported_once_at_its_shallowest_folder(self):
        self.state.update(commits=[], authors="")
        self.write("README.md", "# Project\n")
        line = "x" * 99 + "\n"
        self.write("AGENTS.md", line * 100)                  # 10,000 bytes
        self.write("a/AGENTS.md", line * 250)                # 25,000 bytes: chain to a/ is 35,000
        self.write("a/b/AGENTS.md", line * 10)               # deeper, also over, not repeated
        self.write("c/AGENTS.md", line * 250)                # would be over; the override replaces it
        self.write("c/AGENTS.override.md", line * 10)
        self.write("d/AGENTS.md", line * 227)                # 22,700: chain to d/ is 32,700, under
        out = self.run_audit("--skip-security").stdout
        self.assertIn("from the root down to a total 34 KiB", out)
        self.assertEqual(out.count("Codex reads at most 32 KiB"), 1, out)

        (self.project / "a/AGENTS.md").write_text(line * 100)
        out = self.run_audit("--skip-security").stdout
        self.assertNotIn("Codex reads at most", out)

        (self.project / "AGENTS.md").write_text(line * 340)  # 34,000 bytes on its own
        out = self.run_audit("--skip-security").stdout
        self.assertIn("Codex reads at most 32 KiB of AGENTS.md files by default; those at the root total 33 KiB", out)

    def test_instruction_links_are_not_read(self):
        self.state.update(commits=[], authors="")
        self.write("README.md", "# Project\n")
        outside = self.root / "outside.md"
        outside.write_text("secret\n" * 40000)
        (self.project / "AGENTS.md").symlink_to(outside)
        out = self.run_audit("--skip-security").stdout
        self.assertNotIn("Codex reads at most", out)
        self.assertNotIn("lines; keep instruction files", out)
        self.assertIn("Agent instruction files fit the agents' size limits", out)

    def test_audit_failures_and_unknown_shapes_never_report_clean(self):
        self.package()
        cases = [
            {"stdout": '{"error":{"code":"ENETWORK"}}', "status": 1},
            {"stdout": "not json", "status": 1, "stderr": "network unavailable"},
            {"stdout": "{}"},
            {"stdout": '{"metadata":{"vulnerabilities":{"critical":-1,"high":0,"moderate":0,"low":0}}}'},
            {**self.state["npm_audit"], "status": 1},
            {"stdout": "", "status": 127, "stderr": "missing tool"},
        ]
        for output in cases:
            with self.subTest(output=output):
                self.state["npm_audit"] = output
                result = self.run_audit()
                self.assertNotIn("No known vulnerabilities", result.stdout)
                self.assertIn("could not", result.stdout.lower())
                self.assertIn("Summary", result.stdout)
                self.assertEqual(result.returncode, 1, result.stdout)

    def test_vulnerabilities_are_counted_even_when_audit_exits_one(self):
        self.package()
        self.state["npm_audit"] = {"status": 1, "stdout": json.dumps({
            "metadata": {"vulnerabilities": {"critical": 1, "high": 2, "moderate": 3, "low": 4}},
        })}
        result = self.run_audit()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Critical vulnerabilities: 1", result.stdout)
        self.assertIn("High vulnerabilities: 2", result.stdout)
        self.assertIn("Moderate vulnerabilities: 3", result.stdout)

    def test_outdated_counts_packages_not_table_lines_and_reports_failure(self):
        for pm in ("npm", "pnpm"):
            self.package(pm)
            for payload, expected in (
                ({"stdout": "{}"}, "All dependencies appear up-to-date"),
                ({"status": 1, "stdout": '{"one":{"latest":"2.0.0"},"two":{"latest":"3.0.0"}}'},
                 "2 outdated package(s)"),
                ({"status": 1, "stdout": '{"error":{"code":"ENETWORK"}}'}, "Outdated check could not"),
                ({"status": 1, "stdout": "", "stderr": "offline"}, "Outdated check could not"),
            ):
                with self.subTest(pm=pm, payload=payload):
                    self.state[pm + "_outdated"] = payload
                    result = self.run_audit("--skip-security")
                    self.assertIn(expected, result.stdout)
                    self.assertEqual(result.returncode, 1 if "could not" in expected else 0, result.stdout)
                    self.assertIn(["outdated", "--json"], self.calls(pm))
                    self.assertNotIn(["audit", "--json"], self.calls(pm))

    def test_bun_and_unsupported_managers_do_not_make_false_support_claims(self):
        for pm in ("bun", "yarn"):
            with self.subTest(pm=pm):
                self.package(pm)
                result = self.run_audit()
                self.assertNotIn("does not support", result.stdout)
                self.assertNotIn("not supported", result.stdout)
                self.assertFalse(self.calls(pm))
                self.assertIn("not implemented", result.stdout)

    def test_global_cooldowns_and_invalid_values(self):
        self.package("npm")
        (self.home / ".npmrc").write_text("min-release-age=3\n")
        result = self.run_audit("--skip-security")
        self.assertIn("Release-age cooldown: 3d", result.stdout)
        self.package("pnpm")
        for value, expected in (("oops", "Unrecognized"), ("0", "disabled"),
                                ("0008", "Release-age cooldown: 8m"),
                                ("4320 # comment", "Release-age cooldown: 3d"),
                                ("$(false)", "Unrecognized")):
            with self.subTest(value=value):
                self.write(".npmrc", "minimum-release-age=" + value + "\n")
                result = self.run_audit("--skip-security")
                self.assertEqual(result.stderr, "")
                self.assertIn(expected, result.stdout)
                self.assertIn("Summary", result.stdout)

    def test_vendored_node_runtime_is_flagged_only_when_it_escapes_the_repository(self):
        self.package("pnpm")
        modules = self.project / "node_modules"
        (modules / ".bin").mkdir(parents=True)
        outside = self.root / "pnpm-store" / "node" / "bin"
        outside.mkdir(parents=True)
        (outside / "node").write_text("#!/bin/sh\n")
        inside = modules / ".pnpm" / "node@runtime" / "bin"
        inside.mkdir(parents=True)
        (inside / "node").write_text("#!/bin/sh\n")

        (modules / ".bin" / "node").symlink_to(outside / "node")
        result = self.run_audit("--skip-security")
        self.assertEqual(result.stderr, "")
        self.assertIn("resolves outside the repository", result.stdout)
        self.assertIn("rm -f node_modules/node", result.stdout)

        (modules / ".bin" / "node").unlink()
        (modules / ".bin" / "node").symlink_to(inside / "node")
        result = self.run_audit("--skip-security")
        self.assertEqual(result.stderr, "")
        self.assertNotIn("resolves outside the repository", result.stdout)
        self.assertIn("kept inside the repository", result.stdout)

        (modules / ".bin" / "node").unlink()
        result = self.run_audit("--skip-security")
        self.assertNotIn("Vendored Node runtime", result.stdout)

    def test_devengines_download_notice_respects_runtime_opt_out(self):
        self.package("pnpm")
        manifest = json.loads((self.project / "package.json").read_text())
        manifest["devEngines"] = {"runtime": {"name": "node", "version": "^24.19.0",
                                              "onFail": "download"}}
        self.write("package.json", json.dumps(manifest))
        result = self.run_audit("--skip-security")
        self.assertEqual(result.stderr, "")
        self.assertIn("onFail=download", result.stdout)
        self.assertIn("runtimeOnFail: ignore", result.stdout)

        for value in ("ignore", '"ignore"', "ignore # keep fnm's node"):
            with self.subTest(value=value):
                self.write("pnpm-workspace.yaml", "runtimeOnFail: " + value + "\n")
                result = self.run_audit("--skip-security")
                self.assertEqual(result.stderr, "")
                self.assertNotIn("onFail=download", result.stdout)

        self.write("pnpm-workspace.yaml", "runtimeOnFail: error\n")
        result = self.run_audit("--skip-security")
        self.assertIn("onFail=download", result.stdout)

    def test_jsonc_and_inherited_typescript_settings_are_not_declared_disabled(self):
        self.package()
        self.write("source.ts", "export {};\n")
        for content in ('{// comment\n"compilerOptions":{"strict":true}}',
                        '{"extends":"./base.json"}'):
            with self.subTest(content=content):
                self.write("tsconfig.json", content)
                result = self.run_audit("--skip-security")
                self.assertNotIn("strict mode not enabled", result.stdout)
                self.assertIn("not evaluated", result.stdout)

    def test_history_uses_consistent_filters_and_requested_lookback(self):
        self.write("test_example.py", "pass\n")
        self.state["changed_files"] = ["packages/app/dist/generated.js", "test_example.py"]
        result = self.run_audit("--since", "2 weeks ago")
        self.assertNotIn("generated.js", result.stdout)
        self.assertNotIn("last year", result.stdout)
        for args in self.calls("git"):
            if args[:1] == ["log"]:
                self.assertIn("--no-merges", args)

    def test_history_accepts_compact_duration(self):
        result = self.run_audit("--since", "7d", "--no-package-manager")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any("--since=604800 seconds ago" in args for args in self.calls("git")))
        result = self.run_audit("--since", "1d12h", "--no-package-manager")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any("--since=129600 seconds ago" in args for args in self.calls("git")))
        result = self.run_audit("--since", "15m2h", "--no-package-manager")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid --since duration", result.stderr)
        for typo in ("2h15", "2h 15m", " 2h15m", "2h15m "):
            result = self.run_audit("--since", typo, "--no-package-manager")
            self.assertEqual(result.returncode, 2, typo)
            self.assertIn("invalid --since duration", result.stderr)

    def test_inactive_months_are_included_in_velocity(self):
        today = datetime.date.today()
        older = today.replace(day=1) - datetime.timedelta(days=180)
        self.state["months"] = [older.strftime("%Y-%m")] * 24
        self.write("test_example.py", "pass\n")
        result = self.run_audit()
        self.assertIn("Velocity: slowing", result.stdout)
        self.assertIn("recent avg 0/mo vs 12-mo avg 2/mo", result.stdout)
        self.assertIn("including inactive months", result.stdout)

    def test_framework_scopes_and_default_test_placeholder(self):
        self.package()
        manifest = json.loads((self.project / "package.json").read_text())
        manifest["devDependencies"] = {"@playwright/test": "1.0.0"}
        manifest["scripts"]["test"] = 'echo "Error: no test specified" && exit 1'
        self.write("package.json", json.dumps(manifest))
        result = self.run_audit("--skip-security")
        self.assertIn("Test framework(s): playwright", result.stdout)
        self.assertIn("✗ test script is a placeholder", result.stdout)
        self.assertEqual(result.returncode, 1, result.stdout)
        for script in ('echo "Error: no test specified" && exit 1 || true', 'echo "Error: no test specified"'):
            with self.subTest(script=script):
                manifest["scripts"]["test"] = script
                self.write("package.json", json.dumps(manifest))
                result = self.run_audit("--skip-security")
                self.assertNotIn("placeholder", result.stdout)
                self.assertEqual(result.returncode, 0, result.stdout)

    def test_completed_audit_is_recorded_with_findings_but_not_after_a_failed_check(self):
        state = self.root / "state"
        self.env["DOTFILES_STATE_HOME"] = str(state)
        self.package()
        manifest = json.loads((self.project / "package.json").read_text())
        manifest["scripts"]["test"] = 'echo "Error: no test specified" && exit 1'
        self.write("package.json", json.dumps(manifest))

        def runs():
            log = state / "runs.jsonl"
            return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

        findings = self.run_audit()
        self.assertEqual(findings.returncode, 1, findings.stdout)
        self.assertIn("test script is a placeholder", findings.stdout)
        [run] = runs()
        self.assertEqual((run["item"], run["outcome"], run["repo"]),
                         ("audit-repo", "completed", str(self.project.resolve())))

        for args in (("--skip-security",), ("--no-package-manager",)):
            with self.subTest(args=args):
                self.assertNotIn("could not", self.run_audit(*args).stdout.lower())
                self.assertEqual(len(runs()), 1)
        self.state["npm_audit"] = {"stdout": "", "status": 127, "stderr": "missing tool"}
        failed = self.run_audit()
        self.assertIn("Audit could not be evaluated", failed.stdout)
        self.assertEqual(len(runs()), 1)

    def test_history_and_test_discovery_heuristics_warn_without_failing(self):
        commits = ["c%d fix" % i for i in range(10)]
        self.state.update(commits=commits, authors="10 Solo", changed_files=["app.py"] * 10,
                          bug_commits=commits, fire_commits=commits[:6])
        self.write("app.py", "pass\n")
        self.add_remote()
        result = self.run_audit("--skip-security")
        for finding in ("Top churn: app.py changed in 100%", "Solo wrote 100% of all commits",
                        "10 fix-labelled commits (100% of total)", "Firefighting: 6 hotfix",
                        "No test files found"):
            self.assertRegex(result.stdout, "! [^\n]*" + re.escape(finding))
        self.assertNotIn("✗ ", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_git_read_failure_is_explicit(self):
        for command in ("log", "shortlog", "ls-files"):
            with self.subTest(command=command):
                self.state["git_failure"] = command
                result = self.run_audit()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Simulated Git read failure", result.stderr)
                self.assertNotIn("No notable signals", result.stdout)

    def test_manager_detection_stays_inside_repository_and_checks_lockfile(self):
        self.package()
        manifest = json.loads((self.project / "package.json").read_text())
        manifest.pop("packageManager")
        self.write("package.json", json.dumps(manifest))
        (self.project / "package-lock.json").unlink()
        (self.root / "package.json").write_text('{"packageManager":"pnpm@11.0.0"}')
        result = self.run_audit("--skip-security")
        self.assertIn("Package manager: npm", result.stdout)
        self.assertFalse(self.calls("pnpm"))
        self.package("pnpm")
        (self.project / "pnpm-lock.yaml").unlink()
        self.write("package-lock.json", "{}")
        result = self.run_audit("--skip-security")
        self.assertIn("packageManager field says 'pnpm' but lockfile belongs to 'npm'", result.stdout)

    def test_generated_files_are_excluded_at_any_depth(self):
        self.state.update(commits=[], authors="")
        self.write("test_example.py", "pass\n")
        self.write("packages/app/dist/generated.js", "TODO\n" * 600)
        self.write("node_modules/dependency/index.js", "TODO\n" * 600)
        result = self.run_audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 tracked files | 1 source files | ~1 lines", result.stdout)
        self.assertIn("No TODO/FIXME/HACK/XXX markers", result.stdout)


if __name__ == "__main__":
    unittest.main()
