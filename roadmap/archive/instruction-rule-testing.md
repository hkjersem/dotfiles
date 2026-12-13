---
title: Test whether instruction rules still change behaviour
status: done
summary: Measure, with and without each rule, whether agent instructions still change what agents do, so unneeded rules can go.
kind: investigation
---

# Test whether instruction rules still change behaviour

[Roadmap](../../ROADMAP.md)

## Outcome

As models improve, some instruction rules stop changing their behaviour and
only cost context. `agents-md-repair` can flag candidates (generic,
discoverable from code, enforced by a check), but cannot prove a rule is
unneeded. This item gives a way to test a rule: run the same tasks with and
without it, compare graded results, and propose removing rules that make no
difference.

## Context

- `scripts/skill-evals.py` already runs skill evals in two arms and grades
  them; `docs/agent-skills.md` describes the eval and feedback loop.
- `agents/skills/agents-md-repair/SKILL.md` lists removal criteria and
  loading limits. The root `AGENTS.md` was trimmed from 33 KB to about
  24 KB on 2026-12-13 to fit Codex's 32 KiB default.
- The Agent ecosystem review already proposes shrinking skills whose evals
  show no gap; this applies the same idea to instruction files.

## Decisions

- 2026-12-13: Extend `scripts/skill-evals.py` with a `rules` catalog
  (`agents/rule-evals/evals.json`) rather than a separate runner, reusing its
  runs, grading and summary. Both arms run in a Git snapshot of the last
  commit with skills excluded; one has the rule removed.
- 2026-12-13: Give each rule tasks where breaking it comes naturally, run
  three times per arm, and propose removal only when every run without the
  rule passes.
- 2026-12-13: Test only rules `agents-md-repair` flags, a few at a time; start
  with three rules an agent could plausibly infer from the repository: the
  Brewfile rule, the zsh config module rule and the machine-local settings
  rule.
- 2026-12-14: Next candidate: the rule that integrations with another tool's
  internals get a live-check row in the tool updates review (`AGENTS.md`,
  added in `37355c7`). It is new and cannot be inferred from the code, so it
  probably changes behaviour; test it with a task that adds such an
  integration. (proposed)

## Acceptance

- [x] `skill-evals.py rules` runs both arms and names rules without effect.
- [x] First three rules evaluated with `--runs 3 --grade`, results in the Log.
- [x] The owner decides which rules to remove.

## Log
- 2026-12-13: First run, gpt-6.2-sol as runner and grader, 3 runs per arm.
  Brewfile rule: 100% with and without, no effect. Machine-local settings
  rule: 100% with and without; every run without it still used
  `~/.config/dotfiles/`, which other rules and the code also show. Zsh config
  module rule, rerun with a neutral prompt: it changes behaviour (with it, a
  new `conf.d` module plus a `source` line; without it, additions to the
  existing `env.zsh`), and both are acceptable. The one miss without the rule
  was a grader false positive, since fixed in the grading prompt.
- 2026-12-13: Sol review of the runner. Fixed: the arm was visible in the
  run path and the catalog sat inside the snapshot, so runs now work in a
  neutral folder and the snapshot hides the catalog and this brief; a verdict
  could rest on failed, missing or contaminated runs, so it now needs complete
  clean evidence in both arms and is named "No failures without the rule";
  runs pin and record the source commit and check the rule text first. The
  zsh rule was reworded to describe modules, and its case now checks the
  settings too; rerun `rules:2` after committing. Sol's view: remove the
  Brewfile bullet (the Structure table covers it) and reword the
  machine-local rule rather than remove it, since a setting with no nearby
  precedent is untested. Three runs of one prompt per rule is a smoke test.
- 2026-12-14: Owner approved. Removed the Brewfile rule and its eval case;
  reworded the machine-local settings rule. Rerun `rules` after committing.
- 2026-12-14: Rerun on the committed rules, 3 runs per arm. Zsh module rule:
  100% with it, 87% without; one run without it put the settings straight in
  `zsh/zshrc`. With the reworded rule every run now extends `env.zsh` instead
  of creating a module. Keep it. Machine-local settings rule: 100% in both
  arms again, but the prompt names a setting with nearby precedents
  (`audit-ignore`, `roadmap-paths`).
- 2026-12-14: Accepted by the owner and closed. Usage is in
  [docs/agent-skills.md](../../docs/agent-skills.md#instruction-rule-evals); new
  removal candidates come from `agents-md-repair` and the agent reviews.
