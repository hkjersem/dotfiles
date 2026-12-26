# Cleanup and clean copies

[Back to README](../README.md)

`clean-caches`, `clean-docker` build cache and dangling images, `clean-agents` and
`wipe-clean` record completed runs, and runs that found nothing
to clean, for `dotfiles-due`. Dry runs, declined confirmations and failures
do not count; see [dotfiles-due](dotfiles-due.md) for each command's rule.

## Clean and copy projects

`wipe-clean` previews generated directories and cache files with allocated
sizes and an estimated total, then asks before deleting them. Hard links and
shared APFS blocks may overstate reclaimed space. If sizing fails, cleanup
stops without deleting anything. Git metadata and submodule directories are preserved.
Use `--dry-run` to preview without prompting or deleting.
Use `wipe-clean --sort size` to preview largest targets first; the default is
alphabetical path order. After deletion, fast filesystem queries show available
space before and after, without rescanning. This measures only the current
filesystem; concurrent activity and APFS snapshots mean it is not an exact
measurement of space reclaimed by cleanup.
Add `--older-than 7d` to select only targets whose own modification time and
every descendant's modification time are older than that threshold
(`m`, `h`, `d`, `w`, combinable largest first as in `1d12h`). Symlink
destinations are not inspected. Unreadable
metadata aborts cleanup, and selected ages are rechecked after confirmation.
This needs additional metadata scans. Age does not prove a target is unused;
stop builds and other writers first, since the scan and deletion are not atomic.
It cleans the current directory, or the path you give. Without a path it
refuses to run from `/` or the home folder, which would search everything
below; give the path, such as `wipe-clean ~`, to confirm.
The shared artifact list includes Python's `.pytest_cache`, also excluded by
`copy-clean` and `files --clean`.
`copy-clean` copies a project without the same generated artifacts, using
macOS clone-on-write copies where supported. Existing destinations are never
overwritten.

```sh
wipe-clean
wipe-clean --sort size
wipe-clean --older-than 7d --sort size
copy-clean ../project-copy
copy-clean --ignore-git --keep-name ../copies
copy-clean --zip
copy-clean --zip ../project ../project-clean.zip
```

A single copy argument is the destination; the source defaults to the current
directory. `--keep-name` requires an existing destination directory.
ZIP archives always include the source folder name; without a destination,
the archive is created inside the source. `--ignore-git` excludes `.git`
directories; otherwise Git metadata is copied too.

## Inspect agent storage

`clean-agents --inspect` inspects known storage paths for Copilot, Claude Code and Codex,
including nested files. Use `clean-agents --inspect --agent copilot` to select one provider,
or `--verbose` for paths that could not be inspected.
Like `clean-docker --inspect`, this mode never prompts or changes data.
`--dry-run` separately reviews Copilot extracted packages as described below.
Only older Copilot extracted packages support cleanup; conversations do not.

The report separates conversation artifacts, shared databases, installed
packages and caches. It uses file metadata only: no conversation bodies,
database queries or provider commands. Provider home overrides (`COPILOT_HOME`,
`CLAUDE_CONFIG_DIR`, `CODEX_HOME`) are honoured, and Copilot's clean home is
reported in its own section when it exists; symlinks are not followed.
Configuration, installed plugins and source/worktree folders are outside the
scan. Missing known paths are omitted; inaccessible paths have unknown sizes.

These are allocated file bytes, not a complete home inventory or a reclaim
estimate. Claude's `projects/` includes auto memory, archived Codex conversations
still occupy space, and shared databases are not per-session sizes. The report
does not infer inactivity or deletion eligibility. Nothing is deleted.
Claude uploads, legacy image caches and shell snapshots are included when
present; provider temp-directory attachments and scratchpads are not yet inspected.

### Review older chats

```sh
clean-agents --chats --older-than 30d
clean-agents --chats --older-than 30d --protection
clean-agents --chats --agent codex
clean-agents --chats --older-than 30d --agent codex --verbose
clean-agents --chats --older-than 30d --project ~/Developer/my-repo
clean-agents --chats --older-than 30d --context personal
clean-agents --chats --folders
clean-agents --chats --folders --missing-folder
```

`--chats` summarises saved Copilot, Claude and Codex chat metadata, including chats
outside terminal restoration records. It never prompts, invokes providers,
resumes, archives or deletes chats. It does not read messages from transcript
files or query message tables; for an unarchived Codex subagent thread whose
database row names no parent, it reads only the rollout's first, session-metadata
line to find the parent thread. Database snapshots temporarily copy the entire database and WAL,
which can contain non-metadata bytes. `agent-sessions` remains the separate list
of tracked terminal restoration records.

