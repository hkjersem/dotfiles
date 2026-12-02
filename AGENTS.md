# Agent Instructions

## What this repo is

A dotfiles repository managed by [dotbot](https://github.com/anishathalye/dotbot). Its purpose is to set up an Apple Silicon Mac for development and general use — bootstrapping tools, shell config, git, SSH, and system preferences. Running `./install` reads `install.conf.yaml` and creates symlinks from `~` to files in this repo (e.g. `~/.zshrc` → `~/.dotfiles/zsh/zshrc`). The repo is shared across multiple macOS machines via git.

## Structure

| Path | Purpose |
|------|---------|
| `install` | Dotbot entry point — run this to apply the dotfiles |
| `install.conf.yaml` | Dotbot symlink map |
| `zsh/zshrc` | Main zsh config — sources conf.d modules, installer-managed tool blocks, and local overrides |
| `zsh/conf.d/` | Zsh config modules (sourced in order by zshrc): `omz.zsh`, `plugins.zsh`, `history.zsh`, `env.zsh`, `aliases.zsh`, `completions.zsh`, `flag-highlight.zsh`, `prompt.zsh`, `fnm.zsh`, `fzf.zsh`, `zoxide.zsh`, `agent-sessions.zsh` |
| `zsh/zlogin` | Login shell config (runs after zshrc) — compiles compdump, propagates PATH to launchd |
| `Brewfile` | Homebrew formula/cask declarations — source of truth for brew packages; used by `applications.sh` and `update.sh` via `brew bundle --file` |
| `scripts/machine-profile.sh` | Read, choose, or change the machine-local personal/work profile; also sourced by setup, updates, and audit |
| `scripts/codex-resume.py` | Send `continue` or a custom message to a Codex desktop chat on this Mac now, at a time or at the next usage-limit reset (optionally earlier when periodic checks find an early reset), in a chosen chat, a project's latest chat or the latest chat, through the Codex queue via the app server and a user LaunchAgent; `--recurring` adds a second LaunchAgent that resumes chats a usage limit or a temporary error stopped, staggering chats whose title starts with `!` into later 5-hour windows and, with `--morning`, planning night windows so one is free by morning; scheduled runs ask agent-awake, when installed, to wake the Mac; invoked by the `codex-resume` shell function |
| `docs/codex-resume.md` | Full `codex-resume` usage: scheduling, chat targeting, queue delivery, `--recurring`, requirements; the README keeps a short summary |
| `scripts/agent-awake.py` | Opt-in per Mac: keep it awake, also with the lid closed, while Copilot CLI, Claude Code or Codex works on a turn, and let it sleep when done. `--install` adds turn hooks to each installed agent and the root helper (sudo); hooks write holds to `~/.cache/agent-awake`. Invoked by the `agent-awake` shell function. See [docs/agent-awake.md](docs/agent-awake.md) |
| `scripts/agent-awake-daemon.sh` | Root helper for agent-awake, installed as a root-owned copy with a LaunchDaemon: toggles `pmset disablesleep` from the holds, sleeps a closed Mac when they end, and schedules requested wakes with `pmset schedule wake`. Self-contained; reads but never writes the user's files |
| `scripts/lib/agent_awake.py` | Shared agent-awake paths and the wake-request API used by `codex-resume` |
| `scripts/agent-sessions.py` | Read-only table of tracked terminal sessions, their titles and restoration status; invoked by `agent-sessions`. Reads records and observations without claiming, resuming or deleting them |
| `scripts/lib/agent_sessions.py` | Shared agent session paths, title lookup and reverse transcript readers, used by `agent-sessions` and `agent-awake` |
| `scripts/lib/processes.py` | Strict process metadata snapshot shared by agent activity tracking, session reporting and cleanup; callers retain their own failure policy |
| `scripts/roadmaps.py` | Summary of due, awaiting-acceptance and in-progress items across roadmap-skill roadmaps listed in machine-local `~/.config/dotfiles/roadmap-paths`; `--check` validates and `--sync` refreshes generated index blocks for explicit paths only; imports the skill's `roadmap.py`. Invoked by the `roadmaps` shell function |
| `docs/` (other pages) | Detailed reference that would make the README too long: `audit-repo.md`, `prune-branches.md`, `package-managers.md`, `agent-skills.md`, `agent-awake.md`, `cleanup.md`. The README keeps a summary of each and links to it; update both when behaviour changes |
| `scripts/lib/tool-updates.sh` | Shared custom update/sync routines for installed tools on either profile; standard Homebrew tools only need a Brewfile declaration |
| `scripts/skill-evals.py` | Run repo-authored skill evals in isolated Copilot CLI sessions, with the skill available and with skills excluded; builds each case's `setup` repository or copies its `files` into a fresh workspace (optionally under `workdir`), saves answers, transcripts, usage and timing in the skill-creator layout under `~/.cache/dotfiles/skill-evals/`, and flags failed runs, a skill run that did not load the evaluated skill (or loaded it where a case sets `expect_skill: false`), any skill in the baseline, and changes to this repository. `--grade` (or `--regrade DIR`) grades a copy of each run in an arm-neutral folder with a fresh skills-excluded session, validates and saves `grading.json`, compares the arms, lists assertions every run passed outside `guard` cases, and writes `summary.json` with the gap per case and the runner and grader models. Without a skill it lists cases. A development script: run it as `python3 scripts/skill-evals.py` |
| `bash/aliases` | Shell aliases (sourced by zshrc) |
| `bash/bashrc` | Bash config |
| `bash/inputrc` | Readline config |
| `git/gitconfig` | Git aliases, settings, user config — global default email is personal; machine-local overrides via `~/.gitconfig_local` |
| `git/gitignore_global` | Global gitignore |
| `ssh/config` | SSH host config |
| `scripts/setup-git-local.sh` | Interactive setup for machine-local git identity — generates `~/.gitconfig_local`, `~/.gitconfig_local_work`, `~/.gitconfig_local_personal` (all untracked). Called by `applications.sh` during install. |
| `scripts/dotfiles-help.py` | Read-only, searchable terminal cheat sheet; `dotfiles-help` groups custom commands by topic, `pmh` limits it to package managers, and zsh reads completion candidates from the same command registry |
| `scripts/lib/command_help.py` | Shared command registry and help rendering: descriptions, cautions and examples used by command help, the cheat sheet and its completion candidates; command-local usage and flags stay with each command |
| `scripts/clean-docker.py` | --inspect reports Docker storage and guidance; --dry-run shows a cleanup plan; normal runs prune explicitly selected build cache or dangling images after confirmation and report results. Pins/rechecks context and builder, supports --older-than, never deletes containers or volumes |
| `scripts/history-delete.zsh` | Sourced by `history-delete` in the current zsh; snapshots and replaces its active history after deleting a numbered event without changing native `h` flags |
| `scripts/history-delete.py` | Internal helper for history-delete: filters native history records, preserves unrelated bytes and metadata, and atomically updates saved history under zsh's lock-file convention |
| `scripts/git-amend-date.sh` | `git amend-date` help, optional commit selection and duration parsing using the shared age parser; delegates rewriting to its Python helper |
| `scripts/git-amend-date.py` | Previews dates, warns for parent chronology and local remote-tracking publication, and confirms; rewrites dates and descendant parent hashes on the current branch with compare-and-swap ref updating, leaving the index untouched; refuses signed rewrites and older-commit merge rewrites |
| `scripts/install-zsh-plugins.sh` | Clone or pull oh-my-zsh and custom plugins — called by both `applications.sh` and `update.sh` |
| `scripts/audit.sh` | Read-only drift detection — compares repo declarations vs installed state |
| `scripts/audit-repo.sh` | Repository triage — Git, stale-branch, file, documentation-naming, test, and build indicators; extra checks for a root `package.json`. Aliased as `audit-repo`. npm/pnpm audit and outdated queries can use the network; `--skip-security` skips only audit. See [docs/audit-repo.md](docs/audit-repo.md). |
| `scripts/audit-workspaces.py` | Read-only size-ranked registered-worktree report for audit-repo --workspaces; consumes shared Git assessments and reuses the native allocated-size scanner |
| `scripts/dotfiles-install.sh` | Safe-help entry point for `dotfiles-install`; checks the profile, reapplies links, then bootstraps tools without applying macOS preferences |
| `scripts/audit-skills.sh` | Skills drift detection — read-only under `audit.sh`; explicit repair flags preserve real content and foreign links. `--clean-stale` removes only verified managed links and empty skills-only agent directories. See [docs/agent-skills.md](docs/agent-skills.md). |
| `agents/AGENTS.md` | Personal global agent instructions — symlinked into each installed tool's global instruction file |
| `scripts/sync-agent-instructions.sh` | Links `agents/AGENTS.md` for Claude Code, Codex and Copilot CLI when their home directory exists; existing content is a conflict and never overwritten. Run by setup and update, checked by `audit.sh` |
| `scripts/lib/agent-instructions.sh` | Shared target list and link-state detection for the instruction sync and audit |
| `agents/skills/` | Skills authored in this repository — synced into `~/.agents/skills/` and then linked to installed agent providers |
| `agents/skills/skills.txt` | Third-party global skills installed on every machine; machine-specific skills stay local and unlisted |
| `agents/skills/sources.txt` | Optional `~/path` directories owned by other repositories (e.g. Minne); each `*/SKILL.md` is linked like a repo-authored skill, and missing directories are skipped |
| `scripts/sync-agent-skills.sh` | Collision-safe agent skill sync — links repo-authored skills, unlinks removed ones, and installs missing entries from `agents/skills/skills.txt` without overwriting existing names |
| `scripts/lib/skills-utils.sh` | Shared skills name/manifest validation and conservative link/cleanup helpers |
| `scripts/ensure-pm-config.sh` | Ensures package manager release-age cooldowns are set globally — `min-release-age` in `~/.npmrc`, pnpm `minimumReleaseAge` (if pnpm installed), and `minimumReleaseAge` in `~/.bunfig.toml [install]` (if bun installed) |
| `scripts/corepack-defaults.sh` | Updates corepack's global pnpm/Yarn defaults within their current major, honouring the `~/.npmrc` release-age cooldown; new pnpm/Yarn/Bun majors are only reported (warning when >1 major behind), and Bun is checked in every fnm Node version. Called by `update.sh`; `audit.sh` reports the same state, plus per-Node corepack presence and version and a warning for Node majors with more than one installed version, and a note for end-of-life Node majors, via `scripts/lib/corepack-defaults.sh` (queries the npm registry and Node's release schedule) |
| `scripts/install-node.sh` | Install a Node version via fnm, migrate globals (except npm/corepack), install corepack when not bundled (Node 25+), enable it, clean up old same-major versions |
| `scripts/update-node-versions.sh` | Update every other installed Node major to its newest patch, then give each fnm installation the newest cooldown-eligible npm its Node supports and update its globals; skips global updates where npm predates `min-release-age`. Called by `update.sh` |
| `scripts/npm-globals-diff.sh` | Diff global npm packages between two node versions |
| `scripts/npm-release-age.sh` | Check days since release for an npm package or version |
| `scripts/package-manager/` | Package manager scripts — invoked via `pm`, `pmx`, `pmu`, `pmi`, `pmr`, `pml`, `pmc`, `pma` shell commands |
| `scripts/package-manager/_detect-pm.sh` | Sourced by `run.sh` and `bash/aliases` — detects bun, pnpm or npm for the current project |
| `scripts/package-manager/deps.sh` | Read-only zsh completion helper: prints the dependency names `pmu` (`update`, whole workspace) or `pmr` (`remove`, current target) can act on, reusing the wrappers' root and workspace detection; reads `package.json` with jq and never runs a package manager |
| `scripts/package-manager/audit.sh` | Audit/fix wrapper — `pma`; pnpm uses `--fix` on v10 and `--fix=update` on v11+, and only does a deep lockfile refresh with `--deep` |
| `scripts/package-manager/clean.sh` | Cleanup wrapper — removes unused default pnpm catalog entries when no named catalogs exist, removes empty manifest sections, and reports pnpm catalog suggestions |
| `scripts/package-manager/install.sh` | Install wrapper — runs npm/bun installs directly and makes `pmi` workspace-aware for pnpm roots; unknown packages fall back to root add and catalog rewrites only happen on explicit versions |
| `scripts/package-manager/remove.sh` | Remove wrapper — runs npm/bun removals directly and makes `pmr` workspace-aware for pnpm roots, erroring on ambiguous declarations instead of guessing |
| `scripts/package-manager/link.sh` | Link wrapper — `pml` links a local library into an npm or pnpm 11+ project and `--undo` restores the installed version without leaving file changes; Bun and Yarn are refused |
| `scripts/package-manager/run.sh` | Entry point — auto-detects bun, pnpm or npm from `packageManager` field / lockfile; dispatches to the appropriate update script |
| `scripts/package-manager/_update-lib.sh` | Shared logic: semver, cooldown, display, write-back, workspace scanning |
| `scripts/package-manager/pnpm-update.sh` | pnpm wrapper — catalog read/write, `pnpm outdated`, augmentation |
| `scripts/package-manager/npm-update.sh` | npm wrapper — workspace detection, `npm outdated`, augmentation, reads cooldown from project and global `~/.npmrc` |
| `scripts/package-manager/bun-update.sh` | bun wrapper — `bun outdated`, augmentation, reads cooldown from `bunfig.toml` or `~/.bunfig.toml` |
| `scripts/tests/` | Isolated shell-script regression tests, plus tests for scripts shipped by repo-authored skills — run with `python3 scripts/run-tests.py` |
| `scripts/run-tests.py` | Runs `scripts/tests` in parallel batches of a few tests, each in its own unittest process with `TZ=UTC`; prints failing batches in full, counts skips as unverified and fails if fewer tests ran than were discovered. A development script with no alias |
| `scripts/lib/clean-targets.sh` | Shared generated-artifact lists and matching patterns for cleanup, clean-copy, repository-audit, and branch-pruning scripts |
| `scripts/lib/filesystem.py` | Shared cloud-safe filesystem metadata, sizing, cache paths and report warnings, used by file reports and cleanup commands |
| `scripts/search.py` | Focused ripgrep-backed search with JSON match parsing, shared clean-target exclusions and concise snippets for long lines; --no-clean includes clean targets |
| `scripts/symlink.py` | Create a symbolic link to an existing folder with an absolute target; never replace an existing destination |
| `scripts/zoxide-command.py` | Shared zoxide lookup for `zla`, `zcode`, `zopen` and `zfork`; lists or opens a matched folder without changing directory, using fzf when no keywords are given |
| `scripts/prune-branches.sh` | Delete remotely confirmed stale branches and clean linked worktrees after [y/N] confirmation; --dry-run previews, --include-merged and --include-detached expand eligibility, --older-than retains recent candidates, --stale-after controls old-branch hints. Never deletes never-pushed branches or repositories without a remote. Aliased as prune-branches. See [docs/prune-branches.md](docs/prune-branches.md). |
| `scripts/lib/stale-branches.sh` | Shared stale-branch and worktree classification for `prune-branches.sh` and the read-only section in `audit-repo.sh` |
| `scripts/wipe-clean.sh` | Delete known build artifacts and dependency folders from the current directory, optionally filtered with --older-than. Aliased as `wipe-clean` |
| `scripts/wipe-clean-preview.py` | Filters wipe-clean's NUL-delimited target plan by descendant modification age, previews native allocated sizes, rechecks ages and reports filesystem free space; unreadable metadata aborts cleanup |
| `scripts/wipe.sh` | Delete every file or folder with a given name below the current directory, skipping `node_modules` and `.git`. Aliased as `wipe` |
| `scripts/nosync.py` | Mark folders to keep out of iCloud sync, or inspect their File Provider ignore attribute; already marked folders are not rewritten. `-r`/`--recursive` finds exact folder names; `--gitignore [FILE]` applies Git ignore rules from the current directory (default `.gitignore`), and `--clean-targets` finds shared generated-directory targets. Either mode supports repeatable `--exclude PATH` to omit exact relative paths and their contents. Recursive search does not follow symlinks or descend into matches or already marked parents; results are sorted by path, or with `--sort status` (with `--inspect`) folders that sync first. Uses native attribute calls in one process and treats only the exact bytes `1` as marked; invoked by the `nosync` shell function |
| `scripts/copy-clean.sh` | Clone-copy or ZIP a source directory, defaulting to the current directory, excluding the same artifacts as `wipe-clean`; supports `--ignore-git` and `--keep-name`. Aliased as `copy-clean` |
| `scripts/lib/command-line-tools.sh` | Command Line Tools check (via `brew doctor`) and update through Software Update; used by `update.sh` and `audit.sh` |
| `scripts/lib/output.sh`, `scripts/lib/output.py` | Shared terminal output style for Bash and Python scripts — colours (only on a terminal without `NO_COLOR`), status marks `✓` `!` `✗` `•` (with `ERR_*` variants for stderr), and helpers for the report title, `─` sections, notes, label rows, table headers and audit summaries; `scripts/tests/test_output.py` checks both print the same bytes |
| `scripts/files.py` | Read-only `files` reports: count, large, changed, sizes, empty, types, duplicates, known developer caches and possible leftovers. `caches` always scans nested contents; path reports support optional recursion and exclusions, without following symlinks. `leftovers` always excludes `.git` and Enonic node stores, and supports --older-than. `--clean` uses `scripts/lib/clean-targets.sh` plus Enonic node stores (`repo/blob/*/node`, report-only, not a `wipe-clean` target); `--clean-git` adds `.git` exclusions. Reports stream entries and keep only shown rows or totals. Reuses the shared Python output style |
| `scripts/clean-caches.py` | Global cache cleanup with explicit --only selection and shared single-key [y/N] confirmation; --dry-run previews, queries native tool locations from HOME, gates expensive cleaners with --deep and never touches agent/Docker/temp storage. Invoked by clean-caches |
| `scripts/prune-age.py` | Optional branch/worktree retention check for prune-branches --older-than; reuses descendant modification scanning, excluding .git metadata, and fails closed on unreadable ages |
| `scripts/lib/codex_app_server.py` | Shared stdlib client for `codex app-server` (JSON-RPC over stdio), used by `codex-resume`: one process per session, handshake, requests and paging; `RejectedError` means nothing was done, any other `RuntimeError` means the outcome is unknown |
| `scripts/lib/file_sizes.py` | Native macOS `getattrlistbulk` directory reader used by `files sizes`; batches file-byte metadata without per-file stat calls or compiled helpers |
| `scripts/lib/pm-utils.sh` | Shared package-manager duration and configuration parsing helpers, also used by repository audit |
| `scripts/lib/cache_cleaners.py` | Shared configured cache discovery, native cleaners and cleanup previews, used by `files caches --include-configured` and `clean-caches` |
| `scripts/lib/orphan_caches.py` | Recognised conventional orphan-cache artifact plans and descriptor-anchored deletion; preserves Go fuzz inputs and unknown entries |
| `macos/applications.sh` | Bootstrap script — installs brew formulae and tools |
| `macos/install.sh` | Full machine setup entry point (calls applications.sh etc.) |
| `macos/update.sh` | Update installed tools |
| `macos/osxdefaults.sh` | macOS system preference defaults |
| `iterm/com.googlecode.iterm2.plist` | iTerm2 preferences |
| `hushlogin` | Suppresses the "last login" message in terminal |
| `fonts.zip` | Fonts used by terminal/editor |

