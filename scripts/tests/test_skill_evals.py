"""Tests for skill-evals: isolated workspaces, arm flags and suspicious-run detection, using a fake copilot."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "skill-evals.py"

# As a run, records its arguments and working directory and writes a transcript that shows a
# call to the evaluated skill (named by the run folder, or FAKE_LOADED) unless skills are
# excluded (or FAKE_ALWAYS_SKILL imitates a leaking baseline).
# As a grader (assertions.json present), passes every assertion for runs with the skill and only
# the first without, citing its working folder as evidence. A rule run counts as "with" when
# FAKE_RULE is set and the workspace's AGENTS.md still contains it; FAKE_RULE_ALL passes every
# assertion in every run. FAKE_BAD_GRADE=count, text or exit
# makes it return too few entries, entries for other assertions, or a valid file and exit 1.
FAKE_COPILOT = """#!/bin/bash
share="" usage="" excluded=0
while [ $# -gt 0 ]; do
  case $1 in
    --share) share=$2; shift ;;
    --usage-output-file) usage=$2; shift ;;
    --excluded-tools) excluded=1; shift ;;
  esac
  shift
done
if [ -f assertions.json ]; then
  printf '{"modelMetrics": {"fake-grader": {}}}' > "$usage"
  python3 -c '
import json, os
assertions = json.load(open("assertions.json"))
answer = open("outputs/answer.md").read()
with_skill = "excluded=0" in answer or "has_rule=1" in answer or bool(os.environ.get("FAKE_RULE_ALL"))
bad = os.environ.get("FAKE_BAD_GRADE", "")
entries = [{"text": "x" if bad == "text" else text, "passed": with_skill or index == 0, "evidence": os.getcwd()}
           for index, text in enumerate(assertions)]
json.dump({"expectations": entries[:1] if bad == "count" else entries}, open("grading.json", "w"))'
  [ "${FAKE_BAD_GRADE:-}" = exit ] && exit 1
  exit 0
fi
printf '# run\\n' > "$share"
loaded=${FAKE_LOADED:-$(pwd | sed -E 's#.*/([^/]+)/eval-[0-9]+/.*#\\1#')}
if [ "$excluded" = 0 ] || [ -n "${FAKE_ALWAYS_SKILL:-}" ]; then printf '\\n### `skill`\\n\\n**%s**\\n' "$loaded" >> "$share"; fi
printf '{"tokenDetails": {"output": {"tokenCount": 5}}, "modelMetrics": {"fake-model": {}}}' > "$usage"
printf 'cwd=%s\\nexcluded=%s\\nstate=%s\\n' "$PWD" "$excluded" "${DOTFILES_STATE_HOME:-}"
if [ -n "${FAKE_RULE:-}" ]; then
  if grep -qF -- "$FAKE_RULE" AGENTS.md; then echo has_rule=1; else echo has_rule=0; fi