The default is a short provider table: total discovered, dated chats matching
the filter, unknown dates, and matching file-mtime fallbacks. Observed archived,
pinned and named signals, and identified Codex subagent threads with how many
of them cleanup keeps, are counted among matching chats where present; missing
signals do not prove their absence. A bottom summary repeats totals, marks
incomplete inspection and gives the equivalent `--verbose` command.

Without `--older-than`, all dated chats match. With it, dates strictly before
the cutoff qualify; unknown or invalid dates are counted separately and never
classified as old. Durations use `m`, `h`, `d` or `w`, combinable largest
first (`1d12h`).

Add `--verbose` for individual matches in a date/provider/project/title table,
with full session IDs, date sources and observed flags underneath. Unknown dates
get their own section. Long project paths appear in full underneath the row.
Dates use local time. No size/reclaim estimate is made.

`--folders` lists each start folder once instead: its number of matching chats,
newest activity, agents and context (`work` or `personal`, with `missing` for a
folder that no longer exists or was never recorded). Folders are sorted by path,
with unrecorded ones last, and shown in full, ready to pass to `--project` or
`--exclude-project`. A relative path in a chat's metadata is shown as recorded,
marked `(relative)`, since it cannot be matched to a folder. It takes every filter, but not `--verbose`.

`--protection` adds a read-only terminal-record protection preview. It matches
provider and session ID against tracked Copilot and Claude restoration records,
including their initial and observed IDs, claims and expired records. It
identifies live terminal records when process identity matches, without resolving
titles from transcripts. Use `--verbose` to see the IDs and observed reasons.
Malformed or unreadable records and unresolvable identities make the report
incomplete and return a nonzero exit. A record protects only the chat with its
ID in the home it was recorded in; records from before Copilot switched homes
belong to `~/.copilot`. A match is a conservative veto, not proof of ownership.

Chats without an observed record are **unresolved**, not safe to delete. Codex
has no tracked terminal records in `agent-sessions`; desktop sessions, untracked
terminals, queues, schedules, children and worktrees are not cleared by this
preview. It does not change conversations; chat cleanup rechecks records itself.

### Clean up older chats

```sh
clean-agents --dry-run --only copilot-chats --older-than 30d
clean-agents --only copilot-chats --older-than 30d
clean-agents --only copilot-chats --older-than 30d --include-session ID
clean-agents --dry-run --only codex-chats --older-than 30d
clean-agents --only codex-chats --older-than 30d
clean-agents --dry-run --only copilot-chats --older-than 30d --project .
clean-agents --dry-run --only codex-chats --older-than 30d --project ~ --exact
clean-agents --dry-run --only copilot-chats --older-than 30d --exclude-project ~/.dotfiles
clean-agents --dry-run --only copilot-chats --older-than 30d --context personal
clean-agents --dry-run --only copilot-chats --older-than 30d --missing-folder
```

`--project PATH`, repeatable, limits review and cleanup to chats whose recorded
folder is PATH or below it; the path is matched both as given and with symlinks
resolved. `--exact` matches only the given folders, not folders below them, for
example `--project ~ --exact` for chats started in the home folder. Chats
without a recorded folder are left out, and linked worktrees elsewhere (such as
`~/Developer/worktrees`) need their own `--project`. `--exclude-project PATH`,
also repeatable and allowed without `--project`, leaves out chats started in
PATH or below it; `--exact` does not narrow it.

