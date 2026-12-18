# dotfiles-due

`dotfiles-due` answers "what should I run here?". Inside a repository it lists
the maintenance commands due for this Mac and for that repository, plus the due
routines in the repository's roadmap. Elsewhere, such as in `~/Developer`, it
lists this Mac's items and the tracked repositories below the current folder
that have items due.

```sh
dotfiles-due                    # due items here
dotfiles-due --all              # every item, with last run and next due dates
dotfiles-due --json             # the same report for agents
dotfiles-due --agenda           # due items, then the roadmaps overview and Minne's agenda
dotfiles-due --add .            # start tracking this repository
dotfiles-due --forget ~/old     # stop tracking a repository and remove its records
dotfiles-due --move ~/old .     # keep a moved repository's history
dotfiles-due --done doc-sync    # mark a skill run here by hand
```

## Items and intervals

The intervals are set in the command registry, `scripts/lib/command_help.py`.

| Item | Scope | Every | A run counts when |
|---|---|---|---|
| `dotfiles-update` | Mac | 7 days | Every step succeeded, without `--skip-os-updates` |
| `clean-caches` | Mac | 30 days | A confirmed `--only` run had no failed cleaner, or there was nothing to clean |
| `clean-docker build-cache` | Mac | 30 days | Build cache was cleaned or none was eligible, with the default context and builder and without `--older-than` |
| `clean-docker dangling-images` | Mac | 30 days | Dangling images were cleaned or none were eligible, with the default context and without `--older-than` |
| `clean-agents copilot-packages` | Mac | 30 days | Older packages were removed after confirmation, or there were none, also when `--keep-version` kept an older one |
| `clean-agents copilot-chats`, `codex-chats` | Mac | 30 days | Confirmed cleanup succeeded or nothing was selected, also when filtered with `--project`, `--exclude-project`, `--context` or `--missing-folder` |
| `audit-repo` | Repository | 30 days | Every check ran, without `--skip-security`, `--no-package-manager` or `--offline`. Findings do not stop it counting, nor does a Bun or Yarn project, whose security audit it cannot run |
| `prune-branches` | Repository | 30 days | The repository had no failed check or deletion, with no `--older-than` filter or one of 30 days or less |
| `wipe-clean` | Repository | 90 days | A confirmed run, or one with nothing to clean, from the repository root or a folder above it, with or without `--older-than` |

Repo-authored skills listed in `agents/skills/cadence.txt` (`skill-name|scope|days`,
with 1 to 3650 days) are items too, named `skill <name>`; today `doc-sync` every 30 days,
`repo-audit` and `agents-md-repair` every 90 days, and `repo-audit`'s deep mode
(`repo-audit:deep`) every 180 days, all per repository. A mode's run, recorded
with `dotfiles-due --done repo-audit:deep`, also counts as a run of the skill itself. Each of
these skills ends a full run with `dotfiles-due --done <skill>`, which records it
for the current repository when the skill runs per repository; run it yourself
for a run the agent did not record. A malformed `cadence.txt` warns and leaves
skills out.

Dry runs, declined confirmations and failures never count. Items the Mac cannot
run, such as `clean-docker` without Docker, are left out. A Mac item that has
never run is due. A repository item that has never run there is first due one
interval after the repository was cloned or created on this Mac, judged by when
its Git folder was created, so a new repository or worktree has nothing due
straight away.

## Repositories

A repository is tracked once a repository command completes in it, or once it is
added with `--add`; nothing scans for repositories. Before that, the default view
lists the current repository's items as due and notes that it is not tracked
yet. Runs in a linked worktree count for the main repository, except
`wipe-clean`, which counts for each main working tree it covered: run from a
repository's root or from a folder above several repositories, it records each
of them, but not linked worktrees. `prune-branches` counts in repositories
without a remote too, where it checks branches against the local default
branch. A submodule counts as its own repository; a repository made with
`--separate-git-dir` is keyed by its Git folder, which is what
`git worktree list` names as its main worktree.

Outside a repository, the default view checks the tracked repositories below
the current folder and lists those with items due, and the summary says how
many of them it checked. Untracked repositories there are not listed.

When a tracked path no longer exists, `dotfiles-due` suggests a `--move` to a
known repository with the same first commit. `--move` refuses a destination that
already has records. `--forget` and `--move` match a recorded path exactly
first, so an old path that is now a plain folder inside another repository
does not resolve to that repository.

## Roadmap routines

The default view shows the current repository's due routines from its
skill-managed roadmap. `--all` shows due routines from the paths in
`~/.config/dotfiles/roadmap-paths`; without that file it shows none. A routine
that was never done is due.

`--agenda` prints, after the due items, the `roadmaps` overview unchanged when
`~/.config/dotfiles/roadmap-paths` exists, then `~/minne/minne agenda --text`
when that file exists. A Mac without either gets only the due items. It cannot
be combined with `--json`. When `roadmaps` or Minne fails, `dotfiles-due` exits
1 after printing everything.

## State

Runs are appended to `~/.local/state/dotfiles/runs.jsonl`, or to
`$XDG_STATE_HOME/dotfiles/runs.jsonl` when `XDG_STATE_HOME` is set. The file is
local to this Mac and outside Git. Writers take the lock in `runs.lock`, so
parallel commands never lose a record. An unreadable line is skipped with a
warning, and a failed write warns without failing the command that ran.

Tests set `DOTFILES_STATE_HOME` to a temporary folder, which replaces the whole
state folder; `scripts/run-tests.py` does this for every batch.
