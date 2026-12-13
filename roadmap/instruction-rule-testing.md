---
title: Test whether instruction rules still change behaviour
status: planned
summary: Measure, with and without each rule, whether agent instructions still change what agents do, so unneeded rules can go.
kind: investigation
when: the doc-sync skill and the agents-md-repair changes are committed
---

# Test whether instruction rules still change behaviour

[Roadmap](../ROADMAP.md)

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

## Open questions

- Whether to extend `skill-evals.py` with an instruction-file arm or write a
  separate runner.
- Which tasks represent a rule well enough that a missing difference means
  the rule is unneeded, and how many runs make that trustworthy.
- Cost: testing every rule is expensive, so choose which rules to test
  (flagged candidates only?).
