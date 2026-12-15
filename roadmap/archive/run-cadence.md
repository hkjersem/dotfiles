---
title: Run cadence for commands and skills
status: done
summary: Record when maintenance commands and skills last ran on this Mac and in each repository, and show what is due.
kind: feature
---

# Run cadence for commands and skills

[Roadmap](../../ROADMAP.md)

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
  script, but only format output. Dry runs, empty plans and declined
  confirmations all exit 0 (`wipe-clean.sh`, `clean-agents.py`), so neither
  the helpers nor exit status can tell a completed run. Recording happens
  inside each command, which also catches runs by agents and LaunchAgents
  that shell history misses.
- `agent-awake` (`scripts/agent-awake.py`, `docs/agent-awake.md`) already
  installs hooks into Copilot (`~/.copilot/hooks/agent-awake.json`), Claude
  Code (merged into `~/.claude/settings.json`) and Codex (merged into
  `~/.codex/hooks.json`), leaving other hooks alone. It is opt-in per Mac and
  needs sudo for its root helper, so skill recording must not depend on it.
- Machine-local state stays outside Git (`AGENTS.md`).

## Scope

- Commands: each registry entry gets a scope (`machine`, `repo` or none, for
  one-offs) and a suggested interval, for example `dotfiles-update` weekly on
  the machine and `prune-branches` or `audit-repo` monthly per repository.
  Other machine candidates: `clean-caches`, `clean-agents` (older Copilot
  packages, and chats with `--older-than 30d`), `clean-docker`, and later
  `clean-privacy` and `clean-mac`. Another repository candidate:
  `wipe-clean --older-than`.
- Items: a cadence item is a command, plus a target where the command has
  several (`clean-agents --only copilot-packages` and `copilot-chats` are
  separate items), with its own interval and any flags a run needs to count,
  such as `--older-than` for `wipe-clean`.
- Recording: each command reports its eligible items and their outcomes
  explicitly at its completion points to one Python recorder (Bash calls it
  with quoted arguments and must stay Bash 3.2-compatible); the output
  helpers stay side-effect free. Outcomes are completed, verified empty,
  skipped, unavailable, cancelled and failed; only completed and verified
  empty are recorded. Records go to `~/.local/state/dotfiles/runs.jsonl`,
  keyed by item and, for repo-scoped items, the repository's top-level path.
  Eligibility uses parsed options: a run without an item's required flags,
  a report-only mode such as `clean-agents --chats`, or a narrowing option
  such as `clean-agents --project` records nothing for that item.
- Targets, not the working directory: a run records the paths it actually
  covered. `wipe-clean` counts for a repository only when run from its
  root. `prune-branches`, which can cover several repositories and their
  worktrees, records per main repository (the common Git directory), not per
  worktree, and records nothing for repositories it skipped or failed on.
- Completion, not findings: `audit-repo` counts when it completes, even
  with findings (its exit 1 also covers findings), but not when a check
  fails to run. `dotfiles-update` counts once all its update steps succeed,
  whatever the trailing drift audit (`scripts/audit.sh`) reports.
- State: one Python state API owns the log, with a lock file next to it
  that both appends and read-modify-replace operations (`--forget`,
  `--move`) take, so a run recorded during a rewrite is not lost. It skips a
  truncated last line with a warning, and a write failure warns without
  failing the command that ran.
- Skills (phase 2): only repo-authored skills in `agents/skills/` get a
  cadence. It is declared in a new `agents/skills/cadence.txt` (skill name,
  scope, interval), read by `dotfiles-due`: `repo-audit`, `doc-sync` and
  `agents-md-repair`, all per repository.
- Skill recording (phase 2): `dotfiles-due --done <skill>` records a run of a
  listed skill, for the current repository when it runs per repository, and
  refuses unlisted skills. Each listed skill ends a full run with a "Record
  the run" step that calls `~/.dotfiles/scripts/dotfiles-due.py --done` when
  the script exists, so the skill still works elsewhere. This works in every
  agent and records completion rather than a load; a run the agent forgets
  just shows as due early.
- Roadmap routines: `dotfiles-due` reads due routines through a shared
  structured query, not by parsing `roadmaps` output. The default view
  covers the current repository's roadmap; the all view covers the paths in
  `~/.config/dotfiles/roadmap-paths`, and missing configuration shows
  nothing rather than failing. `--json` changes only the format, and a
  routine never done counts as due.
- A new command, `dotfiles-due`, with a default view, an all view and JSON
  output; listed in the registry, aliases, completion and docs.
