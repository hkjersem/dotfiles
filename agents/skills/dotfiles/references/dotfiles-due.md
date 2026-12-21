# dotfiles-due

Run as `python3 ~/.dotfiles/scripts/dotfiles-due.py [--all | --json | --agenda]`.
Details: `~/.dotfiles/docs/dotfiles-due.md`.

The report depends on the working directory. Inside a repository it lists the
items due for this Mac and for that repository, plus the repository roadmap's
due routines. Outside one, it lists this Mac's items and the tracked
repositories below the current folder that have items due. To answer "is
anything due for this repository?", run it from that repository, not from
`~/.dotfiles`. `--all` lists every item with last run and next due dates;
`--json` gives the same report for parsing; `--agenda` adds the roadmaps
overview and Minne's agenda where this Mac has them. The report is read-only.

## Acting on due items

Quote the due items, then stop. A due item is not a request to run it. When
the user asks to do one, handle it by kind:

- **Command** (`dotfiles-update`, `clean-agents`, `audit-repo`, ...): if
  `dotfiles-help --agent-guide` lists it, read its reference and follow it.
  Otherwise, give the user the command to run in their shell; do not run it.
- **Skill** (`skill doc-sync`, `skill repo-audit`, ...): load that skill and
  run it in the repository the item belongs to. A full run records itself
  with `dotfiles-due --done <skill>`; a narrowed run does not count.
- **Roadmap routine**: follow the roadmap skill and the routine's brief in
  that repository. Doing a routine is recorded in the brief, not in the run log.

## Changing the run log

`--done`, `--add`, `--forget` and `--move` change only
`~/.local/state/dotfiles/runs.jsonl`. Use them only on a direct request.
Record `--done <skill>` only for a run that actually happened, from inside the
repository it covered, never to silence an item. `--forget` deletes a
repository's history; preview the path and ask first. If a sandbox blocks the
write, report the exact command for the user to run.
