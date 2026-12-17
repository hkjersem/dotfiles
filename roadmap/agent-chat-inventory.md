---
title: Claude app and cloud chat inventory
status: idea
summary: Find safe, metadata-only ways to list Claude desktop, Cowork and account-backed histories that clean-agents cannot see.
kind: investigation
blocked: No metadata-only source for Claude desktop or account histories is established.
---

# Claude app and cloud chat inventory

[Roadmap](../ROADMAP.md)

## Outcome

Know whether `clean-agents --chats` can safely list histories it cannot see
today, or document that native app management is the right place for them.
Today the report covers CLI and local runtime stores and states its gaps; see
[CLI and app coverage](../docs/cleanup.md#cli-and-app-coverage).

## Known so far

Details in Git history: `git show f3d0dee:roadmap/agent-conversation-cleanup.md`.

- **Claude desktop Code and Cowork:** session JSON is account- and
  organization-scoped and stores identifiers next to prompts and account
  fields. The app's own reader parses whole files; no metadata-only
  projection exists. Reading only a leading ID prefix cannot establish date,
  locality or a match with a CLI transcript. Desktop transcripts are exempt
  from `cleanupPeriodDays` unless a desktop ceiling is set.
- **Cloud histories:** Anthropic documents Enterprise compliance endpoints with
  scoped credentials; GitHub cloud agent sessions can be archived but not
  deleted; Codex cloud-task coverage in ChatGPT exports is not established.
- **GitHub Copilot app and the OpenAI app** share the CLI stores already
  covered, but also show histories the local stores do not hold.

## Open questions

1. Is there a supported, metadata-only source for Claude desktop Code and
   Cowork sessions, covering several accounts, app/CLI/remote aliases and
   archived state?
2. Which cloud histories have a supported list or export path, and is any
   worth using, or is pointing to native management enough?

Constraints: no whole-session or transcript reading, no cookies, credentials,
private APIs or authenticated cloud calls without the owner's explicit
permission; unknown state stays out of any cleanup.
