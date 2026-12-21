---
title: Repository status across folders
status: planned
summary: A read-only repos-status reporting local-only and out-of-step work across all local repositories, then retiring and restoring chosen repositories from it.
kind: feature
---

# Repository status across folders

[Roadmap](../ROADMAP.md)

## Outcome

The owner runs `repos-status` at any time and sees, across every local
repository, what exists only on this machine or is out of step with its
remote. Only repositories that need attention are listed. The later
[machine migration](machine-migration.md) reuses it as its left-behind report.

A second step builds on the same checks: the owner retires a repository they
are done with, keeping only what exists nowhere else, and can restore it later.

## Context

- `scripts/audit-repo.sh` triages one repository deeply (Git activity,
  workspaces, tests, package managers) and already computes dirty state.
- `scripts/lib/stale-branches.sh` classifies branches and worktrees for
  `prune-branches`, including unpushed and detached-HEAD checks; reuse it so
  "unpushed" means the same in both commands.
- `scripts/audit-workspaces.py` discovers registered worktrees.
- Command conventions: `AGENTS.md` (scripts with `--help`, shared output
  libraries, `scripts/lib/command_help.py`, completions).

## Scope

Per repository, report:

- uncommitted and untracked changes
- stashes, with count and age
- branches ahead of upstream, and branches never pushed
- branches behind upstream
- no remote at all
- detached HEADs and dirty linked worktrees, attributed to the main repository
- unfinished merge, rebase, cherry-pick or bisect
- with `--fetch` only: tags not on any remote (`git ls-remote --tags`; Git
  keeps no local record of remote tags)
- files marked assume-unchanged or skip-worktree
- with `--local-files`: ignored local files such as `.env` that a fresh clone
  lacks, by name and count only, never content

Behaviour:

- Read-only. Without `--fetch`, the first line says ahead/behind is as of the
  last fetch, and repositories fetched more than a day ago show their fetch
  age. `--fetch` fetches first and lists failures (offline, deleted remote,
  authentication) instead of hiding them.
- Scan roots: the outermost entries in `~/.config/dotfiles/folder-contexts` (from
  [agent context isolation](archive/agent-context-isolation.md)). If it is missing,
  `~/Developer` when it exists, stated in the output; otherwise explain how
  to configure. `repos-status <dir>` overrides. Folders listed as `repo:<path>`
  in `~/.config/dotfiles/audit-ignore` are skipped.
- Linked worktrees are reported under their main repository, not as separate
  repositories. Nested repositories are found; directories such as
  `node_modules` are not descended.
- Not in scope: submodule and Git LFS details.

Shared discovery for `roadmaps` (`scripts/roadmaps.py`):

- The overview and `--check` find marker roadmaps in repositories under the
  `personal` entries of `folder-contexts` only; work locations are never scanned for
  roadmaps. Same fallback as above when `folder-contexts` is missing.
- `--sync` is unchanged: explicit paths only.
- Retire `~/.config/dotfiles/roadmap-paths`: on first run with `folder-contexts`,
  report entries not covered by a personal entry so the owner can add them,
  then stop reading the file. Update `AGENTS.md`, README/docs, help and the
  settings backup registry accordingly.

## Later: retire and restore

Builds on the report; implement only after `repos-status` is accepted.
It fills a gap `prune-branches` leaves on purpose: that command never
removes whole repositories or worktrees with local changes.

First, move `copy-clean` to Python: a shared library (for example
`scripts/lib/clean_copy.py`) owns destination resolution, the copy that skips
targets in `scripts/lib/clean-targets.txt` (read through
`filesystem.clean_targets()`), and ZIP creation (`ditto -c -k
--keepParent`). `copy-clean` keeps its interface, and
`scripts/tests/test_clean_tools.py` passes unchanged as the safety net. Update
the structure table in `docs/structure.md` and the help registry accordingly. Retire then
uses the same library, so the two cannot drift apart.

`repos-retire <repo> [destination]` (name open):

1. Shows the `repos-status` findings for the chosen repository or linked
   worktree: what exists only on this machine.
2. Nothing local-only: deletes the folder after a single-key `[y/N]`
   confirmation.
3. Otherwise archives only the local-only parts: a `git bundle` with branches
   never pushed or ahead of their remote, unpushed tags (checked against the
   remote at retire time) and stashes (saved as temporary refs, since a bundle
   cannot carry the stash list); staged, unstaged and untracked changes saved
   as temporary commits in the bundle, so binary files survive and staged and
   unstaged stay apart; ignored local files such as `.env`, skipping
   regenerable targets from `scripts/lib/clean-targets.txt`. A repository
   without a remote is bundled in full. The archive records the remote URL,
   branch upstreams and the original path. Temporary refs are removed again
   if the retire is cancelled or fails.