- Agenda: an opt-in `--agenda` flag prints, after the due items, the
  `roadmaps` overview unchanged (including active and ready work) and then
  `~/minne/minne agenda --text` when `~/minne/minne` exists, skipping that
  part silently otherwise. It only passes their output through and parses
  nothing, so it relies on Minne's public command, not its data format. It is
  terminal-only: the default view never shows Minne content, and `--json`
  refuses `--agenda` with a clear message, since agents in other
  repositories read the JSON.
- Repositories: `--add <path>` starts tracking a repository before anything
  has run in it, so all its repo-scoped items show as due; `--forget <path>`
  removes a repository and its records; `--move <old> <new>` moves its
  records to a new path (a rename is a move) and refuses when the new path
  already has records. The all view marks a recorded repository whose path
  no longer exists as missing rather than dropping it.
- Moved repositories: each recorded repository keeps its root commit, which
  survives moves and renames without a remote. Run in an untracked
  repository whose root commit matches exactly one missing one,
  `dotfiles-due` suggests the `--move`; it never moves by itself, since
  worktrees and forks share a root commit. Root data is advisory: with
  several matches, several roots or none (an unborn or shallow repository)
  it suggests nothing, and `--move` works without a match. A destination
  added with `--add` counts as having records.
- Phases: phase 1 covers commands (items, recording, views, JSON, add,
  forget and move); phase 2 adds repo-authored skills and `--done`.
- Later, not in this item: recording skills automatically through agent
  hooks, if the skills' own step proves unreliable (see the 2026-12-15
  decision for what that needs); and third-party and machine-specific
  skills, such as the work Mac's `workstation-security` (machine) and
  `repo-baseline-audit`, `appsec-advisory`, `repo-pii-audit` and
  `dependency-upgrade` (per repository). Their cadence would live in a
  machine-local file under `~/.config/dotfiles/`, since they are not
  installed on every Mac. None of the shared third-party skills in
  `skills.txt` is periodic today.
- Maintenance cost review: once phase 1 ships, its steps check for new
  commands or skills that should have a cadence, items that are always
  overdue (lengthen the interval or drop the cadence) and items run far more
  often than their interval.

## Decisions

- 2026-12-13: Record only successful runs; dry runs and failures do not
  count. (agreed)
- 2026-12-13: No nudge at shell start or in the prompt; due items show only
  when asked. (agreed)
- 2026-12-13: Repositories are added only once something has been run in
  them or with `--add`; nothing scans `~/Developer`. (agreed)
- 2026-12-13: The default view shows the current context (this Mac, plus the
  current repository); a flag shows every recorded repository. (agreed)
- 2026-12-14: For cleanup commands that confirm, a run that finds nothing to
  clean counts; declining the confirmation does not. (agreed)
- 2026-12-14: The command is `dotfiles-due` and the log is
  `~/.local/state/dotfiles/runs.jsonl`. (agreed)
- 2026-12-14: Runs are recorded per item: command plus target, counting only
  targets actually cleaned and runs with the item's required flags.
  (agreed)
- 2026-12-14: Repositories can be added and forgotten by hand; adding one
  is explicit, so nothing scans `~/Developer`. (agreed)
- 2026-12-14: A moved repository is followed with `--move`, suggested from a
  matching root commit when the old path is missing; there is no automatic
  move and no remote URL is needed. (agreed)
- 2026-12-14: In a batch, a failed target records nothing, while the
  batch's other completed or verified-empty targets are recorded. (agreed)
- 2026-12-14: A run records the targets it covered, not its working
  directory: `wipe-clean` counts only from the repository root and
  `prune-branches` records per main repository. (agreed)
- 2026-12-14: `audit-repo` counts when it completes, findings or not;
  `dotfiles-update` counts once its update steps succeed, whatever the drift
  audit finds. (agreed)
- 2026-12-14: `--agenda` shows the `roadmaps` overview and, where present,
  Minne's own text agenda as they print them; Minne content never appears
  in the default view or in JSON. (agreed)
- 2026-12-14: Skill cadence covers only repo-authored skills, declared in
  `agents/skills/cadence.txt`; third-party and machine-specific skills are a
  later enhancement. (agreed)
- 2026-12-14: `dotfiles-due` installs its own hooks through
  `sync-agent-skills.sh`, not through `agent-awake`, and the hook-merging
  code moves from `agent-awake.py` into a shared `scripts/lib/` helper used
  by both. (agreed) Superseded 2026-12-15.
- 2026-12-13: Skills record automatically through agent hooks rather than by
  asking each skill to call a dotfiles command, since repo-authored skills
  must not depend on this repository. Copilot's `postToolUse` hook receives
  the `skill` tool's arguments and `cwd`; Claude Code's `PostToolUse` with
  the `Skill` matcher is the equivalent. Verify both payloads in the
  installed versions before building on them. (agreed 2026-12-14) Superseded
  2026-12-15.
