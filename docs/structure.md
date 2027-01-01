# Repository structure

What each file in this repository is for. [AGENTS.md](../AGENTS.md) keeps a
short folder map; this table has the detail. Add, move or remove rows together
with the files they describe; `test_every_script_is_listed_in_structure_doc`
in `scripts/tests/test_repo_rules.py` checks that every script is listed.

Scripts behind a shell command need no row: `bash/aliases` names the script,
and the command's description lives in `scripts/lib/command_help.py`
(`dotfiles-help` shows it). List such a script here only when it has another
role, such as being sourced by other scripts.

| Path | Purpose |
|------|---------|
| `install` | Dotbot entry point — run this to apply the dotfiles |
| `install.conf.yaml` | Dotbot symlink map |
| `zsh/zshrc` | Main zsh config — sources conf.d modules, installer-managed tool blocks, and local overrides |
| `zsh/conf.d/` | Zsh config modules, sourced in order by `zsh/zshrc` |
| `zsh/zlogin` | Login shell config (runs after zshrc) — compiles compdump, propagates PATH to launchd |
| `Brewfile` | Homebrew formula/cask declarations — source of truth for brew packages; used by `applications.sh` and `update.sh` via `brew bundle --file` |
| `scripts/machine-profile.sh` | Read, choose, or change the machine-local personal/work profile; also sourced by setup, updates, and audit |
| `docs/codex-resume.md` | Full `codex-resume` usage: scheduling, chat targeting, queue delivery, `--recurring`, requirements; the README keeps a short summary |
| `scripts/agent-awake-daemon.sh` | Root helper for agent-awake, run by a LaunchDaemon: toggles sleep from the holds and schedules requested wakes. Self-contained; never writes the user's files |
| `scripts/lib/agent_awake.py` | Shared agent-awake paths and the wake-request API used by `codex-resume` |
| `scripts/lib/agent_sessions.py` | Shared agent session paths, title lookup and reverse transcript readers, used by `agent-sessions` and `agent-awake` |
| `scripts/lib/copilot_homes.py` | Chooses a folder's Copilot home: on work Macs `~/.copilot` for work folders and a clean home in `~/.local/share/dotfiles/copilot-clean` for personal and unlisted ones; an exported `COPILOT_HOME` wins |
| `scripts/copilot-home.py` | Prints the Copilot home for a folder; called by the `copilot` and `cplt` wrappers in `zsh/conf.d/agent-sessions.zsh`. Internal, no alias |
| `scripts/sync-copilot-clean-home.py` | Sets up the clean Copilot home on work Macs (skill folders, `agents/mcp/personal.json`, agent-awake hooks); `--check` feeds the audit. Run by setup and update |
| `scripts/lib/agent_chats.py` | Read-only saved-chat metadata for `clean-agents --chats` |
| `scripts/lib/processes.py` | Strict process metadata snapshot shared by agent activity tracking, session reporting and cleanup; callers retain their own failure policy |
| `scripts/lib/run_cadence.py` | Locked run log in `~/.local/state/dotfiles/runs.jsonl`: the recorder the cadence commands call at completion (`record ITEM OUTCOME [--repo PATH]` from Bash) and the repository keying `dotfiles-due` reads. `DOTFILES_STATE_HOME` replaces the state folder in tests |
| `scripts/skill-evals.py` | Run repo-authored skill evals in isolated Copilot CLI sessions with and without the skill, and with `--grade` grade and compare the arms; `rules` tests instruction rules from `agents/rule-evals/` with and without each rule. Results go to `~/.cache/dotfiles/skill-evals/`. Without a skill it lists cases. Development script, no alias; see [docs/agent-skills.md](agent-skills.md) |
| `docs/writing-scripts.md` | Agent guide for writing scripts and commands: shared output style and keeping command help current. Linked from Rules |
| `docs/` (other pages) | Detailed reference that would make the README too long: `audit-repo.md`, `prune-branches.md`, `package-managers.md`, `structure.md`, `agent-skills.md`, `agent-awake.md`, `cleanup.md`, `dotfiles-due.md`, `machine-events.md`. The README keeps a summary of each and links to it; update both when behaviour changes |
| `scripts/lib/tool-updates.sh` | Shared custom update/sync routines for installed tools on either profile; standard Homebrew tools only need a Brewfile declaration |
| `bash/aliases` | Shell aliases (sourced by zshrc) |
| `bash/bashrc` | Bash config |
| `bash/inputrc` | Readline config |
| `git/gitconfig` | Git aliases, settings, user config — global default email is personal; machine-local overrides via `~/.gitconfig_local` |
| `git/gitignore_global` | Global gitignore |
| `ssh/config` | SSH host config |
| `scripts/setup-git-local.sh` | Interactive setup of the untracked machine-local Git identity files (`~/.gitconfig_local_work`, `_personal`, with `dotfiles.context` markers) and, on first setup, the work folder; called by `applications.sh` |
| `scripts/lib/folder_contexts.py` | Parses `~/.config/dotfiles/folder-contexts` (most specific folder wins), plans and writes the generated includeIf block in `~/.gitconfig_local` and identity markers; small internal CLI for setup |
| `scripts/lib/command_help.py` | Shared command registry: descriptions, cautions and examples used by `--help`, the cheat sheet and completion |
| `scripts/history-delete.zsh` | Sourced by `history-delete`: deletes a numbered event from the current zsh's history |
| `scripts/history-delete.py` | Helper for history-delete: atomically rewrites saved history under zsh's lock-file convention |
| `scripts/git-amend-date.sh` | `git amend-date` help, verification dispatch, commit selection and duration parsing using the shared age parser |
| `scripts/git-amend-date.py` | Verifies commit chronology or previews, confirms and rewrites commit dates; refuses signed commits and older merge rewrites |
| `scripts/install-zsh-plugins.sh` | Clone or pull oh-my-zsh and custom plugins — called by both `applications.sh` and `update.sh` |
| `scripts/audit-workspaces.py` | Size-ranked worktree report for `audit-repo --workspaces` |
| `scripts/audit-skills.sh` | Skills drift detection, read-only under `audit.sh`; repair flags never touch real content or foreign links. See [docs/agent-skills.md](agent-skills.md) |
| `agents/AGENTS.md` | Personal global agent instructions — symlinked into each installed tool's global instruction file |
| `scripts/sync-agent-instructions.sh` | Links `agents/AGENTS.md` into each installed agent's global instruction file, never overwriting existing content; run by setup and update |
| `scripts/lib/agent-instructions.sh` | Shared target list and link-state detection for the instruction sync and audit |
| `agents/skills/` | Skills authored in this repository — synced into `~/.agents/skills/` and then linked to installed agent providers |
| `agents/skills/cadence.txt` | Repo-authored skills with a cadence (`skill-name[:mode]\|scope\|days`), shown by `dotfiles-due` |
| `agents/skills/skills.txt` | Third-party skills installed on every machine; `(work)` and `(personal)` entries go to profile-dependent collections in `~/.local/share/dotfiles/`. Machine-specific skills stay local and unlisted |
| `agents/skills/sources.txt` | Optional `~/path` skill directories owned by other repositories, linked like repo-authored skills |
| `agents/mcp/personal.json` | MCP servers for Copilot's clean home; servers with the same name are replaced on sync, others are kept and reported |
| `scripts/sync-agent-skills.sh` | Links repo-authored skills, unlinks removed ones and installs, moves or removes `skills.txt` entries by scope and profile, never overwriting existing names; `--update` updates the collections |
| `scripts/lib/skills-utils.sh` | Shared skills name/manifest validation and conservative link/cleanup helpers |
| `scripts/ensure-pm-config.sh` | Sets global release-age cooldowns for npm, pnpm and Bun |
| `scripts/corepack-defaults.sh` | Updates corepack's global pnpm/Yarn defaults within their major, honouring the cooldown, and reports newer majors; called by `update.sh`, reported by `audit.sh` via `scripts/lib/corepack-defaults.sh` |
| `scripts/update-node-versions.sh` | Update other installed Node majors, their npm and globals within the cooldown; called by `update.sh` |
| `scripts/package-manager/` | Package manager scripts — invoked via `pm`, `pmx`, `pmu`, `pmi`, `pmr`, `pml`, `pmc`, `pma` shell commands |
| `scripts/package-manager/_detect-pm.sh` | Sourced by `run.sh` and `bash/aliases` — detects bun, pnpm or npm for the current project |
| `scripts/package-manager/deps.sh` | Read-only completion helper listing dependencies `pmu` or `pmr` can act on |
| `scripts/package-manager/_update-lib.sh` | Shared logic: semver, cooldown, display, write-back, workspace scanning |
| `scripts/package-manager/pnpm-update.sh` | pnpm wrapper — catalog read/write, `pnpm outdated`, augmentation |
| `scripts/package-manager/npm-update.sh` | npm wrapper — workspace detection, `npm outdated`, augmentation, reads cooldown from project and global `~/.npmrc` |
| `scripts/package-manager/bun-update.sh` | bun wrapper — `bun outdated`, augmentation, reads cooldown from `bunfig.toml` or `~/.bunfig.toml` |
| `scripts/tests/` | Isolated shell-script regression tests, plus tests for scripts shipped by repo-authored skills — run with `python3 scripts/run-tests.py` |
| `scripts/run-tests.py` | Runs `scripts/tests` in parallel batches with an isolated `DOTFILES_STATE_HOME`, and fails on skips, missing tests or writes to the real run log. Development script, no alias |
| `scripts/lib/clean-targets.txt` | The shared generated-artifact list, one entry per line; a trailing `/` marks a folder. Read by `clean-targets.sh` and `filesystem.clean_targets()` |
| `scripts/lib/clean-targets.sh` | Bash arrays and matching patterns built from `clean-targets.txt`, for cleanup, clean-copy, repository-audit, and branch-pruning scripts |
| `scripts/lib/filesystem.py` | Shared cloud-safe filesystem metadata, sizing, cache paths and report warnings, used by file reports and cleanup commands |
| `scripts/lib/agent_storage.py` | Metadata-only agent storage locations, symlink- and cloud-safe metadata reads and the `clean-agents --inspect` report |
| `scripts/lib/stale-branches.sh` | Shared stale-branch and worktree classification for `prune-branches.sh` and the read-only section in `audit-repo.sh` |
| `scripts/wipe-clean-preview.py` | Filters and previews wipe-clean's targets by age and size; unreadable metadata aborts cleanup |
| `scripts/lib/command-line-tools.sh` | Command Line Tools check (via `brew doctor`) and update through Software Update; used by `update.sh` and `audit.sh` |
| `scripts/lib/output.sh`, `scripts/lib/output.py` | Shared terminal output style and single-key y/N prompt for Bash and Python scripts; `scripts/tests/test_output.py` checks both print the same bytes. See [docs/writing-scripts.md](writing-scripts.md) |
| `scripts/lib/claude_limits.py` | Reads Claude's 5-hour and weekly limits through the signed-in Claude Code CLI without sending a message; `codex-resume` records new ones as machine events |
| `scripts/lib/mac_status.py` | This Mac's current status for other local apps, `~/.local/state/machine-events/status.json`, and the only fields it accepts. `codex-resume`'s recurring check writes it; format in [docs/machine-events.md](machine-events.md#mac-status) |
| `scripts/lib/machine_events.py` | General log of events on this Mac that other local apps may read, `~/.local/state/machine-events/events.jsonl`, and the only event types and fields it accepts. Any command can record to it; format in [docs/machine-events.md](machine-events.md) |
| `scripts/lib/local_files.py` | The list of files the dotfiles keep on a Mac outside Git, with purpose, backup plan and short log names; read by `dotfiles-status` and checked by `test_repo_rules.py` |
| `scripts/lib/codex_app_server.py` | Shared client for `codex app-server` (JSON-RPC over stdio), used by `codex-resume` and `clean-agents` |
| `scripts/lib/chat_cleanup.py` | Plans and applies confirmed chat cleanup for `clean-agents`; keeps in-use, named, scheduled, pinned and subagent chats |
| `scripts/lib/copilot-sessions.mjs` | Node bridge to the installed Copilot runtime's session API: `checkInUse` and exact-ID `bulkDelete`, reading a JSON request on stdin |
| `scripts/prune-age.py` | Retention-age check for `prune-branches --older-than` |
| `scripts/lib/file_sizes.py` | Native macOS `getattrlistbulk` directory reader used by `files sizes`; batches file-byte metadata without per-file stat calls or compiled helpers |
| `scripts/lib/age.sh` | Command-line duration helpers (`2h15m`, `1w2d`) for Bash scripts; `filesystem.age_arg` parses the same syntax in Python |
| `scripts/lib/pm-utils.sh` | Shared package-manager cooldown duration and configuration parsing helpers, also used by repository audit; sources `age.sh` |
| `scripts/lib/cache_cleaners.py` | Shared configured cache discovery, native cleaners and cleanup previews, used by `files caches --include-configured` and `clean-caches` |
| `scripts/lib/orphan_caches.py` | Recognised conventional orphan-cache artifact plans and descriptor-anchored deletion; preserves Go fuzz inputs and unknown entries |
| `macos/applications.sh` | Bootstrap script — installs brew formulae and tools |
| `macos/install.sh` | Full machine setup entry point (calls applications.sh etc.) |
| `iterm/com.googlecode.iterm2.plist` | iTerm2 preferences |
| `hushlogin` | Suppresses the "last login" message in terminal |
| `fonts.zip` | Fonts used by terminal/editor |
