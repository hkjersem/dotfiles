---
title: Review older agent conversations
status: active
summary: Review and confirmed cleanup implemented (Copilot delete with Trash copy, Codex archive, Claude native setting); real runs done, awaiting the owner's acceptance. Claude app stores are not yet inventoried.
blocked: Claude desktop and account histories need a safe metadata-only source.
kind: investigation
---

# Review older agent conversations

[Roadmap](../ROADMAP.md)

## Outcome

Help the owner find older Copilot, Claude and Codex conversations for batch
review and, where validated, approve native cleanup of an exact batch.
Read-only discovery is implemented. On 10. november 2026 the owner requested the
next Copilot batch-cleanup investigation; this authorises disposable native
fixtures and implementation of a proven safe boundary, not deletion of real chats
or a universal conversation cleaner.

On 10. november 2026 the owner expanded the goal to CLI and apps for all three
agents and requested the storage/inventory investigation. App coverage includes
explicitly reporting account/cloud boundaries, not silently treating a local
cache as a complete account history. This does not authorise account access,
private API automation, preference changes or deletion of live conversations.

The owner's clarification on 10. november 2026: the end goal is review and
approval of batches, not one-by-one deletion. The report now defaults to provider
counts and a bottom summary; `--verbose` reveals individual matches. Batch
mutation remains future work: agree grouping/selection, revalidate the exact
approved batch, and establish each provider's activity, queue and deletion-unit
contract before exposing it. Do not equate an age-filtered count with deletable
chats.

Interface: `clean-agents --chats --older-than 30d`, optionally filtered
by provider. Without an age filter, show all discovered chats; 30 days is an
example filter, not a retention policy. The owner's implementation request on
9. november 2026 authorises this read-only phase, not conversation deletion.

Show last activity, provider, project, title and session ID using provider
metadata and existing title readers, without reading message bodies. Report
unknown dates separately instead of treating them as old. Distinguish reliable
activity dates from filesystem-mtime fallbacks. Any size shown must distinguish
session-owned artifacts from shared databases and must not imply reclaimability.
Archived, named/pinned and active signals are context for review, not deletion
eligibility or proof of inactivity.

`agent-sessions` already lists tracked terminal restoration records; it is not
an inventory of every saved chat and should not be rebuilt for this feature.
Provider metadata discovery must cover saved chats outside those records.

## Decisions

- 2026-11-16: The owner accepts that deleting an old, inactive Copilot chat may
  cancel scheduled or queued work it holds. Chats open in a running process stay
  protected; chats with schedule evidence are flagged in the preview and need
  explicit selection; removal should be recoverable (Trash) where possible. (agreed)
- 2026-11-16: Claude Code CLI transcripts are left to its native
  `cleanupPeriodDays` sweep (default 30 days); `clean-agents --chats` reports the
  setting rather than deleting. Codex threads are archived, not deleted, through
  the app server (`thread/archive`, reversible with `thread/unarchive`). (agreed)
- 2026-11-16: Copilot cleanup covers CLI-only chats only; chats registered in the
  Copilot app, in use, tracked by a terminal record or of unknown date are always
  kept; named chats and chats with schedule events need `--include-session`. (agreed)

## Prior work

