"""Tests for scripts/dotfiles-due.py and the run log in scripts/lib/run_cadence.py."""

import datetime
import fcntl
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/dotfiles-due.py"
RECORDER = REPO / "scripts/lib/run_cadence.py"
SKILL = REPO / "agents/skills/roadmap/scripts/roadmap.py"
sys.path.insert(0, str(REPO / "scripts/lib"))
import run_cadence  # noqa: E402

TODAY = "2026-12-14"


class RunCadenceTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dotfiles-due-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("GIT_") and key not in ("DOTFILES_STATE_HOME", "XDG_STATE_HOME")}
        self.env.update(HOME=str(self.home), NO_COLOR="1", GIT_CONFIG_GLOBAL=str(self.root / "gitconfig"),
                        GIT_CONFIG_NOSYSTEM="1", PATH="/usr/bin:/bin")
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"),
                           ("init.defaultBranch", "main")):
            self.git(self.root, "config", "--global", key, value)
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log = self.home / ".local/state/dotfiles/runs.jsonl"

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def make_repo(self, relative):
        path = self.root / relative
        path.mkdir(parents=True)
        self.git(path, "init", "-q")
        (path / "README.md").write_text("x\n")
        self.git(path, "add", "README.md")
        self.git(path, "commit", "-q", "-m", "first")
        return path

    def entries(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def write_log(self, *entries):
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    def due(self, *args, cwd=None, today=TODAY):
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), *args, "--today", today],
                                cwd=cwd or self.home, env=self.env, capture_output=True, text=True,
                                timeout=60)
        return result

    def due_json(self, *args, cwd=None, today=TODAY):
        result = self.due(*args, "--json", cwd=cwd, today=today)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)


