"""Isolated tests for folder contexts and the work-context command."""

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/work-context.py"
COPILOT_HOME_SCRIPT = REPO / "scripts/copilot-home.py"
BEGIN = "# --- BEGIN setup-git-local.sh ---"
END = "# --- END setup-git-local.sh ---"
WORK_EMAIL = "work@example.invalid"
PERSONAL_EMAIL = "personal@example.invalid"


def load_command():
    spec = importlib.util.spec_from_file_location("work_context", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="work-context-test-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve() / "home with spaces"
        self.home.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("GIT_") and key not in ("BASH_ENV", "ENV")}
        self.env.update(HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=str(self.home / ".gitconfig"))
        self.git("config", "--global", "user.name", "Personal")
        self.git("config", "--global", "user.email", PERSONAL_EMAIL)
        self.git("config", "--global", "include.path", "~/.gitconfig_local")
        self.contexts = self.home / ".config/dotfiles/folder-contexts"
        self.local = self.home / ".gitconfig_local"
        self.work_identity = self.home / ".gitconfig_local_work"
        self.dev = self.home / "Developer"

    def git(self, *args, check=True):
        result = subprocess.run(["git", *map(str, args)], env=self.env, cwd=self.home,
                                text=True, capture_output=True, timeout=10)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def repo(self, path):
        self.git("init", "-q", path)
        return path

    def email(self, path):
        return self.git("-C", path, "config", "user.email").stdout.strip()

    def write_work_identity(self):
        self.work_identity.write_text(f"[user]\n\tname = Work\n\temail = {WORK_EMAIL}\n")

    def write_contexts(self, text):
        self.contexts.parent.mkdir(parents=True, exist_ok=True)
        self.contexts.write_text(text)

    def run_command(self, *args, cwd=None, env=None):
        result = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], env=env or self.env,
                                cwd=cwd or self.home, text=True, capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=20)
        for email in (WORK_EMAIL, PERSONAL_EMAIL):
            self.assertNotIn(email, result.stdout + result.stderr)
        return result

    def run_confirmed(self, answer, *args):
        command = load_command()
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(sys, "argv", ["work-context", *map(str, args)]), \
                mock.patch.object(command, "interactive", return_value=True), \
                mock.patch.object(command, "confirm", return_value=answer) as confirm, \
                contextlib.redirect_stdout(stdout):
            code = command.main()
        return code, stdout.getvalue(), confirm.called

    def snapshot(self):
        files = [path for path in (self.contexts, self.local, self.work_identity,
                                   self.home / ".gitconfig_local_personal") if path.exists()]
        return {path.name: path.read_bytes() for path in files}

    def test_invalid_lines_are_reported_with_line_numbers(self):
        for text, line, message in (
            ("# comment\nhome ~/Developer\n", 2, "expected"),
            ("work Developer\n", 1, "absolute"),
            ("work ~/Developer\npersonal ~/Developer/\n", 2, "already listed on line 1"),
            ("\nwork ~/Developer/*\n", 2, "must not contain"),
        ):
            with self.subTest(text=text):
                self.write_contexts(text)
                result = self.run_command("--list")
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"line {line}:", result.stderr)
                self.assertIn(message, result.stderr)

    def test_most_specific_folder_wins_whatever_the_file_order(self):
        self.write_work_identity()
        nested = self.repo(self.dev / "side/inner")
        side = self.repo(self.dev / "side/app")
        work = self.repo(self.dev / "team")
        self.write_contexts("work ~/Developer/side/inner\npersonal ~/Developer/side\nwork ~/Developer\n")
        result = self.run_command("--apply", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.email(work), WORK_EMAIL)
        self.assertEqual(self.email(side), PERSONAL_EMAIL)
        self.assertEqual(self.email(nested), WORK_EMAIL)
        status = self.run_command(cwd=side)
        self.assertIn("personal  (~/.gitconfig_local_personal)", status.stdout)
        self.assertIn("personal ~/Developer/side", status.stdout)
        self.assertEqual((self.home / ".gitconfig_local_personal").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.local.stat().st_mode & 0o777, 0o600)

    def test_folder_with_spaces_and_unlisted_folders(self):
        self.write_work_identity()
        spaced = self.repo(self.home / "Work stuff/app")
        other = self.repo(self.home / "Other")
        self.write_contexts("work ~/Work stuff\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        self.assertEqual(self.email(spaced), WORK_EMAIL)
        self.assertEqual(self.email(other), PERSONAL_EMAIL)
        status = self.run_command(cwd=other)
        self.assertIn("personal  (no marker)", status.stdout)
        self.assertIn("none; unlisted folders are personal", status.stdout)

    def copilot_home(self, path, *flags):
        env = {key: value for key, value in self.env.items() if key != "COPILOT_HOME"}
        result = subprocess.run([sys.executable, str(COPILOT_HOME_SCRIPT), *flags, str(path)], env=env,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_copilot_home_follows_folder_rules_outside_repositories_on_work_macs(self):
        work, clean = str(self.home / ".copilot"), str(self.home / ".local/share/dotfiles/copilot-clean")
        listed, exception = self.dev / "team", self.dev / "side"
        listed.mkdir(parents=True)
        exception.mkdir()
        self.write_contexts("work ~/Developer\npersonal ~/Developer/side\n")
        self.assertEqual([self.copilot_home(path) for path in (listed, exception, self.home)], [work] * 3)
        profile = self.home / ".config/dotfiles/profile"
        profile.write_text("work\n")
        self.assertEqual([self.copilot_home(path) for path in (listed, exception, self.home)], [work, clean, clean])
        self.assertEqual(self.copilot_home(self.home, "--work"), work)
        self.write_work_identity()
        status = self.run_command(cwd=exception)
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("Copilot home           ~/.local/share/dotfiles/copilot-clean", status.stdout)
        profile.write_text("personal\n")
        self.assertEqual(self.copilot_home(exception), work)
        self.assertIn("homes switch only on work Macs", self.run_command(cwd=exception).stdout)

    def test_worktree_follows_its_main_repository(self):
        self.write_work_identity()
        main = self.repo(self.home / "Personal/app")
        self.git("-C", main, "commit", "-q", "--allow-empty", "-m", "start")
        worktree = self.dev / "worktrees/app-branch"
        self.git("-C", main, "worktree", "add", "-q", "-b", "branch", worktree)
        self.write_contexts("work ~/Developer\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        self.assertEqual(self.email(worktree), PERSONAL_EMAIL)
        status = self.run_command(cwd=worktree)
        self.assertIn("Context", status.stdout)
        self.assertIn("personal  (", status.stdout)
        self.assertIn("Git says personal, the folder list says work", status.stdout)

    def test_repository_and_command_line_overrides_are_named(self):
        self.write_work_identity()
        app = self.repo(self.dev / "app")
        self.write_contexts("work ~/Developer\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        self.git("-C", app, "config", "dotfiles.context", "personal")
        status = self.run_command(cwd=app)
        self.assertIn("personal  (repository setting)", status.stdout)
        self.assertNotIn("Mismatch", status.stdout)
        self.git("-C", app, "config", "--unset", "dotfiles.context")
        env = dict(self.env, GIT_CONFIG_PARAMETERS="'dotfiles.context'='personal'")
        status = self.run_command(cwd=app, env=env)
        self.assertIn("personal  (git -c)", status.stdout)
        env = dict(self.env, GIT_CONFIG_PARAMETERS="'dotfiles.context'='home'")
        status = self.run_command(cwd=app, env=env)
        self.assertEqual(status.returncode, 1)
        self.assertIn("must be work or personal", status.stderr)

    def test_broken_repository_config_is_an_error_not_outside_a_repository(self):
        app = self.repo(self.dev / "app")
        (app / ".git/config").write_text("[broken\n")
        broken = self.run_command(cwd=app)
        self.assertEqual(broken.returncode, 1)
        self.assertIn("could not read the Git configuration", broken.stderr)
        outside = self.run_command(self.home)
        self.assertEqual(outside.returncode, 0, outside.stderr)
        self.assertIn("not a Git repository", outside.stdout)

    def test_nothing_to_apply_creates_nothing(self):
        result = self.run_command("--apply", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.snapshot(), {})

    def test_work_folders_need_a_work_identity(self):
        self.write_contexts("work ~/Developer\n")
        result = self.run_command("--apply", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn("setup-git-local.sh", result.stderr)
        self.assertFalse(self.local.exists())

    def legacy_block(self):
        self.write_work_identity()
        exception = self.dev / "mine"
        self.local.write_text(
            f"[fetch]\n\tprune = true\n{BEGIN}\n[includeIf \"gitdir:{self.dev}/\"]\n"
            f"\tpath = {self.work_identity}\n[includeIf \"gitdir:{exception}/\"]\n"
            f"\tpath = {self.home}/.gitconfig_local_personal\n{END}\n")
        return self.repo(self.dev / "app"), self.repo(exception)

    def test_first_change_needs_a_terminal_and_then_migrates_the_older_block(self):
        app, mine = self.legacy_block()
        before = self.snapshot()
        listed = self.run_command("--list")
        self.assertIn("work      ~/Developer", listed.stdout)
        self.assertIn("work ~/Developer", self.run_command(cwd=self.dev).stdout)
        skipped = self.run_command("--apply", "--quiet")
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertIn("first confirmation", skipped.stdout)
        self.assertEqual(self.snapshot(), before)

        code, _, asked = self.run_confirmed(False, "--apply")
        self.assertEqual((code, asked), (1, True))
        self.assertEqual(self.snapshot(), before)

        code, text, asked = self.run_confirmed(True, "--apply")
        self.assertEqual((code, asked), (0, True), text)
        self.assertEqual(self.contexts.read_text().splitlines()[-2:],
                         ["work ~/Developer", "personal ~/Developer/mine"])
        self.assertTrue(self.local.read_text().startswith("[fetch]\n\tprune = true\n"))
        self.assertIn("Generated from", self.local.read_text())
        self.assertEqual(self.email(app), WORK_EMAIL)
        self.assertEqual(self.email(mine), PERSONAL_EMAIL)
        self.assertEqual(self.git("-C", app, "config", "dotfiles.context").stdout.strip(), "work")

        self.write_contexts(self.contexts.read_text() + "personal ~/Developer/app\n")
        later = self.run_command("--apply", "--quiet")
        self.assertEqual(later.returncode, 0, later.stderr)
        self.assertIn("Updated the Git rules", later.stdout)
        self.assertEqual(self.email(app), PERSONAL_EMAIL)
        self.assertEqual(self.run_command("--apply", "--quiet").stdout, "")

    def test_invalid_managed_block_is_never_replaced(self):
        self.write_work_identity()
        self.write_contexts("work ~/Developer\n")
        for content in (BEGIN + "\n", f"{BEGIN}\n{END}\n{BEGIN}\n{END}\n",
                        f"{BEGIN}\n[core]\n\teditor = vi\n{END}\n"):
            with self.subTest(content=content):
                self.local.write_text(content)
                before = self.snapshot()
                result = self.run_command("--apply", "--yes")
                self.assertEqual(result.returncode, 1)
                self.assertIn("managed block", result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_set_and_unset_preview_confirm_and_keep_comments(self):
        self.write_work_identity()
        side = self.repo(self.dev / "side")
        self.write_contexts("# my folders\nwork ~/Developer\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        before = self.snapshot()

        refused = self.run_command("--set", "personal", side)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("needs a terminal", refused.stderr)
        self.assertEqual(self.snapshot(), before)

        code, text, _ = self.run_confirmed(False, "--set", "personal", side)
        self.assertEqual(code, 1)
        self.assertIn("+ personal  ~/Developer/side", text)
        self.assertEqual(self.snapshot(), before)

        code, text, _ = self.run_confirmed(True, "--set", "personal", side)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.contexts.read_text(), "# my folders\nwork ~/Developer\npersonal ~/Developer/side\n")
        self.assertEqual(self.email(side), PERSONAL_EMAIL)

        missing = self.run_command("--unset", self.dev / "side/sub")
        self.assertIn("not listed", missing.stdout)
        result = self.run_command("--unset", "--yes", side)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.contexts.read_text(), "# my folders\nwork ~/Developer\n")
        self.assertEqual(self.email(side), WORK_EMAIL)

    def test_symlinked_work_folder_matches_both_spellings(self):
        self.write_work_identity()
        real = self.home / "Volumes/code"
        app = self.repo(real / "app")
        self.dev.symlink_to(real)
        self.write_contexts("work ~/Developer\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        self.assertEqual(self.email(self.dev / "app"), WORK_EMAIL)
        self.assertEqual(self.email(app), WORK_EMAIL)
        self.contexts.unlink()
        listed = self.run_command("--list")
        self.assertEqual(listed.stdout.count("~/Developer"), 1, listed.stdout)
        self.assertNotIn("Volumes", listed.stdout)

    def test_exception_under_physical_spelling_of_work_folder(self):
        self.write_work_identity()
        real = self.home / "Real"
        private = self.repo(real / "private")
        self.dev.symlink_to(real)
        self.write_contexts("work ~/Developer\npersonal ~/Real/private\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        self.assertEqual(self.email(private), PERSONAL_EMAIL)
        self.assertEqual(self.email(self.dev / "private"), PERSONAL_EMAIL)

    def test_same_folder_listed_as_both_contexts_is_refused(self):
        self.write_work_identity()
        (self.dev / "private").mkdir(parents=True)
        (self.home / "Client").symlink_to(self.dev / "private")
        self.write_contexts("work ~/Developer\npersonal ~/Developer/private\nwork ~/Client\n")
        result = self.run_command("--apply", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn("same folder", result.stderr)
        self.assertFalse(self.local.exists())

    def test_separate_git_dir_override_is_a_repository_setting(self):
        self.write_work_identity()
        self.write_contexts("work ~/Developer\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        app = self.dev / "app"
        (self.home / "gitdirs").mkdir()
        self.git("init", "-q", "--separate-git-dir", self.home / "gitdirs/app", app)
        self.git("-C", app, "config", "--local", "dotfiles.context", "personal")
        status = self.run_command(cwd=app)
        self.assertIn("repository setting", status.stdout)
        self.assertNotIn("Mismatch", status.stdout)

    def test_duplicate_markers_are_replaced_and_files_made_private(self):
        self.work_identity.write_text(f"[user]\n\temail = {WORK_EMAIL}\n"
                                      "[dotfiles]\n\tcontext = work\n\tcontext = personal\n")
        self.work_identity.chmod(0o644)
        side = self.repo(self.dev / "side")
        self.write_contexts("work ~/Developer\n")
        self.contexts.chmod(0o644)
        result = self.run_command("--set", "personal", "--yes", side)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git("config", "--file", self.work_identity, "--get-all",
                                  "dotfiles.context").stdout, "work\n")
        for path in (self.contexts, self.work_identity, self.local):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600, path)
        self.assertEqual(self.run_command("--apply", "--quiet").stdout, "")

    def test_top_level_personal_folder_needs_no_rule(self):
        self.write_contexts("personal ~/Projects\n")
        result = self.run_command("--apply", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.local.exists())
        self.assertFalse((self.home / ".gitconfig_local_personal").exists())
        self.write_work_identity()
        self.write_contexts("personal ~/Projects\nwork ~/Developer\n")
        self.assertEqual(self.run_command("--apply", "--yes").returncode, 0)
        self.assertNotIn("Projects", self.local.read_text())
        self.assertFalse((self.home / ".gitconfig_local_personal").exists())

    def test_mismatch_is_reported_for_unlisted_folders(self):
        self.write_work_identity()
        self.git("config", "--file", self.work_identity, "dotfiles.context", "work")
        self.git("config", "--global", "--add", "include.path", "~/.gitconfig_local_work")
        other = self.repo(self.home / "elsewhere")
        status = self.run_command(cwd=other)
        self.assertIn("Git says work, the folder list says personal", status.stdout)

    def test_older_block_with_repeated_or_conflicting_rules(self):
        self.write_work_identity()
        rule = f"[includeIf \"gitdir:{self.dev}/\"]\n\tpath = {self.work_identity}\n"
        self.local.write_text(f"{BEGIN}\n{rule}{rule}{END}\n")
        listed = self.run_command("--list")
        self.assertEqual(listed.stdout.count("~/Developer"), 1, listed.stdout)
        self.local.write_text(f"{BEGIN}\n{rule}[includeIf \"gitdir:{self.dev}/\"]\n"
                              f"\tpath = ~/.gitconfig_local_personal\n{END}\n")
        conflict = self.run_command("--list")
        self.assertEqual(conflict.returncode, 1)
        self.assertIn("both work and personal", conflict.stderr)

    def test_set_requires_an_existing_folder(self):
        result = self.run_command("--set", "work", self.home / "missing")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not a folder", result.stderr)
        self.assertEqual(self.snapshot(), {})


if __name__ == "__main__":
    unittest.main()