Keep conversation-owned data separate from installation/cache artifacts.
The owner's storage report on 4. november 2026 showed multiple Copilot package
versions under `~/.copilot/pkg/{universal,darwin-arm64}` and marketplace caches,
alongside `~/.copilot/session-state`. These are investigation candidates, not
proof that any version or session is safe to delete. Copilot package
retention is already implemented separately; see
[Copilot package cleanup](../docs/cleanup.md#clean-older-copilot-packages).

The stash titled **Agent cleanup and handoff (deferred)** contains untracked
`scripts/cleanup-agents.sh` and `handoff-agent-cleanup.md` in its third parent.
It was inspected read-only on 28. oktober 2026; it was not applied or dropped.
Locate it by title, not a fixed stash number.

Reuse its research into provider metadata, project/session selection and
grouped previews, not its deletion code without revalidation. The handoff
records path traversal risks, unknown timestamps becoming old, incomplete
activity checks, Bash 4-only arrays and incomplete provider cleanup. Copilot
conversation directories, Claude background sessions versus interactive history,
and OpenCode database records versus diff files are distinct deletion units.
The old script does not establish a safe or complete implementation.

Current providers differ from that draft: scope chat review to Copilot, Claude
and Codex as installed, not OpenCode. For any future deletion, prefer verified
native deletion, avoid reading conversation bodies for discovery, preserve
active/resumable sessions and recovery material until explicitly selected,
and never sweep source repositories into session deletion.

Reuse `scripts/lib/agent_sessions.py` for metadata/title readers,
`scripts/agent-sessions.py` for read-only session reporting, and existing
`scripts/agent-awake.py` activity tracking where applicable. These are evidence,
not standalone proof of inactivity. Add isolated provider fixtures and mock
destructive calls; do not test against live conversation storage.

## Delivered baseline

The owner accepted the read-only inspection scope on 4. november 2026.
Usage and behavior live in [cleanup documentation](../docs/cleanup.md#inspect-agent-storage),
`scripts/clean-agents.py` and its `--help`; inspection is not outstanding roadmap
work. Copilot extracted-package cleanup is also delivered and documented there;
Claude/Codex installations, plugins and SDK runtimes remain report-only.
This brief tracks the unfinished older-chat review and retains deletion research
for any later, separately authorised cleanup.
Reuse the existing metadata scanner, provider home resolution and output style.
Gemini, Cursor and Aider support is excluded at the owner's request.

## Investigation evidence

Read-only investigation completed on 4. november 2026. The stash was read,
not applied or dropped. Installed CLI help, directory names/counts, file metadata
and selected SQLite schemas were inspected; no conversation bodies or database
message rows were read. No cleanup commands or native deletion APIs were run.

### Copilot

- Installed CLI: 1.0.105. `copilot sessions --help` exposes only `import`, not
  deletion. Further inspection of installed host code and native help strings
  establishes interactive `/session delete`, `/session prune`, `/session cleanup`
  and `/session delete-all`. This supersedes the earlier uncertainty about
  whether native conversation deletion exists.
- Native prune syntax is `/session prune --older-than <days> [--dry-run]
  [--include-named]`. Do not pass our duration syntax directly: native cutoff is
  days, not `30d`. Native strings distinguish named-session inclusion, but exact
  default retention, lock rechecks and artifact coverage were not fixture-tested.
- Installed SDK declarations expose `CopilotClient.deleteSession(sessionId)` and
  `listSessions(filter)`. Deletion is documented as irreversible; disconnect/stop
  preserves history. This is a more appropriate integration seam than private
  database writes or shell prompt automation, but requires compatibility tests.
- Host deletion checks another session's in-use status. Synced conversations
  distinguish `--local-only` and `--remote`; remote removal uses a separate task
  API. Local deletion must never silently become account-history deletion.
  Omitting an ID can target the current session and start a fresh one; a wrapper
  must require exact non-current IDs and never depend on native prompt defaults.
- `session-state/` contains conversation directories and saved artifacts.
  Allocated size was approximately 1.33 GiB; 14 `inuse.*.lock` names were observed.
  A lock filename alone proves neither live ownership nor safe inactivity.
- Read-only schemas show both `session-store.db` (sessions, turns, checkpoints,
  search index and related tables) and `data.db` (sessions, workspaces, deletion
  intents and many related tables). Removing a session directory is not evidence
  of complete native deletion. Do not write to either database directly.
- Installation packages and marketplace caches belong to the separate
  [package cleanup guide](../docs/cleanup.md#clean-older-copilot-packages), not conversation deletion.

### Claude

- Installed CLI: 2.1.312. `claude rm --help` is for background sessions and can
  remove a worktree; it is not general interactive-history deletion. Never pass
  its discard/force options through a generic conversation cleaner.
- Current official documentation describes native `cleanupPeriodDays` retention
  (default 30 days), including transcripts and several session artifacts.
  Desktop/Cowork transcripts have separate exceptions/settings. No local
  retention configuration was read or changed, so effective local retention
  is not established.
- `claude purge --help` supports a project path, `--dry-run`, and confirmation.
  Official documentation says purge also removes project auto memory and the
  project's configuration entry, while leaving temp scratchpads/images and
  shared backups behind. It must not be presented as age-filtered or
  single-conversation cleanup.
- `projects/` was approximately 30 MiB and `file-history/` 10.5 MiB allocated.
  `sessions/` was empty; official docs identify it as live-process metadata,
  not the conversation archive targeted by the old stash.
- No general age-filtered single-interactive-session deletion command was
  established by current CLI help and official documentation. Native retention
  remains preferable; project purge and background-session removal have different
  destructive scopes and must not substitute for it.

### Codex

- Installed CLI: 0.165.0. Conversations include compressed `.jsonl.zst` rollouts,
  `state_5.sqlite`, and a separate `thread_history_1.sqlite`. Archived rollouts
  still occupy disk: archive is not deletion. Active/archived rollout trees
  were approximately 8.8/52.6 MiB allocated, excluding shared databases.
- Version-matched upstream source provides app-server `thread/delete`.
  The handler expands spawned descendants, rejects attached-thread conflicts,
  and invokes native thread-store deletion with writer and fork-reference checks.
  The store removes rollouts, thread history and state rows and invokes a
  host-owned cleanup callback.
- Do not assume this callback removes every attachment, log, memory or external
  workspace. Its exact coverage and activity behavior need fixture validation
  before a wrapper claims complete deletion. Native removal preparation can
  affect loaded work; our wrapper must not use deletion as an activity probe.
- Further version-tagged source inspection confirms removal preparation shuts
  down a loaded thread and continues even if shutdown submission fails or times
  out. Native deletion is not an idle-only operation. Refusal for external writer
  conflicts does not protect all work loaded in the same server.
- `StateRuntime::delete_threads_strict` removes thread-specific log rows, queue,
  versioned memory and goals before dynamic tools, spawn edges, read receipts and
  thread records. The core cleanup callback removes agent message boards.
  Thus deletion also destroys queued messages and thread memory; protecting
  scheduled/queued work must precede deletion, not merely rely on its success.
  The local store also removes persisted history and rollout/name entries.
  No claim of physical database-space reclamation or secure erasure is made.
- Never remove rollout files or edit shared databases manually. Queued or
  scheduled `codex-resume` work must count as protected, not merely idle.

## Surprises

- The old script conflates Claude live-session records with saved conversations.
- Copilot has shared indexed and application state beyond session directories.
- Codex rollouts are predominantly compressed here; filename/JSONL-only discovery
  would miss them. Native deletion is preferable to reverse-engineering tables.
- Recursive storage rows overlap. These measurements are observations, not
  additive reclaimable-space promises or durable inventory.

## Remaining scope

**Update 16. november 2026:** `clean-agents --only copilot-chats|codex-chats
--older-than AGE` is implemented (`scripts/lib/chat_cleanup.py`,
`scripts/lib/copilot-sessions.mjs`) and documented in
[docs/cleanup.md](../docs/cleanup.md#clean-up-older-chats). Real previews on this
Mac: 273 Copilot chats selected, 174 kept; 1 Codex thread selected, 68 kept.
No real chat has been deleted or archived yet; the first apply needs the owner's
go-ahead on the preview. The text below predates this.

**Update 13. desember 2026:** `--project`, `--exclude-project` and `--exact`
narrow the selection by folder. First real runs by the owner: one Copilot chat
deleted with a Trash copy, then restored and resumed (the restored chat has no
`session-store.db` rows, so it is missing from cross-session search; see
[docs/cleanup.md](../docs/cleanup.md#clean-up-older-chats)), and two empty Codex
threads in `~` archived (`archived=1` verified). Awaiting the owner's acceptance.

Read-only older-chat discovery is implemented. The current authorised follow-up
is Copilot native batch-cleanup validation in disposable homes; see the latest
evidence below. Real conversation deletion has not been requested or performed.

Establish reliable per-session metadata and protection for active, queued,
scheduled and resumable work. Distinguish conversation-owned artifacts from
regenerable caches and shared state. Age is a filter, never proof of disposability.

For deletion, prefer Claude's own retention, investigate Copilot's native
session controls further, and fixture-test Codex native deletion first.
No automatic schedule, project-memory deletion, worktree removal or universal
bulk-delete implementation is agreed. Exact-session targeting, age defaults,
child-session treatment and recovery policy still need owner decisions.

## Investigation conclusion

Read-only follow-up completed on 4. november 2026. Do not enable a universal
`--only conversations` mutation yet. Copilot has a public SDK deletion seam;
Codex has an app-server API with broader shutdown and descendant effects;
Claude's verified native controls do not match that per-session scope.

The earlier proposed deletion implementation was a provider-specific exact-session plan,
not age-only bulk removal. Protect current/loaded sessions, child and fork
dependencies, scheduled resumes, queued messages and unknown ownership.
Preview every native deletion unit and account/local scope before confirmation.
Keep unsupported providers report-only. Fixture tests must establish activity
races, partial failures and exact artifact coverage before mutation is exposed.
No live native prune/delete/purge or SDK deletion was run in this investigation.

## Evidence

- Native help: `copilot sessions --help`, `copilot help commands`,
  `claude rm --help`, `claude purge --help`, `codex app-server --help`.
- [Claude application data and retention](https://code.claude.com/docs/en/claude-directory.md#application-data)
  and [project purge scope](https://code.claude.com/docs/en/claude-directory.md#clear-local-data).
- Version-matched Codex source:
  [thread-delete handler](https://github.com/openai/codex/blob/rust-v0.165.0/codex-rs/app-server/src/request_processors/thread_delete.rs),
  [local deletion](https://github.com/openai/codex/blob/rust-v0.165.0/codex-rs/thread-store/src/local/delete_thread.rs),
  [native deletion tests](https://github.com/openai/codex/blob/rust-v0.165.0/codex-rs/app-server/tests/suite/v2/thread_delete.rs).
- Additional version-matched Codex evidence:
  [loaded-thread shutdown](https://github.com/openai/codex/blob/rust-v0.165.0/codex-rs/app-server/src/request_processors/thread_processor.rs#L1114-L1139),
  [database deletion scope](https://github.com/openai/codex/blob/rust-v0.165.0/codex-rs/state/src/runtime/threads.rs#L1167-L1225),
  [message-board callback](https://github.com/openai/codex/blob/rust-v0.165.0/codex-rs/core/src/thread_manager.rs#L502-L522).
- Copilot evidence: installed 1.0.105 `cli-main.js` session handler,
  `copilot-sdk/client.d.ts` and help strings in `prebuilds/darwin-arm64/runtime.node`.
  Code and type declarations were read without invoking their deletion APIs.
- SQLite connections used `mode=ro` and `PRAGMA query_only=ON`; only table/column
  schemas were queried. Filesystem inventory did not follow directory symlinks.

## Acceptance for future cleanup

- [x] Agree retention, session/project selection, child-session and recovery policy.
- [x] Verify native deletion coverage and activity protections with isolated fixtures.
- [x] Preview exact supported deletion units; fail closed on unknown state.
- [x] Require explicit selection and confirmation; retain shared memory and workspaces.
- [ ] Owner runs the first real cleanup and accepts the result. (Runs done
  13. desember 2026; acceptance outstanding.)

## Acceptance for chat review

- [x] Implement the requested command syntax and document provider date semantics.
- [x] List saved conversations independently of terminal tracking records,
  honouring provider home overrides and showing provider, project, title and ID.
- [x] Age filtering has tested cutoff boundaries; unknown dates and fallback
  timestamps are explicit and cannot silently qualify as old.
- [x] Missing required, inaccessible or changed metadata produces an explicit incomplete
  result; no message bodies, provider mutation APIs or direct database writes.
- [x] Isolated fixtures cover all supported providers, archived chats, unknown
  dates and read-only behaviour. Docs, help and autocomplete match the interface.

## Chat review implementation evidence

9. november 2026: `clean-agents --chats [--older-than AGE] [--agent PROVIDER]`
implemented. Maintained usage and limitations live in
[Review older chats](../docs/cleanup.md#review-older-chats). No provider commands,
conversation mutation APIs or message-table queries are used. SQLite queries
run against disposable DB/WAL copies to avoid provider-side sidecar writes.
Claude transcript bodies are not opened; missing index metadata uses labelled
file-mtime fallback with unavailable titles/projects, not guessed values.

Thirteen focused cases cover all providers, strict cutoff, unknown dates, home
overrides, archived/pinned metadata, Copilot multiline titles, no transcript
reads, WAL visibility without source SHM creation, corrupt/changed metadata and
flag separation from package mutation. These passed with cleanup/help/repo-rule
regressions (61 tests) on both default and system Python. Command help/completion
checks passed (35 tests), including duration suggestions and exclusion of package
flags in chat mode. The live read-only all-provider report completed successfully;
counts are observations, not retained inventory or deletion eligibility.

Owner acceptance and the full repository suite remain outstanding. Chat deletion
remains unimplemented. The subsequent Copilot investigation request extends the
earlier read-only scope only as described in Outcome and the latest evidence.

10. november 2026: summary-first output implemented, with provider totals,
matching/unknown/fallback counts, observed flags and an actionable bottom
summary. Individual details require `--verbose`. Three focused regression cases
cover summary counts and hidden details, fallback/signal counts among matches,
verbose detail and warnings/nonzero status; the combined 64-test targeted suites
passed on both Python interpreters. Live summary output, roadmap consistency and
zsh syntax passed. No conversations were changed.

## Follow-up evidence

Read-only follow-up on 4. november 2026 inspected public Copilot SDK revision
`d28a13687fbe122c14e81fbb9cd01725e051bb14`; this is upstream evidence, not a
version-matched validation of the installed 1.0.105 runtime.

- `deleteSession` sends only `sessionId`. Its public client API offers no
  dry-run, local-only selector or conditional "delete only if still idle" guard.
  The response is success/error, not a deletion-unit inventory.
- `SessionMetadata` provides timestamps, summary, remote status and context,
  but not authoritative busy/queued/locked state. Listing metadata cannot
  establish inactivity across processes.
- A published integration test deletes a session after `send_and_wait` without
  first disconnecting, then checks that it is absent and cannot resume. Thus
  connection alone is not a deletion veto in that scenario. This does not test
  an actively generating turn, another process's lock or local/cloud scope.
- Another test explicitly disconnects before deleting and verifies missing
  metadata. Neither inspected test establishes complete artifact removal,
  queue protection or race-safe cross-process inactivity.
- Claude's current application-data documentation confirms native retention
  covers transcripts, checkpoint history and many temporary artifacts, while
  preserving auto memory. Its sweep may pause on unsafe retention settings.
  Project purge also deletes auto memory/configuration; it is still not an
  equivalent to age-filtered conversation cleanup. Effective local settings
  were not read or changed.

Recommendation: retain read-only inspection and provider-native guidance for
now. Do not add a generic conversation-delete command based on age or SDK list
metadata. Codex's previously verified shutdown/queue/descendant effects remain
unresolved; its deletion API was not invoked or retested in this follow-up.

Sources:
[SDK deletion client](https://github.com/github/copilot-sdk/blob/d28a13687fbe122c14e81fbb9cd01725e051bb14/nodejs/src/client.ts#L2964-L2997),
[metadata fields](https://github.com/github/copilot-sdk/blob/d28a13687fbe122c14e81fbb9cd01725e051bb14/nodejs/src/types.ts#L4122-L4142),
[connected-session deletion test](https://github.com/github/copilot-sdk/blob/d28a13687fbe122c14e81fbb9cd01725e051bb14/python/e2e/test_session_e2e.py#L428-L464),
[disconnected-session deletion test](https://github.com/github/copilot-sdk/blob/d28a13687fbe122c14e81fbb9cd01725e051bb14/python/e2e/test_client_api_e2e.py#L22-L41),
and [Claude retention](https://code.claude.com/docs/en/claude-directory.md#cleaned-up-automatically).

## Copilot native batch validation

10. november 2026: exercised the installed 1.0.108 runtime and bundled Node SDK,
protocol 3, in fresh disposable homes. No real conversations or credentials were
copied. Synthetic event journals contained only fixture text. A loopback HTTP
stub held a model request open to establish an actual active turn in a second
runtime; no real model or account API was called.

The generated RPC declarations expose `sessions.pruneOld`, `sessions.bulkDelete`
and `sessions.checkInUse`, a richer seam than the earlier public SDK research.
The CLI's installed session manager delegates bulk deletion to that RPC.

Observed and asserted in the disposable probe:

| Boundary | Result |
|---|---|
| Old versus recent | Native prune selected old fixtures and retained the recent one. |
| Named protection | Named fixture was skipped by default and selected with `includeNamed`. |
| Explicit exclusions | Excluded old fixture survived preview and apply. |
| Exact batch | `bulkDelete` deleted only the supplied fixture ID, without broadening to other old chats. |
| Active external turn | `checkInUse` detected it; `bulkDelete` returned an empty result map and preserved its directory. |
| Preview accuracy | `pruneOld(dryRun)` still included that active chat. A candidate is not a deletion promise. |
| Partial failure | Failure can be an omitted ID rather than an exception. Every approved ID needs its own outcome check. |
| Unknown date | Invalid workspace `updated_at` fell back to the synthetic journal's old date and qualified. The wrapper must retain its own unknown-date exclusions. |
| Session artifacts | Selected directory and its synthetic owned file were removed; a source-file sentinel outside session storage survived. |
| Desktop boundary | A schema-subset `data.db` fixture retained its session and scheduled-automation rows after native exact-ID deletion; no deletion intent was added. |

An earlier idle-resume probe also observed `checkInUse: []` and successful
deletion of a session resumed by another SDK host without starting a turn.
Connection/resume alone is therefore not a sufficient protection signal.

The Desktop probe is deliberately limited: it establishes that this native-host
RPC does not perform those writes in the synthetic database. It is not a
full-schema Desktop integration test and does not establish how the Desktop app
reconciles an externally removed session. Do not infer either complete cleanup
or real Desktop corruption from it. The native host created and used
`session-store.db`; it did not create Desktop `data.db` itself.

**Apply remains unimplemented.** The metadata report's matching count must not
be handed straight to prune. A safe next implementation needs an exact approved
ID batch, named/unknown/current/loaded/queued/scheduled protections, compatible
native capability checks, revalidation after confirmation, and explicit
per-ID outcomes. Investigate the Desktop-owned deletion/reconciliation seam or
prove a reliably identifiable CLI-only scope that excludes Desktop-managed and
dependent work. Do not bypass this by directly editing shared databases.

Native active-turn protection is useful, but does not settle idle loaded work,
queue/schedule retention, child/fork references, local/synced reconciliation or
complete shared-index cleanup. No claim is made about database compaction,
physical space reclamation, secure erasure or all-provider cleanup.

The final disposable probe passed assertions for the boundaries above and
stopped both runtime hosts without stop errors; its temporary home was removed.
The probe is retained as a session artifact, not a supported cleanup command.
The broader repository suite was not rerun for this investigation-only change.

### CLI-only follow-up

10. november 2026: the owner permits a CLI-only scope if Desktop is too hard and
requested research, not live deletion. CLI-only is a scope restriction, not a
reason to waive activity, restoration, schedule or dependency protections.

Installed `LocalSessionMetadataValue` documents `clientName` as the creating
client and `lastClientName` as the most recent client that ran the session;
observation-only resume need not change the latter. Neither field proves
exclusive ownership throughout the chat's history, and older chats may omit
either field. They are useful conservative filters, not an ownership guarantee.

Aggregate live metadata inspection (no journal bodies, titles or message rows)
found 55 workspaces marked CLI/autopilot-created that were also registered in
Desktop `data.db`. Creator alone therefore cannot isolate CLI-only storage.
Roughly 480 workspaces had both `client_name: github/cli` and
`last_client_name: github/cli`, without observed Desktop database membership or
`vscode.*` artifacts. These changing aggregate counts are not an approved batch.
Unknown provenance, autopilot/SDK/ACP/VS Code, Desktop membership and non-CLI
artifacts should remain excluded initially. Absence of a Desktop row alone is
not positive CLI provenance.

The disposable probe now also writes a valid `session.schedule_created` event
with a future one-shot date into an old CLI-provenance fixture. Native prune
preview includes it. A separate SDK host resumes it and `schedule.list` confirms
the schedule was restored. Nevertheless `checkInUse` returns no IDs and
`bulkDelete` deletes its directory. The final probe asserts all three outcomes:
**native deletion does not protect an idle saved schedule**. No real schedule,
provider or model was used.

The generated SDK's `schedule.list` and `queue.pendingItems` are session-scoped,
not dormant-session metadata APIs. Schedule entries are rebuilt from event
history; `sessions.readPersistedEvents` returns full events with no type-only
projection. The inspected native history database has no schedule/queue table.
Do not resume candidate chats just to inspect them, assume no lock means no
schedule, or read real transcripts under the existing metadata-only contract.
An event-metadata-only protection reader or a verified native projection remains
to be designed; reading schedule prompts or conversation messages is unnecessary.

`agent-sessions` records are another required veto, not an eligibility source.
Reuse/extract their underlying marker and observation parser rather than parsing
terminal output. Match provider plus session ID, protect live and waiting/claimed
restores, and fail closed on invalid or unresolvable records. The reporter also
does title lookup (Claude's lookup reads transcript records), so do not import
its full reporting/title path into metadata-only cleanup. Its seven-day expiry
is a restoration policy, not proof that deleting a conversation is safe. Missing
records do not establish inactivity in Desktop or untracked terminals.

Next implementation, once authorised: a read-only protected CLI-batch preview,
with exclusion reasons and exact IDs, shared restoration parsing and explicit
uncertainty for saved schedules and dependencies. Keep mutation disabled until
that boundary can be verified without loading candidates. Require all Copilot
surfaces closed for any eventual offline apply; revalidate after confirmation
and preserve native lock refusal as an additional guard, not the sole guard.

Public web search failed with a service transport error; the official GitHub
CLI best-practices page was reachable but did not establish these ownership or
deletion guarantees. Findings above rely on version-matched installed RPC/event
declarations, source bridge inspection, metadata snapshots and disposable native
tests, not an inferred public support contract.

### Storage ownership and client surfaces

10. november 2026: traced installed client code and official documentation to
resolve the earlier ambiguous use of "Desktop." No app was launched, no live
deletion was attempted, and no conversation content was inspected.

| Surface | Established storage relationship |
|---|---|
| Copilot CLI 1.0.108 | Uses the runtime workspace/history under the Copilot home. Its `/app` bridge creates a workspace and launches the GitHub app with that session ID. |
| GitHub Copilot app 1.1.35 | The standalone app (`com.github.githubapp`) contains `data.db` recovery/schema code, session/workspace/automation state, deletion-intent SQL and runtime history integration. App metadata can register CLI-origin sessions. |
| VS Code bundled Copilot 0.71.0 | Its Copilot CLI integration resolves `COPILOT_HOME` or `~/.copilot`, uses `session-state/<id>`, supplies `clientName: vscode`, and maintains `vscode.metadata.json`, request mappings and a shared-home metadata cache. |
| Other VS Code chat/history | The extension also creates a `session-store.db` under its own `globalStorageUri`. A shared filename does not establish that it is the CLI database or that all editor chats are included in our report. |
| Microsoft Copilot app | A separate installed product (`com.microsoft.m365copilot`), not the standalone GitHub app. No inclusion or common chat-storage ownership was established. Keep it outside this feature. |

This confirms an app-owned state layer in `data.db`, not an exclusively
app-origin set of conversations. It does not prove that no other process writes
the database. Conversely, `session-state` is not CLI-exclusive: editor and app
clients also use runtime sessions. Creator/last-runner fields describe provenance,
not mutually exclusive deletion ownership. Future preview should distinguish
positive client provenance, app registration and editor artifacts instead of
inventing one authoritative "Desktop" category.

Bounded string inspection of the app executable found actual
`INSERT OR IGNORE INTO session_deletion_intents`, workspace detachment/deletion
and `DELETE FROM sessions` statements. Its lifecycle paths refer to
`session_lifecycle_lock`, `stop_background_work` and side-chat suspension.
These establish app-owned orchestration beyond runtime folder deletion, but
binary strings alone do not prove execution order or race safety. The previous
synthetic native-host test still does not establish a real app corruption bug.

The VS Code extension's delete path disposes an active session wrapper and calls
its session manager; its metadata layer separately removes folder associations,
cache entries and request-mapping files. Therefore neither the editor deletion
path nor the CLI runtime API should be assumed idle-only or complete for another
client's auxiliary state. Official VS Code docs also state that Copilot-harness
sessions can outlive an editor window while Agent Host remains running.

**Existing native batch workflow:** GitHub's official app guide documents
Settings → Sessions → Manage sessions, with search/filter, multiple selection,
archive/delete, archived-chat restoration and separate working-file/history
sizes. This may already meet the owner's bulk-cleanup goal without a new
destructive wrapper. It is documented, not UI-tested here; exact installed-build
availability, visibility of all CLI histories, deletion scope, worktree effects
and protection of idle schedules/open sessions remain unverified. Do not equate
native UI availability with a verified safe age-filtered policy.

The installed app executable also advertises a separate data directory via
`--config-dir <dir>` or `COPILOT_HOME=<dir>` when another process owns its data.
This is stronger evidence for possible test isolation than before, but is not
proof that credentials, services, keychain entries, notifications and every
filesystem write are isolated. A complete isolated app validation has not run.

Next: inspect native Manage sessions coverage and deletion options without
deleting anything. If it covers the needed CLI/app histories, prefer that
workflow and keep our command as discovery/protection guidance. Otherwise,
establish full test isolation before comparing real app deletion to the native
runtime API. Do not implement private app IPC or database writes merely because
entry-point names and SQL can be found.

Evidence:

- `/Applications/GitHub Copilot.app/Contents/Info.plist`,
  `Contents/MacOS/github` bounded string/SQL inspection, and bundled
  `Resources/copilot-sdk/cliVersion.d.ts` (app SDK identifies a different,
  1.0.102 unstable runtime; CLI 1.0.108 fixture findings do not automatically
  transfer to it).
- Installed CLI 1.0.108 `cli-main.js` `/app` workspace/launch bridge.
- Installed VS Code `Contents/Resources/app/extensions/copilot/package.json`
  and `dist/extension.js`: Copilot home resolution, session metadata paths,
  `clientName: vscode`, global-storage index and delete-session code.
- [GitHub app session management](https://docs.github.com/en/copilot/how-tos/github-copilot-app/agent-sessions#managing-sessions-and-chats).
- [VS Code harness and session lifetimes](https://code.visualstudio.com/docs/agents/run/agent-harnesses).
- [GitHub app links](https://docs.github.com/en/copilot/how-tos/github-copilot-app/open-with-deep-links)
  and [automations](https://docs.github.com/en/copilot/how-tos/github-copilot-app/using-automations).

Documentation/roadmap consistency is checked separately; no new native mutation
test or full repository suite is needed for these research-only edits.

### Installed native manager inspection

10. november 2026: opened Settings → Sessions → Manage sessions in the already
running GitHub app using macOS accessibility. No chats were selected, opened,
archived or deleted, and no preference was changed.

Verified in the installed UI:

- Search and Type, Status, State, Repository, Environment and Pinned filters.
  The Type menu offers Repository session, Chat and Project, not a CLI-only
  category.
- Multi-select checkboxes, Select all sessions and Select archived.
- Sort controls for Updated, Created and Disk usage, plus repository,
  environment, path and branch/PR columns. Existence of Disk usage is verified;
  separate working-file/history byte values were not verified.
- A row menu with Rename, Show in Finder, Open in…, Archive and Delete.
  No action in that menu was executed.
- The table exposed 50 selectable rows and six header/group rows to
  accessibility. This is an exposed-row count, not proof of total coverage:
  pagination, virtualization and app admission may limit it.

Aggregate `data.db` metadata at inspection time had 55 session registrations:
50 `cli_session`, two `agent` and three `project`; 25 registrations were older
than 30 days. Their workspace creator metadata was CLI (48) or autopilot (7).
Thus the app has registrations for older CLI-origin histories, but this does
not prove that all of the much larger CLI inventory is accessible in Manage
sessions. An attempted exact row-ID comparison could not be completed after
the dynamic accessibility tree changed; do not report complete reconciliation.

Settings explicitly describes Show Copilot CLI Session as a **sidebar** policy:
only repositories/folders added to the app, within a selectable history window.
Do not silently extend that documented restriction to the full manager without
testing. No repository was added or history window changed in this inspection.

**Deletion confirmation remains unverified.** The app exposes Delete sessions
without confirmation; its checkbox was observed unchecked, but Delete was not
invoked on a real chat, since settings/races and another deletion path could
make such a "preview" destructive. Settings also warns that automatic session
deletion removes workflow runs and cannot be undone. This warning is not a
verified scope description for a manually selected CLI row. No worktree,
source-directory, schedule, active-session or cloud-history deletion guarantee
was established by looking at the controls.

The native manager is a real available batch-review workflow, not just future
documentation. Prefer it for user review where it covers the relevant history;
do not claim it meets the full older-chat inventory or safe batch-deletion
acceptance yet. Further destructive validation belongs in an isolated app
profile with disposable sessions, not this live UI. The repository changes in
this step are documentation only; roadmap and whitespace checks cover them.

## Cross-agent CLI/app inventory map

10. november 2026: completed the first storage/coverage map for the expanded goal.
The maintained matrix and current omissions are in
[CLI and app coverage](../docs/cleanup.md#cli-and-app-coverage). This is a research
deliverable, not implemented app discovery or validated deletion.

### New evidence and corrections

- Claude app 1.46388.4 implements account/organization-scoped
  `claude-code-sessions` and `local-agent-mode-sessions` under its user-data
  directory. Installed bundled code exposes separate local session,
  `cliSessionId` and remote-control session bindings, import-source types, and
  a Code `scheduled-tasks.json` path. Do not equate any one ID/store with all
  Claude history. At inspection time the Code session-store directory was
  absent on this machine; the local-agent store existed. This is not a
  representative fixture or proof that app history is empty.
- Official Claude docs explicitly exempt desktop/Cowork-written transcripts from
  normal retention, unless a separate desktop ceiling or documented managed/HIPAA
  exception applies. Installed bundled schema agrees that the desktop ceiling
  defaults to zero/no ceiling. The current machine's effective retention was
  not read or changed. The earlier recommendation to check retention remains
  useful, but a universal 30-day assumption is wrong.
- The Claude Code desktop guide warns that archiving can discard or later
  remove worktree changes. Archive is not a harmless reversible proxy for
  history cleanup. Desktop local schedules, cloud schedules and resumable
  session `/loop` schedules also have different lifetimes.
- Anthropic now documents a staged chat/Cowork merge and cloud-backed Cowork.
  Installed legacy local/VM artifacts and the latest cloud documentation describe
  different generations; neither should be silently omitted or conflated.
  The native Recents bulk-delete workflow is officially documented for ordinary
  conversations, but its full Cowork coverage has not been UI-tested.
- The OpenAI desktop app on this machine is named `ChatGPT.app` but retains
  bundle ID `com.openai.codex`. Its installed code resolves `CODEX_HOME` or
  `~/.codex`, initializes its home from app-server, lists native threads and
  calls `thread/delete` (with an app-specific archived/missing-rollout recovery
  path). This corroborates shared Codex thread storage, not coverage of every
  conversation shown by the app.
- Current official OpenAI app documentation distinguishes Work, Codex and
  ordinary ChatGPT histories. The local Codex state database is therefore not
  an all-app/account inventory. Its `source` metadata also includes editor,
  CLI and structured subagent sources; existing report totals include child
  threads and cannot be advertised as independent user-chat counts.

Evidence: official links in the maintained coverage matrix, plus installed
Claude `app.asar` `.vite/build/index.chunk-CMJVFTis.js`,
`index.chunk-B-ezFD8O.js` and bundled retention schema; installed OpenAI
`app.asar` home-resolution/thread-list/thread-delete bridge and app Info.plist;
local directory existence/counts and Codex DB metadata snapshots. No real
transcripts, app session payloads, cookies or credentials were read, and no
provider history APIs were called. Public search was unavailable; direct
official documentation was used. Some documentation URLs redirect to newer
product pages, so installed-build code and current docs are labelled separately.

### Read-only inventory follow-up

The report now merges GitHub app `data.db` registrations with runtime records
only for matching local IDs in the same home. Non-local and unknown locations
stay separate, invalid app dates remain unknown, and app running/archived state
is descriptive. It labels identifiable Codex subagent threads and states
app/cloud coverage gaps in the output. Claude app JSON is not parsed: a
metadata-only projection and its identity bindings have not been verified.
Database snapshots copy whole files and WALs temporarily, although queries
select metadata columns and do not query message tables. No conversation
mutation or cloud access was added.

### Remaining investigation and implementation gates

13. november 2026: with the owner's permission to investigate reading journal
contents in memory, a synthetic-only Python probe detects top-level
`session.schedule_created`, `session.schedule_cancelled` and
`session.schedule_rearmed` events without returning or printing their payloads.
It treats any such event as a historical veto, including cancelled schedules;
it does not claim that a schedule is active. Tests cover prompt text containing
event names, duplicate keys, malformed or oversized records, journal links
and a detected event followed by corruption. Both installed Python versions
passed. The probe did not open real journals or change the command.

The 1.0.110 event schema declares `session.journal_link` pointing at a preceding
numbered archive, and `pending_messages.modified` is ephemeral with an empty
payload. A scan of only the current journal cannot establish complete history or
an empty queue. Even a complete scan with no schedule event is not yet a safe
deletion signal: replay, unknown versions and event generation need native
fixture validation. A production opt-in would also need bounded reads,
descriptor/identity rechecks, archive-chain validation and explicit incomplete
results. Parsing would transiently hold conversation text in process memory;
not logging or intentionally persisting it does not guarantee protection from
OS swap or crash dumps. Existing `--chats` remains metadata-only.

13. november 2026: the owner agreed that old chats are candidates only;
active or unknown schedules remain protected, while verified cancelled or
expired schedules need not themselves veto cleanup. In a separate confined
1.0.110 synthetic replay, `schedule.list` restored a future one-shot and a
recurring cron entry, removed a created-then-cancelled entry, and reflected a
self-paced rearm's new time. A one-shot with a past absolute time was still
listed, including after two seconds; elapsed time alone is not proof of expiry.
Visible queue snapshots were empty, but do not cover every internal item or
prove that work could not execute later. These fixtures used hand-written
events, not a fully exercised native firing lifecycle. Archive/checkpoint
replay, actual firing and queued work, unknown versions, concurrent changes
and complete cancellation semantics remain unverified. Therefore no real
journals were read, no schedule-state classification was added, and neither
an empty scan nor a cancelled event authorises deletion. The host exited
without stop errors; the restrictions were independently checked for this
fixture, not asserted to be full OS isolation.

13. november 2026: a second confined 1.0.110 SDK fixture registered an actual
one-shot with the native RPC and paused queue draining. When it became due,
the native runtime enqueued its synthetic prompt while `schedule.list` still
showed the schedule. In a separate fixture, stopping the schedule after firing
persisted `session.schedule_cancelled` and removed it from the list, but the
already queued prompt remained pending. A paused ordinary queue item and the
scheduled item were no longer visible after host shutdown and resume; the
uncancelled schedule remained listed immediately and three seconds later. These
are observations of this SDK host and lifecycle, not guarantees about queues
in other hosts or versions. A cancellation event alone cannot establish that
previously queued work was completed or discarded safely.

Hand-constructed linked-journal fixtures with a numbered archive also exercised
the native readers. With a copied schedule checkpoint, history and replay both
found the schedule and it was restored; without the checkpoint, history still
found it but replay did not restore it. A missing archive produced explicit
errors from dormant-history and active-history reads. These fixtures do not
establish that a native writer legitimately creates the no-checkpoint case or
cover all rollover generations. The dormant API follows the tested link but
returns full event payloads, and the active filtered API requires a resume.
Neither establishes a safe metadata-only queue check or deletion boundary.
All hosts stopped cleanly; no real chat was read or deleted.

13. november 2026: repeated the scheduled-session boundary with the installed
Copilot 1.0.110 SDK/runtime in a fresh, credential-free synthetic home. A
macOS sandbox denied network, real-user-home reads, Mach service lookup and
writes outside the fixture; separate probes verified the home, network and
write restrictions. An old fixture with a future scheduled prompt appeared
in native age preview. A second host restored its schedule, but native
`checkInUse` returned empty and exact-ID `bulkDelete` deleted it. An
unselected fixture and a source-file sentinel survived. The host exited
without stop errors. This verifies neither full OS isolation nor app/editor
state, real cloud scope, queue handling or other providers.

The current 1.0.110 `sessions.readPersistedEvents` request has pagination but
no event-type or field projection; returned event pages may include resolved
binary assets. `schedule.list` and `queue.pendingItems` remain session-scoped,
and the schedule-created event contains its prompt. No metadata-only dormant
schedule/queue source has been established; do not infer no scheduled work from
missing locks, age or a partial event scan.

A separate Codex 0.167.0 app-server started in the same constrained fixture and
accepted initialization, but `thread/start` failed because managed preferences
could not be synchronized with Mach lookups denied. No Codex thread or deletion
was created; isolation was not weakened. App profile/keychain/service isolation
and Codex/Claude native deletion fixtures remain unverified.

Installed Claude Code app serialization writes `sessionId` and `cliSessionId`
before other fields, but sensitive values precede activity, SSH/cloud,
import/lineage and ownership fields. A guarded synthetic one-byte prefix probe
demonstrated reading those initial identifiers without reading the first
unselected value; missing, reordered or malformed prefixes must fail closed.
It cannot establish date, locality or safe reconciliation, and no real app
record was opened or adapter enabled. Official Claude Desktop on 3P docs also
describe a distinct `Claude-3p` root, while Code shares Claude Code transcripts
with standard Desktop and the terminal:
https://claude.com/docs/third-party/claude-desktop/data-storage.

13. november 2026: traced the installed Claude app's Code serializer and its
import/discovery reader without opening app records. The serializer writes
`sessionId` and `cliSessionId` before `cwd` and potentially private prompt
fields; `createdAt`, `lastActivityAt`, SSH/WSL configuration, import and lineage
fields occur later. The installed app's own discovery path reads and parses
whole session JSON for both Code and Cowork; it is not a metadata-only
projection. It also supports shortened account, organization and Cowork session
directory names, so an eight-character path component is not a unique full ID
or sufficient account binding.

Guarded synthetic tests show equal-length records with identical readable
prefixes can describe local or SSH backends, and an identical prefix can hide
truncation or a conflicting later `cliSessionId`. Both installed Python
versions passed the prefix and boundary fixtures. This does not prove that no
other supported metadata-only source exists, or that a native serializer emits
duplicate keys. It does show why prefix-only IDs cannot validate a whole record,
establish locality or deduplicate it against a CLI transcript. No app adapter
was enabled and no real app session payload was read.

13. november 2026: `--chats --protection` adds a read-only veto preview using
the shared terminal-record parser. It protects all valid initial and observed
IDs, including expired and claimed records; missing or invalid IDs remain
unresolved, not eligible. It does not establish app activity, schedules,
dependencies or deletion safety. An unreadable or malformed record marks the
preview incomplete. No mutation or authenticated account access was added.

Installed Claude local session serialization persists identifiers together
with prompt recents, recap, prompt snapshots and account fields; parsing the
whole JSON would exceed the metadata-only boundary. A safe projection and
account-scoped identity binding remain open. Official Anthropic documentation
now identifies Enterprise compliance list endpoints for local/remote sessions
and metadata-only chat lists, gated by scoped credentials, with documented
coverage exclusions. Consumer data exports include conversation content.
GitHub documents cloud agent sessions as archivable but not deletable. ChatGPT
account export is documented for eligible accounts, but Codex cloud-task
coverage is not established. No account export or API call was made.

1. Define and fixture-test metadata-only adapters for Claude desktop Code and
   local Cowork, including missing directories, multiple accounts/organizations,
   app/CLI/remote aliases, archived state and version-specific schemas. Read
   only whitelisted metadata; no whole-session or transcript fallback.
2. Extend the partial Copilot reconciliation and Codex source classification to
   other app indexes and child/fork units without assuming the creating client
   owns deletion. Verify remote hosts and account-backed histories separately.
3. Identify supported metadata-list/export/native-management options for
   cloud-only histories. No authenticated cloud enumeration is authorised in
   this step; until a supported path is verified, state the coverage gap and
   route to native management rather than scrape caches or private APIs.
4. Combine shared terminal-restoration parsing with provider activity, queues,
   schedules, native dependency
   metadata and app-owned worktree protection. Invalid/unknown state stays
   protected. Preview distinct independent conversations and expanded native
   deletion units separately.
5. Before any apply implementation, fixture-test each native path with actual
   isolated schemas/profiles, exact approved IDs, race/partial-failure cases,
   local-versus-account scope and source/worktree sentinels. Claude purge,
   background `rm`, archive and cloud deletion are different operations.

Cloud access, settings changes, live cleanup, provider UI coverage and native
deletion acceptance remain outstanding.