## Active toolchain

- **Shell**: zsh + oh-my-zsh (theme: agnoster)
- **Plugins**: zsh-syntax-highlighting, zsh-autosuggestions, history-substring-search, fzf-tab
- **Node**: fnm (Fast Node Manager) — installed via brew
- **Fuzzy finder**: fzf

## Rules

- **Symlinks are live** — editing a linked file in this checkout changes the machine's configuration before staging or committing. Run Bash entry points with `bash`, not `source` from zsh.
- **Never hardcode paths** — always use `$HOME` or `~`, never `/Users/<username>/...`
- **Never commit generated or cache files** — `.zcompdump`, `.zwc` and similar are machine-specific and gitignored
- **All changes must be portable** — must work across Apple Silicon Macs running macOS 26.7 or newer, not just the current machine. Intel support is out of scope. Bash scripts must work with macOS's bundled Bash 3.2.
- **When adding a new zsh config** — add it to a file in `zsh/conf.d/` and add a `source` line in `zsh/zshrc`
- **Script output uses `scripts/lib/output.sh` or `scripts/lib/output.py`** — no local colour codes. A command does not announce itself. A dry run says so on its first line with `out_dry_run`; only when dry run is the default does that line say how to apply. Then it may print one dim `out_context` line (`~/Developer │ 3 repositories`) for the target, and groups its output in `─` sections and `▸` subsections. An `out_title` heading (`━`) only marks a report run inside another, such as `Audit` at the end of `dotfiles-update`. Whole-run lines (dry run, context, headings) start in column 0. Entries line up with the text of their heading: under a section (`─ Name`) they are `  <mark> text` or table rows in column 2, under a subsection (`  ▸ Name`) in column 4. Details and notes under an entry, such as a verdict, indent two more spaces without a mark. Progress goes through `out_progress`, which only shows on a terminal and is cleared once done. Use the helpers for titles, notes, label rows, table headers and audit summaries instead of formatting them by hand. Errors about how the command was called stay plain `Error: …` lines on stderr. There are no emoji, since their width varies between terminals. Change both libraries together.
- **Shell commands with logic or flags live in scripts** — `bash/aliases` keeps a one-line function that calls the script with `"$@"`; only functions that must change the current shell, such as `cd`, or pass straight through to another tool, such as `pm` and `pmx`, stay inline. Each script handles `-h`/`--help` before anything else, printing a `Usage:` line and each flag on an indented `  -x, --flag  description` line, then exits 0 without side effects. List the command in `dotfiles_commands` in `zsh/conf.d/completions.zsh`; zsh completes its flags from that help, and `flag-highlight.zsh` marks flags the help does not list in red.
- **Keep command help current** — when adding, renaming, removing or changing a user-facing command, update `scripts/lib/command_help.py` for its shared purpose, examples and change/destruction cautions. Reuse these in `--help`; usage, flags and detailed behavior stay with the command. Cover every script command and every alias in `bash/aliases`; keep the default overview compact and Git/zsh tips curated from configured features. Completion candidates use the same registry. Update relevant README/docs workflows and run `test_dotfiles_help.py` and `test_command_help.py`. Only commands for daily use on the machine get an alias, completion and help entry. Scripts that only run as a step of another command, such as `update-node-versions.sh` under `dotfiles-update`, and scripts for developing this repository, such as `skill-evals.py`, run directly from `scripts/` and stay out of `bash/aliases` and `dotfiles-help`. A step that is also useful on its own, such as `dotfiles-audit`, keeps its alias.
- **The `pm*` commands support every pnpm version from 10.29**, the oldest one a project still pins, not just the newest release of each major. Raise the floor only when the owner agrees. A feature that needs a newer pnpm must be opt-in, check `pnpm --version`, and fail with a clear message on older pnpm, as `pmu --actions` does. When behaviour differs between versions, test each one.
- **When adding a new brew tool**: add it to `Brewfile` — this is the single source of truth for brew packages. `applications.sh` and `update.sh` both use `brew bundle` to install from it
- **Machine-local settings for this repository's scripts** go in `~/.config/dotfiles/` (e.g. `profile`, `roadmap-paths`, `audit-ignore`), never in Git. The exceptions are files whose location a tool dictates (`~/.zshrc_local`, `~/.gitconfig_local*`).
- **Machine profile** lives in `~/.config/dotfiles/profile`, never in Git. Load it through `scripts/machine-profile.sh`; conditional Brewfile entries use the exported `DOTFILES_PROFILE` for automatic installation only. Update and sync installed tools on either profile, regardless of their intended profile; never uninstall them automatically.
- **Local machine overrides** belong in `~/.zshrc_local` (shell) and `~/.gitconfig_local` (git) — these files are intentionally untracked. Run `scripts/setup-git-local.sh` to generate the git local config interactively.
- **Git identity is directory-based** — global default is the personal email; `~/.gitconfig_local` applies work identity under the work directory, with optional personal exceptions. Never hardcode emails in tracked files — `setup-git-local.sh` prompts for work email and reads the personal identity from the effective global Git configuration (`git config --global user.email` and `user.name`).
- **After making changes** that affect symlinks, brew formulae, plugins, or npm globals — run `bash scripts/audit.sh` to verify the repo and installed state are consistent
- **After installing or removing skills** via `npx skills` — run `bash scripts/audit-skills.sh --fix-symlinks` to sync symlinks across all preferred agent providers
- **Repo-authored skills** belong in `agents/skills/` and are linked with `bash scripts/sync-agent-skills.sh`. Existing names are conflicts and must never be overwritten automatically.
- **Skill command reuse** — repo-authored skills may use this repository's commands instead of duplicating their logic. Only skills explicitly intended for standalone distribution must avoid dotfiles dependencies. Reuse does not expand the task's execution, network or change permissions; report missing tools and access failures instead of installing tools or bypassing restrictions.
- **Command guidance** stays in `agents/skills/dotfiles/`, one reference file per command; other skills may consult those references. The `dotfiles` skill itself still loads only when the user says "dotfiles", and runs a command only on a direct request, previewing before any change.
- **Repo-authored skills must support repositories with and without a remote** — where a skill compares against the default branch, use the remote-tracking ref (e.g. `origin/main`) when a remote exists, and the local default branch in local-only repositories.
- **Global agent instructions** belong in `agents/AGENTS.md`, never in a tool-specific global file. Keep it short and free of repository-specific rules.
- **Skills owned by another repository** stay in that repository; list its skill directory as `~/path` in `agents/skills/sources.txt` instead of copying the skill here.
- **Agent learning loop** — when a substantive correction or failed check reveals a reusable agent mistake, fix the durable layer: a behavior test/check, repository instruction, or skill; add a focused skill eval when the failure concerns a skill. Keep only the generalized failure pattern, not private conversation transcripts. See [the skill eval and feedback loop](docs/agent-skills.md#eval-and-feedback-loop); defer out-of-scope work to the roadmap.
- **Cross-machine third-party skills** belong in `agents/skills/skills.txt`; machine-specific skills remain installed locally and must not be added to the manifest.
- **To suppress audit warnings** — add entries to `~/.config/dotfiles/audit-ignore` with format `category:name` (e.g. `brew:tool`, `home:.config/dir`, `skills:dirname`). The file is machine-specific and outside Git.

### Enforced rules

These rules have been broken before. Each is checked by the test the table names, by default in `scripts/tests/test_repo_rules.py`, which also covers new files that aren't committed yet. When a rule keeps getting broken, add a check there rather than more wording here.

| Rule | Check |
|------|-------|
| Every script in `scripts/`, `scripts/lib/`, `scripts/package-manager/` and `macos/` is listed in the structure table | `test_every_script_is_listed_in_agents_md` |
| Paths to `~/.dotfiles/...` in shell config point to files that exist | `test_shell_config_references_existing_repo_files` |
| Public command names in `bash/aliases` use kebab-case (`clean-caches`), never underscores; internal helpers start with `_` | `test_public_command_names_use_hyphens` |
| Bash files avoid Bash 4+ syntax (`bash -n` in CI does not catch it) | `test_bash_scripts_avoid_bash4_only_syntax` |
| No hardcoded `/Users/<name>` paths | `test_no_hardcoded_home_paths` |
| Paths to `~/.dotfiles/...` in every repo-authored skill point to files that exist | `test_repo_authored_skill_dotfiles_references_exist` |
| Every script command in `bash/aliases` prints `--help` without running tools or changing files, and zsh completes and highlights its flags | `scripts/tests/test_command_help.py` |

## Roadmap

Planned work and recurring reviews live in [ROADMAP.md](ROADMAP.md). Each item's
brief in `roadmap/` is self-contained; read it before working on the item. A
listed item does not authorise implementing it.

## Testing

- See [README testing instructions](README.md#testing) for prerequisites and suite commands. Run relevant suites from the repository root; shell regression tests must exercise `/bin/bash`, not only a newer Homebrew Bash.
- Keep ShellCheck at zero warnings (CI enforces it; command in the [README](README.md#testing)). Fix real findings; silence a false positive only on its line, with a reason.
- For configuration-writing tests, isolate `HOME`, XDG configuration, and Git configuration as needed. Mock package-manager/network calls and destructive operations; do not use live setup, update, defaults, or cleanup commands as automated test runners.
- Keep success, error, and cancellation cases together. A sandbox- or PTY-related skip is an unverified case, not a passing check; report it without bypassing restrictions.
- Wait for an observable event, such as a file, output or exit, instead of a fixed sleep or run time, which a busy machine or CI runner can overrun. Keep a pseudo-terminal's follower end open until the child has exited, then read what is left; macOS can drop unread output once it closes.