class StateTests(RunCadenceTestCase):
    def test_only_completed_and_empty_outcomes_are_written(self):
        for outcome in run_cadence.OUTCOMES:
            run_cadence.record("dotfiles-update", outcome)
        self.assertEqual([entry["outcome"] for entry in self.entries()], ["completed", "empty"])
        self.assertTrue(all(entry["item"] == "dotfiles-update" and "repo" not in entry
                            for entry in self.entries()))

    def test_repository_runs_are_keyed_by_main_worktree_with_root_commits(self):
        main = self.make_repo("code/app")
        linked = self.root / "worktrees/app-feature"
        self.git(main, "worktree", "add", "-q", "-b", "feature", str(linked))
        root = self.git(main, "rev-list", "--max-parents=0", "HEAD")
        run_cadence.record("audit-repo", "completed", repo=str(linked))
        [entry] = self.entries()
        self.assertEqual(entry["repo"], str(main))
        self.assertEqual(entry["roots"], [root])
        with self.assertRaises(ValueError):
            run_cadence.record("audit-repo", "completed")
        with self.assertRaises(ValueError):
            run_cadence.record("dotfiles-update", "completed", repo=str(main))
        self.assertEqual(len(self.entries()), 1)

    def test_separate_git_directories_and_submodules_share_one_key_per_repository(self):
        self.git(self.root, "config", "--global", "safe.bareRepository", "explicit")
        store, main, linked = self.root / "store", self.root / "code/split", self.root / "worktrees/split-b"
        main.parent.mkdir()
        self.git(self.root, "init", "-q", f"--separate-git-dir={store}", str(main))
        self.git(main, "commit", "-q", "--allow-empty", "-m", "first")
        self.git(main, "worktree", "add", "-q", "-b", "b", str(linked))
        self.assertEqual({run_cadence.repository(str(path)) for path in (main, linked, store)}, {str(store)})

        super_repo = self.make_repo("code/super")
        self.git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(main), "sub")
        modules = super_repo / ".git/modules/sub"
        self.assertEqual(run_cadence.repository(str(super_repo / "sub")), str(super_repo / "sub"))
        self.assertEqual(run_cadence.repository(str(modules)), str(super_repo / "sub"))

    def test_truncated_last_line_is_skipped_and_next_record_starts_a_new_line(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text('{"event": "run", "item": "clean-caches", "outcome": "completed", '
                            '"at": "2026-12-01T10:00:00+01:00"}\n{"event": "ru')
        entries, warnings = run_cadence.load()
        self.assertEqual(len(entries), 1)
        self.assertIn("truncated last line", warnings[0])
        self.assertTrue(run_cadence.record("dotfiles-update", "completed"))
        entries, warnings = run_cadence.load()
        self.assertEqual([entry["item"] for entry in entries], ["clean-caches", "dotfiles-update"])
        self.assertIn("unreadable line 2", warnings[0])

    def test_write_failure_warns_without_failing_the_command(self):
        blocker = self.home / ".local/state"
        blocker.parent.mkdir(parents=True)
        blocker.write_text("not a folder")
        result = subprocess.run([sys.executable, "-B", str(RECORDER), "record", "dotfiles-update", "completed"],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Warning: could not record the run", result.stderr)

    def test_records_wait_for_the_lock_and_rewrites_hold_it(self):
        holder = subprocess.Popen(
            [sys.executable, "-B", "-c",
             "import sys; sys.path.insert(0, sys.argv[1]); import run_cadence\n"
             "with run_cadence.locked():\n    print('locked', flush=True); sys.stdin.read()",
             str(REPO / "scripts/lib")],
            env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait, 30)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.stdin.close)  # runs first, so a failed check does not leave the holder waiting
        self.assertEqual(holder.stdout.readline().strip(), "locked")
        writer = threading.Thread(target=run_cadence.record, args=("dotfiles-update", "completed"))
        writer.start()
        writer.join(0.5)
        self.assertTrue(writer.is_alive(), "record wrote while another process held the lock")
        self.assertEqual(self.entries(), [])
        holder.stdin.close()
        writer.join(30)
        self.assertFalse(writer.is_alive())
        self.assertEqual(len(self.entries()), 1)

        def change(entries):
            with open(self.log.parent / "runs.lock") as lock:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return entries

        run_cadence.rewrite(change)
        self.assertEqual(len(self.entries()), 1)


class ReportTests(RunCadenceTestCase):
    def test_default_view_lists_due_machine_items_that_apply_here(self):
        self.write_log(
            {"event": "run", "item": "dotfiles-update", "outcome": "completed", "at": "2026-12-01T09:00:00+01:00"},
            {"event": "run", "item": "clean-caches", "outcome": "empty", "at": "2026-12-01T09:00:00+01:00"},
        )
        report = self.due_json()
        rows = {row["item"]: row for row in report["machine"]}
        # dotfiles-update runs weekly, so it is overdue; clean-caches is next due 31 December.
        self.assertEqual(rows["dotfiles-update"]["next_due"], "2026-12-08")
        self.assertNotIn("clean-caches", rows)
        # Docker, Copilot and Codex are not on PATH here.
        self.assertNotIn("clean-docker build-cache", rows)
        everything = {row["item"]: row for row in self.due_json("--all")["machine"]}
        self.assertFalse(everything["clean-docker build-cache"]["applies"])
        self.assertEqual(everything["clean-caches"]["next_due"], "2026-12-31")
        self.assertFalse(everything["clean-caches"]["due"])
        self.assertEqual(report["repositories"], [])

        text = self.due()
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("dotfiles-update", text.stdout)
        self.assertIn("overdue since 2026-12-08", text.stdout)
        self.assertNotIn("clean-caches", text.stdout)

    def test_new_repository_items_are_first_due_one_interval_after_it_was_created(self):
        repo = self.make_repo("code/app")
        created = datetime.date.today()
        [entry] = self.due_json(cwd=repo / ".", today=created.isoformat())["repositories"]
        self.assertEqual((entry["path"], entry["tracked"], entry["items"]), (str(repo), False, []))
        self.assertIn("Not tracked yet", self.due(cwd=repo).stdout)
        self.assertEqual(self.entries(), [])

        later = (created + datetime.timedelta(days=90)).isoformat()
        rows = {row["item"]: row for row in self.due_json(cwd=repo, today=later)["repositories"][0]["items"]}
        self.assertEqual(set(rows), {"wipe-clean", "prune-branches", "audit-repo", "skill agents-md-repair",
                                     "skill doc-sync", "skill repo-audit"})
        self.assertEqual((rows["audit-repo"]["since"], rows["audit-repo"]["next_due"]),
                         (created.isoformat(), (created + datetime.timedelta(days=30)).isoformat()))
        self.assertIn("never run, due since", self.due(cwd=repo, today=later).stdout)
        soon = self.due("--all", cwd=repo, today=created.isoformat())
        self.assertNotIn("never run,", soon.stdout)

        added = self.due("--add", str(repo))
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertIn("first due one interval after", added.stdout)
        self.assertTrue(self.due_json("--all")["repositories"][0]["tracked"])
        listed = {row["item"]: row for row in self.due_json("--all", today=created.isoformat())
                  ["repositories"][0]["items"]}
        self.assertFalse(listed["audit-repo"]["due"])
        self.assertIn(f"never run, first due {listed['audit-repo']['next_due']}",
                      self.due("--all", today=created.isoformat()).stdout)
        run_cadence.record("audit-repo", "completed", repo=str(repo))
        audit = {row["item"]: row for row in self.due_json("--all", today=later)["repositories"][0]["items"]}
        self.assertEqual((audit["audit-repo"]["last_run"], audit["audit-repo"]["since"]),
                         (created.isoformat(), None))
        self.assertEqual(audit["audit-repo"]["next_due"], (created + datetime.timedelta(days=30)).isoformat())

        forgotten = self.due("--forget", str(repo))
        self.assertEqual(forgotten.returncode, 0, forgotten.stderr)
        self.assertEqual(self.entries(), [])
        again = self.due("--forget", str(repo))
        self.assertEqual(again.returncode, 1)
        self.assertIn("not tracked", again.stderr)

    def test_outside_a_repository_lists_tracked_repositories_below_with_items_due(self):
        first, second, outside = self.make_repo("code/first"), self.make_repo("code/group/second"), \
            self.make_repo("elsewhere/app")
        self.make_repo("code/untracked")
        for repo in (first, second, outside):
            run_cadence.add(str(repo))
        self.write_log(*self.entries(), {"event": "run", "item": "audit-repo", "outcome": "completed",
                                         "repo": str(first), "at": "2026-01-05T10:00:00+01:00"})
        today = datetime.date.today()
        later = (today + datetime.timedelta(days=20)).isoformat()
        soon = self.due_json(cwd=self.root / "code", today="2026-01-10")
        self.assertEqual((soon["view"], soon["checked"], soon["repositories"]), ("below", 2, []))
        self.assertIn("0 of 2 tracked repositories with items due",
                      self.due(cwd=self.root / "code", today="2026-01-10").stdout)

        report = self.due_json(cwd=self.root / "code", today=later)
        self.assertEqual([repo["path"] for repo in report["repositories"]], [str(first)])
        self.assertEqual({row["item"] for row in report["repositories"][0]["items"]}, {"audit-repo"})
        self.assertIn("1 of 2 tracked repositories with items due",
                      self.due(cwd=self.root / "code", today=later).stdout)
        self.assertNotIn("checked", self.due_json(cwd=first, today=later))

    def test_moved_repository_is_suggested_and_move_keeps_its_records(self):
        repo = self.make_repo("code/app")
        run_cadence.record("prune-branches", "completed", repo=str(repo))
        moved = self.root / "elsewhere/app"
        moved.parent.mkdir()
        repo.rename(moved)

        everything = self.due_json("--all")
        self.assertTrue(everything["repositories"][0]["missing"])
        self.assertEqual(self.due_json(cwd=moved)["suggestions"], [{"move": [str(repo), str(moved)]}])

        result = self.due("--move", str(repo), str(moved))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([entry["repo"] for entry in self.entries()], [str(moved)])
        items = {row["item"] for row in self.due_json(cwd=moved)["repositories"][0]["items"]}
        self.assertNotIn("prune-branches", items)

        other = self.make_repo("code/other")
        run_cadence.record("audit-repo", "completed", repo=str(other))
        refused = self.due("--move", str(moved), str(other))
        self.assertEqual(refused.returncode, 1)
        self.assertIn("already has records", refused.stderr)
        self.assertEqual(sorted(entry["repo"] for entry in self.entries()), sorted([str(moved), str(other)]))

    def test_move_is_suggested_only_for_a_single_missing_repository_with_the_same_root(self):
        repo = self.make_repo("code/app")
        clones = []
        for name in ("old-one", "old-two"):
            clone = self.root / name
            self.git(self.root, "clone", "-q", str(repo), str(clone))
            run_cadence.record("prune-branches", "completed", repo=str(clone))
            clones.append(clone)
        for clone in clones:
            subprocess.run(["rm", "-rf", str(clone)], check=True)
        self.assertEqual(self.due_json(cwd=repo)["suggestions"], [])
        unrelated = self.make_repo("code/unrelated")
        self.assertEqual(self.due_json(cwd=unrelated)["suggestions"], [])

    def test_move_suggestion_quotes_paths_with_spaces(self):
        repo = self.make_repo("code/My App")
        run_cadence.record("prune-branches", "completed", repo=str(repo))
        moved = self.root / "code/Renamed App"
        repo.rename(moved)
        suggestion = next(line.strip() for line in self.due(cwd=moved).stdout.splitlines()
                          if line.strip().startswith("dotfiles-due --move"))
        self.assertEqual(shlex.split(suggestion)[2:], [str(repo), str(moved)])

    def test_forget_prefers_an_exact_recorded_path_over_its_enclosing_repository(self):
        outer = self.make_repo("code/outer")
        inner = self.make_repo("code/outer/inner")
        for repo in (outer, inner):
            run_cadence.record("audit-repo", "completed", repo=str(repo))
        inner.rename(self.root / "code/inner-moved")
        inner.mkdir()
        result = self.due("--forget", str(inner))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([entry["repo"] for entry in self.entries()], [str(outer)])

    def test_repository_routines_that_are_due_or_never_done(self):
        repo = self.make_repo("code/app")
        options = ["--root", str(repo), "--index", "ROADMAP.md", "--dir", "roadmap"]
        subprocess.run([sys.executable, str(SKILL), "init", *options], check=True, capture_output=True)
        briefs = {
            "weekly": "kind: routine\nevery: 1w\nlast_done: 2026-12-01",
            "fresh": "kind: routine\nevery: 1m\nlast_done: 2026-12-10",
            "new": "kind: routine\nevery: 1m",
        }
        for slug, fields in briefs.items():
            (repo / "roadmap" / f"{slug}.md").write_text(
                f"---\ntitle: {slug.title()}\nstatus: ready\n{fields}\n---\n# {slug}\n\n[Roadmap](../ROADMAP.md)\n")
        subprocess.run([sys.executable, str(SKILL), "sync", *options], check=True, capture_output=True)

        routines = {row["slug"]: row for row in self.due_json(cwd=repo)["routines"]}
        self.assertEqual(set(routines), {"weekly", "new"})
        self.assertEqual(self.due_json()["routines"], [])
        self.assertEqual(self.due_json("--all")["routines"], [])
        config = self.home / ".config/dotfiles/roadmap-paths"
        config.parent.mkdir(parents=True)
        config.write_text(f"{repo}\n")
        everywhere = self.due_json("--all")["routines"]
        self.assertEqual({row["slug"] for row in everywhere}, {"weekly", "new"})
        listed = self.due("--all").stdout
        self.assertIn("Weekly", listed)
        self.assertIn("never done", listed)
        self.assertEqual(routines["weekly"]["next_due"], "2026-12-08")
        self.assertIsNone(routines["new"]["last_done"])
        text = self.due(cwd=repo).stdout
        self.assertIn("never done", text)
        self.assertIn("due since 2026-12-08", text)

    def test_done_marks_a_listed_skill_for_the_current_repository_only(self):
        repo = self.make_repo("work/app")
        outside = self.due("--done", "doc-sync")
        self.assertEqual(outside.returncode, 1)
        self.assertIn("run --done inside the repository", outside.stderr)
        unlisted = self.due("--done", "tidy-diff", cwd=repo)
        self.assertEqual(unlisted.returncode, 1)
        self.assertEqual(self.entries(), [])

        result = self.due("--done", "doc-sync", cwd=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([(entry["item"], entry["repo"]) for entry in self.entries()],
                         [("skill doc-sync", str(repo))])
        later = (datetime.date.today() + datetime.timedelta(days=90)).isoformat()
        items = {item["item"]: item for item in self.due_json("--all", today=later)["repositories"][0]["items"]}
        self.assertEqual(items["skill doc-sync"]["last_run"], datetime.date.today().isoformat())
        self.assertIsNone(items["skill doc-sync"]["since"])
        self.assertTrue(items["skill repo-audit"]["due"])

    def test_done_for_a_skill_mode_also_counts_as_the_skill_run(self):
        repo = self.make_repo("work/app")
        result = self.due("--done", "repo-audit:deep", cwd=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(entry["item"] for entry in self.entries()),
                         ["skill repo-audit", "skill repo-audit:deep"])
        self.assertEqual(self.due("--done", "repo-audit:shallow", cwd=repo).returncode, 1)

    def test_skill_cadence_accepts_only_listed_repo_authored_skills(self):
        skills = self.root / "skills"
        (skills / "audit").mkdir(parents=True)
        (skills / "audit/SKILL.md").write_text("---\nname: audit\n---\n")
        cadence = skills / "cadence.txt"
        cadence.write_text("# comment\n\naudit|repo|30\naudit:deep|repo|180\n")
        self.assertEqual({name: (item.scope, item.days)
                          for name, item in run_cadence.skill_cadence(cadence).items()},
                         {"audit": ("repo", 30), "audit:deep": ("repo", 180)})
        (self.root / "outside").mkdir()
        (self.root / "outside/SKILL.md").write_text("---\nname: outside\n---\n")
        (skills / "linked").symlink_to(self.root / "outside")
        for line in ("missing|repo|30", "audit|weekly|30", "audit|repo|0", "audit|repo|3651", "audit|repo",
                     "audit|repo|30\naudit|machine|7", f"{skills / 'audit'}|repo|30", "../outside|repo|30",
                     "linked|repo|30", "audit:|repo|30", "missing:deep|repo|30", "audit:Deep|repo|30",
                     "audit:deep:x|repo|30"):
            with self.subTest(line=line):
                cadence.write_text(line + "\n")
                with self.assertRaises(ValueError):
                    run_cadence.skill_cadence(cadence)

        with mock.patch.object(run_cadence, "SKILL_CADENCE", cadence), \
                mock.patch.object(run_cadence, "warn") as warn:
            found = run_cadence.items()
        warn.assert_called_once()
        self.assertIn("dotfiles-update", found)
        self.assertFalse([name for name in found if name.startswith("skill ")])

    def test_agenda_is_terminal_only_and_skips_parts_this_mac_lacks(self):
        refused = self.due("--agenda", "--json")
        self.assertEqual(refused.returncode, 2)
        result = self.due("--agenda")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("dotfiles-update", result.stdout)
        self.assertNotIn("Roadmaps", result.stdout)
        self.assertNotIn("Minne", result.stdout)
        config = self.home / ".config/dotfiles/roadmap-paths"
        config.parent.mkdir(parents=True)
        config.write_text("missing-folder\n")
        result = self.due("--agenda")
        self.assertIn("Roadmaps", result.stdout)
        self.assertNotIn("Minne", result.stdout)
        config.write_text("")
        minne = self.home / "minne/minne"
        minne.parent.mkdir()
        minne.write_text('#!/bin/sh\necho "agenda $1 $2"\n')
        minne.chmod(0o755)
        result = self.due("--agenda")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(result.stdout.index("Roadmaps"), result.stdout.index("Minne"))
        self.assertIn("agenda agenda --text", result.stdout)
        for args in ((), ("--json",)):
            self.assertNotIn("agenda --text", self.due(*args).stdout)


if __name__ == "__main__":
    unittest.main()