fi
ls -R
"""


class SkillEvalsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="skill-evals-test-")
        root = Path(self.temporary.name)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "copilot"
        fake.write_text(FAKE_COPILOT)
        fake.chmod(0o755)
        self.out = root / "out"
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", NO_COLOR="1")

    def tearDown(self):
        self.temporary.cleanup()

    def run_evals(self, *specs, env=None):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *specs, "--out", str(self.out)],
                              capture_output=True, text=True, env=env or self.env, timeout=120)

    def answer(self, skill, ident, arm):
        return (self.out / skill / f"eval-{ident}" / arm / "run-1" / "outputs" / "answer.md").read_text()

    def test_only_the_baseline_excludes_skills_and_setup_builds_the_workdir(self):
        result = self.run_evals("dotfiles:3")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with_skill = self.answer("dotfiles", 3, "with_skill")
        without_skill = self.answer("dotfiles", 3, "without_skill")
        self.assertIn("excluded=0", with_skill)
        self.assertIn("excluded=1", without_skill)
        workspace = self.out / "dotfiles" / "eval-3" / "with_skill" / "run-1" / "workspace"
        self.assertIn(f"cwd={workspace.resolve() / 'demo'}", with_skill)
        self.assertIn(f"state={workspace.resolve().parent / 'outputs' / 'state'}\n", with_skill)
        self.assertTrue((workspace / "remote.git").is_dir())
        metadata = json.loads((self.out / "dotfiles" / "eval-3" / "eval_metadata.json").read_text())
        self.assertTrue(metadata["assertions"])

    def test_fixture_files_are_copied_relative_to_their_common_folder(self):
        result = self.run_evals("blast-radius:1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        workspace = self.out / "blast-radius" / "eval-1" / "without_skill" / "run-1" / "workspace"
        self.assertTrue((workspace / "change.diff").is_file())
        self.assertTrue((workspace / "src" / "cache_keys.py").is_file())

    def test_a_baseline_that_uses_a_skill_fails_the_run(self):
        result = self.run_evals("test-plan:3", env=dict(self.env, FAKE_ALWAYS_SKILL="1"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("without_skill 1", result.stdout)
        self.assertIn("skill used", result.stdout)

    def test_a_skill_run_must_load_the_evaluated_skill(self):
        result = self.run_evals("test-plan:3", env=dict(self.env, FAKE_LOADED="handoff"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("test-plan not loaded (loaded handoff)", result.stdout)

    def test_a_case_can_require_that_its_skill_stays_unloaded(self):
        loaded = self.run_evals("orchestrate:17")
        self.assertEqual(loaded.returncode, 1)
        self.assertIn("orchestrate loaded where it should not be", loaded.stdout)
        self.out = self.out.with_name("out-other")
        other = self.run_evals("orchestrate:17", env=dict(self.env, FAKE_LOADED="handoff"))
        self.assertEqual(other.returncode, 0, other.stdout + other.stderr)

    def test_grade_writes_blind_gradings_and_compares_the_arms(self):
        result = self.run_evals("test-plan:3", "test-plan:2", "--grade")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        case = self.out / "test-plan" / "eval-2"
        assertions = json.loads((case / "eval_metadata.json").read_text())["assertions"]
        total = len(assertions)
        with_skill = json.loads((case / "with_skill" / "run-1" / "grading.json").read_text())
        without_skill = json.loads((case / "without_skill" / "run-1" / "grading.json").read_text())
        self.assertEqual([entry["text"] for entry in with_skill["expectations"]], assertions)
        self.assertEqual(with_skill["summary"]["passed"], total)
        self.assertEqual(without_skill["summary"]["passed"], 1)
        for grading in (with_skill, without_skill):
            evidence = grading["expectations"][0]["evidence"]
            self.assertNotIn("with_skill", evidence)
            self.assertNotIn("without_skill", evidence)
        gap = round(100 * (total - 1) / total)
        self.assertRegex(result.stdout, rf"test-plan:2 +{total}/{total} 100% +1/{total} \d+% +\+{gap}")
        self.assertIn("test-plan:3 guard", result.stdout)
        self.assertRegex(result.stdout, r"test-plan:2 +assertion 1 does not separate the arms")
        self.assertNotIn("assertion 2 does not", result.stdout)
        self.assertNotRegex(result.stdout, r"test-plan:3 +assertion")
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(summary["runner_models"], ["fake-model"])
        self.assertEqual(summary["grader_models"], ["fake-grader"])
        self.assertEqual(summary["cases"]["test-plan:2"]["gap"], gap)
        self.assertTrue(summary["cases"]["test-plan:3"]["guard"])

    def test_regrade_rejects_an_invalid_grading(self):
        self.assertEqual(self.run_evals("test-plan:3").returncode, 0)
        for bad, message in (("count", "no valid grading.json"), ("text", "no valid grading.json"),
                             ("exit", "grader exited 1")):
            with self.subTest(bad=bad):
                result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--regrade", str(self.out)],
                                        capture_output=True, text=True, timeout=120,
                                        env=dict(self.env, FAKE_BAD_GRADE=bad))
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stdout)
                self.assertFalse(list(self.out.glob("*/eval-*/*/run-*/grading.json")))

    def test_a_relative_out_folder_holds_the_run_artifacts(self):
        root = self.out.parent
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "test-plan:3", "--out", "relative"],
                                capture_output=True, text=True, env=self.env, timeout=120, cwd=root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = root / "relative" / "test-plan" / "eval-3" / "with_skill" / "run-1"
        self.assertIn("### `skill`", (run / "outputs" / "transcript.md").read_text())

    def rule_case(self, ident):
        """A fixture catalog with one committed rule, so tests do not depend on the real rules."""
        committed = subprocess.run(["git", "-C", str(REPO), "show", "HEAD:AGENTS.md"], capture_output=True,
                                   text=True, check=True).stdout
        rule = next(line for line in committed.splitlines() if line.startswith("- **"))
        case = {"id": ident, "file": "AGENTS.md", "rule": rule, "prompt": "Follow the rules.",
                "assertions": ["Answers.", "Follows the rule."]}
        catalog = Path(self.temporary.name) / "rule-evals.json"
        catalog.write_text(json.dumps({"evals": [case]}))
        self.env["SKILL_EVALS_RULE_CATALOG"] = str(catalog)
        return case

    def test_rule_arms_differ_only_in_the_rule_and_hide_the_arm(self):
        case = self.rule_case(1)
        result = self.run_evals("rules:1", env=dict(self.env, FAKE_RULE=case["rule"]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("has_rule=1", self.answer("rules", 1, "with_rule"))
        self.assertIn("has_rule=0", self.answer("rules", 1, "without_rule"))
        runs = [self.out / "rules" / "eval-1" / arm / "run-1" for arm in ("with_rule", "without_rule")]
        for arm, run in zip(("with_rule", "without_rule"), runs):
            answer = self.answer("rules", 1, arm)
            self.assertIn("excluded=1", answer)
            cwd = next(line for line in answer.splitlines() if line.startswith("cwd="))
            self.assertNotIn("rule", cwd)
            self.assertNotIn(str(self.out), cwd)
            for hidden in ("agents/rule-evals", "roadmap/archive/instruction-rule-testing.md"):
                self.assertFalse((run / "workspace" / hidden).exists(), hidden)
            self.assertTrue((run / "workspace" / "ROADMAP.md").is_file())
            self.assertEqual(json.loads((run / "status.json").read_text()), {"ok": True, "problem": ""})
        workspaces = [run / "workspace" for run in runs]
        texts = [(w / case["file"]).read_text() for w in workspaces]
        self.assertEqual(texts[0].replace(case["rule"] + "\n", "", 1), texts[1])
        logs = [subprocess.run(["git", "-C", str(w), "log", "--format=%an %ad %s"], capture_output=True,
                               text=True, check=True).stdout for w in workspaces]
        self.assertEqual(logs[0], logs[1])
        self.assertEqual(len(logs[0].splitlines()), 1)
        self.assertEqual(subprocess.run(["git", "-C", str(workspaces[1]), "status", "--porcelain"],
                                        capture_output=True, text=True).stdout, "")
        metadata = json.loads((self.out / "rules" / "eval-1" / "eval_metadata.json").read_text())
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
        self.assertEqual(metadata["source_commit"], head)

    def test_only_complete_clean_evidence_names_a_rule_to_remove(self):
        case = self.rule_case(1)
        kept = self.run_evals("rules:1", "--grade", env=dict(self.env, FAKE_RULE=case["rule"]))
        self.assertEqual(kept.returncode, 0, kept.stdout + kept.stderr)
        self.assertNotIn("No failures without the rule", kept.stdout)
        self.assertRegex(kept.stdout, r"rules:1 +\d+/\d+ 100% ")
        self.out = self.out.with_name("out-removable")
        removable = self.run_evals("rules:1", "--runs", "2", "--grade", env=dict(self.env, FAKE_RULE_ALL="1"))
        self.assertEqual(removable.returncode, 0, removable.stdout + removable.stderr)
        self.assertRegex(removable.stdout.split("No failures without the rule", 1)[1],
                         r"rules:1 +all runs without it passed \(2\)")
        self.assertNotIn("Passed in every run", removable.stdout)
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(set(summary["cases"]["rules:1"]) - {"guard", "gap"}, {"with_rule", "without_rule"})

        status = self.out / "rules" / "eval-1" / "without_rule" / "run-2" / "status.json"
        status.write_text(json.dumps({"ok": False, "problem": "copilot exited 1"}))
        failed = self.regrade(dict(self.env, FAKE_RULE_ALL="1"))
        self.assertIn("rules:1 ", failed.stdout)
        self.assertNotIn("No failures without the rule", failed.stdout)

        status.write_text(json.dumps({"ok": True, "problem": ""}))
        shutil.rmtree(self.out / "rules" / "eval-1" / "with_rule")
        missing = self.regrade(dict(self.env, FAKE_RULE_ALL="1"))
        self.assertNotIn("No failures without the rule", missing.stdout)

        self.out = self.out.with_name("out-contaminated")
        contaminated = self.run_evals("rules:1", "--grade",
                                      env=dict(self.env, FAKE_RULE_ALL="1", FAKE_ALWAYS_SKILL="1"))
        self.assertEqual(contaminated.returncode, 1)
        self.assertIn("skill used", contaminated.stdout)
        self.assertNotIn("No failures without the rule", contaminated.stdout)

    def regrade(self, env):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), "--regrade", str(self.out)],
                              capture_output=True, text=True, env=env, timeout=120)

    def test_rule_text_must_be_in_the_pinned_commit(self):
        spec = importlib.util.spec_from_file_location("skill_evals", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
        missing = {"id": 9, "file": "AGENTS.md", "rule": "- **A rule that is not in the file**"}
        self.assertEqual(module.check_rules([self.rule_case(1)], head), [])
        self.assertEqual(module.check_rules([missing], head), ["rules:9: rule text found 0 times, expected once"])
        self.assertEqual(module.remove_rule("a\nrule\nb\n", "rule"), "a\nb\n")
        with self.assertRaises(ValueError):
            module.remove_rule("rule\nrule\n", "rule")

    def test_every_rule_case_names_text_found_once_in_its_file(self):
        cases = json.loads((REPO / "agents" / "rule-evals" / "evals.json").read_text())["evals"]
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual((REPO / case["file"]).read_text().count(case["rule"]), 1)
                self.assertTrue(case["prompt"] and case["assertions"])

    def test_dry_run_starts_no_agent(self):
        result = self.run_evals("test-plan:3", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Dry run"))
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
