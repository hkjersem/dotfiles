# Writing scripts and commands

Read this before adding or changing a script in `scripts/` or `macos/`, or a
user-facing command. The rules in [AGENTS.md](../AGENTS.md) still apply.

## Output

**Script output uses `scripts/lib/output.sh` or `scripts/lib/output.py`** — no local colour codes. A command does not announce itself. A dry run says so on its first line with `out_dry_run`; only when dry run is the default does that line say how to apply. Then it may print one dim `out_context` line (`~/Developer │ 3 repositories`) for the target, and groups its output in `─` sections and `▸` subsections. An `out_title` heading (`━`) only marks a report run inside another, such as `Audit` at the end of `dotfiles-update`. Whole-run lines (dry run, context, headings) start in column 0. Entries line up with the text of their heading: under a section (`─ Name`) they are `  <mark> text` or table rows in column 2, under a subsection (`  ▸ Name`) in column 4. Details and notes under an entry, such as a verdict, indent two more spaces without a mark. Progress goes through `out_progress`, which only shows on a terminal and is cleared once done. Use the helpers for titles, notes, label rows, table headers and audit summaries instead of formatting them by hand. Ask before changing anything with `confirm_apply` (Bash) or `output.confirm()` (Python): one key, `[y/N]` by default, and closed input declines. Errors about how the command was called stay plain `Error: …` lines on stderr. There are no emoji, since their width varies between terminals. Change both libraries together.

## Files kept on the Mac

**Keep the file list current**: when a script starts or stops keeping a file outside this repository, update `scripts/lib/local_files.py` in the same change. `dotfiles-status` shows that list and the planned backup reads it. [AGENTS.md](../AGENTS.md) says where each kind of file goes. `test_local_files_are_registered` finds unlisted files in those places, but not files elsewhere, paths built from variables, or entries for files no script uses any more, so check those yourself.

## Command help

**Keep command help current** — when adding, renaming, removing or changing a user-facing command, update `scripts/lib/command_help.py` for its shared purpose, examples and change/destruction cautions. Reuse these in `--help`; usage, flags and detailed behavior stay with the command. Cover every script command and every alias in `bash/aliases`; keep the default overview compact and Git/zsh tips curated from configured features. Completion candidates use the same registry. Update relevant README/docs workflows and run `test_dotfiles_help.py` and `test_command_help.py`. Only commands for daily use on the machine get an alias, completion and help entry. Scripts that only run as a step of another command, such as `update-node-versions.sh` under `dotfiles-update`, and scripts for developing this repository, such as `skill-evals.py`, run directly from `scripts/` and stay out of `bash/aliases` and `dotfiles-help`. A step that is also useful on its own, such as `dotfiles-audit`, keeps its alias.
