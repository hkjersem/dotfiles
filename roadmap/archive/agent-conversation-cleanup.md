---
title: Review older agent conversations
status: done
summary: Review and confirmed cleanup of older Copilot and Codex chats; Claude left to its native retention setting.
kind: feature
---

# Review older agent conversations

[Roadmap](../../ROADMAP.md)

## Outcome

The owner can review older Copilot, Claude and Codex chats in batches and clean
up a confirmed batch with each provider's native mechanism:

- `clean-agents --chats [--older-than AGE] [--agent PROVIDER]` lists saved chats
  with last activity, provider, project, title and ID, from metadata only.
  Unknown dates and file-time fallbacks are labelled, never treated as old.
- `clean-agents --only copilot-chats|codex-chats --older-than AGE` deletes
  Copilot chats through Copilot's own session runtime, with a Trash copy, and
  archives Codex threads through the app server. `--project`,
  `--exclude-project` and `--exact` narrow the selection.
- Claude Code transcripts are left to Claude's `cleanupPeriodDays` setting,
  which the report shows.

Usage, protections and limits live in
[docs/cleanup.md](../../docs/cleanup.md#review-older-chats), including the
[CLI and app coverage](../../docs/cleanup.md#cli-and-app-coverage) matrix.

## Decisions

- 2026-11-04: Scope is Copilot, Claude and Codex as installed; Gemini, Cursor,
  Aider and OpenCode are excluded. Discovery reads metadata, never message
  bodies, and never writes to provider databases. (agreed)
- 2026-11-10: The goal is review and approval of batches, not one-by-one
  deletion. Age is a filter, never proof that a chat can go. (agreed)
- 2026-11-13: Old chats are candidates only. Active or unknown schedules stay
  protected; verified cancelled or expired schedules need not block cleanup.
  (agreed)
- 2026-11-16: Deleting an old, inactive Copilot chat may cancel scheduled or
  queued work it holds. Chats open in a running process stay protected; chats
  with schedule evidence are flagged and need explicit selection; removal keeps
  a Trash copy. (agreed)
- 2026-11-16: Claude Code CLI transcripts are left to `cleanupPeriodDays`;
  Codex threads are archived (`thread/archive`, reversible), not deleted.
  (agreed)
- 2026-11-16: Copilot cleanup covers CLI-only chats. Chats registered in the
  GitHub Copilot app, in use, tracked by a terminal restoration record or of
  unknown date are always kept; named chats and chats with schedule events need
  `--include-session`. (agreed)

## Findings worth keeping

The full investigation log (native APIs, disposable fixture runs, app and
editor storage traces) is in Git history: `git show
f3d0dee:roadmap/agent-conversation-cleanup.md`. The conclusions that still
constrain changes:

- **Copilot:** delete through the session runtime (`checkInUse`, exact-ID
  `bulkDelete` in `scripts/lib/copilot-sessions.mjs`), never by removing
  `session-state` folders or writing `session-store.db` or `data.db`. A lock
  file alone proves neither activity nor inactivity. `checkInUse` does not see
  scheduled work in a closed session, so schedule evidence is checked
  separately. A restored chat has no `session-store.db` rows and is missing
  from cross-session search.
- **GitHub Copilot app:** it keeps its own state in `data.db` and can register
  CLI chats; its Settings → Sessions → Manage sessions is a native batch
  workflow. App-registered chats are therefore left to the app.
- **Codex:** `thread/delete` shuts down loaded threads and removes queued
  messages and thread memory, so the command archives instead. Never remove
  rollout files or edit its databases.
- **Claude:** no native per-chat deletion matches this scope; `claude rm` and
  `claude purge` have wider, different effects. Desktop and Cowork transcripts
  are exempt from `cleanupPeriodDays` unless a desktop ceiling is set.

## Follow-ups

- [Copilot chat cleanup in both homes](../copilot-chat-cleanup-both-homes.md):
  cover the clean Copilot home on work Macs.
- [Claude app and cloud chat inventory](../agent-chat-inventory.md): the open
  investigation into histories this command cannot see.

## Evidence

- 2026-11-09: Read-only `--chats` implemented with isolated fixtures for all
  providers, cutoff boundaries, unknown dates, home overrides and no transcript
  reads.
- 2026-11-16: Confirmed cleanup implemented; real previews selected 273 Copilot
  and 1 Codex chat.
- 2026-12-13: Owner ran the first real cleanups: one Copilot chat deleted with
  a Trash copy, restored and resumed; two empty Codex threads archived
  (`archived=1` verified).
- 2026-12-17: Accepted by the owner.