4. Test-restores the archive into a temporary folder and compares ref and
   stash commit hashes and checksums of restored files with the original;
   deletes only when they match and the owner confirms. `--dry-run` shows the
   plan and archive size.

`repos-restore <archive> [folder]` (name open):

1. Clones from the recorded remote, or from the bundle when there was none.
2. Fetches local-only branches and tags from the bundle and restores their
   upstreams, then the stashes.
3. Re-applies uncommitted and untracked changes and copies back ignored files.
4. Refuses a non-empty target folder; ends with `repos-status` for the
   restored repository.

Pushed work is not archived, so restoring it depends on the remote: a branch
deleted or force-pushed there after retiring is lost. The retire preview says
so, and `--all-branches` bundles every branch except the default one.

A main repository retires only together with its linked worktrees; a linked
worktree can be retired on its own.

The archive is one ZIP holding the bundle, saved files and recorded details,
with `copy-clean --zip` destination rules: an existing folder receives
`<repo-name>-<date>.zip`, a `.zip` path is used as given, an existing file is
never overwritten and the parent folder must exist. Without a destination it
goes in the repository's parent folder, since the source is deleted. Archives
are unencrypted; the preview names the destination and warns before
confirming when it syncs to iCloud (Desktop, Documents, iCloud Drive), since
archives may hold `.env` secrets.

Constraints: never retire a repository or worktree with an active agent or
editor session or an unfinished merge or rebase; never force-remove. Reuse `scripts/lib/stale-branches.sh` so local-only means the
same as in `prune-branches`.

## Decisions

- 2026-11-09: Name `repos-status`; separate from `audit-repo`. (agreed)
- 2026-11-09: No fetch by default, with a staleness warning. (agreed)
- 2026-11-09: `.env`-style files behind `--local-files`; on by default in
  migration. (agreed)
- 2026-11-09: Scan roots from the shared `folder-contexts` file. (agreed)
- 2026-11-09: `roadmaps` scans only `personal` entries and `roadmap-paths` is
  retired. (agreed)
- 2026-11-18: Workspace retirement merged here as a later retire and restore
  step that archives only local-only work. (agreed)
- 2026-11-18: Unpushed tags only with `--fetch`; uncommitted work archived as
  temporary commits; test restore compares hashes and checksums; pushed work
  depends on the remote unless `--all-branches`; main repositories retire with
  their worktrees; archives unencrypted in a local folder, not iCloud. (agreed)
- 2026-12-01: Archives are ZIPs following `copy-clean --zip` destination rules,
  defaulting to the repository's parent folder with a dated name, with an
  iCloud warning. `copy-clean` moves to a shared Python library first, and
  retire reuses it. (agreed)

## Acceptance

- [ ] Isolated fixture repositories cover each reported state, and a clean,
  pushed repository is not listed.
- [ ] Without `--fetch`, nothing touches the network and the staleness line
  appears; with `--fetch`, failures are listed per repository.
- [ ] `--local-files` lists names only; without it, ignored files are not read.
- [ ] Linked worktrees are attributed to their main repository; `repo:` ignore
  entries and the missing-config fallback behave as specified.
- [ ] `roadmaps` overview and `--check` find marker roadmaps under personal
  entries only, never under work entries; `--sync` still requires paths;
  uncovered `roadmap-paths` entries are reported once.
- [ ] `--help`, `dotfiles-help`, completions and docs cover the command;
  relevant suites and ShellCheck pass.

Retire and restore (later step):

- [ ] `copy-clean` runs on the shared Python library with
  `scripts/tests/test_clean_tools.py` unchanged and passing.
- [ ] Retire's destination handling matches `copy-clean --zip` (folder,
  explicit `.zip`, existing file refused, missing parent) and defaults to the
  parent folder with a dated name; an iCloud destination warns before confirm.

- [ ] In isolated fixtures, retiring then restoring reproduces each
  local-only state: unpushed and never-pushed branches, tags, stashes,
  staged, unstaged, untracked (including binary) and ignored files, and a
  repository without a remote; hashes and checksums match the original.
- [ ] A clean, pushed repository is deleted without an archive; a failed test
  restore, cancellation or active session deletes nothing and leaves no
  temporary refs; retiring a main repository with linked worktrees includes
  them or refuses.
