---
title: Copilot chat cleanup in both homes
status: done
summary: Let clean-agents list and clean up Copilot chats in the clean home on work Macs, not only ~/.copilot.
kind: feature
---

# Copilot chat cleanup in both homes

[Roadmap](../../ROADMAP.md)

## Outcome

On a work Mac, `clean-agents --chats` and `clean-agents --only copilot-chats`
cover Copilot chats in both homes: the work home `~/.copilot` and the clean
home `~/.local/share/dotfiles/copilot-clean` used for personal and unlisted
folders. Each chat shows which home it belongs to, and deletion keeps every
existing protection in both homes.

## Context

Work Macs run Copilot with one of two homes; see
[Copilot homes](../../README.md#copilot-homes) and
`scripts/lib/copilot_homes.py` (`homes()` lists the existing homes, an
exported `COPILOT_HOME` first). `clean-agents --inspect` already reports both
homes (`scripts/lib/agent_storage.py`). Chat listing and cleanup still use a
single home from `agent_home("copilot")`:

- `scripts/lib/agent_chats.py`: `report_chats` (~424) and `copilot_chats(home, …)` (~164).
- `scripts/lib/chat_cleanup.py`: `copilot_plan` (~53) and `apply_copilot`
  (~219) read `agent_home("copilot")`; `copy_to_trash` (~179) names the Trash
  folder `clean-agents copilot <time>`; `copilot_rpc` (~204) runs
  `scripts/lib/copilot-sessions.mjs`, which uses the Copilot runtime for
  `checkInUse` and exact-ID `bulkDelete` in the home given by `COPILOT_HOME`.
- Restoration protection reads terminal records through
  `scripts/lib/agent_sessions.py`; each record's ninth line holds its home
  (`record_home`). Older records without it belong to `~/.copilot`.

Maintained docs: [docs/cleanup.md](../../docs/cleanup.md#clean-up-older-chats).
Settled cleanup policy and the reasons behind it:
[Review older agent conversations](agent-conversation-cleanup.md).

## Scope

- List, plan and apply per home, showing the home on each chat and in the
  summary when more than one home exists.
- Run the runtime helper with `COPILOT_HOME` set to the chat's home, one call
  per home; never pass one home's IDs to another home's runtime.
- Match restoration records to chats by home and ID, so the same ID in two
  homes is not confused.
- Name the Trash copy after the home, so restoring puts it back in the right
  place.
- On personal Macs, and when `COPILOT_HOME` is exported, behaviour stays as
  today: one home.
- `--context work|personal` limits `--chats` and chat cleanup, for every
  agent, to chats whose start folder has that context in the folder list
  (`folder_context` in `scripts/lib/copilot_homes.py`). Chats without a known
  start folder match neither. Added 17. desember 2026 at the owner's request.
- `--missing-folder` limits the same way to chats whose start folder no longer
  exists or was never recorded; a folder whose status cannot be read stops the
  run. `--chats --folders` lists each start folder once with its chat count,
  newest activity, agents and context. Both added 17. desember 2026 at the
  owner's request, since most chats outside both contexts came from deleted
  temporary folders.

## Acceptance

- [x] Isolated tests with two fixture homes: chats in each home are listed with
  their home, selected by age, kept when in use or tracked by a record in the
  same home, and deleted only through that home's runtime.
- [x] A record for the same ID in the other home does not protect or select a chat.
- [x] The Trash copy names the home it came from.
- [x] `--context` selects by start folder in both homes and for Claude and
  Codex, combines with `--project`, leaves chats without a folder out, and
  completes its values in zsh.
- [x] `--missing-folder` selects deleted and unrecorded start folders, combines
  with `--context`, and never treats an unreadable folder as missing;
  `--folders` shows one row per folder. Both complete in zsh.
- [x] A personal-profile fixture and an exported `COPILOT_HOME` still show one home.
- [x] `docs/cleanup.md` and the README Copilot homes note no longer say chat
  cleanup covers only `~/.copilot`.
- [x] One real `clean-agents --chats` preview on a work Mac shows both homes.

2026-12-18: Accepted by the owner. Maintained docs:
[chat cleanup](../../docs/cleanup.md),
[Copilot homes](../../README.md#copilot-homes) and
[dotfiles-due](../../docs/dotfiles-due.md).
