"""Offline integration tests for the update wrappers on system Bash."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
NOW = 1800000000


class DurationArgumentTests(unittest.TestCase):
    def test_cooldown_units_and_rejection_of_implicit_days(self):
        script = ('source "$1/scripts/package-manager/_update-lib.sh"; '
                  '_parse_args --cooldown "$2"; printf "%s" "$COOLDOWN_MINUTES"')
        for value, expected in (("30m", "30"), ("24h", "1440"), ("7d", "10080"),
                                ("2w", "20160"), ("0", "0"), ("0d", "0"), ("07d", "10080"),
                                ("2h15m", "135"), ("1w2d3h4m", "13144")):
            result = subprocess.run(["/bin/bash", "-c", script, "test", str(REPO), value],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)
        for value in ("7", "-7d", "1.5d", "week", "15m2h", "1h1h", "2h15", "2h 15m"):
            result = subprocess.run(["/bin/bash", "-c", script, "test", str(REPO), value],
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("requires a duration", result.stderr)

    def test_equals_cooldown_zero_disables_a_configured_cooldown(self):
        script = ('source "$1/scripts/package-manager/_update-lib.sh"; '
                  'COOLDOWN_MINUTES=4320; _parse_args --cooldown=0; '
                  'printf "%s|%s" "$COOLDOWN_MINUTES" "$COOLDOWN_SOURCE"')
        result = subprocess.run(["/bin/bash", "-c", script, "test", str(REPO)],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "0|--cooldown flag")

    def test_release_age_values_must_match_the_key_unit(self):
        script = ('source "$1/scripts/lib/pm-utils.sh"; '
                  'printf "%s" "$(release_age_minutes "$2" "$3")"')
        for value, unit, expected in (
            ("3", "days", "4320"), ("4320", "minutes", "4320"),
            ("259200", "seconds", "4320"), ("'3 days'", "seconds", "4320"),
            ("3  # comment", "days", "4320"), ("007", "minutes", "7"),
            ("3 days", "minutes", ""), ("3 days", "days", ""),
            ("3d", "days", ""), ("-1", "minutes", ""), ("", "minutes", ""),
            # Bun's documented forms: "90m", "12 hours", "3d", "2 weeks".
            ("3d", "seconds", "4320"), ("90m", "seconds", "90"), ("12 hours", "seconds", "720"),
            ("2 weeks", "seconds", "20160"), ("3x", "seconds", ""),
        ):
            with self.subTest(value=value, unit=unit):
                result = subprocess.run(["/bin/bash", "-c", script, "test", str(REPO), value, unit],
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)

    def test_cooldown_excludes_with_versions_exempt_only_those_versions(self):
        script = ('source "$1/scripts/package-manager/_update-lib.sh"; '
                  'COOLDOWN_EXCLUDE=(typescript@5.4.5 "esbuild@0.21.4 || 0.21.5" "@types/*" ms); '
                  'is_cooldown_excluded "$2" "$3" && echo yes || echo no')
        for pkg, version, expected in (
            ("typescript", "5.4.5", "yes"), ("typescript", "5.4.6", "no"), ("typescript", "", "no"),
            ("esbuild", "0.21.5", "yes"), ("esbuild", "0.21.6", "no"),
            ("@types/node", "26.0.0", "yes"), ("ms", "", "yes"), ("other", "1.0.0", "no"),
        ):
            with self.subTest(pkg=pkg, version=version):
                result = subprocess.run(["/bin/bash", "-c", script, "test", str(REPO), pkg, version],
                                        text=True, capture_output=True, env={**os.environ, "PM_NAME": "pnpm"})
                self.assertEqual(result.stdout.strip(), expected, result.stderr)

    def test_bunfig_excludes_are_read_from_a_multiline_array(self):
        with tempfile.TemporaryDirectory() as tmp:
            bunfig = Path(tmp) / "bunfig.toml"
            bunfig.write_text('[install]\nminimumReleaseAge = "3d"\nminimumReleaseAgeExcludes = [\n'
                              '  "@types/bun", # trusted\n  \'esbuild@0.21.4 || 0.21.5\',\n]\n'
                              '[run]\nshell = "system"\n')
            result = subprocess.run(["/bin/bash", "-c", 'source "$1/scripts/lib/pm-utils.sh"; read_bunfig_excludes "$2"',
                                     "test", str(REPO), str(bunfig)], text=True, capture_output=True)
        self.assertEqual(result.stdout.splitlines(), ["@types/bun", "esbuild@0.21.4 || 0.21.5"])


class LocationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="locations-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, relative, manifest):
        path = self.root / relative / "package.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(manifest))

    def lib(self, command, cwd=None):
        script = 'source "$1/scripts/package-manager/_update-lib.sh"; ROOT="$2"; ' + command
        result = subprocess.run(["/bin/bash", "-c", script, "test", str(REPO), str(self.root)],
                                cwd=cwd or self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_pins_win_over_open_ranges_which_are_only_a_fallback(self):
        self.write(".", {"workspaces": ["packages/*"], "devDependencies": {"pkg": ">=1", "loose": ">=2"}})
        self.write("packages/a", {"dependencies": {"pkg": "1.2.3"}})
        self.write("packages/b", {"dependencies": {"pkg": "2.0.0"}})
        self.write("packages/c", {"peerDependencies": {"pkg": "*", "empty": ""}})
        root, a, b, c = (str(self.root) + "/" + p + "package.json"
                         for p in ("", "packages/a/", "packages/b/", "packages/c/"))

        self.assertEqual(self.lib("find_location pkg"), [a + ":dependencies"])
        self.assertEqual(self.lib("find_all_locations pkg"), [a + ":dependencies", b + ":dependencies"])
        self.assertEqual(self.lib("find_all_update_locations pkg"), [a + ":dependencies", b + ":dependencies"])
        self.assertEqual(self.lib("find_all_declared_locations pkg"),
                         [root + ":devDependencies", a + ":dependencies", b + ":dependencies", c + ":peerDependencies"])
        for finder in ("find_location", "find_all_locations", "find_all_update_locations"):
            with self.subTest(finder=finder):
                self.assertEqual(self.lib(finder + " loose"), [root + ":devDependencies"])
                self.assertEqual(self.lib(finder + " missing"), ["unknown"])
        self.assertEqual(self.lib("find_all_declared_locations empty"), ["unknown"])

    def test_bun_root_is_found_by_its_text_lockfile(self):
        self.write(".", {"name": "fixture"})
        (self.root / "bun.lock").write_text("{}\n")
        nested = self.root / "src" / "deep"
        nested.mkdir(parents=True)
        self.assertEqual(self.lib('_find_pm_root bun; echo "$ROOT"', cwd=nested), [str(self.root)])


MOCK_TOOL = r'''
import json
import os
from pathlib import Path
import sys

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["UPDATE_TEST_LOG"], "a") as log:
    log.write(json.dumps([tool, args]) + "\n")
fixture = json.loads(Path(os.environ["UPDATE_TEST_FIXTURE"]).read_text())
if tool == "date" and args == ["+%s"]:
    print(fixture["now"])
elif args and args[0] == "outdated":
    if fixture.get("outdated_stderr"):
        print(fixture["outdated_stderr"], file=sys.stderr)
    if tool == "bun":
        print("| Package | Current | Update | Latest |")
        for package, value in fixture["outdated"].items():
            current = value.get("current", value.get("wanted"))
            print(f"| {package} | {current} | {value['latest']} | {value['latest']} |")
    else:
        print(json.dumps(fixture["outdated"]))
elif tool == "npm" and len(args) >= 3 and args[0] == "view":
    package, field = args[1:3]
    if field == "version" and "@^" in package:
        print(json.dumps(fixture["prefix_versions"][package]))
    else:
        value = fixture["registry"][package][field]
        print(json.dumps(value) if "--json" in args else value)
elif tool == "pnpm" and args == ["--version"]:
    print(fixture.get("pnpm_version", "12.14.0"))
elif tool == "pnpm" and args[:2] == ["config", "get"]:
    print(fixture.get("pnpm_global_config", {}).get(args[2], "undefined"))
elif tool == "pnpm" and args and args[0] == "update":
    pass
elif args == ["install"]:
    if fixture.get("fail_install"):
        sys.exit("Simulated install failure")
else:
    sys.exit("Unexpected tool call: " + tool + " " + " ".join(args))
'''


class PackageUpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="package-update-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls.jsonl"
        self.fixture_path = self.root / "fixture.json"
        for tool in ("npm", "pnpm", "bun", "date"):
            path = self.bin / tool
            path.write_text("#!" + sys.executable + "\n" + MOCK_TOOL)
            path.chmod(0o755)
        (self.bin / "bash").symlink_to("/bin/bash")
        self.env = dict(os.environ)
        for key in ("BASH_ENV", "ENV", "COOLDOWN_MINUTES", "COOLDOWN_SOURCE",
                    "CONFIG_RELEASE_AGE", "AUGMENT_ALWAYS"):
            self.env.pop(key, None)
        self.env.update(
            HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"),
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            UPDATE_TEST_LOG=str(self.log), UPDATE_TEST_FIXTURE=str(self.fixture_path),
            COREPACK_ENABLE_NETWORK="0",
        )
        self.fixture = {"now": NOW, "outdated": {}, "registry": {}, "prefix_versions": {}}

    def manifest(self, pm, dependencies, **extra):
        data = {"name": "fixture", "packageManager": pm + "@1.0.0",
                "dependencies": dependencies}
        data.update(extra)
        (self.project / "package.json").write_text(json.dumps(data, indent=2) + "\n")

    def package(self, name, latest="1.2.0", current="1.0.0", ages=None):
        self.fixture["outdated"][name] = {"current": current, "latest": latest}
        times = {}
        for version, age in (ages or {}).items():
            times[version] = datetime.fromtimestamp(
                NOW - age * 60, timezone.utc,
            ).isoformat().replace("+00:00", "Z")
        self.fixture["registry"][name] = {
            "version": latest, "versions": [current, latest], "time": times,
        }

    def invoke(self, *args, input=""):
        if self.log.exists():
            self.log.unlink()
        self.fixture_path.write_text(json.dumps(self.fixture))
        return subprocess.run(
            ["/bin/bash", str(REPO / "scripts/package-manager/run.sh"), *args],
            cwd=self.project, env=self.env, input=input, text=True,
            capture_output=True, timeout=30,
        )

    def calls(self, tool=None):
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [row for row in rows if tool is None or row[0] == tool]

    def dependencies(self):
        return json.loads((self.project / "package.json").read_text())["dependencies"]

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("unbound variable", result.stderr)
        self.assertNotIn("invalid option", result.stderr)

    def test_pnpm_versioned_outdated_keys_map_to_package_names(self):
        self.package("ms", latest="2.1.3", current="2.0.0")
        self.package("@scope/pkg", latest="1.2.0", current="1.0.0")
        # Key shapes from pnpm 11.28.5 `outdated --recursive --json` with duplicates.
        self.fixture["outdated"] = {
            "ms@2.1.1": {"current": "2.1.1", "wanted": "2.1.1", "latest": "2.1.3"},
            "ms@2.0.0 (dev)": {"current": "2.0.0", "wanted": "2.0.0", "latest": "2.1.3"},
            "@scope/pkg@1.0.0 (dev)": {"current": "1.0.0", "wanted": "1.0.0", "latest": "1.2.0"},
        }
        self.manifest("pnpm", {"ms": "2.0.0", "@scope/pkg": "1.0.0"})
        result = self.invoke("--dry-run")
        self.assert_success(result)
        self.assertIn("2.0.0", result.stdout)
        self.assertIn("2.1.3", result.stdout)
        self.assertIn("@scope/pkg", result.stdout)
        self.assertNotIn("ms@", result.stdout)
        self.assertNotIn("(dev)", result.stdout)
        self.assertNotIn(["npm", ["view", "ms@2.1.1", "version"]], self.calls("npm"))

    def test_pnpm_tool_versions_in_outdated_are_not_planned_as_packages(self):
        self.package("ms", latest="2.1.3", current="2.0.0")
        # pnpm 12.30 reports packageManager and devEngines.runtime like this.
        dev = {"isDeprecated": False, "dependencyType": "devDependencies"}
        self.fixture["outdated"]["node"] = {**dev, "current": "26.13.0", "wanted": "26.13.0", "latest": "26.15.1"}
        self.fixture["outdated"]["pnpm"] = {**dev, "current": "12.18.0", "wanted": "12.18.0", "latest": "12.30.1"}
        self.manifest("pnpm", {"ms": "2.0.0"})
        result = self.invoke("--dry-run")
        self.assert_success(result)
        self.assertIn("ms", result.stdout)
        self.assertNotIn("26.15.1", result.stdout)
        self.assertNotIn("12.30.1", result.stdout)
        self.assertEqual([args for _, args in self.calls("npm") if any(a.split("@")[0] in ("node", "pnpm") for a in args)], [])

    def actions_fixture(self):
        self.package("ms", latest="2.1.3", current="2.0.0")
        action = {"isDeprecated": False, "dependencyType": "githubAction"}
        self.fixture["outdated"]["actions/checkout"] = {
            **action, "current": "4.0.0", "wanted": "4.4.0", "latest": "7.0.1"}
        self.fixture["outdated"]["actions/cache"] = {
            **action, "current": "4.2.0", "wanted": "4.2.0", "latest": "5.0.0"}
        self.manifest("pnpm", {"ms": "2.0.0"})

    def test_actions_updates_only_actions_within_their_major(self):
        self.actions_fixture()
        # The oldest pnpm that applies minimumReleaseAge to actions.
        self.fixture["pnpm_version"] = "12.7.0"
        before = (self.project / "package.json").read_bytes()
        result = self.invoke("--actions", "--yes")
        self.assert_success(result)
        updates = [args for _, args in self.calls("pnpm") if args[0] == "update"]
        self.assertEqual(updates, [["update", "--include-github-actions", "actions/checkout"]])
        self.assertIn("actions/cache 4.2.0 → 5.0.0", result.stdout)
        self.assertEqual((self.project / "package.json").read_bytes(), before)

    def test_actions_diagnostics_print_after_the_progress_line_is_cleared(self):
        import pty
        import select
        self.actions_fixture()
        self.fixture["outdated_stderr"] = "ERR_PNPM_FETCH_401 Unauthorized"
        self.fixture_path.write_text(json.dumps(self.fixture))
        main, follower = pty.openpty()
        process = subprocess.Popen(
            ["/bin/bash", str(REPO / "scripts/package-manager/run.sh"), "--actions", "--dry-run"],
            cwd=self.project, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=follower)
        # Keep the follower open until the script exits: macOS can drop unread output once it closes.
        chunks = []
        while True:
            done = process.poll() is not None
            while select.select([main], [], [], 0 if done else 0.05)[0]:
                chunks.append(os.read(main, 4096))
            if done:
                break
        os.close(follower)
        os.close(main)
        self.assertEqual(process.wait(timeout=30), 0)
        stderr = b"".join(chunks).decode()
        progress = stderr.index("Checking GitHub Actions…")
        self.assertIn("\r\033[K", stderr[progress:stderr.index("ERR_PNPM_FETCH_401")])

    def test_actions_major_updates_the_named_action_to_latest(self):
        self.actions_fixture()
        result = self.invoke("--actions", "--major", "--yes", "actions/cache")
        self.assert_success(result)
        updates = [args for _, args in self.calls("pnpm") if args[0] == "update"]
        self.assertEqual(updates, [["update", "--include-github-actions", "--latest", "actions/cache"]])

    def test_actions_dry_run_changes_nothing(self):
        self.actions_fixture()
        result = self.invoke("--actions", "--dry-run")
        self.assert_success(result)
        self.assertIn("actions/checkout", result.stdout)
        self.assertFalse(any(args[0] == "update" for _, args in self.calls("pnpm")))

    def test_actions_is_rejected_before_pnpm_12_7(self):
        self.actions_fixture()
        for version in ("11.28.5", "12.6.9"):
            with self.subTest(version=version):
                self.fixture["pnpm_version"] = version
                result = self.invoke("--actions", "--yes")
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"requires pnpm 12.7 or newer, which applies the release-age "
                              f"cooldown to actions (found {version})", result.stderr)
                self.assertFalse(any(args[0] in ("outdated", "update")
                                     for _, args in self.calls("pnpm")))
        for pm in ("npm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"ms": "2.0.0"})
                result = self.invoke("--actions", "--yes")
                self.assertEqual(result.returncode, 1)
                self.assertIn("--actions needs a pnpm project", result.stderr)
                self.assertFalse(self.log.exists())

    def test_package_plan_ignores_reported_actions(self):
        # Projects with update.githubActions set report actions in plain outdated.
        self.actions_fixture()
        result = self.invoke("--dry-run")
        self.assert_success(result)
        self.assertIn("ms", result.stdout)
        self.assertNotIn("actions/", result.stdout)
        self.assertFalse(any("actions/" in " ".join(args) for _, args in self.calls("npm")))

    def test_dry_run_with_scoped_package_on_all_managers(self):
        self.package("@scope/pkg")
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"@scope/pkg": "^1.0.0"})
                before = (self.project / "package.json").read_bytes()
                result = self.invoke("--dry-run")
                self.assert_success(result)
                self.assertIn("@scope/pkg", result.stdout)
                self.assertIn("1.2.0", result.stdout)
                self.assertTrue(result.stdout.startswith("Dry run — nothing will be changed."), result.stdout)
                self.assertEqual((self.project / "package.json").read_bytes(), before)
                self.assertFalse(any(args == ["install"] for _, args in self.calls()))

    def test_empty_plan_on_all_managers(self):
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {})
                result = self.invoke("--yes")
                self.assert_success(result)
                self.assertIn("All packages are up to date", result.stdout)
                self.assertFalse(any(args == ["install"] for _, args in self.calls()))

    def test_augmentation_deduplicates_scoped_names_and_updates_existing_entries(self):
        self.package("@scope/pkg")
        self.package("plain", latest="1.1.0")
        self.fixture["outdated"] = {"@scope/pkg": {"current": "1.0.0", "latest": "1.0.1"}}
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"@scope/pkg": "1.0.0", "plain": "1.0.0"},
                              devDependencies={"@scope/pkg": "1.0.0"})
                result = self.invoke("--force", "--yes")
                self.assert_success(result)
                self.assertEqual(self.dependencies(), {"@scope/pkg": "1.2.0", "plain": "1.1.0"})
                self.assertEqual(self.calls("npm").count(["npm", ["view", "@scope/pkg", "version"]]), 1)
                self.assertEqual(self.calls(pm).count([pm, ["install"]]), 1)

    def test_cooldown_cache_keeps_package_histories_separate(self):
        self.package("@scope/fallback", ages={"1.0.0": 20000, "1.1.0": 5000, "1.2.0": 60})
        self.package("boundary", ages={"1.0.0": 20000, "1.2.0": 4320})
        self.package("too-new", ages={"1.0.0": 20000, "1.2.0": 4319})
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {name: "^1.0.0" for name in self.fixture["outdated"]})
                result = self.invoke("--cooldown", "3d", "--yes")
                self.assert_success(result)
                self.assertEqual(self.dependencies(), {
                    "@scope/fallback": "^1.1.0", "boundary": "^1.2.0", "too-new": "^1.0.0",
                })
                for name in self.fixture["outdated"]:
                    self.assertEqual(self.calls("npm").count(["npm", ["view", name, "time", "--json"]]), 1)

    def test_all_updates_blocked_by_cooldown(self):
        self.package("recent", ages={"1.0.0": 20000, "1.2.0": 10})
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"recent": "^1.0.0"})
                result = self.invoke("--cooldown", "3d", "--yes")
                self.assert_success(result)
                self.assertIn("Nothing to update", result.stdout)
                self.assertEqual(self.dependencies(), {"recent": "^1.0.0"})
                self.assertFalse(any(args == ["install"] for _, args in self.calls()))

    def test_cooldown_exclusions_skip_history_lookup(self):
        self.package("@scope/excluded", ages={"1.2.0": 10})
        self.manifest("pnpm", {"@scope/excluded": "^1.0.0"})
        (self.project / "pnpm-workspace.yaml").write_text(
            "minimumReleaseAge: 4320\nminimumReleaseAgeExclude:\n  - '@scope/*'\n"
        )
        result = self.invoke("--yes")
        self.assert_success(result)
        self.assertEqual(self.dependencies(), {"@scope/excluded": "^1.2.0"})
        self.assertFalse(any("time" in args for _, args in self.calls("npm")))

    def test_pnpm_falls_back_to_global_cooldown(self):
        self.package("recent", ages={"1.0.0": 20000, "1.2.0": 10})
        self.manifest("pnpm", {"recent": "^1.0.0"})
        self.fixture["pnpm_global_config"] = {"minimumReleaseAge": "4320"}
        result = self.invoke("--yes")
        self.assert_success(result)
        self.assertIn("pnpm global config", result.stdout)
        self.assertEqual(self.dependencies(), {"recent": "^1.0.0"})

        (self.project / "pnpm-workspace.yaml").write_text("minimumReleaseAge: 5\n")
        result = self.invoke("--yes")
        self.assert_success(result)
        self.assertEqual(self.dependencies(), {"recent": "^1.2.0"})

    def test_major_only_plan_and_explicit_major_opt_in(self):
        self.package("pkg", latest="2.0.0")
        self.fixture["prefix_versions"]["pkg@^1"] = "1.0.0"
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"pkg": "^1.0.0"})
                result = self.invoke("--yes")
                self.assert_success(result)
                self.assertIn("─ Skipped ", result.stdout)
                self.assertEqual(self.dependencies(), {"pkg": "^1.0.0"})
                result = self.invoke("--major", "--yes")
                self.assert_success(result)
                self.assertEqual(self.dependencies(), {"pkg": "^2.0.0"})

    def test_stable_packages_do_not_move_to_prerelease_latest(self):
        self.package("pkg", latest="1.3.0-beta.1")
        self.fixture["registry"]["pkg"]["versions"] = ["1.0.0", "1.2.0", "1.3.0-beta.1"]
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"pkg": "^1.0.0"})
                result = self.invoke("--yes")
                self.assert_success(result)
                self.assertEqual(self.dependencies(), {"pkg": "^1.2.0"})

    def test_pnpm_catalog_override_and_member_pins_stay_in_sync(self):
        self.package("@scope/pkg")
        self.manifest("pnpm", {"@scope/pkg": "catalog:"})
        (self.project / "pnpm-workspace.yaml").write_text(
            "packages:\n  - 'packages/*'\ncatalog:\n  '@scope/pkg': '1.0.0'\n"
            "overrides:\n  '@scope/pkg': '1.0.0'\n"
        )
        member = self.project / "packages/member"
        member.mkdir(parents=True)
        (member / "package.json").write_text(json.dumps(
            {"dependencies": {"@scope/pkg": "~1.0.0"}}, indent=2,
        ) + "\n")
        result = self.invoke("--force", "--yes")
        self.assert_success(result)
        workspace = (self.project / "pnpm-workspace.yaml").read_text()
        self.assertEqual(workspace.count("'@scope/pkg': '1.2.0'"), 2)
        self.assertEqual(self.dependencies(), {"@scope/pkg": "catalog:"})
        self.assertEqual(json.loads((member / "package.json").read_text())["dependencies"],
                         {"@scope/pkg": "~1.2.0"})
        self.assertEqual(self.calls("npm").count(["npm", ["view", "@scope/pkg", "version"]]), 1)

    def test_confirmation_needs_an_answer_and_enter_accepts(self):
        self.package("pkg")
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"pkg": "^1.0.0"})
                for answer in ("", "n"):
                    result = self.invoke(input=answer)
                    self.assert_success(result)
                    self.assertIn("Aborted", result.stdout)
                    self.assertEqual(self.dependencies(), {"pkg": "^1.0.0"})
                    self.assertNotIn(["install"], [args for _, args in self.calls()])
                result = self.invoke(input="\n")
                self.assert_success(result)
                self.assertEqual(self.dependencies(), {"pkg": "^1.2.0"})

    def test_install_failure_is_not_reported_as_success(self):
        self.package("pkg")
        self.fixture["fail_install"] = True
        for pm in ("npm", "pnpm", "bun"):
            with self.subTest(pm=pm):
                self.manifest(pm, {"pkg": "^1.0.0"})
                result = self.invoke("--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Simulated install failure", result.stderr)
                self.assertNotIn("Done!", result.stdout)


if __name__ == "__main__":
    unittest.main()
