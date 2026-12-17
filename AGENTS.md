# Agent Instructions

## What this repo is

A dotfiles repository managed by [dotbot](https://github.com/anishathalye/dotbot). Its purpose is to set up an Apple Silicon Mac for development and general use — bootstrapping tools, shell config, git, SSH, and system preferences. Running `./install` reads `install.conf.yaml` and creates symlinks from `~` to files in this repo (e.g. `~/.zshrc` → `~/.dotfiles/zsh/zshrc`). The repo is shared across multiple macOS machines via git.

## Structure

| Path | Purpose |
|------|---------|
| `install` | Dotbot entry point — run this to apply the dotfiles |
| `install.conf.yaml` | Dotbot symlink map |
| `zsh/zshrc` | Main zsh config — sources conf.d modules, installer-managed tool blocks, and local overrides |
| `zsh/conf.d/` | Zsh config modules, sourced in order by `zsh/zshrc` |
| `zsh/zlogin` | Login shell config (runs after zshrc) — compiles compdump, propagates PATH to launchd |
| `Brewfile` | Homebrew formula/cask declarations — source of truth for brew packages; used by `applications.sh` and `update.sh` via `brew bundle --file` |
| `scripts/machine-profile.sh` | Read, choose, or change the machine-local personal/work profile; also sourced by setup, updates, and audit |
| `scripts/codex-resume.py` | Send `continue` or a message to a Codex desktop chat now, at a time or at the next usage-limit reset, through the app server and a LaunchAgent; `--recurring` keeps resuming stopped chats. Invoked by `codex-resume` |
| `docs/codex-resume.md` | Full `codex-resume` usage: scheduling, chat targeting, queue delivery, `--recurring`, requirements; the README keeps a short summary |
| `scripts/agent-awake.py` | Opt-in per Mac: keep it awake, also with the lid closed, while Copilot CLI, Claude Code or Codex works on a turn. `--install` adds agent hooks and the root helper (sudo). Invoked by `agent-awake`; see [docs/agent-awake.md](docs/agent-awake.md) |
| `scripts/agent-awake-daemon.sh` | Root helper for agent-awake, run by a LaunchDaemon: toggles sleep from the holds and schedules requested wakes. Self-contained; never writes the user's files |
| `scripts/lib/agent_awake.py` | Shared agent-awake paths and the wake-request API used by `codex-resume` |
| `scripts/agent-sessions.py` | Read-only table of tracked terminal sessions, their titles and restoration status; invoked by `agent-sessions` |
| `scripts/lib/agent_sessions.py` | Shared agent session paths, title lookup and reverse transcript readers, used by `agent-sessions` and `agent-awake` |
| `scripts/lib/copilot_homes.py` | Chooses a folder's Copilot home: on work Macs `~/.copilot` for work folders and a clean home in `~/.local/share/dotfiles/copilot-clean` for personal and unlisted ones; an exported `COPILOT_HOME` wins |
| `scripts/copilot-home.py` | Prints the Copilot home for a folder; called by the `copilot` and `cplt` wrappers in `zsh/conf.d/agent-sessions.zsh`. Internal, no alias |
| `scripts/sync-copilot-clean-home.py` | Sets up the clean Copilot home on work Macs (skill folders, `agents/mcp/personal.json`, agent-awake hooks); `--check` feeds the audit. Run by setup and update |
| `scripts/lib/agent_chats.py` | Read-only saved-chat metadata for `clean-agents --chats` |
| `scripts/lib/processes.py` | Strict process metadata snapshot shared by agent activity tracking, session reporting and cleanup; callers retain their own failure policy |
| `scripts/dotfiles-due.py` | Lists maintenance commands and roadmap routines due on this Mac and in the current repository; `--add`, `--forget` and `--move` manage tracked repositories. Invoked by `dotfiles-due`; see [docs/dotfiles-due.md](docs/dotfiles-due.md) |
| `scripts/lib/run_cadence.py` | Locked run log in `~/.local/state/dotfiles/runs.jsonl`: the recorder the cadence commands call at completion (`record ITEM OUTCOME [--repo PATH]` from Bash) and the repository keying `dotfiles-due` reads. `DOTFILES_STATE_HOME` replaces the state folder in tests |
| `scripts/roadmaps.py` | Summary of due and in-progress items across the roadmaps listed in `~/.config/dotfiles/roadmap-paths`; `--check` and `--sync` use the roadmap skill's `roadmap.py`. Invoked by `roadmaps` |
| `scripts/skill-evals.py` | Run repo-authored skill evals in isolated Copilot CLI sessions with and without the skill, and with `--grade` grade and compare the arms; `rules` tests instruction rules from `agents/rule-evals/` with and without each rule. Results go to `~/.cache/dotfiles/skill-evals/`. Without a skill it lists cases. Development script, no alias; see [docs/agent-skills.md](docs/agent-skills.md) |
| `docs/writing-scripts.md` | Agent guide for writing scripts and commands: shared output style and keeping command help current. Linked from Rules |
| `docs/` (other pages) | Detailed reference that would make the README too long: `audit-repo.md`, `prune-branches.md`, `package-managers.md`, `agent-skills.md`, `agent-awake.md`, `cleanup.md`, `dotfiles-due.md`. The README keeps a summary of each and links to it; update both when behaviour changes |
| `scripts/lib/tool-updates.sh` | Shared custom update/sync routines for installed tools on either profile; standard Homebrew tools only need a Brewfile declaration |
| `bash/aliases` | Shell aliases (sourced by zshrc) |
| `bash/bashrc` | Bash config |
| `bash/inputrc` | Readline config |
| `git/gitconfig` | Git aliases, settings, user config — global default email is personal; machine-local overrides via `~/.gitconfig_local` |
| `git/gitignore_global` | Global gitignore |
| `ssh/config` | SSH host config |
| `scripts/setup-git-local.sh` | Interactive setup of the untracked machine-local Git identity files (`~/.gitconfig_local_work`, `_personal`, with `dotfiles.context` markers) and, on first setup, the work folder; called by `applications.sh` |
| `scripts/work-context.py` | Show, list, set or unset folder contexts and regenerate the Git rules from them; `--apply --quiet` runs in `dotfiles-update`. Invoked by `work-context` |
| `scripts/lib/folder_contexts.py` | Parses `~/.config/dotfiles/folder-contexts` (most specific folder wins), plans and writes the generated includeIf block in `~/.gitconfig_local` and identity markers; small internal CLI for setup |
| `scripts/dotfiles-help.py` | Searchable terminal cheat sheet of custom commands (`dotfiles-help`, `pmh` for package managers) |
| `scripts/lib/command_help.py` | Shared command registry: descriptions, cautions and examples used by `--help`, the cheat sheet and completion |
| `scripts/clean-docker.py` | Inspect Docker storage and, after confirmation, prune selected build cache, dangling images or (opt-in) stopped containers; never running containers or volumes. See [docs/cleanup.md](docs/cleanup.md) |
| `scripts/history-delete.zsh` | Sourced by `history-delete`: deletes a numbered event from the current zsh's history |
| `scripts/history-delete.py` | Helper for history-delete: atomically rewrites saved history under zsh's lock-file convention |
| `scripts/git-amend-date.sh` | `git amend-date` help, verification dispatch, commit selection and duration parsing using the shared age parser |
| `scripts/git-amend-date.py` | Verifies commit chronology or previews, confirms and rewrites commit dates; refuses signed commits and older merge rewrites |
| `scripts/install-zsh-plugins.sh` | Clone or pull oh-my-zsh and custom plugins — called by both `applications.sh` and `update.sh` |
| `scripts/audit.sh` | Read-only drift detection — compares repo declarations vs installed state |
| `scripts/audit-repo.sh` | Read-only repository triage: Git, stale branches, files, docs naming, tests and build, plus package checks that may use the network. Aliased as `audit-repo`; see [docs/audit-repo.md](docs/audit-repo.md) |
| `scripts/audit-workspaces.py` | Size-ranked worktree report for `audit-repo --workspaces` |
| `scripts/dotfiles-install.sh` | Safe-help entry point for `dotfiles-install`; checks the profile, reapplies links, then bootstraps tools without applying macOS preferences |
| `scripts/audit-skills.sh` | Skills drift detection, read-only under `audit.sh`; repair flags never touch real content or foreign links. See [docs/agent-skills.md](docs/agent-skills.md) |
| `agents/AGENTS.md` | Personal global agent instructions — symlinked into each installed tool's global instruction file |
| `scripts/sync-agent-instructions.sh` | Links `agents/AGENTS.md` into each installed agent's global instruction file, never overwriting existing content; run by setup and update |
| `scripts/lib/agent-instructions.sh` | Shared target list and link-state detection for the instruction sync and audit |
| `agents/skills/` | Skills authored in this repository — synced into `~/.agents/skills/` and then linked to installed agent providers |
| `agents/skills/cadence.txt` | Repo-authored skills with a cadence (`skill-name\|scope\|days`), shown by `dotfiles-due` |
| `agents/skills/skills.txt` | Third-party skills installed on every machine; `(work)` and `(personal)` entries go to profile-dependent collections in `~/.local/share/dotfiles/`. Machine-specific skills stay local and unlisted |
| `agents/skills/sources.txt` | Optional `~/path` skill directories owned by other repositories, linked like repo-authored skills |
| `agents/mcp/personal.json` | MCP servers for Copilot's clean home; servers with the same name are replaced on sync, others are kept and reported |
| `scripts/sync-agent-skills.sh` | Links repo-authored skills, unlinks removed ones and installs, moves or removes `skills.txt` entries by scope and profile, never overwriting existing names; `--update` updates the collections |
| `scripts/lib/skills-utils.sh` | Shared skills name/manifest validation and conservative link/cleanup helpers |
| `scripts/ensure-pm-config.sh` | Sets global release-age cooldowns for npm, pnpm and Bun |
| `scripts/corepack-defaults.sh` | Updates corepack's global pnpm/Yarn defaults within their major, honouring the cooldown, and reports newer majors; called by `update.sh`, reported by `audit.sh` via `scripts/lib/corepack-defaults.sh` |
| `scripts/install-node.sh` | Install a Node version via fnm, migrate globals, enable corepack and remove older same-major versions |
| `scripts/update-node-versions.sh` | Update other installed Node majors, their npm and globals within the cooldown; called by `update.sh` |
| `scripts/npm-globals-diff.sh` | Diff global npm packages between two node versions |
| `scripts/npm-release-age.sh` | Check days since release for an npm package or version |
| `scripts/package-manager/` | Package manager scripts — invoked via `pm`, `pmx`, `pmu`, `pmi`, `pmr`, `pml`, `pmc`, `pma` shell commands |
| `scripts/package-manager/_detect-pm.sh` | Sourced by `run.sh` and `bash/aliases` — detects bun, pnpm or npm for the current project |
| `scripts/package-manager/deps.sh` | Read-only completion helper listing dependencies `pmu` or `pmr` can act on |
| `scripts/package-manager/audit.sh` | Audit/fix wrapper — `pma`; pnpm uses `--fix` on v10 and `--fix=update` on v11+, and only does a deep lockfile refresh with `--deep` |
| `scripts/package-manager/clean.sh` | Cleanup wrapper (`pmc`): removes unused pnpm catalog entries and empty manifest sections |
| `scripts/package-manager/install.sh` | Install wrapper (`pmi`), workspace-aware for pnpm |
| `scripts/package-manager/remove.sh` | Remove wrapper (`pmr`), workspace-aware for pnpm; errors on ambiguous declarations |
| `scripts/package-manager/link.sh` | Link wrapper (`pml`): links a local library into an npm or pnpm 11+ project; `--undo` restores it |
| `scripts/package-manager/run.sh` | Entry point — auto-detects bun, pnpm or npm from `packageManager` field / lockfile; dispatches to the appropriate update script |
| `scripts/package-manager/_update-lib.sh` | Shared logic: semver, cooldown, display, write-back, workspace scanning |
| `scripts/package-manager/pnpm-update.sh` | pnpm wrapper — catalog read/write, `pnpm outdated`, augmentation |
| `scripts/package-manager/npm-update.sh` | npm wrapper — workspace detection, `npm outdated`, augmentation, reads cooldown from project and global `~/.npmrc` |
| `scripts/package-manager/bun-update.sh` | bun wrapper — `bun outdated`, augmentation, reads cooldown from `bunfig.toml` or `~/.bunfig.toml` |
| `scripts/tests/` | Isolated shell-script regression tests, plus tests for scripts shipped by repo-authored skills — run with `python3 scripts/run-tests.py` |
| `scripts/run-tests.py` | Runs `scripts/tests` in parallel batches with an isolated `DOTFILES_STATE_HOME`, and fails on skips, missing tests or writes to the real run log. Development script, no alias |
| `scripts/lib/clean-targets.sh` | Shared generated-artifact lists and matching patterns for cleanup, clean-copy, repository-audit, and branch-pruning scripts |
| `scripts/lib/filesystem.py` | Shared cloud-safe filesystem metadata, sizing, cache paths and report warnings, used by file reports and cleanup commands |
| `scripts/lib/agent_storage.py` | Metadata-only agent storage locations, symlink- and cloud-safe metadata reads and the `clean-agents --inspect` report |
| `scripts/search.py` | Ripgrep-backed search that skips clean targets and shortens long lines |
| `scripts/symlink.py` | Create a symbolic link to an existing folder with an absolute target; never replace an existing destination |
| `scripts/zoxide-command.py` | Shared zoxide lookup for `zla`, `zcode`, `zopen` and `zfork` |
| `scripts/prune-branches.sh` | Delete remotely confirmed stale branches and their worktrees after confirmation; never deletes never-pushed branches. Aliased as `prune-branches`; see [docs/prune-branches.md](docs/prune-branches.md) |
| `scripts/lib/stale-branches.sh` | Shared stale-branch and worktree classification for `prune-branches.sh` and the read-only section in `audit-repo.sh` |
| `scripts/wipe-clean.sh` | Delete known build artifacts and dependency folders from the current directory, optionally filtered with --older-than. Aliased as `wipe-clean` |
| `scripts/wipe-clean-preview.py` | Filters and previews wipe-clean's targets by age and size; unreadable metadata aborts cleanup |
| `scripts/wipe.sh` | Delete every file or folder with a given name below the current directory, skipping `node_modules` and `.git`. Aliased as `wipe` |
| `scripts/nosync.py` | Mark folders to keep out of iCloud sync, or inspect which are marked, by name, Git ignore rules or clean targets. Invoked by `nosync` |
| `scripts/copy-clean.sh` | Clone-copy or ZIP a directory without the `wipe-clean` artifacts. Aliased as `copy-clean` |
| `scripts/lib/command-line-tools.sh` | Command Line Tools check (via `brew doctor`) and update through Software Update; used by `update.sh` and `audit.sh` |
| `scripts/lib/output.sh`, `scripts/lib/output.py` | Shared terminal output style for Bash and Python scripts; `scripts/tests/test_output.py` checks both print the same bytes. See [docs/writing-scripts.md](docs/writing-scripts.md) |
| `scripts/files.py` | Read-only `files` reports: counts, large, changed, sizes, empty, types, duplicates, developer caches and leftovers. See [docs/files.md](docs/files.md) |
| `scripts/clean-agents.py` | Agent storage inspection and confirmed cleanup of older Copilot packages and, with `--only`, older Copilot and Codex chats; keeps anything in use or pinned. See [docs/cleanup.md](docs/cleanup.md) |
| `scripts/lib/codex_app_server.py` | Shared client for `codex app-server` (JSON-RPC over stdio), used by `codex-resume` and `clean-agents` |
| `scripts/lib/chat_cleanup.py` | Plans and applies confirmed chat cleanup for `clean-agents`; keeps in-use, named, scheduled, pinned and subagent chats |
| `scripts/lib/copilot-sessions.mjs` | Node bridge to the installed Copilot runtime's session API: `checkInUse` and exact-ID `bulkDelete`, reading a JSON request on stdin |
| `scripts/clean-caches.py` | Global cache cleanup for explicitly selected caches after confirmation; never touches agent, Docker or temp storage. Invoked by `clean-caches` |
| `scripts/prune-age.py` | Retention-age check for `prune-branches --older-than` |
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

## Rules

- **Symlinks are live** — editing a linked file in this checkout changes the machine's configuration before staging or committing. Run Bash entry points with `bash`, not `source` from zsh.
- **Never commit generated or cache files** — `.zcompdump`, `.zwc` and similar are machine-specific and gitignored
- **All changes must be portable** — must work across Apple Silicon Macs running macOS 26.7 or newer, not just the current machine. Intel support is out of scope. Bash scripts must work with macOS's bundled Bash 3.2.
- **Zsh config lives in modules** in `zsh/conf.d/`, sourced in order by `zsh/zshrc`: add settings to the module they belong to, or create a module for a new tool or topic and add its `source` line to `zsh/zshrc`.
- **Writing or changing a script or user-facing command** — read [docs/writing-scripts.md](docs/writing-scripts.md) first; it sets the shared output style and how command help is kept current.
- **Shell commands with logic or flags live in scripts** — `bash/aliases` keeps a one-line function that calls the script with `"$@"`; only functions that must change the current shell, such as `cd`, or pass straight through to another tool, such as `pm` and `pmx`, stay inline. Each script handles `-h`/`--help` before anything else, printing a `Usage:` line and each flag on an indented `  -x, --flag  description` line, then exits 0 without side effects. List the command in `dotfiles_commands` in `zsh/conf.d/completions.zsh`; zsh completes its flags from that help, and `flag-highlight.zsh` marks flags the help does not list in red.
- **The `pm*` commands support every pnpm version from 10.29**, the oldest one a project still pins, not just the newest release of each major. Raise the floor only when the owner agrees. A feature that needs a newer pnpm must be opt-in, check `pnpm --version`, and fail with a clear message on older pnpm, as `pmu --actions` does. When behaviour differs between versions, test each one.
- **Keep machine-local settings for repo scripts** in `~/.config/dotfiles/`, outside Git. Use a different path only when the tool requires it (`~/.zshrc_local`, `~/.gitconfig_local*`).
- **Machine profile** lives in `~/.config/dotfiles/profile`, never in Git. Load it through `scripts/machine-profile.sh`; conditional Brewfile entries use the exported `DOTFILES_PROFILE` for automatic installation only. Update and sync installed tools on either profile, regardless of their intended profile; never uninstall them automatically.
- **Local machine overrides** belong in `~/.zshrc_local` (shell) and `~/.gitconfig_local` (git) — these files are intentionally untracked. Run `scripts/setup-git-local.sh` to generate the git local config interactively.
- **Git identity is directory-based** — global default is the personal email; `~/.config/dotfiles/folder-contexts` lists work folders and personal exceptions, and `work-context` generates the managed includeIf block in `~/.gitconfig_local` from it. Never edit that block by hand. Never hardcode emails in tracked files — `setup-git-local.sh` prompts for work email and reads the personal identity from the effective global Git configuration (`git config --global user.email` and `user.name`).
- **After making changes** that affect symlinks, brew formulae, plugins, or npm globals — run `bash scripts/audit.sh` to verify the repo and installed state are consistent
- **After installing or removing skills** via `npx skills` — run `bash scripts/audit-skills.sh --fix-symlinks` to sync symlinks across all preferred agent providers
- **Repo-authored skills** belong in `agents/skills/` and are linked with `bash scripts/sync-agent-skills.sh`. Existing names are conflicts and must never be overwritten automatically.
- **Skill command reuse** — repo-authored skills may use this repository's commands instead of duplicating their logic. Only skills explicitly intended for standalone distribution must avoid dotfiles dependencies. Reuse does not expand the task's execution, network or change permissions; report missing tools and access failures instead of installing tools or bypassing restrictions.
- **Integrations with other tools' internals** — code that relies on another tool's internal API, file format or undocumented behaviour (such as Copilot's SDK or Codex's app server) gets a read-only row in the [tool updates review's live checks](roadmap/tool-updates-review.md#live-checks); remove the row when the integration goes. Unit tests use fakes and cannot notice upstream changes.
- **Agent learning loop** — when a substantive correction or failed check reveals a reusable agent mistake, fix the durable layer: a behavior test/check, repository instruction, or skill; add a focused skill eval when the failure concerns a skill. Keep only the generalized failure pattern, not private conversation transcripts. See [the skill eval and feedback loop](docs/agent-skills.md#eval-and-feedback-loop); defer out-of-scope work to the roadmap.
- **Command guidance** stays in `agents/skills/dotfiles/`, one reference file per command; other skills may consult those references. The `dotfiles` skill itself still loads only when the user says "dotfiles", and runs a command only on a direct request, previewing before any change.
- **Repo-authored skills must support repositories with and without a remote** — where a skill compares against the default branch, use the remote-tracking ref (e.g. `origin/main`) when a remote exists, and the local default branch in local-only repositories.
- **Global agent instructions** belong in `agents/AGENTS.md`, never in a tool-specific global file. Keep it short and free of repository-specific rules.
- **Skills owned by another repository** stay in that repository; list its skill directory as `~/path` in `agents/skills/sources.txt` instead of copying the skill here.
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
