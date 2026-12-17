"""Date-only amendments in disposable repositories; never touch the user's Git state."""

from contextlib import redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/git-amend-date.sh"


class AmendDateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".dotfiles").symlink_to(REPO, target_is_directory=True)
        self.work = self.root / "repo"
        self.work.mkdir()
        self.env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"], "TZ": "UTC",
            "LANG": "en_US.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Original Author", "GIT_AUTHOR_EMAIL": "author@example.invalid",
            "GIT_COMMITTER_NAME": "Original Committer", "GIT_COMMITTER_EMAIL": "committer@example.invalid",
        }
        self.git("init", "-q")
        alias = subprocess.check_output(
            ["git", "config", "--file", str(REPO / "git/gitconfig"), "alias.amend-date"],
            env=self.env, text=True,
        ).strip()
        self.git("config", "alias.amend-date", alias)
        self.git("config", "core.logAllRefUpdates", "true")
        self.commit("parent", 1700000000, 1700000600)
        self.commit("tip", 1700100000, 1700100600)

    def git(self, *args, data=None, env=None):
        result = subprocess.run(
            ["git", *args], cwd=self.work, env={**self.env, **(env or {})},
            input=data, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return result.stdout

    def commit(self, content, author, committer):
        (self.work / "file").write_text(content)
        self.git("add", "file")
        self.git("commit", "-qm", content, env={
            "GIT_AUTHOR_DATE": f"@{author} +0100", "GIT_COMMITTER_DATE": f"@{committer} +0200",
        })

    def run_amend(self, *args, answer="y", expected=0, env=None):
        result = subprocess.run(
            ["git", "amend-date", *args], cwd=self.work,
            env={**self.env, **(env or {})}, input=answer, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def dates(self):
        return [int(value) for value in self.git("show", "-s", "--format=%at %ct").split()]

    def apply_suggestion(self, result, env=None):
        suggestions = [line.strip() for line in result.stdout.splitlines()
                       if line.strip().startswith("git amend-date ")]
        self.assertEqual(len(suggestions), 1, result.stdout)
        command = shlex.split(suggestions[0])
        self.assertEqual(command[:2], ["git", "amend-date"])
        self.run_amend(*command[2:], env=env)
        return command

    def test_verify_suggests_oldest_fixable_commit_and_rechecks_after_rewrite(self):
        self.commit("older problem", 1699999900, 1700200000)
        older = self.git("rev-parse", "HEAD").strip().decode()
        self.commit("newer problem", 1699999800, 1700100000)
        before = self.git("rev-parse", "HEAD")
        result = self.run_amend("verify", expected=1)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertRegex(result.stdout, r"Fix count\s+2 fixes for the checked commits")
        command = self.apply_suggestion(result)
        self.assertNotEqual(command[-1], older)
        self.assertIn("No date fits between parents and child", result.stdout)
        result = self.run_amend("verify", expected=1)
        self.assertEqual(self.apply_suggestion(result)[-1], older)
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_suggests_parent_outside_count_when_affected_commit_has_no_room(self):
        self.commit("parent with late committer", 1700101200, 1700200000)
        parent = self.git("rev-parse", "HEAD").strip().decode()
        self.commit("affected child", 1700102400, 1700102400)
        self.commit("later child", 1700103000, 1700103000)
        before = self.git("rev-parse", "HEAD")
        objects = {path.relative_to(self.work / ".git/objects")
                   for path in (self.work / ".git/objects").rglob("*")}
        result = self.run_amend("verify", "2", expected=1)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(objects, {path.relative_to(self.work / ".git/objects")
                                   for path in (self.work / ".git/objects").rglob("*")})
        self.assertRegex(result.stdout, r"Fix count\s+1 fix is enough for the checked commits")
        self.assertIn("No date fits between parents and child", result.stdout)
        self.assertIn("Fix parent of", result.stdout)
        self.assertIn("safe --relative 0m–29m", result.stdout)
        self.assertIn("moves a date earlier", result.stdout)
        self.assertNotIn("Adjacent-date bounds", result.stdout)
        self.assertNotIn("    Commit:", result.stdout)
        command = self.apply_suggestion(result)
        self.assertEqual(command[2:], ["--relative", "10m", parent])
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_reports_when_fix_count_depends_on_start_seconds(self):
        base = 1700200020
        self.commit("signed ancestor", base - 90, base - 90)
        raw = self.git("cat-file", "commit", "HEAD")
        headers, message = raw.split(b"\n\n", 1)
        signed = headers + b"\ngpgsig fake\n signature\n\n" + message
        oid = self.git("hash-object", "-t", "commit", "-w", "--stdin", data=signed).strip().decode()
        self.git("update-ref", "HEAD", oid)
        self.commit("older problem", base - 200, base + 30)
        self.commit("middle problem", base - 120, base - 120)
        self.commit("newer problem", base - 180, base)
        result = self.run_amend("verify", expected=1)
        self.assertIn("Depends on command start times or may be blocked", result.stdout)
        self.git("branch", "second-zero")
        self.git("branch", "second-thirty")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        clock = bin_dir / "date"
        env = {"PATH": f"{bin_dir}:{self.env['PATH']}"}
        self.git("switch", "-q", "second-zero")
        clock.write_text("#!/bin/sh\nprintf '1800000000\\n'\n")
        clock.chmod(0o755)
        self.apply_suggestion(result, env=env)
        blocked = self.run_amend("verify", expected=1)
        self.assertIn("Cannot finish with suggested fixes", blocked.stdout)
        self.git("switch", "-q", "second-thirty")
        clock.write_text("#!/bin/sh\nprintf '1800000030\\n'\n")
        self.apply_suggestion(result, env=env)
        for _ in range(2):
            next_result = self.run_amend("verify", expected=1)
            self.apply_suggestion(next_result, env=env)
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_counts_independent_fixes(self):
        for index in range(3):
            stamp = 1700200020 + index * 12000
            self.commit(f"normal {index}", stamp, stamp)
            self.commit(f"early {index}", stamp - 600, stamp - 600)
            self.commit(f"after {index}", stamp + 600, stamp + 600)
        for count in (3, 2, 1):
            result = self.run_amend("verify", expected=1)
            detail = "1 fix is enough" if count == 1 else f"{count} fixes"
            self.assertIn(f"{detail} for the checked commits", result.stdout)
            self.apply_suggestion(result)
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_reports_simulation_limit_instead_of_guessing(self):
        self.commit("early", 1699999900, 1700100000)
        spec = importlib.util.spec_from_file_location("amend_date", REPO / "scripts/git-amend-date.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        previous = Path.cwd()
        captured = io.StringIO()
        try:
            os.chdir(self.work)
            with patch.dict(os.environ, self.env, clear=True), \
                    patch.object(module, "SIMULATION_MAX_STATES", 1), redirect_stdout(captured):
                self.assertEqual(module.verify(""), 1)
        finally:
            os.chdir(previous)
        self.assertIn("Unknown: simulation limit reached", captured.getvalue())
        self.assertNotRegex(captured.getvalue(), r"Fix count\s+\d+ fix")

    def test_verify_refuses_parent_suggestion_if_parent_is_signed(self):
        self.commit("signed parent", 1700101200, 1700200000)
        raw = self.git("cat-file", "commit", "HEAD")
        headers, message = raw.split(b"\n\n", 1)
        signed = headers + b"\ngpgsig fake\n signature\n\n" + message
        oid = self.git("hash-object", "-t", "commit", "-w", "--stdin", data=signed).strip().decode()
        self.git("update-ref", "HEAD", oid)
        self.commit("affected child", 1700102400, 1700102400)
        self.commit("later child", 1700103000, 1700103000)
        result = self.run_amend("verify", "2", expected=1)
        self.assertIn("Cannot fix parent of", result.stdout)
        self.assertIn("the rewrite includes a signed commit", result.stdout)
        self.assertNotIn("    git amend-date ", result.stdout)

    def test_verify_refuses_parent_suggestion_if_parent_is_a_merge(self):
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        other = self.git("commit-tree", tree, data=b"other parent\n").strip().decode()
        merge = self.git("commit-tree", tree, "-p", "HEAD", "-p", other,
                         data=b"late merge\n", env={
                             "GIT_AUTHOR_DATE": "@1700101200 +0000",
                             "GIT_COMMITTER_DATE": "@1700200000 +0000",
                         }).strip().decode()
        self.git("update-ref", "HEAD", merge)
        self.commit("affected child", 1700102400, 1700102400)
        self.commit("later child", 1700103000, 1700103000)
        result = self.run_amend("verify", "2", expected=1)
        self.assertIn("Cannot fix parent of", result.stdout)
        self.assertIn("the rewrite includes a merge", result.stdout)
        self.assertNotIn("    git amend-date ", result.stdout)

    def test_verify_can_suggest_correcting_a_root_parent(self):
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        root = self.git("commit-tree", tree, data=b"late root\n", env={
            "GIT_AUTHOR_DATE": "@1700200000 +0000",
            "GIT_COMMITTER_DATE": "@1700200000 +0000",
        }).strip().decode()
        self.git("update-ref", "HEAD", root)
        self.commit("affected child", 1700102400, 1700102400)
        self.commit("later child", 1700103000, 1700103000)
        result = self.run_amend("verify", "2", expected=1)
        self.assertIn("Root commit: --relative is unavailable", result.stdout)
        command = self.apply_suggestion(result)
        self.assertEqual(command[2:], ["@1700102400 +0000", root])
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_suggestion_supports_far_future_dates(self):
        self.commit("future parent", 4102444800, 4102444800)
        self.commit("early tip", 1700200000, 1700200000)
        result = self.run_amend("verify", "1", expected=1)
        command = self.apply_suggestion(result)
        self.assertEqual(command[2:4], ["--relative", "0m"])
        self.assertTrue(all(4102444800 <= stamp <= 4102444859 for stamp in self.dates()))
        self.assertIn("Chronological", self.run_amend("verify", "1").stdout)

    def test_verify_relative_range_is_safe_at_both_second_and_range_boundaries(self):
        self.commit("middle", 1700100000, 1700100500)
        middle = self.git("rev-parse", "HEAD").strip().decode()
        self.commit("child", 1700100900, 1700101200)
        result = self.run_amend("verify", expected=1)
        self.assertIn("safe --relative 0m–4m", result.stdout)
        self.assertIn(f"git amend-date --relative 0m {middle}", result.stdout)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        clock = bin_dir / "date"
        env = {"PATH": f"{bin_dir}:{self.env['PATH']}"}
        cases = ((0, 0, 1700100600), (0, 59, 1700100659),
                 (4, 0, 1700100840), (4, 59, 1700100899))
        for index in range(len(cases)):
            self.git("branch", f"case-{index}")
        for index, (minutes, seconds, expected) in enumerate(cases):
            with self.subTest(minutes=minutes, seconds=seconds):
                self.git("switch", "-q", f"case-{index}")
                clock.write_text(f"#!/bin/sh\nprintf '{1800000000 + seconds}\\n'\n")
                clock.chmod(0o755)
                self.run_amend("--relative", f"{minutes}m", middle, env=env)
                self.assertEqual(self.git("show", "-s", "--format=%at %ct", "HEAD~1").strip(),
                                 f"{expected} {expected}".encode())
                self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_range_includes_parent_author_date(self):
        self.commit("parent with later author", 1700100730, 1700100600)
        self.commit("middle", 1700100600, 1700100600)
        self.commit("child", 1700100900, 1700100900)
        result = self.run_amend("verify", expected=1)
        self.assertIn("safe --relative 3m–4m", result.stdout)
        self.apply_suggestion(result)
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_uses_exact_date_when_range_is_narrower_than_a_minute(self):
        self.commit("middle", 1700100000, 1700100500)
        self.commit("child", 1700100600, 1700100600)
        result = self.run_amend("verify", expected=1)
        self.assertIn("No safe whole-minute --relative range", result.stdout)
        command = self.apply_suggestion(result)
        self.assertEqual(command[2], "@1700100600 +0200")
        raw = self.git("cat-file", "commit", "HEAD~1")
        self.assertRegex(raw, rb"(?m)^author .* 1700100600 \+0200$")
        self.assertRegex(raw, rb"(?m)^committer .* 1700100600 \+0200$")
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_warns_if_safe_fix_must_move_a_date_earlier(self):
        self.commit("middle", 1700099999, 1700200000)
        self.commit("child", 1700100900, 1700100900)
        result = self.run_amend("verify", expected=1)
        self.assertIn("2 of 4 commit(s); 2 date comparison(s)", result.stdout)
        self.assertIn("1 fix is enough for the checked commits", result.stdout)
        self.assertIn("moves a date earlier", result.stdout)
        command = self.apply_suggestion(result)
        self.assertEqual(command[2], "@1700100900 +0200")
        self.assertEqual(self.git("show", "-s", "--format=%at %ct", "HEAD~1").strip(),
                         b"1700100900 1700100900")
        self.assertIn("Chronological", self.run_amend("verify").stdout)

    def test_verify_explains_signed_blocker_and_suggests_fixable_head(self):
        self.commit("signed problem", 1699999900, 1700000000)
        raw = self.git("cat-file", "commit", "HEAD")
        headers, message = raw.split(b"\n\n", 1)
        signed = headers + b"\ngpgsig fake\n signature\n\n" + message
        oid = self.git("hash-object", "-t", "commit", "-w", "--stdin", data=signed).strip().decode()
        self.git("update-ref", "HEAD", oid)
        self.commit("unsigned problem", 1699999800, 1699999900)
        tip = self.git("rev-parse", "HEAD").strip().decode()
        result = self.run_amend("verify", expected=1)
        self.assertIn(f"{oid[:12]}           Cannot suggest a fix: the rewrite includes a signed commit",
                      result.stdout)
        self.assertIn("Cannot finish with suggested fixes", result.stdout)
        self.assertEqual(self.apply_suggestion(result)[-1], tip)
        result = self.run_amend("verify", expected=1)
        self.assertIn("the rewrite includes a signed commit", result.stdout)
        self.assertNotIn("    git amend-date ", result.stdout)

    def test_verify_explains_detached_and_merge_blockers(self):
        self.commit("older problem", 1699999900, 1700000000)
        self.commit("tip", 1700200000, 1700200000)
        self.git("checkout", "--detach", "-q")
        result = self.run_amend("verify", expected=1)
        self.assertIn("an older commit requires a checked-out branch", result.stdout)
        self.assertNotIn("    git amend-date ", result.stdout)
        self.git("switch", "-qc", "merges")
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        other = self.git("commit-tree", tree, data=b"other\n").strip().decode()
        merge = self.git("commit-tree", tree, "-p", "HEAD", "-p", other,
                         data=b"merge\n", env={
                             "GIT_AUTHOR_DATE": "@1700300000 +0000",
                             "GIT_COMMITTER_DATE": "@1700300000 +0000",
                         }).strip().decode()
        self.git("update-ref", "HEAD", merge)
        result = self.run_amend("verify", expected=1)
        self.assertIn("the rewrite includes a merge", result.stdout)

    def test_verify_checks_boundary_both_date_types_and_preserves_state(self):
        self.commit("mixed dates", 1699999900, 1700200000)
        self.commit("both early", 1699999800, 1700100000)
        before = self.git("rev-parse", "HEAD")
        index = (self.work / ".git/index").read_bytes()
        result = self.run_amend("verify", "1", expected=1)
        self.assertIn("1 of 1 commit(s); 2 date comparison(s)", result.stdout)
        self.assertIn("both early", result.stdout)
        self.assertNotIn("mixed dates", result.stdout)
        result = self.run_amend("verify", expected=1)
        self.assertIn("2 of 4 commit(s); 3 date comparison(s)", result.stdout)
        self.assertIn("mixed dates", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual((self.work / ".git/index").read_bytes(), index)

    def test_verify_equal_dates_and_invalid_counts(self):
        self.commit("equal", 1700100000, 1700100600)
        result = self.run_amend("verify", "100")
        self.assertIn("3 commit(s) checked", result.stdout)
        for args in (("verify", "0"), ("verify", "000"), ("verify", "-1"),
                     ("verify", ""), ("verify", "x"), ("verify", "1", "extra")):
            with self.subTest(args=args):
                result = self.run_amend(*args, expected=2)
                self.assertIn("positive commit count", result.stderr)

    def test_verify_compares_every_merge_parent(self):
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        later = self.git("commit-tree", tree, data=b"other parent\n", env={
            "GIT_AUTHOR_DATE": "@1700400000 +0000",
            "GIT_COMMITTER_DATE": "@1700400000 +0000",
        }).strip().decode()
        merge = self.git("commit-tree", tree, "-p", "HEAD", "-p", later,
                         data=b"merge\n", env={
                             "GIT_AUTHOR_DATE": "@1700300000 +0000",
                             "GIT_COMMITTER_DATE": "@1700300000 +0000",
                         }).strip().decode()
        self.git("update-ref", "HEAD", merge)
        result = self.run_amend("verify", "1", expected=1)
        self.assertEqual(result.stdout.count(f"Earlier than parent {later[:12]}"), 2)
        self.assertEqual(self.apply_suggestion(result)[-1], merge)
        self.assertTrue(all(1700400000 <= stamp <= 1700400059 for stamp in self.dates()))
        self.assertIn("Chronological", self.run_amend("verify", "1").stdout)

    def test_verify_fails_when_parent_object_is_missing(self):
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        missing = "a" * 40
        raw = (f"tree {tree}\nparent {missing}\n"
               "author A <a@example.invalid> 1700000000 +0000\n"
               "committer A <a@example.invalid> 1700000000 +0000\n\nbroken\n").encode()
        oid = self.git("hash-object", "-t", "commit", "-w", "--stdin", data=raw).strip().decode()
        self.git("update-ref", "HEAD", oid)
        result = self.run_amend("verify", "1", expected=2)
        self.assertIn(missing, result.stderr)
        self.assertNotIn("Chronological", result.stdout)

    def test_verify_reports_shallow_history_as_an_error(self):
        alias = self.git("config", "alias.amend-date").decode().strip()
        clone = self.root / "shallow"
        self.git("clone", "-q", "--depth=1", self.work.as_uri(), str(clone))
        self.work = clone
        self.git("config", "alias.amend-date", alias)
        before = self.git("rev-parse", "HEAD")
        result = self.run_amend("verify", "1", expected=2)
        self.assertIn("shallow repository, fetch more history", result.stderr)
        self.assertNotIn("Chronological", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)

    def test_explicit_date_changes_only_headers_preserving_index_message_and_identity(self):
        before = self.git("cat-file", "commit", "HEAD")
        old = self.git("rev-parse", "HEAD")
        (self.work / "file").write_text("staged change")
        self.git("add", "file")
        (self.work / "file").write_text("unstaged change")
        index = (self.work / ".git/index").read_bytes()
        status = self.git("status", "--porcelain")
        result = self.run_amend("2023-11-16T12:00:00+01:00", env={
            "GIT_AUTHOR_NAME": "Different Author", "GIT_COMMITTER_NAME": "Different Committer",
        })
        self.assertIn("16. november 2023, kl. 12.00.00 +0100", result.stdout)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), old)
        after = self.git("cat-file", "commit", "HEAD")
        def without_dates(raw):
            return re.sub(rb"(?m)^((?:author|committer) .*?) [0-9]+ [+-][0-9]{4}$", rb"\1", raw)
        self.assertEqual(without_dates(after), without_dates(before))
        self.assertEqual(self.dates(), [1700132400, 1700132400])
        self.assertEqual((self.work / ".git/index").read_bytes(), index)
        self.assertEqual(self.git("status", "--porcelain"), status)
        self.assertEqual((self.work / "file").read_text(), "unstaged change")

    def test_duration_is_ago_from_now_and_shared_units_are_supported(self):
        for age, seconds in (("30m", 1800), ("2h", 7200), ("1d", 86400), ("2w", 1209600),
                             ("2h15m", 8100)):
            with self.subTest(age=age):
                start = int(time.time())
                self.run_amend(age)
                end = int(time.time())
                author, committer = self.dates()
                self.assertEqual(author, committer)
                self.assertLessEqual(start - seconds, author)
                self.assertLessEqual(author, end - seconds)

    def test_shift_subtracts_from_each_date_and_keeps_offsets(self):
        self.run_amend("--shift", "1d")
        self.assertEqual(self.dates(), [1700013600, 1700014200])
        self.assertEqual(self.git("show", "-s", "--format=%ai %ci").strip(),
                         b"2023-11-15 03:00:00 +0100 2023-11-15 04:10:00 +0200")

    def test_relative_uses_selected_first_parent_committer_and_start_seconds(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        clock = bin_dir / "date"
        clock.write_text("#!/bin/sh\nprintf '1700000027\\n'\n")
        clock.chmod(0o755)
        self.commit("descendant", 1700200000, 1700200600)
        result = self.run_amend("--relative", "1h", "HEAD~1",
                                env={"PATH": f"{bin_dir}:{self.env['PATH']}"})
        self.assertIn("Rewrites 2 hashes", result.stdout)
        self.assertEqual(self.git("show", "-s", "--format=%at %ct %ai %ci", "HEAD~1").strip(),
                         b"1700004227 1700004227 2023-11-15 01:23:47 +0200 "
                         b"2023-11-15 01:23:47 +0200")
        self.assertEqual(self.dates(), [1700200000, 1700200600])

    def test_relative_zero_warns_if_seconds_precede_parent_and_root_is_refused(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        clock = bin_dir / "date"
        clock.write_text("#!/bin/sh\nprintf '1699999980\\n'\n")
        clock.chmod(0o755)
        env = {"PATH": f"{bin_dir}:{self.env['PATH']}"}
        before = self.git("rev-parse", "HEAD")
        result = self.run_amend("--relative", "0m", answer="n", env=env)
        self.assertIn("Earlier than parent", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        result = self.run_amend("--relative", "1h", "HEAD~1", expected=1, env=env)
        self.assertIn("require a parent", result.stderr)
        self.assertNotIn("Change these commit dates?", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.run_amend("--relative", "0m", env=env)
        self.assertEqual(self.dates(), [1700000580, 1700000580])

    def test_earlier_parent_warning_appears_before_confirmation(self):
        result = self.run_amend("--shift", "2d", answer="n")
        self.assertEqual(result.stdout.count("Earlier than parent"), 2)
        self.assertLess(result.stdout.index("Earlier than parent"),
                        result.stdout.index("Change these commit dates?"))
        self.assertEqual(self.dates(), [1700100000, 1700100600])
        self.assertNotIn("Updated", result.stdout)

    def test_cancellation_and_bad_dates_leave_head_and_index_unchanged(self):
        old = self.git("rev-parse", "HEAD")
        index = (self.work / ".git/index").read_bytes()
        for answer in ("n", "\n", "", "x"):
            self.run_amend("1d", answer=answer)
            self.assertEqual(self.git("rev-parse", "HEAD"), old)
        for args, status in (
            ((), 2), (("1",), 2), (("1y",), 2), (("2h15",), 2), (("15m2h",), 2), (("2h 15m",), 2), ((" 2h15m",), 2), (("2h15m ",), 2),
            (("--shift", "tomorrow"), 2),
            (("--relative", "tomorrow"), 2), (("--relative", "--shift", "1h"), 2),
            (("--shift", "999999999d"), 2), (("not a date",), 1),
            (("--unknown",), 2), (("--shift", "1d", "HEAD", "extra"), 2),
            (("1d", "no-such-commit"), 1), (("1d", "--all"), 2), (("1d", ""), 2),
        ):
            with self.subTest(args=args):
                result = self.run_amend(*args, expected=status)
                self.assertIn("Error:", result.stderr)
                self.assertEqual(self.git("rev-parse", "HEAD"), old)
                self.assertEqual((self.work / ".git/index").read_bytes(), index)

    def test_signed_commit_is_refused_without_losing_signature(self):
        raw = self.git("cat-file", "commit", "HEAD")
        headers, message = raw.split(b"\n\n", 1)
        signed = headers + b"\ngpgsig -----BEGIN PGP SIGNATURE-----\n test\n -----END PGP SIGNATURE-----\n\n" + message
        oid = self.git("hash-object", "-t", "commit", "-w", "--stdin", data=signed).strip().decode()
        self.git("update-ref", "HEAD", oid)
        result = self.run_amend("1d", expected=1)
        self.assertIn("signed commits are not supported", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD").strip().decode(), oid)

    def test_hash_selection_rewrites_only_current_branch_preserving_descendants_and_index(self):
        selected = self.git("rev-parse", "HEAD").strip()
        original = self.git("cat-file", "commit", "HEAD")
        self.commit("descendant one", 1700200000, 1700200600)
        first = self.git("cat-file", "commit", "HEAD")
        self.commit("descendant two", 1700300000, 1700300600)
        second = self.git("cat-file", "commit", "HEAD")
        tip = self.git("rev-parse", "HEAD")
        self.git("branch", "untouched")
        (self.work / "file").write_text("staged")
        self.git("add", "file")
        (self.work / "file").write_text("working")
        index = (self.work / ".git/index").read_bytes()
        result = self.run_amend("--shift", "1h", selected[:7].decode())
        self.assertIn("Rewrites 3 hashes", result.stdout)
        self.assertIn("other branches stay unchanged", result.stdout)
        self.assertEqual(self.git("rev-parse", "untouched"), tip)
        self.assertEqual(self.git("cat-file", "commit", "HEAD~2"),
                         original.replace(b"1700100000", b"1700096400")
                                 .replace(b"1700100600", b"1700097000"))
        for revision, before in (("HEAD~1", first), ("HEAD", second)):
            after = self.git("cat-file", "commit", revision)
            self.assertNotEqual(after, before)
            self.assertEqual(re.sub(rb"(?m)^parent [0-9a-f]+$", b"parent", after),
                             re.sub(rb"(?m)^parent [0-9a-f]+$", b"parent", before))
        self.assertEqual((self.work / ".git/index").read_bytes(), index)
        self.assertEqual((self.work / "file").read_text(), "working")

    def test_older_hash_accepts_explicit_dates_and_cancellation_does_not_move_refs(self):
        old = self.git("rev-parse", "HEAD")
        result = self.run_amend("1d", "HEAD~1", answer="n")
        self.assertIn("Rewrites 2 hashes", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), old)
        self.run_amend("2023-11-16T12:00:00+01:00", "HEAD~1")
        self.assertEqual(self.git("show", "-s", "--format=%at %ct", "HEAD~1").strip(),
                         b"1700132400 1700132400")
        self.assertEqual(self.dates(), [1700100000, 1700100600])

    def test_older_rewrites_refuse_merges_detached_heads_and_unrelated_commits(self):
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        unrelated = self.git("commit-tree", tree, data=b"unrelated\n").strip().decode()
        before = self.git("rev-parse", "HEAD")
        result = self.run_amend("1d", unrelated, expected=1)
        self.assertIn("not an ancestor", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.git("checkout", "--detach", "-q")
        result = self.run_amend("1d", "HEAD~1", expected=1)
        self.assertIn("checked-out branch", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.git("switch", "-qc", "merges")
        merge = self.git("commit-tree", tree, "-p", "HEAD", "-p", unrelated,
                         data=b"merge\n").strip().decode()
        self.git("update-ref", "HEAD", merge)
        for target in ("HEAD~1", merge):
            with self.subTest(target=target):
                if target == merge:
                    self.commit("after merge", 1700400000, 1700400600)
                tip = self.git("rev-parse", "HEAD")
                result = self.run_amend("1d", target, expected=1)
                self.assertIn("cannot include merges", result.stderr)
                self.assertEqual(self.git("rev-parse", "HEAD"), tip)

    def test_signed_descendants_are_refused_before_confirmation(self):
        raw = self.git("cat-file", "commit", "HEAD")
        headers, message = raw.split(b"\n\n", 1)
        signed = headers + b"\ngpgsig fake\n signature\n\n" + message
        oid = self.git("hash-object", "-t", "commit", "-w", "--stdin", data=signed).strip().decode()
        self.git("update-ref", "HEAD", oid)
        self.commit("unsigned tip", 1700200000, 1700200600)
        before = self.git("rev-parse", "HEAD")
        result = self.run_amend("1d", "HEAD~2", expected=1)
        self.assertIn("signed commits", result.stderr)
        self.assertNotIn("Change these commit dates?", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)

    def test_pushed_warning_uses_remote_tracking_refs_for_selected_ancestor(self):
        # A local bare remote exercises publication without network access.
        remote = self.root / "remote.git"
        self.git("init", "--bare", "-q", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "origin", "HEAD:refs/heads/published")
        published = self.git("rev-parse", "refs/remotes/origin/published")
        self.commit("local only", 1700200000, 1700200600)
        local = self.run_amend("1d", answer="n")
        self.assertNotIn("Already pushed", local.stdout)
        result = self.run_amend("--shift", "1h", "HEAD~1", answer="n")
        self.assertIn("Already pushed", result.stdout)
        self.assertIn("origin/published", result.stdout)
        self.assertLess(result.stdout.index("Already pushed"),
                        result.stdout.index("Change these commit dates?"))
        self.assertEqual(self.git("rev-parse", "refs/remotes/origin/published"), published)
        self.git("update-ref", "-d", "refs/remotes/origin/published")
        unknown = self.run_amend("1d", answer="n")
        self.assertIn("Pushed status unknown", unknown.stdout)

    def test_root_and_detached_head_and_merge_parent_warning(self):
        self.git("checkout", "--detach", "-q", "HEAD~1")
        self.run_amend("--shift", "1h")
        self.assertEqual(self.dates(), [1699996400, 1699997000])
        parent = self.git("rev-parse", "HEAD").strip().decode()
        tree = self.git("rev-parse", "HEAD^{tree}").strip().decode()
        merge = self.git("commit-tree", tree, "-p", parent, "-p", "HEAD@{1}",
                         data=b"merge\n", env={
                             "GIT_AUTHOR_DATE": "@1700200000 +0000",
                             "GIT_COMMITTER_DATE": "@1700200000 +0000",
                         }).strip().decode()
        self.git("update-ref", "HEAD", merge)
        result = self.run_amend("2023-11-14T22:13:20+00:00", answer="n")
        self.assertIn("Earlier than parent", result.stdout)

    def test_ref_update_failure_leaves_head_unchanged(self):
        # A reference-transaction hook rejects the final compare-and-swap.
        hook = self.work / ".git/hooks/reference-transaction"
        hook.write_text('#!/bin/sh\n[ "$1" != prepared ]\n')
        hook.chmod(0o755)
        before = self.git("rev-parse", "HEAD")
        result = self.run_amend("1d", expected=1)
        self.assertIn("Error:", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)

    def test_head_or_branch_changes_during_confirmation_are_not_overwritten(self):
        spec = importlib.util.spec_from_file_location("amend_date", REPO / "scripts/git-amend-date.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        real_run = subprocess.run
        before = self.git("rev-parse", "HEAD").strip()
        parent = self.git("rev-parse", "HEAD^").strip()
        branch = self.git("symbolic-ref", "--short", "HEAD").strip().decode()
        self.git("branch", "other")
        for action in ("commit", "branch"):
            with self.subTest(action=action):
                def during_confirmation(args, **kwargs):
                    if args[0] == "/bin/bash":
                        command = (["git", "update-ref", "HEAD", parent.decode()]
                                   if action == "commit" else ["git", "checkout", "-q", "other"])
                        real_run(command, cwd=self.work, env=self.env, check=True, capture_output=True)
                        return subprocess.CompletedProcess(args, 0)
                    return real_run(args, **kwargs)
                previous = Path.cwd()
                try:
                    os.chdir(self.work)
                    with patch.dict(os.environ, self.env, clear=True), \
                            patch.object(module.subprocess, "run", side_effect=during_confirmation), \
                            redirect_stdout(io.StringIO()):
                        with self.assertRaises(ValueError):
                            module.amend("--shift-seconds", "3600")
                finally:
                    os.chdir(previous)
                expected = parent if action == "commit" else before
                self.assertEqual(self.git("rev-parse", "HEAD").strip(), expected)
                self.git("checkout", "-q", branch)
                self.git("update-ref", "HEAD", before.decode())

    def test_help_requires_no_repository_or_git_execution(self):
        env = dict(self.env, PATH="/usr/bin:/bin")
        result = subprocess.run(["/bin/bash", str(SCRIPT), "--help"],
                                cwd=self.home, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Usage: git amend-date"))
        self.assertIn("--shift", result.stdout)


if __name__ == "__main__":
    unittest.main()
