---
title: Run cadence for commands and skills
status: planned
summary: Record when maintenance commands and skills last ran on this Mac and in each repository, and show what is due.
kind: feature
---

# Run cadence for commands and skills

[Roadmap](../ROADMAP.md)

## Outcome

The owner forgets what most commands are for and when to run them. One
command answers "what should I do here?": in a repository it lists the
maintenance commands and skills due for that repository, plus those due for
this Mac; outside a repository, only the Mac's. A flag shows everything
recorded, the Mac and every repository, with last run and next due dates. A
JSON flag gives agents the same answer.

## Context

- `scripts/lib/command_help.py` is the single registry of commands, used by
  `dotfiles-help`, `--help` and completion. Cadence belongs there, not in a
  second catalogue.
- Roadmap routines already have `every` and `last_done`, and `roadmaps`
  (`scripts/roadmaps.py`) shows what is due; the new command should include
  due routines rather than reimplement them.
- `scripts/lib/output.sh` and `scripts/lib/output.py` are shared by every
  script, so a run-recording helper there reaches all of them, including runs
  by agents and LaunchAgents that shell history misses.
- `agent-awake` (`scripts/agent-awake.py`, `docs/agent-awake.md`) already
  installs hooks into Copilot, Claude Code and Codex; skill recording can
  extend that installer.
- Machine-local state stays outside Git (`AGENTS.md`).

## Scope

- Commands: each registry entry gets a scope (`machine`, `repo` or none, for
  one-offs) and a suggested interval, for example `dotfiles-update` weekly on
  the machine and `prune-branches` or `audit-repo` monthly per repository.
  Other machine candidates: `clean-caches`, `clean-agents` (older Copilot
  packages, and chats with `--older-than 30d`), `clean-docker`, and later
  `clean-privacy` and `clean-mac`. Another repository candidate:
  `wipe-clean --older-than`.
- Recording: a successful, non-dry run appends to a machine-local log keyed
  by command and, for repo-scoped commands, the repository's top-level path.
- Skills: repo-authored and third-party skills can have a cadence too, and
  their runs are recorded automatically where the agent allows it.
- A new command (name to decide, such as `dotfiles-due`) with a default view,
  an all view and JSON output; listed in the registry, aliases, completion and
  docs.

## Decisions

- 2026-12-13: Record only successful runs; dry runs and failures do not
  count. (agreed)
- 2026-12-13: No nudge at shell start or in the prompt; due items show only
  when asked. (agreed)
- 2026-12-13: Repositories are added only once something has been run in
  them; nothing scans `~/Developer`. (agreed)
- 2026-12-13: The default view shows the current context (this Mac, plus the
  current repository); a flag shows every recorded repository. (agreed)
- 2026-12-14: For cleanup commands that confirm, a run that finds nothing to
  clean counts; declining the confirmation does not. (agreed)
- 2026-12-13: Skills record automatically through agent hooks rather than by
  asking each skill to call a dotfiles command, since repo-authored skills
  must not depend on this repository. Copilot's `postToolUse` hook receives
  the `skill` tool's arguments and `cwd`; Claude Code's `PostToolUse` with the
  `Skill` matcher is the equivalent. (proposed)
- 2026-12-13: A manual `--done <name>` marks a run the hooks cannot see.
  (proposed)

## Open questions

- Codex has no skill tool event. Options: match its shell hook on a read of
  `*/SKILL.md`, read its session logs afterwards, or rely on `--done`.
- A hook sees a skill being loaded, not finishing. Record at load, or at the
  end of the turn that loaded it, and does a turn that ends in an error
  count?
- Where the log lives (for example `~/.local/state/dotfiles/runs.jsonl`) and
  how a moved or deleted repository is shown or pruned.
- Command name.

## Acceptance

- [ ] Running a repo-scoped command successfully in a repository adds that
  repository; a dry run or a failed run adds nothing.
- [ ] A cleanup run that finds nothing to clean is recorded; one where the
  confirmation is declined is not.
- [ ] Inside a repository, the default view lists due machine and
  repository items with last run dates; outside one, only machine items.
- [ ] The all view lists the Mac and every recorded repository; JSON output
  matches it.
- [ ] Using a skill in Copilot and Claude Code is detected for the session's
  repository without the skill referring to this repository, and only a run
  that meets the agreed completion signal (or `--done`) resets its due date.
- [ ] Due roadmap routines appear without duplicating `roadmaps` logic.
- [ ] Tests isolate `HOME` and state; help, completion and docs are updated.
