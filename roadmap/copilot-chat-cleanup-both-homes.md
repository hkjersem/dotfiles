---
title: Copilot chat cleanup in both homes
status: ready
summary: Let clean-agents list and clean up Copilot chats in the clean home on work Macs, not only ~/.copilot.
kind: feature
---

# Copilot chat cleanup in both homes

[Roadmap](../ROADMAP.md)

## Outcome

On a work Mac, `clean-agents --chats` and `clean-agents --only copilot-chats`
cover Copilot chats in both homes: the work home `~/.copilot` and the clean
home `~/.local/share/dotfiles/copilot-clean` used for personal and unlisted
folders. Each chat shows which home it belongs to, and deletion keeps every
existing protection in both homes.

## Context

Work Macs run Copilot with one of two homes; see
[Copilot homes](../README.md#copilot-homes) and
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

Maintained docs: [docs/cleanup.md](../docs/cleanup.md#clean-up-older-chats).
Settled cleanup policy and the reasons behind it:
[Review older agent conversations](archive/agent-conversation-cleanup.md).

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

## Acceptance

- [ ] Isolated tests with two fixture homes: chats in each home are listed with
  their home, selected by age, kept when in use or tracked by a record in the
  same home, and deleted only through that home's runtime.
- [ ] A record for the same ID in the other home does not protect or select a chat.
- [ ] The Trash copy names the home it came from.
- [ ] A personal-profile fixture and an exported `COPILOT_HOME` still show one home.
- [ ] `docs/cleanup.md` and the README Copilot homes note no longer say chat
  cleanup covers only `~/.copilot`.
- [ ] One real `clean-agents --chats` preview on a work Mac shows both homes.
