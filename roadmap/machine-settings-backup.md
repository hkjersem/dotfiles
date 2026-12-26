---
title: Back up and restore machine-local settings
status: planned
summary: A ZIP backup of the settings dotfiles-status lists outside Git, and a conflict-safe restore.
kind: feature
depends_on: [agent-context-isolation]
---

# Back up and restore machine-local settings

[Roadmap](../ROADMAP.md)

## Outcome

The owner runs one command to save this Mac's dotfiles settings that live
outside Git into a ZIP in `~/Downloads`, and can restore them on a new or
reinstalled Mac without silently overwriting anything. A single registry lists
every such file, and a test keeps it complete as new settings are added.

## Context

Machine-local settings are deliberately kept out of Git (see `AGENTS.md`),
and nothing saves them yet. `scripts/lib/local_files.py` lists every file the
dotfiles keep on a Mac, `dotfiles-status` shows them, and
`test_local_files_are_registered` finds unlisted ones. The backup copies the
entries marked `backup=True`:

| File | Purpose |
|---|---|
| `~/.config/dotfiles/profile` | Machine profile (`scripts/machine-profile.sh`) |
| `~/.config/dotfiles/copilot-models.zsh` | Copilot model preferences (`zsh/conf.d/agent-sessions.zsh`) |
| `~/.config/dotfiles/roadmap-paths` | Roadmaps for `roadmaps`; retired by [repos-status](repos-status.md) |
| `~/.config/dotfiles/audit-ignore` | Suppressed audit warnings (`scripts/audit.sh`) |
| `~/.zshrc_local`, `~/.bashrc_local` | Shell overrides (`zsh/zshrc`, `bash/bashrc`) |
| `~/.gitconfig_local`, `~/.gitconfig_local_work`, `~/.gitconfig_local_personal` | Git identity rules (`scripts/setup-git-local.sh`) |
| `~/.npmrc`, `~/.bunfig.toml` | Package manager cooldowns (`scripts/ensure-pm-config.sh`) |
| `~/.config/dotfiles/folder-contexts` | Work and personal folders for Git identity and Copilot homes (`work-context`; see [agent context isolation](archive/agent-context-isolation.md)) |
| `~/.local/state/dotfiles/runs.jsonl` | When maintenance last ran (`dotfiles-due`); without it, everything counts as never run |

Background jobs are not copied: `recreate` names the command that sets each up
again, such as `codex-resume --recurring`. Logs, caches, session state and the
machine event log are left out.

## Scope

- Extend the registry (`scripts/lib/local_files.py`, built) with whether restoring
  a file calls for `dotfiles-update` and any lines to strip. The backup command
  reads it; the list exists in one place only. Drop "planned" from
  `dotfiles-status` once the backup exists, and show when it last ran.
- Tool-owned settings are not backed up: Copilot and cplt files under
  `~/.copilot` and `~/.config/cplt` (settings, MCP config, login state, trust
  decisions, sessions, hooks), Playwright's saved browser login, and the clean
  Copilot home, which dotfiles regenerates from tracked declarations.
- `dotfiles-backup`: writes `~/Downloads/dotfiles-backup-<date>.zip` readable
  only by the owner, with a manifest of included, missing and stripped
  entries.
- `dotfiles-restore <zip>`: restores from such a backup.
- Restore lists the recorded jobs with the command that recreates each, including
  the options this Mac used, such as `codex-resume --recurring 15 --morning`.

Constraints:

- Never include SSH keys, credentials, tokens or Copilot's credential store.
  Lines matching known secret patterns (such as `_authToken` in `~/.npmrc`)
  are stripped from the copy, and every stripped line is reported by the
  command (file and line number, never the value) and recorded in the manifest.
- Restore never overwrites silently. For each file: identical is skipped,
  absent is restored, different is a conflict shown with a diff; the owner
  chooses per file (keep, replace with a backup of the current file, or skip).
  A dry run shows the plan first. Stripped lines are not restored and are
  listed so the owner can recreate them.
- Restore never runs `dotfiles-update` or other setup itself. Registry entries
  mark when a restored file needs it (for example `profile`, `folder-contexts`
  and the Git identity files), and restore ends by recommending
  `dotfiles-update` and naming the files that need it.
- No encryption: owner-only permissions and secret stripping are enough.
- Paths stored with `~` so a backup restores on a Mac with another username;
  restore rejects entries outside the registry and paths escaping `$HOME`.
- Output follows `scripts/lib/output.sh`/`output.py`; commands get `--help`,
  `scripts/lib/command_help.py` entries with change cautions, and completions.

## Decisions

- 2026-11-09: Separate registry-driven backup of dotfiles' own machine-local
  settings only; no tool-owned Copilot or cplt files. (agreed)
- 2026-11-09: Stripped or skipped lines must be reported by the command. (agreed)
- 2026-11-09: Restore is wanted but must handle conflicts carefully. (agreed)
- 2026-11-09: Enforce registry completeness with a test, not only an
  `AGENTS.md` line. (built 2026-12-26)
- 2026-11-09: Implement after agent context isolation. (agreed)
- 2026-11-09: No encryption. (agreed)
- 2026-11-09: Restore recommends `dotfiles-update` when restored files need it;
  it never runs it. (agreed)
- 2026-11-09: Shell and agent histories are not backed up; they may hold secrets
  and belong in the encrypted migration bundle. (agreed)
- 2026-12-26: Include the `dotfiles-due` run log, and list commands that recreate
  background jobs instead of copying them. (agreed)
- 2026-12-26: Build the registry and `dotfiles-status` first, the backup after.
  (agreed)

## Acceptance

- [ ] The backup contains every existing registered file, reports missing ones,
  and contains no tool-owned Copilot or cplt files.
- [ ] Stripped lines are reported per file and line and are absent from the ZIP.
- [ ] Restore in an isolated home: absent files restored, identical skipped,
  differing files shown as conflicts and never overwritten without a choice;
  dry run changes nothing; restoring a flagged file ends with a
  `dotfiles-update` recommendation, without running it.
- [x] The registry test fails for an unregistered local file reference.
- [ ] `dotfiles-status` lists every registered file; `--help`, `dotfiles-help` and
  completions cover both commands.
