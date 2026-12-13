---
title: clean-privacy
status: idea
summary: Replace the legacy clearlogs alias with a previewed, confirmed cleanup of download history, CLI histories, Quick Look cache and the clipboard.
kind: feature
---

# clean-privacy

[Roadmap](../ROADMAP.md)

## Outcome

`clean-privacy` clears local traces by explicitly selected category, each
previewed and confirmed like `clean-caches`, and replaces the `clearlogs`
alias.

## Context

`clearlogs` in `bash/aliases` runs `sudo rm -rfv /private/var/log/asl/*.asl`
and deletes every row from
`~/Library/Preferences/com.apple.LaunchServices.QuarantineEventsV*`, without
preview or confirmation. Its registry entry is in `scripts/lib/command_help.py`
and `scripts/tests/test_dotfiles_help.py` uses it as an example.

The `asl` part is obsolete: about 1.6 MB, rotated by macOS itself, and needs
sudo.

Reuse the structure of `scripts/clean-caches.py` (`--only`, `--dry-run`,
single-key [y/N] confirmation) and the shared output style.

## Scope

Categories, each selectable with `--only`:

- Download history: `LSQuarantineEvent` rows in `QuarantineEventsV2`.
- Command-line histories other than zsh: `.lesshst`, `.python_history`,
  `.node_repl_history`, `.sqlite_history`, `.psql_history`. Zsh history stays
  with `history-delete`.
- Quick Look thumbnails: `qlmanage -r cache`.
- The clipboard.
- Recent items (`com.apple.sharedfilelist`): needs Full Disk Access, so report
  it as unavailable rather than request access.

Not in scope: the `asl` logs, and anything needing sudo.

## Acceptance

- [ ] `--dry-run` lists each selected category with its size or entry count
  and changes nothing.
- [ ] A normal run deletes only the confirmed categories; declining changes
  nothing.
- [ ] Missing files and an unavailable category are reported, not errors.
- [ ] `clearlogs` is removed from `bash/aliases`, help, completions and docs,
  replaced by `clean-privacy`.