`--context work` or `--context personal` keeps only chats started in a folder
of that context, for every agent and combined with the folder options above. A
folder that still exists is classified the way
[Copilot homes](../README.md#copilot-homes) are chosen: inside a Git repository
by its `dotfiles.context` marker, otherwise by the folder list, with unmarked
and unlisted folders counted as personal. A folder that no longer exists has
lost its marker, so only a folder-list entry decides; without one, like a chat
without a recorded folder, it matches neither context.

`--missing-folder` keeps only chats whose start folder no longer exists or was
never recorded, such as chats from deleted repositories and temporary folders.
It combines with the options above; with `--context work` it selects chats from
deleted work folders the folder list still covers. A renamed or moved folder, or
one on a disk that is not mounted, also counts as missing, so check the preview.
A folder whose status cannot be read, for example because access is denied,
stops the run instead of counting as missing.

`--older-than` is required. The preview lists the selected chats and counts the
kept ones by reason, and how many matching chats are newer than the cutoff;
`--verbose` adds IDs and per-chat reasons. Any incomplete
inspection changes nothing. After confirmation the plan is rebuilt, and nothing
changes if it differs from the preview.

**Copilot** selects CLI-only chats in `~/.copilot/session-state` whose newest
`workspace.yaml` `updated_at` and `events.jsonl` modification are older than the
cutoff. It keeps:

- chats used by another client (`client_name` or `last_client_name` other than
  `github/cli`, or VS Code files in the folder);
- chats registered in the GitHub Copilot app (`data.db`), since native deletion
  does not update the app;
- chats with an `inuse.*` lock or `.hold` file, or a tracked terminal record;
- unknown dates;
- named chats, and chats whose transcript contains a `session.schedule_created`
  event. Pass `--include-session ID` to select these. The transcript is only
  scanned for that event type; nothing else is decoded or shown.

On a work Mac the [clean home](../README.md#copilot-homes)
(`~/.local/share/dotfiles/copilot-clean`) is covered too. Each home is planned
on its own, with its own app registrations and records, and the preview adds a
Home column and per-home counts. An exported `COPILOT_HOME` replaces both, and
personal Macs use only `~/.copilot`. Copilot exports `COPILOT_HOME` into its own
shells, so run cleanup from a terminal to cover both homes. An
`--include-session` ID found in both homes stops the run; set `COPILOT_HOME` to
the home you mean. Before the second home is cleaned up, its chats are checked
again, and that home is left alone if they changed.

Deletion goes through Copilot's own session runtime (the newest installed
package, run with Node), once per home with `COPILOT_HOME` set to it:
`checkInUse`, then `bulkDelete` by exact ID. First, the selected folders are
copied (APFS clones) into `~/.Trash/clean-agents copilot <time>`, or
`clean-agents copilot-clean <time>` for the clean home. Each ID is then checked,
and a chat Copilot did not delete is reported. Its copy is removed only when Copilot
reported it in use and so left it untouched; otherwise the copy stays, since a
failed deletion may have removed part of the folder. To restore a chat, move its
folder back to `session-state` in the home it came from; the command prints the
path. It then appears in `copilot --resume` again. Copilot's search index
(`session-store.db`) is not rebuilt, so a restored chat does not show up when
searching across past sessions. The helper supports both the older
Copilot SDK and the one from 1.0.114, which renamed the runtime connection.

Deleting a chat also cancels any scheduled or queued work it held. That risk is
accepted for old, inactive chats; schedule events still need `--include-session`.

**Codex** archives, rather than deletes, older unarchived threads through its app
server (`codex app-server`, from the ChatGPT app or `PATH`). Pinned threads and
unknown dates are kept. Subagent threads, such as Codex's guardian approval
reviewers, are archived only when their parent thread is archived or no longer
in the database; those whose parent is active, not recorded or unreadable are
kept. `--chats --verbose` notes this for each unarchived subagent, and
`--chats --folders` adds a Subagents column with how many cleanup keeps. Threads the app server reports as loaded,
threads with queued messages, and threads whose queue cannot be read are skipped.
The app server only sees threads it loaded itself, not ones open in the desktop
app, so archiving relies on the age cutoff and stays reversible from Codex's
archived chats. If the app server stops answering partway, the run stops and
reports how many threads were archived; the thread in flight may or may not be.

**Claude Code** deletes its own transcripts after `cleanupPeriodDays` (default 30)
when a session starts; desktop sessions are kept unless
`desktopSessionCleanupPeriodDays` is set. `--chats` reports the setting from
`~/.claude/settings.json`; change it there rather than through `clean-agents`.

Copilot's storage is not split cleanly by interface: CLI sessions can also be
used by the standalone **GitHub Copilot app** and VS Code's Copilot CLI
integration. The GitHub app maintains additional state in `data.db`; VS Code
maintains its own metadata too. This does not include every kind of VS Code chat
or the separate Microsoft Copilot app.

For native batch management, GitHub documents **Settings → Sessions → Manage
sessions** in the GitHub Copilot app, with multi-select archive/delete and
separate working-file/history sizes. The installed UI was inspected: search,
filters, selection controls, date/disk sorting and row Archive/Delete actions
are present. Complete CLI-history coverage, deletion confirmation scope and
open/scheduled-work protections remain unverified. The app can skip deletion
confirmation depending on its settings; do not invoke Delete merely to preview
its effects. This is not equivalent to our age-filtered report.
See [GitHub's session-management guide](https://docs.github.com/en/copilot/how-tos/github-copilot-app/agent-sessions#managing-sessions-and-chats).

Copilot merges `session-store.db` metadata with per-session `workspace.yaml`
and local GitHub app `data.db` registrations by exact session ID in the same
home, using the latest available `updated_at`. App entries with a non-local or
unknown execution location, or cloud/remote ownership markers, remain separate,
even when IDs match. Project sessions are included and labelled; totals need
not equal independent conversations. An invalid app date makes a merged entry's
activity unknown. App running and archive markers
are observations, not proof of current state. Codex reads the newest numbered
`state_*.sqlite` database's thread metadata, including archived and pinned
threads; identifiable subagent sources are labelled with their parent's
status (active, archived, missing, not recorded or unreadable), and millisecond
`updated_at` takes precedence when available. Missing or unknown source values
do not establish that a thread is an independent user chat. Databases
and their WALs are copied to disposable local snapshots before read-only queries,
so SQLite cannot create sidecars in provider storage. A changing snapshot or
unsupported schema produces an explicit incomplete report and nonzero exit.

Claude uses `projects/*/sessions-index.json` when present. Unindexed top-level
transcripts are listed using **file modification time as a labelled fallback**,
not inferred conversation activity. Their title and real project path remain
unavailable; the encoded storage directory is shown without guessing how to
decode it. Nested subagent transcripts are not inventoried. Missing titles or
projects are explicit rather than filled from message text.

Provider home overrides are honoured. Symlinks and cloud-only metadata are not
followed/materialised. Inaccessible or malformed metadata is reported, not
silently treated as an empty provider. Named/pinned, archived and Copilot marker
signals are descriptive only. No claim is made that an entry is inactive:
loaded, queued and scheduled work is not authoritatively detected, and age is
never deletion eligibility.

`--chats` cannot be combined with storage inspection, package preview or removal
flags. It does not expand the dotfiles skill's supported command subset.

### CLI and app coverage

The goal is to cover CLI and app history for all three agents. The current
command is **a local metadata inventory, not a complete account inventory**.
An app can show local, remote and cloud conversations in the same list.

| Surface | Storage and current report coverage |
|---|---|
| Copilot CLI, GitHub app, VS Code Copilot CLI integration | Runtime history and GitHub app `data.db` session registrations in the configured home are inventoried. Local registrations are reconciled by ID; non-local or unknown locations remain separate. This does not inventory all app lifecycle data, other editor stores or cloud-only history. |
| Codex CLI and app/editor clients using the same local home | The configured Codex home's thread database is inventoried, including archived threads. Identifiable subagent threads are labelled; client origin is not an exclusive ownership label. Totals are not counts of independent user chats. Remote homes and cloud-only histories are not enumerated. |
| Ordinary ChatGPT chats / Work history in the OpenAI app | Not established by scanning Codex's local thread database. The installed app may present these alongside Codex features; an app name does not prove shared history. |
| Claude Code CLI | The configured Claude Code home's project metadata/transcript file dates are inventoried. This does not inventory every Claude desktop session. |
| Claude desktop Code | The installed app implements a separate account/organization-scoped `claude-code-sessions` store, CLI-session bindings and remote-control identities. That app store is not currently scanned; shared transcripts must not be double-counted when support is added. |
| Claude local/legacy Cowork | The installed app has an account/organization-scoped `local-agent-mode-sessions` store and local/VM artifacts. These are not inventoried. Their existence does not establish a complete or current cloud history. |
| Claude ordinary chats and newer cloud Cowork | Account-backed history is outside the local report. Anthropic documents a staged rollout merging chat and Cowork, so coverage must account for both legacy local storage and cloud-backed conversations. |

Claude Code's documented default retention is 30 days, but transcripts started
or most recently continued in desktop/Cowork are normally exempt.
`desktopSessionCleanupPeriodDays` supplies a separate ceiling (default `0`:
no ceiling), with managed/HIPAA exceptions. These are documented defaults,
not a determination of this machine's effective policy. Project purge is not
an age-filtered alternative: it also deletes project memory/configuration.

For ordinary Claude conversations, Anthropic documents **Recents → View all →
select conversations → Delete Selected**. This is native account-history batch
management, not local cache removal. It has not been UI-tested here, nor has
its coverage of every Cowork rollout been established.

Future discovery should identify a conversation by provider, storage host/home
and native ID, then record explicit app/CLI/cloud aliases where available.
Never deduplicate by title or project alone, equate a migrated/imported copy
with its source, or infer a cloud deletion from removal of local files.
Open/restorable sessions, queues, schedules, child/fork references and app-owned
worktrees need independent protection. `--protection` cross-checks
`agent-sessions` terminal records only; it is not an authoritative activity check.

The installed Claude local session serializer includes fields such as prompt
recents, summaries and account information alongside session IDs. No safe
metadata-only projection has been verified, so those app records are not opened.
A synthetic experiment can read the initial Code-session ID fields without
reading later values, but cannot establish activity, remote/imported identity or
safe deduplication: those fields occur later in the record. It is not used by
the report. Identical prefixes can also hide malformed or conflicting later
fields; shortened app directory names are not unique account or session IDs.
The installed app's own discovery code parses whole session records, not a
metadata-only projection. Third-party Claude Desktop has a separate `Claude-3p` data root;
its Code transcripts may still share the normal Claude Code store.
Anthropic documents a [Compliance API for Enterprise](https://platform.claude.com/docs/en/manage-claude/compliance-sessions)
with local and remote session listing, and a separate
[metadata-only chat list](https://platform.claude.com/docs/en/manage-claude/compliance-content-data).
It requires a scoped compliance key and has coverage exclusions, including
Claude Code cloud sessions; no authenticated enumeration has been performed.
Individuals can request a [Claude data export](https://support.claude.com/en/articles/9450526-export-your-claude-data),
which includes conversation content, not just metadata. GitHub documents that
[cloud agent sessions can be archived but not deleted](https://docs.github.com/en/copilot/how-tos/copilot-on-github/use-copilot-agents/manage-and-track-agents#archive-sessions).
ChatGPT offers an [account export](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data)
for eligible accounts; its coverage of Codex cloud tasks has not been established.

Sources: [Claude application data and retention](https://code.claude.com/docs/en/claude-directory.md#application-data),
[Claude desktop sessions](https://code.claude.com/docs/en/desktop.md#manage-sessions),
[Claude chat/Cowork rollout](https://support.claude.com/en/articles/16761823),
[Claude bulk conversation deletion](https://privacy.claude.com/en/articles/11117329-how-can-i-delete-or-rename-a-conversation),
[Codex app-server](https://learn.chatgpt.com/docs/app-server)
and [OpenAI app history distinctions](https://learn.chatgpt.com/docs/projects).

### Clean older Copilot packages

```sh
clean-agents --dry-run
clean-agents --dry-run --only copilot-packages --keep-version 1.0.104
clean-agents --only copilot-packages
```

The preview identifies older recognised packages for offline cleanup.
It reads package manifests and metadata, not conversation bodies or configuration,
and does not invoke Copilot, prompt, install, rename or delete anything.
`--inspect` remains metadata-only and cannot be combined with package-plan flags.
The package proposal supports only Copilot; Claude, Codex, plugins, marketplace
checkouts, SDK caches and Homebrew/app-owned runtimes remain outside it.

The plan searches the roots used by the inspected macOS loader:
`$COPILOT_PKG_CACHE_HOME/pkg`, `$COPILOT_CACHE_HOME/pkg`,
`~/Library/Caches/copilot/pkg`, `${XDG_CACHE_HOME:-~/.cache}/copilot/pkg`,
`$COPILOT_HOME/pkg` and `~/.copilot/pkg`, deduplicating identical paths.
Only `universal` and `darwin-arm64` stable-version directories with matching
`@github/copilot` manifests and an `index.js` entry point are recognised.
Symlinks, cloud-only files, unknown layouts, staging entries and packages that
change during inspection are reported as unknown, with an unsuccessful exit
status. The loader's `pkg/tmp` extraction workspace is not inspected.
Allocated bytes are not guaranteed reclaimed space.

The retention policy keeps the newest two stable versions
in each root/architecture, every repeated `--keep-version VERSION`, stable
`COPILOT_CLI_VERSION` overrides, and packages named by the current distribution
override. Packages with `.hold` or `inuse.*` entries are conservatively retained;
even stale-looking markers do not prove inactivity. Supply explicit protections
for versions selected elsewhere with `copilot --prefer-version`; the plan does
not read other shells or launcher configuration. The inspected launcher falls
back to its bundled version when a preferred cached version is absent.

The architecture's `.session-operation-locks` directory is preserved. Only
empty, regular `<stable-version>.lock` files are recognised there; unexpected
entries block cleanup. Those files persist after unlocking, so their presence
alone does not pin a package. The open-file check covers the lock directory
as well as installed packages.

`clean-agents --only copilot-packages` previews targets, checks processes and
open files, and asks for single-key `[y/N]` confirmation. Close all Copilot
sessions, background hosts and updates first. **Do not launch Copilot or start
an update until the command finishes.** An agent running in Copilot cannot
clean its own package installation.

The command refuses detected Copilot processes, open package files, failed
activity checks and incomplete inventory, and names each blocking process.
A Copilot process is the `copilot` CLI, or a `copilot-*` program running from
a package root; runtimes that other apps ship elsewhere, such as the Copilot
app's `copilot-sdk` cache or VS Code's bundled runtime, block only if they have
package files open. It rechecks activity, the inventory and exact file
identities after confirmation, then activity again before each package
removal. Deletion is anchored to opened directories and never follows
cached links; a detected change fails explicitly. Earlier removals can remain
if a later package fails.

This is an offline-use contract, not a provider lock: process/open-file checks
cannot prevent a new launch or updater between checking and removal. Custom
launchers and pins in other shells must be protected explicitly. Do not use
this command where you cannot keep other Copilot users and updates stopped.
No live package deletion has been used for validation; removal tests use fixtures.

## Clean Docker storage

`clean-docker --inspect` shows Docker storage and inspection guidance.
`--dry-run` shows only the cleanup plan, for `build-cache,dangling-images` by
default or those selected with `--only`. Neither mode prompts or deletes.
A normal run requires explicit `--only` selection, asks with the single-key
`[y/N]` prompt, then reports what happened without displaying a plan.
Volumes are never deleted; it never runs `system prune` or VM disk compaction.
`dangling-images` retains tagged images. Explicitly select
`unused-images` to also remove tagged images not referenced by any running or
stopped container (`docker image prune --all`). Its preview lists candidate
image tags or IDs, and confirmation warns that later runs may need pulling
or rebuilding. Do not select both image cleaners: `unused-images` includes
`dangling-images`. Broader image cleanup is never selected by default.

Opt-in `stopped-containers` removes created, exited or dead containers, never
running, paused or restarting ones. Its preview lists names, writable-layer
sizes and creation ages; unavailable sizes show `Unknown`. Confirmation warns
that writable container data will be lost. Before removal, it rechecks the
original IDs and keeps containers that are no longer eligible. It uses
`docker container rm` without `--force` or `--volumes`, so a container that
starts after the recheck causes a visible failure rather than a forced removal. Newly
stopped containers are not added after confirmation. Containers are never
selected by default; volumes remain available for manual inspection and removal.

```sh
clean-docker --inspect
clean-docker --dry-run
clean-docker --only build-cache --older-than 30d
clean-docker --only build-cache,dangling-images --older-than 7d --dry-run
clean-docker --only unused-images --dry-run
clean-docker --only unused-images --older-than 30d
clean-docker --only stopped-containers --older-than 30d --dry-run
clean-docker --context colima --builder colima --only build-cache
```

`--older-than` uses `m`, `h`, `d` or `w`, combinable largest first (`1d12h`):
build-cache age means last use, while
image and container age mean creation, not last use or when a container stopped.
Containerd-backed image stores use local image-record creation, so a recently
pulled old image may be retained. Without the flag, all eligible data in the
selected categories is considered.
Build-cache previews exclude shared, internal and frontend records. With an age
filter, cache counts are upper bounds **before age filtering**: Buildx exposes
only rounded last-use ages. Unused-image previews exclude images referenced by
existing containers. With an age filter, image counts are upper bounds based on
image build creation, not containerd's local timestamp. Docker applies the
native age and eligibility checks during pruning. Cache cleanup can slow later
builds. When combining image and container cleanup, image candidates are
assessed before container removal, so a later image-cleanup run may find more.

The default builder is the context's own builder, **not** whichever builder
Buildx has selected. `--builder` selects another explicitly; the context and
builder targets are pinned and rechecked after confirmation. A stopped builder
is reported, not started. If `DOCKER_HOST` is set, choose a named `--context`
explicitly. Storage totals describe the context's daemon; a different builder
can have separate storage. Docker's reclaimable totals are not the filtered
cleanup estimate or guaranteed space returned to macOS from Colima/Docker's VM.
The command is also listed under `dotfiles-help cleanup`.

In `--inspect`, storage totals are labelled "potentially reclaimable by Docker",
not promised savings from this command. Separate candidate counts show
`dangling-images`, `unused-images` (including dangling images), stopped containers
and private unused build-cache records for the chosen builder. Volumes remain
manual-only. Nonzero counts include context-pinned preview commands.
Counts are not byte estimates: images can share layers, and Docker rechecks
eligibility when pruning. An “Inspect further” section prints read-only commands
for the same context and builder, with volume-reference checks and manual
removal guidance when containers or volumes exist. Manual removals have no
confirmation prompt and can destroy needed data; `--help` stays focused on flags and examples. `--inspect` cannot be
combined with `--dry-run`, `--only` or `--older-than`; `--context` and `--builder`
work in all modes.

Docker's totals do not measure host disk allocation or recoverable macOS space:
VM disks can also contain operating-system data and free guest space that has
not been returned to the host. A smaller Docker total therefore does not imply
a smaller Colima `diffdisk`. Never delete VM disk files as though they were caches.
Reclamation requires a separate check of the provider and installed version;
this command does not perform it.

`docker system prune` also removes unused networks and stopped containers without
requiring a separate cleaner selection. It does not remove volumes by default,
but stopped containers can hold unsaved changes. It is not a substitute for
returning free VM blocks to macOS and is never run by `clean-docker`.

## Clean global caches

`clean-caches` previews supported global developer caches. It runs from HOME
regardless of your current folder; use `wipe-clean` for project-local output.
Go cleanup prefers Go on PATH, otherwise discovers already-installed mise Go
versions from HOME (active first, otherwise newest stable). The executable is
pinned through the cache-path recheck and cleanup. Discovery is offline, and Go
toolchain auto-downloads are disabled; nothing is installed or updated.
When Go is unavailable on PATH and in mise, existing conventional Go cache paths are reported as
unverified defaults with cleanup blocked (exit status 1). No configuration is
inferred, Go is not installed, and these paths are never deleted as a fallback.
An absent default path is reported as no cache directory, not a failed check;
this does not rule out caches at custom locations.
Cleaning requires explicit `--only` selection and single-key `[y/N]`
confirmation. `--dry-run` previews without prompting or cleaning.
`--deep` permits expensive cleaners but does not select them.
Temporary scan progress clears before the cache/size/folder table is printed;
paths beneath HOME use `~/`. Sizes show cache usage, not guaranteed savings.
Add `--sort size` to list largest caches first, with missing caches last.

```sh
clean-caches --dry-run
clean-caches --only uv,pip
clean-caches --only go-modules,playwright --deep
```

Native cleaners: npm (`cache clean --force`), pnpm (`store prune`),
Homebrew (`cleanup`), Bun (`pm cache rm`), Yarn (`cache clean`),
pip3 (`cache purge`), uv (`cache clean`), Go (`clean -cache` or
`clean -modcache`). Locations are queried from the installed tool before
preview and again after confirmation; Yarn uses its version-specific query.
These queries run tools and may invoke a tool-manager shim. Missing tools,
invalid locations and incomplete size scans are errors; failed preflight
checks prevent all cleaning. Failed cleaners are reported and make the
command exit nonzero, while remaining selected cleaners are still attempted.

npm and Yarn discovery checks PATH, every fnm Node installation, and existing
Corepack packages without invoking Corepack download shims. fnm's npm is run
with its matching Node; duplicate cache locations are cleaned only once.
Yarn Classic queries `cache dir`. Modern Yarn is forced into global-cache
mode for both `config get cacheFolder` and `cache clean`; project-local
`.yarn/cache` folders and installed global packages are not selected.
Invalid queries or cache paths enclosing installed tools block cleanup.

Bun discovery checks PATH, `BUN_INSTALL/bin/bun` (default `~/.bun/bin/bun`),
every fnm Node installation, and already-installed mise Bun (active first,
otherwise newest stable). Executables are resolved and duplicate queried
cache paths are cleaned once. No Bun installation or update is performed.
All-cache previews omit unavailable cleaners without known cache folders and
measure their existing known cache locations under `Report-only storage`,
with no duplicate `Skipped cleaners` entry.
That section also shows Corepack tools, Cargo storage and mise downloads when
present, explaining why they are not cleanup targets. These rows are never
included in cleanup or confirmation. Explicitly selecting an unavailable
cleaner remains an error. General explanations appear under `Notes`.
When orphan cleanup is supported, the report-only row gives its explicit
`--orphaned --dry-run` command. This is a separate content-verification step,
not a claim that the whole reported folder is eligible for deletion.

For missing Bun, npm, pip or Go, explicit orphan cleanup is available:

```sh
clean-caches --only bun --orphaned --dry-run
clean-caches --only bun --orphaned
```

`--orphaned` requires an explicit allowlisted `--only` selection and refuses
when the tool is discovered; use native cleanup without the flag instead.
Only conventional HOME locations are considered, not inferred custom paths.
It removes recognised Bun package/manifest entries, npm's `_cacache`, pip's
`http`, `http-v2` and `wheels`, or Go's hash-sharded build artifacts and
`log.txt`. Cache roots, unknown entries, npm logs/npx environments, pip
self-check data and Go fuzz inputs are preserved. Bun package manifests and
version aliases must match its cache layout; unsupported layouts stay.

The preview shows only selected artifact bytes and lists preserved entries.
After confirmation, every plan and tool check is repeated before deletion.
Descriptor-anchored removal never follows cached symlinks; symlink roots or
ancestors are rejected. Close all cache users first: missing executables do
not prove inactivity, and changes can still cause partial cleanup errors.
Downloads may be needed again and offline-only artifacts may be lost.
uv, pnpm stores, Corepack tools, Cargo sources, Go modules and mise storage
are not eligible for orphan cleanup. Fuzz-cache deletion is not included.

For pnpm, the preview includes the configured store and sibling store
generations (for example `v10` and `v11`), plus the separate metadata/execution
cache folder, counted once. A store format is not a CLI major: pnpm 11 and 12
can share `v11`. The current pnpm is preferred; other generations use the
newest already-installed compatible Corepack pnpm per major, discovered under
`COREPACK_HOME` (default `$XDG_CACHE_HOME/node/corepack`, or
`~/.cache/node/corepack` when unset). Executables and versions
are pinned and paths rechecked before native pruning. Missing compatible
versions, invalid packages, symlinks and overlapping store/cache paths block
cleanup; no versions are downloaded or installed.

Native pnpm pruning removes eligible store contents, cached registry metadata
and expired dlx/pnx entries, not the entire cache folder. Unexpired execution
caches and installed package-manager/Node versions are not blanket-deleted.
Corepack downloads and package-manager version switching are disabled for
cleaner subprocesses. Custom project stores outside the configured store root
are not discovered.

`files caches` stays tool-free by default. `files caches --include-configured` also
queries discovered tools from HOME using the same discovery as the cleaners,
merges identical locations with source labels, and reports unavailable tools
and failed queries. Known defaults are retained so orphaned caches remain
visible. Nested rows can overlap; there is no reclaimable-space total.
Failed queries make the command exit nonzero. Tool queries may refresh their
own metadata; they never invoke a cleanup command or install a tool.

`clean-caches --only mise` uses native `mise cache prune`, respecting
`cache_prune_age` and environment-cache TTL. It previews the metadata cache,
environment cache and any external task-cache root. Installed tools, config
and general state are protected from overlapping cache roots. Discovery
disables opportunistic mise age pruning; the actual cleanup honours your
normal retention settings. Installer downloads under `MISE_DATA_DIR/downloads`
are reported separately; they and installed runtimes are not removed wholesale.

Corepack's `v1` directory is reported as **installed package-manager versions**:
`corepack cache clean` removes those packages, so it is deliberately not a
cleaner. Cargo registry/Git locations honour `CARGO_HOME` and remain report-only.
They may contain edited source and dependencies needed offline. Stable Cargo
has automatic retention (since Rust 1.88); manual global garbage collection
currently requires nightly `cargo clean gc -Zgc`, so no nightly toolchain or
third-party cleaner is installed or invoked here.

Xcode's default `~/Library/Developer/Xcode/DerivedData` is removed directly;
custom DerivedData locations are not discovered. Deep cleaners also allow
direct deletion of Gradle's `caches` under `GRADLE_USER_HOME` (default
`~/.gradle`) and Playwright's global browser directory
(`PLAYWRIGHT_BROWSERS_PATH`, or `~/Library/Caches/ms-playwright`).
Project-local Playwright mode (`0`) and relative paths are refused, as is a
Playwright folder holding entries besides `<browser>-<revision>` names and
Playwright bookkeeping (`.links`, `__dirlock`, `.DS_Store`).
Symlink cache paths and ancestors, home/root and ancestors of home,
and non-directory targets are refused.

Cleared downloads need downloading again; build caches need rebuilding.
Close builds and cache users first. Preview sizes are allocated bytes, not a
promise of reclaimed space: native cleaners may preserve cache contents or,
as with Homebrew, clean old installations outside the displayed cache.
Observed free-space changes are measured on each cache's filesystem and
can include concurrent activity and APFS effects.

`dotfiles-update` keeps its existing npm verification, `_npx` removal, pnpm
pruning and Homebrew cleanup; no aggressive cleaners were added there.
Docker, agent sessions, temporary directories and Cargo storage are excluded.