- 2026-12-13: A manual `--done <name>` marks a run the hooks cannot see. It
  is built first in phase 2, before the hooks, and works in every agent.
  (agreed 2026-12-14) Superseded 2026-12-15.
- 2026-12-14: Codex uses `--done` only, since matching reads of `SKILL.md`
  or parsing its session logs depends on Codex internals. The agent
  ecosystem review checks whether Codex gains a skill tool event. (agreed)
  Superseded 2026-12-15.
- 2026-12-14: A skill run counts when the skill was loaded in a turn that
  ended normally (Copilot `agentStop`, Claude Code `Stop`); an interrupted
  or failed turn does not count and cannot be credited by a later turn.
  (agreed) Superseded 2026-12-15.

- 2026-12-14: `--agenda` works on any Mac: the `roadmaps` overview is
  skipped without `~/.config/dotfiles/roadmap-paths`, and Minne without
  `~/minne/minne`. (agreed)

- 2026-12-14: `clean-docker` dangling images get their own 30-day item,
  counted only for the default context; unused images and stopped
  containers stay without a cadence. (agreed)

- 2026-12-14: Unreadable CI results in `audit-repo` stay informational and
  do not stop the run counting, as when `gh` or a GitHub remote is missing;
  `dotfiles-update` recording is checked by review, not by a test. (agreed)

- 2026-12-14: `clean-docker --older-than` and an older Copilot package kept
  only by `--keep-version` narrow a run, so it does not count; a package kept
  by `COPILOT_CLI_VERSION` is in use and does not narrow it. A submodule is
  its own repository; a `--separate-git-dir` repository is keyed by its Git
  folder, as `git worktree list` does.

- 2026-12-14: `audit-repo` still counts for Bun and Yarn projects, whose
  security audit it cannot run; otherwise they would always be due. (agreed)

- 2026-12-15: Skills record their runs themselves with `dotfiles-due --done`
  in a final step, instead of agent hooks. With three skills run every 30 to
  90 days, hooks would need a shared hook helper with `agent-awake`, hook
  files for Copilot and Claude Code, per-turn tracking, special cases for
  subagents and slash-started skills, and live checks of the undocumented
  `skill` and `Skill` tool arguments, for a weaker signal (loaded, not
  finished). Repo-authored skills may use this repository's commands
  (`AGENTS.md`), so the step replaces the earlier rule that skills never
  refer to it; it is guarded so the skills work without it. Codex needs no
  special case. Supersedes the 2026-12-13 hook decision and the 2026-12-14
  completion-signal decision. (agreed)

## Open questions

None.

## Acceptance

- [x] Running a repo-scoped command successfully in a repository adds that
  repository; a dry run or a failed run adds nothing.
- [x] A run that cleans only some of a command's targets resets only those
  items; a run without an item's required flags, in a report-only mode or
  narrowed by an option resets nothing.
- [x] A batch where one target fails records the others; dry runs, empty
  plans and declined confirmations, including non-interactive
  cancellation, are told apart, tested under `/bin/bash` for Bash scripts.
- [x] `wipe-clean` in a subfolder records nothing for the repository;
  `prune-branches` across several repositories and worktrees records per
  main repository and nothing for one it skipped or failed on.
- [x] `audit-repo` with findings is recorded and with a failed check is not;
  `dotfiles-update` is recorded when only the drift audit reports problems
  (by review; it has no test harness).
- [x] A run recorded during `--forget` or `--move` is not lost; a truncated
  last line or a write failure warns without failing the command.
- [x] `--add` tracks a repository with all its repo-scoped items due;
  `--forget` removes it and its records; `--move` moves them; a missing
  path shows as missing, and a single matching root commit suggests the
  move; several or no matches suggest nothing.
- [x] A cleanup run that finds nothing to clean is recorded; one where the
  confirmation is declined is not.
- [x] Inside a repository, the default view lists due machine and
  repository items with last run dates; outside one, only machine items.
- [x] `--agenda` prints the due items, the `roadmaps` overview and Minne's
  text agenda; without `~/minne/minne` it skips Minne silently; `--json`
  with `--agenda` fails with a clear message; the default view and JSON
  contain no Minne content.
- [x] The all view lists the Mac and every recorded repository; JSON output
  matches it.
- [x] `dotfiles-due --done <skill>` records a skill listed in `cadence.txt`
  for the current repository, refuses an unlisted skill or a repo-scoped
  skill outside a repository, and the skill then shows its next due date.
