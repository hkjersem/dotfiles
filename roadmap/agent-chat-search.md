---
title: Agent chat search
status: idea
summary: Read-only search of Copilot, Claude Code and Codex chat text, with snippets and filters by agent, project and age.
kind: feature
---

# Agent chat search

[Roadmap](../ROADMAP.md)

## Outcome

One read-only command finds earlier conversations by their content: it searches
the text of Copilot CLI, Claude Code and Codex chats and lists each match with
its agent, project, last activity, title and a short snippet, so the chat can be
resumed or cleaned up. Filters match `clean-agents --chats`: `--agent`,
`--project`/`--exclude-project`/`--exact` and `--older-than`.

## Context

Today chats can only be found by title or folder (`clean-agents --chats`) or
through each agent's own resume picker; nothing searches all three by content.

Reusable pieces:

- `scripts/lib/agent_chats.py`: chat discovery, activity dates, project filters
  (`filter_projects`, `project_context`) and isolated SQLite snapshots.
- `scripts/lib/agent_sessions.py`: reverse transcript readers.
- `scripts/lib/output.py`: shared output style.

New work: reading each agent's message format (Copilot `events.jsonl`, Claude
Code project JSONL, Codex rollout files), matching, snippet trimming, and
optionally Copilot's own search index in `session-store.db`, read from an
isolated copy as cleanup does.

## Scope

Constraints: read-only, never modify chat files or databases; stream
transcripts instead of loading them whole; skip unreadable chats with a note
rather than failing the run.

## Decisions

- 2026-12-14: Transcripts are the source of truth. `session-store.db` may only
  speed up Copilot search: a chat restored from the Trash has no rows there
  (`clean-agents` deletion removes them), so it must still be found. (proposed)

## Open questions

- Command name: a new command such as `agent-search`, or a `clean-agents`
  mode? A separate command fits better, since searching is not cleanup.
- Plain substring, regular expression, or both?
- Search user messages only, or assistant replies and tool output too?

Estimated 1–2 hours of agent time.
