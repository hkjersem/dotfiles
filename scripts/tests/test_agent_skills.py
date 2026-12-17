"""Skills synchronization and repair tests using disposable homes and fake npx."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
MOCK_NPX = r'''
import json
import os
from pathlib import Path
import shutil
import sys

args = sys.argv[1:]
with open(os.environ["SKILLS_TEST_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "cwd": os.getcwd()}) + "\n")
if os.environ.get("SKILLS_TEST_FAIL"):
    sys.exit("Simulated skills command failure")
if os.environ.get("SKILLS_TEST_NOOP"):
    sys.exit(0)
sys.stdin.read()
home = Path(os.environ["HOME"])
# Like the real CLI, a configured default scope applies unless a flag or
# SKILLS_NO_CONFIG overrides it.
config = home / ".config/skills/config.yaml"
global_default = (not os.environ.get("SKILLS_NO_CONFIG") and config.exists()
                  and "scope: global" in config.read_text())
if "-g" in args or ("--project" not in args and global_default):
    root = Path(os.environ["HOME"]) / ".agents"
    lock = root / ".skill-lock.json"
else:
    root = Path.cwd() / ".agents"
    lock = Path.cwd() / "skills-lock.json"
canonical = root / "skills"
state = json.loads(lock.read_text()) if lock.exists() else {"skills": {}}
if args[2] == "add":
    name = args[args.index("--skill") + 1]
    target = canonical / name
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("fixture skill\n")
    state["skills"][name] = {"source": args[3]}
elif args[2] == "remove":
    name = args[3]
    (canonical / name / "SKILL.md").unlink()
    (canonical / name).rmdir()
    state["skills"].pop(name, None)
    # A global removal also deletes same-name entries in agent folders, real
    # folders included, unless the folder is the global store itself.
    if root == home / ".agents":
        for agent in (".claude/skills", ".codex/skills", ".copilot/skills"):
            folder = home / agent
            entry = folder / name
            if not os.path.lexists(entry) or folder.resolve() == canonical.resolve():
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
elif args[2] == "update":
    sys.exit(0)
lock.write_text(json.dumps(state))
'''
MOCK_COPILOT = r'''
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
with open(os.environ["SKILLS_TEST_LOG"], "a") as log:
    log.write(json.dumps({"args": ["copilot", *args], "cwd": os.getcwd()}) + "\n")
settings = Path(os.environ["COPILOT_HOME"]) / "settings.json"
state = json.loads(settings.read_text()) if settings.exists() else {}
directories = state.setdefault("skillDirectories", [])
if args[:2] == ["skill", "add"] and args[2] not in directories:
    directories.append(args[2])
elif args[:2] == ["skill", "remove"]:
    if args[2] not in directories:
        sys.exit("Error: No custom, personal, or project skill found")
    directories.remove(args[2])
settings.parent.mkdir(parents=True, exist_ok=True)
settings.write_text(json.dumps(state))
'''


class AgentSkillsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="agent-skills-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.dotfiles = self.home / ".dotfiles"
        self.authored = self.dotfiles / "agents/skills"
        self.authored.mkdir(parents=True)
        (self.dotfiles / "scripts").mkdir()
        (self.dotfiles / "scripts/lib").symlink_to(REPO / "scripts/lib")
        (self.dotfiles / "scripts/machine-profile.sh").symlink_to(REPO / "scripts/machine-profile.sh")
        self.manifest = self.authored / "skills.txt"
        self.manifest.write_text("")
        self.canonical = self.home / ".agents/skills"
        self.canonical.mkdir(parents=True)
        self.lock = self.home / ".agents/.skill-lock.json"
        self.log = self.root / "npx.jsonl"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "python3").symlink_to(sys.executable)
        npx = self.bin / "npx"
        npx.write_text("#!" + sys.executable + "\n" + MOCK_NPX)
        npx.chmod(0o755)
        copilot = self.bin / "copilot"
        copilot.write_text("#!" + sys.executable + "\n" + MOCK_COPILOT)
        copilot.chmod(0o755)
        self.work = self.home / ".local/share/dotfiles/work-skills"
        self.personal = self.home / ".local/share/dotfiles/personal-skills"
        self.env = dict(os.environ, HOME=str(self.home), DOTFILES=str(self.dotfiles),
                        XDG_CONFIG_HOME=str(self.home / ".config"),
                        PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        SKILLS_TEST_LOG=str(self.log))
        for key in ("BASH_ENV", "ENV", "SKILLS_TEST_FAIL", "SKILLS_TEST_NOOP",
                    "COPILOT_HOME", "DOTFILES_PROFILE"):
            self.env.pop(key, None)

    def run_script(self, name, *args):
        return subprocess.run(
            ["/bin/bash", str(REPO / "scripts" / name), *args],
            cwd=self.root, env=self.env, input="", text=True,
            capture_output=True, timeout=20,
        )

    def snapshot(self):
        result = {}
        for directory, dirs, files in os.walk(self.home, followlinks=False):
            for name in dirs + files:
                path = Path(directory) / name
                if path.is_symlink():
                    result[str(path)] = ("link", os.readlink(path))
                elif path.is_file():
                    result[str(path)] = ("file", path.read_bytes())
                else:
                    result[str(path)] = ("dir",)
        return result

    def installed(self, name="sample", source="owner/repo"):
        directory = self.canonical / name
        directory.mkdir()
        (directory / "SKILL.md").write_text("keep\n")
        state = json.loads(self.lock.read_text()) if self.lock.exists() else {"skills": {}}
        state["skills"][name] = {"source": source}
        self.lock.write_text(json.dumps(state))
        return directory

    def collection_skill(self, root, name="sample", source="owner/repo"):
        directory = root / ".agents/skills" / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text("keep\n")
        lock = root / "skills-lock.json"
        state = json.loads(lock.read_text()) if lock.exists() else {"skills": {}}
        state["skills"][name] = {"source": source}
        lock.write_text(json.dumps(state))
        return directory

    def set_profile(self, profile):
        path = self.home / ".config/dotfiles/profile"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(profile + "\n")

    def registered(self):
        settings = self.home / ".copilot/settings.json"
        return json.loads(settings.read_text()).get("skillDirectories", []) if settings.exists() else []

    def provider(self):
        directory = self.home / ".claude/skills"
        directory.mkdir(parents=True)
        return directory

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_authored_links_are_idempotent_and_collisions_preserve_data(self):
        local = self.authored / "local"
        local.mkdir()
        (local / "SKILL.md").write_text("local skill\n")
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.canonical / "local").resolve(), local)
        before = self.snapshot()
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.snapshot(), before)
        (self.canonical / "local").unlink()
        self.installed("local")
        before = self.snapshot()
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_manifest_installs_multiple_entries_without_consuming_stdin(self):
        self.manifest.write_text("owner/repo|one\nowner/other|two")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("installed: one (owner/repo)", result.stdout)
        self.assertIn("installed: two (owner/other)", result.stdout)
        self.assertEqual(len(self.calls()), 2)
        self.assertTrue((self.canonical / "one/SKILL.md").exists())
        self.assertTrue((self.canonical / "two/SKILL.md").exists())

    def test_dry_run_does_not_link_install_or_uninstall(self):
        self.installed()
        self.manifest.write_text("# disabled: owner/repo|sample\nowner/repo|new\n")
        local = self.authored / "local"
        local.mkdir()
        (local / "SKILL.md").write_text("local\n")
        before = self.snapshot()
        result = self.run_script("sync-agent-skills.sh", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.calls())

    def test_disabled_entries_only_remove_matching_third_party_source(self):
        self.installed()
        self.manifest.write_text("# disabled: different/source|sample\n")
        before = self.snapshot()
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.calls())
        self.manifest.write_text("# disabled: owner/repo|sample\n")
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.canonical / "sample").exists())

    def test_manifest_paths_duplicates_and_authored_names_are_rejected_before_changes(self):
        local = self.authored / "local"
        local.mkdir()
        (local / "SKILL.md").write_text("local\n")
        for invalid in ("owner/repo|../escape", "owner/repo|--all", "-option/repo|skill",
                        "owner/repo|good\nother/repo|good", "# disabled: owner/repo|local",
                        "owner/repo|good(team)", "owner/repo|first(work)",
                        "# disabled: owner/repo|first(personal)"):
            with self.subTest(invalid=invalid):
                self.manifest.write_text("owner/repo|first\n" + invalid + "\n")
                before = self.snapshot()
                for script in ("sync-agent-skills.sh", "audit-skills.sh"):
                    result = self.run_script(script)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.calls())

    def test_install_failure_or_false_success_is_not_reported_as_success(self):
        self.manifest.write_text("owner/repo|sample\n")
        for flag in ("SKILLS_TEST_FAIL", "SKILLS_TEST_NOOP"):
            with self.subTest(flag=flag):
                self.env[flag] = "1"
                result = self.run_script("sync-agent-skills.sh")
                self.env.pop(flag)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("✗ ", result.stderr)

    def test_invalid_lockfile_is_preserved(self):
        for content in ("bad json", '{"skills":{"../escape":{"source":"owner/repo"}}}'):
            with self.subTest(content=content):
                self.lock.write_text(content)
                before = self.snapshot()
                for script, args in (("sync-agent-skills.sh", ()),
                                     ("audit-skills.sh", ("--fix-lockfile",))):
                    result = self.run_script(script, *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(self.snapshot(), before)

    def test_audit_is_read_only_and_repair_preserves_real_provider_folders(self):
        self.installed()
        directory = self.provider() / "sample"
        directory.mkdir()
        (directory / "custom.txt").write_text("do not delete")
        before = self.snapshot()
        for args in ((), ("--fix-symlinks",)):
            result = self.run_script("audit-skills.sh", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("left unchanged", result.stdout)
            self.assertEqual(self.snapshot(), before)

    def test_repair_creates_and_corrects_managed_links_but_preserves_foreign_links(self):
        skill = self.installed()
        provider = self.provider()
        link = provider / "sample"
        result = self.run_script("audit-skills.sh", "--fix-symlinks")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(link.resolve(), skill)
        link.unlink()
        link.symlink_to(self.canonical / "missing")
        result = self.run_script("audit-skills.sh", "--fix-symlinks")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(link.resolve(), skill)
        link.unlink()
        foreign = self.root / "foreign"
        foreign.mkdir()
        link.symlink_to(foreign)
        before = self.snapshot()
        result = self.run_script("audit-skills.sh", "--fix-symlinks")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_last_removed_skill_cleans_only_managed_dangling_links(self):
        provider = self.provider()
        managed = provider / "gone"
        managed.symlink_to("../../.agents/skills/gone")
        foreign = provider / "foreign"
        foreign.symlink_to(self.root / "missing")
        result = self.run_script("audit-skills.sh", "--fix-symlinks", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(managed.is_symlink())
        self.assertTrue(foreign.is_symlink())
        self.assertIn("warning(s)", result.stdout)
        self.assertNotIn("Skills ok", result.stdout)

    def test_legacy_codex_links_are_reported_then_removed_preserving_other_content(self):
        self.installed()
        legacy = self.home / ".codex/skills"
        (legacy / ".system").mkdir(parents=True)
        managed = legacy / "sample"
        managed.symlink_to(self.canonical / "sample")
        real = legacy / "own"
        real.mkdir()
        foreign = legacy / "foreign"
        foreign.symlink_to(self.root)
        before = self.snapshot()
        result = self.run_script("audit-skills.sh")
        self.assertIn("1 legacy link(s)", result.stdout)
        self.assertEqual(self.snapshot(), before)
        result = self.run_script("audit-skills.sh", "--fix-symlinks")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(managed.is_symlink())
        self.assertTrue((legacy / ".system").is_dir() and real.is_dir() and foreign.is_symlink())
        result = self.run_script("audit-skills.sh")
        self.assertNotIn("legacy", result.stdout)

    def test_stale_cleanup_preserves_real_content_and_similarly_named_directories(self):
        self.installed()
        candidate = self.home / ".cursor"
        (candidate / "skills").mkdir(parents=True)
        (candidate / "skills/sample").symlink_to(self.canonical / "sample")
        backup = candidate / "skills-backup"
        backup.mkdir()
        (backup / "keep").write_text("precious")
        before = self.snapshot()
        result = self.run_script("audit-skills.sh", "--clean-stale")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        (backup / "keep").unlink()
        backup.rmdir()
        (candidate / "skills/custom.txt").write_text("precious")
        before = self.snapshot()
        result = self.run_script("audit-skills.sh", "--clean-stale", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("warning(s)", result.stdout)

    def test_claude_synced_and_trash_folders_are_never_touched(self):
        provider = self.provider()
        synced = provider / "synced"
        (synced / "remote").mkdir(parents=True)
        (synced / "remote/SKILL.md").write_text("from claude.ai\n")
        (synced / "gone").symlink_to("../../../.agents/skills/gone")
        trash = provider / ".trash"
        trash.mkdir()
        (trash / "gone").symlink_to("../../../.agents/skills/gone")
        dangling = provider / "removed"
        dangling.symlink_to("../../.agents/skills/removed")

        def kept():
            return {path: entry for path, entry in self.snapshot().items()
                    if path.startswith((str(synced), str(trash)))}

        before = kept()
        for script, args in (("audit-skills.sh", ()), ("audit-skills.sh", ("--fix-symlinks", "--clean-stale")),
                             ("sync-agent-skills.sh", ())):
            with self.subTest(script=script, args=args):
                result = self.run_script(script, *args)
                self.assertEqual(kept(), before)
                self.assertNotIn("synced", result.stdout + result.stderr)
                self.assertNotIn(".trash", result.stdout + result.stderr)
        self.assertFalse(dangling.is_symlink(), "the repair run should still clean the provider's top level")

    def test_skills_suppressions_come_from_machine_config(self):
        self.installed()
        (self.home / ".cursor/skills").mkdir(parents=True)
        (self.home / ".cursor/skills/custom.txt").write_text("precious")
        warning = "real content or unmanaged links preserved"
        self.assertIn(warning, self.run_script("audit-skills.sh").stdout)

        (self.dotfiles / "audit.ignore").write_text("skills:.cursor\n")
        self.assertIn(warning, self.run_script("audit-skills.sh").stdout,
                      "the former location in the repository is no longer read")

        config = self.home / ".config/dotfiles/audit-ignore"
        config.parent.mkdir(parents=True)
        config.write_text("# comment\nbrew:other\nskills:.cursor\n")
        self.assertNotIn(warning, self.run_script("audit-skills.sh").stdout)

    def test_stale_cleanup_removes_only_links_and_empty_directories_even_in_quiet_mode(self):
        skill = self.installed()
        candidate = self.home / ".cursor"
        (candidate / "skills/empty").mkdir(parents=True)
        (candidate / "skills/sample").symlink_to(skill)
        before = self.snapshot()
        result = self.run_script("audit-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        result = self.run_script("audit-skills.sh", "--clean-stale", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(candidate.exists())
        self.assertEqual((skill / "SKILL.md").read_text(), "keep\n")
        self.assertIn("change(s)", result.stdout)

    def test_gemini_leftovers_are_cleaned_across_listed_subtrees_only(self):
        skill = self.installed()
        gemini = self.home / ".gemini"
        (gemini / "skills").mkdir(parents=True)
        for tree in ("antigravity/skills", "antigravity/global_skills"):
            (gemini / tree).mkdir(parents=True)
            link = gemini / tree / "sample"
            link.symlink_to(os.path.relpath(skill, link.parent))
        settings = gemini / "settings.json"
        settings.write_text("{}")
        stray = gemini / "antigravity/notes.txt"
        stray.write_text("keep")
        for keep in (settings, stray):
            before = self.snapshot()
            result = self.run_script("audit-skills.sh", "--clean-stale")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.snapshot(), before)
            keep.unlink()
        before = self.snapshot()
        result = self.run_script("audit-skills.sh")
        self.assertEqual(self.snapshot(), before)
        self.assertIn(".gemini — only managed links", result.stdout)
        result = self.run_script("audit-skills.sh", "--clean-stale")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(gemini.exists())
        self.assertEqual((skill / "SKILL.md").read_text(), "keep\n")

    def test_lockfile_ghost_fix_preserves_installed_records_and_symlinked_lockfiles(self):
        self.installed()
        state = json.loads(self.lock.read_text())
        state["skills"]["ghost"] = {"source": "owner/repo"}
        self.lock.write_text(json.dumps(state))
        result = self.run_script("audit-skills.sh", "--fix-lockfile")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(json.loads(self.lock.read_text())["skills"]), ["sample"])
        external = self.root / "external-lock.json"
        external.write_text(json.dumps(state))
        self.lock.unlink()
        self.lock.symlink_to(external)
        result = self.run_script("audit-skills.sh", "--fix-lockfile")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.lock.is_symlink())
        self.assertEqual(json.loads(external.read_text()), state)

    def test_external_provider_and_stale_directory_symlinks_are_preserved(self):
        self.installed()
        foreign = self.root / "foreign"
        (foreign / "skills").mkdir(parents=True)
        (foreign / "skills/sample").symlink_to(self.canonical / "sample")
        provider = self.home / ".claude"
        provider.mkdir()
        (provider / "skills").symlink_to(foreign)
        (self.home / ".cursor").symlink_to(foreign)
        before = self.snapshot()
        result = self.run_script("audit-skills.sh", "--fix-symlinks", "--clean-stale")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue((foreign / "skills/sample").is_symlink())
        self.assertFalse((foreign / "sample").exists())

    def test_stale_inspection_failure_preserves_all_content(self):
        self.installed()
        candidate = self.home / ".cursor"
        (candidate / "skills").mkdir(parents=True)
        (candidate / "skills/sample").symlink_to(self.canonical / "sample")
        find = self.bin / "find"
        find.write_text("#!/bin/bash\necho 'Simulated traversal failure' >&2\nexit 1\n")
        find.chmod(0o755)
        before = self.snapshot()
        result = self.run_script("audit-skills.sh", "--clean-stale")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not inspect", result.stdout)
        self.assertIn("Simulated traversal failure", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_sourced_audit_ignores_repair_options(self):
        self.installed()
        self.provider()
        before = self.snapshot()
        result = subprocess.run(
            ["/bin/bash", "-c", '''
ISSUES=0; WARNINGS=0; BOLD=""; RED=""; YELLOW=""; GREEN=""; RESET=""
section_start() { SECTION_ISSUES=0; SECTION_WARNINGS=0; }
section_end() { :; }
ok() { :; }
warn() { WARNINGS=$((WARNINGS + 1)); SECTION_WARNINGS=$((SECTION_WARNINGS + 1)); }
attn() { warn "$@"; }
fail() { ISSUES=$((ISSUES + 1)); SECTION_ISSUES=$((SECTION_ISSUES + 1)); }
source "$1" --fix-symlinks --fix-lockfile --clean-stale
echo "issues=$ISSUES"
''', "test", str(REPO / "scripts/audit-skills.sh")],
            cwd=self.root, env=self.env, text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("issues=1", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_unknown_audit_flag_fails_without_changes(self):
        before = self.snapshot()
        result = self.run_script("audit-skills.sh", "--unknown")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def external_source(self, *names):
        source = self.home / "other/skills"
        for name in names:
            (source / name).mkdir(parents=True)
            (source / name / "SKILL.md").write_text(name + "\n")
        (self.authored / "sources.txt").write_text("# comment\n~/other/skills\n~/missing/skills\n")
        return source

    def test_external_sources_link_idempotently_and_skip_missing_directories(self):
        source = self.external_source("ext")
        (self.lock).write_text(json.dumps({"skills": {}}))
        provider = self.provider()
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.readlink(self.canonical / "ext"), str(source / "ext"))
        before = self.snapshot()
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.snapshot(), before)
        result = self.run_script("audit-skills.sh", "--fix-symlinks")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skills — External", result.stdout)
        self.assertNotIn("not in lockfile", result.stdout)
        self.assertEqual((provider / "ext").resolve(), source / "ext")

    def test_external_name_collisions_preserve_existing_skills(self):
        local = self.authored / "local"
        local.mkdir()
        (local / "SKILL.md").write_text("local\n")
        self.manifest.write_text("owner/repo|third\n")
        self.installed("third")
        self.installed("taken", source="some/where")
        self.external_source("local", "third", "taken")
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("repo-authored", result.stderr)
        self.assertIn("manifest skill", result.stderr)
        self.assertIn("taken already exists", result.stderr)
        self.assertEqual((self.canonical / "local").resolve(), local)
        self.assertFalse((self.canonical / "third").is_symlink())
        self.assertFalse((self.canonical / "taken").is_symlink())
        result = self.run_script("audit-skills.sh")
        self.assertNotEqual(result.returncode, 0)

    def test_removed_external_skill_unlinks_only_its_own_dangling_link(self):
        source = self.external_source("ext")
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        foreign = self.canonical / "foreign"
        foreign.symlink_to(self.root / "missing")
        (source / "ext/SKILL.md").unlink()
        (source / "ext").rmdir()
        before = self.snapshot()
        result = self.run_script("audit-skills.sh")
        self.assertIn("external skill no longer present", result.stdout)
        result = self.run_script("sync-agent-skills.sh", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.canonical / "ext").is_symlink())
        self.assertTrue(foreign.is_symlink())

    def test_external_skill_without_skill_md_is_unlinked_but_folder_kept(self):
        source = self.external_source("ext")
        self.lock.write_text(json.dumps({"skills": {}}))
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        (source / "ext/SKILL.md").unlink()
        (source / "ext/notes.txt").write_text("keep")
        result = self.run_script("audit-skills.sh")
        self.assertIn("external skill no longer present", result.stdout)
        self.assertNotIn("not in lockfile", result.stdout)
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.canonical / "ext").is_symlink())
        self.assertEqual((source / "ext/notes.txt").read_text(), "keep")

    def test_removed_authored_skill_unlinks_only_its_own_dangling_link(self):
        for name in ("old", "kept"):
            (self.authored / name).mkdir()
            (self.authored / name / "SKILL.md").write_text(name + "\n")
        result = self.run_script("sync-agent-skills.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        provider = self.provider()
        (provider / "old").symlink_to("../../.agents/skills/old")
        foreign = self.canonical / "foreign"
        foreign.symlink_to(self.root / "missing")
        nested = self.canonical / "nested"
        nested.symlink_to(self.authored / "kept/missing")
        (self.authored / "old").rename(self.authored / "new")
        before = self.snapshot()
        result = self.run_script("audit-skills.sh")
        self.assertIn("old (repo-authored skill no longer present", result.stdout)
        self.assertNotIn("foreign (repo-authored", result.stdout)
        self.assertNotIn("nested (repo-authored", result.stdout)
        result = self.run_script("sync-agent-skills.sh", "--dry-run")
        self.assertIn("would unlink: old", result.stdout)
        self.assertEqual(self.snapshot(), before)
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertIn("unlinked: old", result.stdout)
        self.assertIn("linked: new", result.stdout)
        self.assertNotIn("ok:", result.stdout)
        self.assertFalse((self.canonical / "old").is_symlink())
        self.assertEqual(os.readlink(self.canonical / "new"), str(self.authored / "new"))
        self.assertTrue(foreign.is_symlink())
        self.assertTrue(nested.is_symlink())
        result = self.run_script("audit-skills.sh", "--fix-symlinks", "--quiet")
        self.assertIn("old (removed dangling symlink)", result.stdout)
        self.assertIn("new (linked)", result.stdout)
        self.assertFalse((provider / "old").is_symlink())
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotIn("unlink", result.stdout)

    def test_work_skill_installs_into_registered_work_collection_on_work_machine(self):
        self.set_profile("work")
        self.manifest.write_text("owner/repo|enonic (work)\n")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("installed: enonic (owner/repo) in the work collection", result.stdout)
        self.assertIn("registered: work collection with Copilot", result.stdout)
        add = self.calls()[0]
        self.assertEqual(add["cwd"], str(self.work))
        self.assertNotIn("-g", add["args"])
        self.assertEqual(add["args"][add["args"].index("--agent") + 1], "github-copilot")
        self.assertTrue((self.work / ".agents/skills/enonic/SKILL.md").exists())
        self.assertFalse((self.canonical / "enonic").exists())
        self.assertEqual(self.registered(), [str(self.work / ".agents/skills")])
        before, calls = self.snapshot(), len(self.calls())
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.calls()), calls)

    def test_work_machine_moves_matching_global_install_and_keeps_other_sources(self):
        self.set_profile("work")
        self.installed("enonic")
        self.installed("foreign", source="someone/else")
        self.manifest.write_text("owner/repo|enonic(work)\nowner/repo|foreign(work)\n")
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("foreign exists in " + str(self.canonical) + " from someone/else", result.stderr)
        self.assertTrue((self.work / ".agents/skills/enonic/SKILL.md").exists())
        self.assertFalse((self.canonical / "enonic").exists())
        self.assertNotIn("enonic", json.loads(self.lock.read_text())["skills"])
        self.assertEqual((self.canonical / "foreign/SKILL.md").read_text(), "keep\n")
        self.assertFalse((self.work / ".agents/skills/foreign").exists())
        actions = [(call["args"][2], call["args"][3]) for call in self.calls()
                   if call["args"][0] != "copilot"]
        self.assertEqual(actions, [("add", "owner/repo"), ("remove", "enonic")])

    def test_failed_collection_install_keeps_global_copy(self):
        self.set_profile("work")
        self.installed("enonic")
        self.manifest.write_text("owner/repo|enonic(work)\n")
        self.env["SKILLS_TEST_NOOP"] = "1"
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("installation could not be verified in the work collection", result.stderr)
        self.assertTrue((self.canonical / "enonic/SKILL.md").exists())
        self.assertEqual([call["args"][2] for call in self.calls()], ["add"])

    def test_personal_machine_skips_work_skills_and_removes_work_collection(self):
        self.set_profile("personal")
        self.manifest.write_text("owner/repo|enonic(work)\n")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout + result.stderr, "")
        self.assertFalse(self.calls())
        audit = self.run_script("audit-skills.sh")
        self.assertEqual(audit.returncode, 0, audit.stdout)
        self.assertNotIn("enonic", audit.stdout)

        self.collection_skill(self.work, "enonic")
        self.collection_skill(self.work, "local-only", source="someone/else")
        (self.home / ".copilot").mkdir()
        (self.home / ".copilot/settings.json").write_text(json.dumps(
            {"skillDirectories": [str(self.work / ".agents/skills"), "/other"]}))
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("uninstalled: enonic (owner/repo) in the work collection", result.stdout)
        self.assertIn("unregistered: work collection from Copilot", result.stdout)
        self.assertIn("local-only in the work collection is not in the manifest", result.stderr)
        self.assertEqual(self.registered(), ["/other"])
        self.assertTrue((self.work / ".agents/skills/local-only/SKILL.md").exists())
        (self.work / ".agents/skills/local-only/SKILL.md").unlink()
        (self.work / ".agents/skills/local-only").rmdir()
        lock = json.loads((self.work / "skills-lock.json").read_text())
        lock["skills"].pop("local-only")
        (self.work / "skills-lock.json").write_text(json.dumps(lock))
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("removed: empty work collection", result.stdout)
        self.assertFalse(self.work.exists())

    def test_personal_skill_moves_between_global_and_personal_collection_with_profile(self):
        self.set_profile("work")
        (self.home / ".codex").mkdir()
        claude = self.provider()
        self.installed("impeccable")
        (claude / "impeccable").symlink_to(self.canonical / "impeccable")
        self.manifest.write_text("owner/repo|impeccable(personal)\n")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        skill = self.personal / ".agents/skills/impeccable"
        self.assertTrue((skill / "SKILL.md").exists())
        self.assertFalse((self.canonical / "impeccable").exists())
        for link_dir in (claude, self.home / ".codex/skills"):
            self.assertEqual(os.readlink(link_dir / "impeccable"), str(skill))
        self.assertEqual(self.registered(), [])
        audit = self.run_script("audit-skills.sh", "--fix-symlinks")
        self.assertEqual(audit.returncode, 0, audit.stdout)
        self.assertTrue((self.home / ".codex/skills/impeccable").is_symlink())

        self.set_profile("personal")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("installed: impeccable (owner/repo)\n", result.stdout)
        self.assertIn("uninstalled: impeccable (owner/repo) in the personal collection", result.stdout)
        self.assertTrue((self.canonical / "impeccable/SKILL.md").exists())
        self.assertFalse(self.personal.exists())
        self.assertFalse((self.home / ".codex/skills/impeccable").is_symlink())
        self.assertFalse((claude / "impeccable").is_symlink())

    def test_missing_profile_leaves_scoped_skills_alone(self):
        self.installed("enonic")
        self.manifest.write_text("owner/repo|enonic(work)\nowner/repo|shared\n")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 work or personal skill(s) skipped: no machine profile", result.stderr)
        self.assertTrue((self.canonical / "enonic/SKILL.md").exists())
        self.assertEqual([call["args"][4] for call in self.calls()], ["--skill"])

    def test_dry_run_and_disabled_entries_cover_collections(self):
        self.set_profile("work")
        self.installed("enonic")
        self.collection_skill(self.work, "old")
        self.manifest.write_text("owner/repo|enonic(work)\n# disabled: owner/repo|old(work)\n")
        before = self.snapshot()
        result = self.run_script("sync-agent-skills.sh", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would install: enonic from owner/repo in the work collection", result.stdout)
        self.assertIn("would uninstall: enonic from owner/repo\n", result.stdout)
        self.assertIn("would uninstall: old from owner/repo in the work collection", result.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.calls())
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.work / ".agents/skills/old").exists())
        self.assertTrue((self.work / ".agents/skills/enonic").exists())

    def test_update_runs_project_update_in_existing_collections_only(self):
        self.collection_skill(self.work, "enonic")
        result = self.run_script("sync-agent-skills.sh", "--update")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [{"args": ["-y", "skills", "update", "--project", "-y"],
                                         "cwd": str(self.work)}])
        self.env["SKILLS_TEST_FAIL"] = "1"
        result = self.run_script("sync-agent-skills.sh", "--update")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not update the work collection", result.stderr)

    def test_audit_reports_exposed_work_skills_and_registration(self):
        self.set_profile("work")
        self.installed("enonic")
        self.manifest.write_text("owner/repo|enonic(work)\n")
        audit = self.run_script("audit-skills.sh")
        self.assertIn("enonic (missing in the work collection", audit.stdout)
        self.assertIn("enonic (work skill exposed — run", audit.stdout)
        self.assertEqual(self.run_script("sync-agent-skills.sh").returncode, 0)
        audit = self.run_script("audit-skills.sh")
        self.assertEqual(audit.returncode, 0, audit.stdout)
        self.assertIn("no issues found", audit.stdout)
        (self.home / ".copilot/settings.json").write_text("{}")
        audit = self.run_script("audit-skills.sh")
        self.assertIn("work collection not registered in Copilot's work home", audit.stdout)
        self.set_profile("personal")
        (self.home / ".copilot/settings.json").write_text(json.dumps(
            {"skillDirectories": [str(self.work / ".agents/skills")]}))
        audit = self.run_script("audit-skills.sh")
        self.assertIn("work collection still registered in Copilot's work home", audit.stdout)
        self.assertIn("enonic (also installed in the work collection", audit.stdout)

    def test_global_removal_never_deletes_real_agent_folder(self):
        self.set_profile("work")
        self.installed("enonic")
        own = self.provider() / "enonic"
        own.mkdir()
        (own / "SKILL.md").write_text("mine\n")
        self.manifest.write_text("owner/repo|enonic(work)\n")
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(own) + " would be deleted by uninstalling enonic", result.stderr)
        self.assertEqual((own / "SKILL.md").read_text(), "mine\n")
        self.assertTrue((self.canonical / "enonic/SKILL.md").exists())
        self.assertFalse(self.work.exists())
        self.assertFalse(self.calls())

    def test_collection_commands_ignore_a_global_default_scope(self):
        config = self.home / ".config/skills/config.yaml"
        config.parent.mkdir(parents=True)
        config.write_text("scope: global\n")
        self.set_profile("work")
        self.manifest.write_text("owner/repo|impeccable(personal)\n")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.personal / ".agents/skills/impeccable/SKILL.md").exists())
        self.assertFalse((self.canonical / "impeccable").exists())
        self.set_profile("personal")
        result = self.run_script("sync-agent-skills.sh", "--quiet")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.canonical / "impeccable/SKILL.md").exists())
        self.assertFalse(self.personal.exists())

    def test_personal_links_require_verified_entry_and_separate_folder(self):
        self.set_profile("work")
        self.collection_skill(self.personal, "impeccable")
        self.collection_skill(self.personal, "foreign", source="someone/else")
        self.collection_skill(self.personal, "worky")
        self.manifest.write_text("owner/repo|impeccable(personal)\nowner/repo|foreign(personal)\n"
                                 "owner/repo|worky(work)\n")
        (self.home / ".claude").mkdir()
        (self.home / ".claude/skills").symlink_to(self.canonical)
        result = self.run_script("sync-agent-skills.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("resolves to " + str(self.canonical), result.stderr)
        self.assertEqual(sorted(p.name for p in self.canonical.iterdir()), [])
        audit = self.run_script("audit-skills.sh")
        self.assertIn("resolves to " + str(self.canonical), audit.stdout)

        (self.home / ".claude/skills").unlink()
        claude = self.provider()
        result = self.run_script("sync-agent-skills.sh")
        self.assertIn("foreign exists in the personal collection from someone/else", result.stderr)
        self.assertEqual(os.readlink(claude / "impeccable"),
                         str(self.personal / ".agents/skills/impeccable"))
        self.assertFalse((claude / "foreign").is_symlink())
        self.assertFalse((claude / "worky").is_symlink())
        (claude / "foreign").symlink_to(self.personal / ".agents/skills/foreign")
        audit = self.run_script("audit-skills.sh")
        self.assertIn(str(claude / "foreign") + " (link into the personal collection no longer wanted",
                      audit.stdout)

    def test_update_refuses_dry_run(self):
        self.collection_skill(self.work, "enonic")
        result = self.run_script("sync-agent-skills.sh", "--dry-run", "--update")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--update cannot be combined with --dry-run", result.stderr)
        self.assertFalse(self.calls())

    def test_audit_fails_collection_skill_without_skill_md(self):
        self.set_profile("work")
        self.collection_skill(self.work, "enonic")
        (self.work / ".agents/skills/enonic/SKILL.md").unlink()
        self.lock.write_text(json.dumps({"skills": {}}))
        self.manifest.write_text("owner/repo|enonic(work)\n")
        audit = self.run_script("audit-skills.sh")
        self.assertNotEqual(audit.returncode, 0)
        self.assertIn("enonic (no readable SKILL.md in the work collection)", audit.stdout)

    def test_invalid_external_sources_are_rejected_before_changes(self):
        for invalid in ("/absolute/skills", "relative/skills", "~/a/../b", "~/", "~/$(touch x)"):
            with self.subTest(invalid=invalid):
                (self.authored / "sources.txt").write_text(invalid + "\n")
                before = self.snapshot()
                for script in ("sync-agent-skills.sh", "audit-skills.sh"):
                    result = self.run_script(script)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