- [x] Each listed skill ends a full run by recording it with `--done` when
  `~/.dotfiles/scripts/dotfiles-due.py` exists, and skips it for a narrowed
  or blocked run.
- [x] Due roadmap routines appear through a shared structured query, the
  same in the default view, the all view and JSON, including a routine
  never done.
- [x] The maintenance cost review's steps include the cadence check.
- [x] Tests isolate `HOME` and state; help, completion and docs are updated.

## Progress

- 2026-12-14: Phase 1 built and committed (c567a09): cadence in the registry (`scripts/lib/command_help.py`), the
  locked run log and recorder (`scripts/lib/run_cadence.py`), the shared
  routine query (`scripts/roadmaps.py`), `dotfiles-due` with `--all`,
  `--json`, `--agenda`, `--add`, `--forget` and `--move`, and recording in
  `clean-caches`, `clean-docker`, `clean-agents`, `wipe-clean`,
  `prune-branches`, `audit-repo` and `dotfiles-update`. Docs:
  `docs/dotfiles-due.md`, with pointers from the README, `docs/cleanup.md`,
  `docs/audit-repo.md` and `docs/prune-branches.md`.
- 2026-12-15: Phase 2 built and committed: `agents/skills/cadence.txt`,
  skill items in `dotfiles-due` and `--done`, and a "Record the run" step in
  `doc-sync`, `repo-audit` and `agents-md-repair`. The hooks were dropped
  (see Decisions). `skill-evals` gives each run its own state folder, and
  `doc-sync` eval cases 6 and 7 check that a full run records itself and a
  narrowed one does not; they run against the installed skill, so they are
  run from `~/.dotfiles` once the branch is merged.
- 2026-12-15: Merged to `master`; the `doc-sync` evals pass (see Evidence).
- 2026-12-15: Accepted by the owner. Maintained docs:
  [dotfiles-due](../../docs/dotfiles-due.md) and the Cadence section of
  [agent skills](../../docs/agent-skills.md#cadence).

## Surprises

- Setting `XDG_STATE_HOME` for tests moved mise's cache under the `/var`
  symlink, which `clean-caches` refuses. Tests use `DOTFILES_STATE_HOME`
  instead, which replaces the whole state folder.
- A test that clears the environment also drops the runner's
  `DOTFILES_STATE_HOME`; `test_clean_docker` wrote to the real run log this
  way. `scripts/run-tests.py` now fails when the real log changes during a
  run.
- `clean-agents` names its Trash folder to the second, so two confirmed
  chat cleanups in the same second failed with "File exists". Fixed
  separately on `master` (80f88e5), as was ShellCheck 0.12.0's SC2337
  (4cce227).
- `roadmaps` exits 1 without `roadmap-paths`, which made `--agenda` fail on
  a Mac without it; `--agenda` now skips that part, as it does Minne.

- A review found that `prune-branches` recorded an `empty` run, and exited 0,
  when Git could not read a repository's branches; it now reports the
  repository as failed. `update.sh` also left several steps out of
  `FAILED_STEPS`, including `pnpm store prune` and re-pointing `fnm`.

## Evidence

- Full suite: 1057 tests passed, none skipped (`python3 scripts/run-tests.py`).
- `python3 scripts/skill-evals.py doc-sync:6 doc-sync:7 --grade` on
  2026-12-15, gpt-6.2-sol as runner and grader, one run per arm: case 6
  5/5 with the skill and 2/5 without, its run log holding one completed
  `skill doc-sync` entry for the fixture repository; guard case 7 4/4 in
  both arms, with no run log written.
- Skill cadence tests: `--done` and `skill_cadence` in `test_dotfiles_due.py`
  (unlisted, unscoped, path-like and symlinked names, intervals outside
  1–3650 days), and the per-run state folder in `test_skill_evals.py`.
- Recording tests: `test_dotfiles_due.py`, and one each in
  `test_clean_caches.py`, `test_clean_docker.py`, `test_clean_agents.py`
  (packages and chats), `test_clean_tools.py` (`wipe-clean`),
  `test_prune_branches.py` and `test_audit_repo.py`.
- Mutation checks failed as expected: dropping the confirmation or
  narrowing check in `clean-agents`, the repository-root check in
  `wipe-clean`, the default-builder and default-context checks in `clean-docker`, the lock in
  `append`, and isolation in `test_clean_docker` (caught by the runner).
- ShellCheck: no warnings. `/bin/bash -n` passes for the changed Bash
  scripts.
- Untested: `dotfiles-update` recording (`macos/update.sh` has no test
  harness; recording happens before the drift audit and only when no step
  failed and `--skip-os-updates` was not given), and the lock test's
  negative check is bounded at 0.5 s.
