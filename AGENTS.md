# Agent Instructions

## What this repo is

A dotfiles repository managed by [dotbot](https://github.com/anishathalye/dotbot). Its purpose is to set up an Apple Silicon Mac for development and general use — bootstrapping tools, shell config, git, SSH, and system preferences. Running `./install` reads `install.conf.yaml` and creates symlinks from `~` to files in this repo (e.g. `~/.zshrc` → `~/.dotfiles/zsh/zshrc`). The repo is shared across multiple macOS machines via git.

## Structure

| Path | Contents |
|------|----------|
| `install`, `install.conf.yaml`, `dotbot/` | Dotbot entry point, its symlink map and the pinned Dotbot submodule |
| `zsh/` | `zshrc` sources the modules in `zsh/conf.d/` in order; `zlogin` runs after it for login shells |
| `bash/` | `aliases` (the shell commands, sourced by zshrc), `bashrc`, `inputrc` |
| `git/`, `ssh/` | Global Git config and ignore file; SSH host config |
| `macos/` | Machine setup (`install.sh`, `applications.sh`), `update.sh` (dotfiles-update) and `osxdefaults.sh` |
| `Brewfile` | Homebrew packages, the source of truth for `brew bundle` |
| `scripts/` | The command scripts behind `bash/aliases`, plus setup, sync and audit scripts |
| `scripts/lib/` | Shared Bash and Python libraries, including `output.sh`/`output.py` and the command help registry `command_help.py` |
| `scripts/package-manager/` | The `pm*` commands: package-manager detection, updates, installs, links and audits |
| `scripts/tests/`, `scripts/run-tests.py` | Isolated regression tests and their runner |
| `agents/` | Global agent instructions (`AGENTS.md`), repo-authored skills and skill manifests (`skills/`), MCP servers (`mcp/`) and rule evals |
| `docs/` | Detailed reference pages; the README keeps a summary of each and links to it, so update both when behaviour changes |
| `roadmap/`, `ROADMAP.md` | Planned work and recurring reviews |
| `iterm/`, `fonts.zip`, `hushlogin` | iTerm2 preferences, terminal fonts, and the file that hides the last-login message |

For what each file does, read [docs/structure.md](docs/structure.md), or
search; `dotfiles-help` describes the shell commands. When adding, moving or
removing a script, update its row there, unless a command registered in
`scripts/lib/command_help.py` runs it.

## Rules

- **Symlinks are live** — editing a linked file in this checkout changes the machine's configuration before staging or committing. Run Bash entry points with `bash`, not `source` from zsh.
- **Never commit generated or cache files** — `.zcompdump`, `.zwc` and similar are machine-specific and gitignored
- **All changes must be portable** — must work across Apple Silicon Macs running macOS 27.3 or newer, not just the current machine. Intel support is out of scope. Bash scripts must work with macOS's bundled Bash 3.2.
- **Zsh config lives in modules** in `zsh/conf.d/`, sourced in order by `zsh/zshrc`: add settings to the module they belong to, or create a module for a new tool or topic and add its `source` line to `zsh/zshrc`.
- **Writing or changing a script or user-facing command** — read [docs/writing-scripts.md](docs/writing-scripts.md) first; it sets the shared output style and how command help is kept current.
- **Shell commands with logic or flags live in scripts** — `bash/aliases` keeps a one-line function that calls the script with `"$@"`; only functions that must change the current shell, such as `cd`, or pass straight through to another tool, such as `pm` and `pmx`, stay inline. Each script handles `-h`/`--help` before anything else, printing a `Usage:` line and each flag on an indented `  -x, --flag  description` line, then exits 0 without side effects. List the command in `dotfiles_commands` in `zsh/conf.d/completions.zsh`; zsh completes its flags from that help, and `flag-highlight.zsh` marks flags the help does not list in red.
- **The `pm*` commands support every pnpm version from 10.29**, the oldest one a project still pins, not just the newest release of each major. Raise the floor only when the owner agrees. A feature that needs a newer pnpm must be opt-in, check `pnpm --version`, and fail with a clear message on older pnpm, as `pmu --actions` does. When behaviour differs between versions, test each one.
- **Keep machine-local settings for repo scripts** in `~/.config/dotfiles/`, outside Git. Use a different path only when the tool requires it (`~/.zshrc_local`, `~/.gitconfig_local*`).
- **Files a command keeps on the Mac** go in fixed places: settings as above, state in `~/.local/state/dotfiles/`, caches in `~/.cache/dotfiles/` and logs in `~/Library/Logs/<command>.log`. List each one in `scripts/lib/local_files.py`, which `dotfiles-status` shows. Things that happen on the Mac and that other local apps may show go in the machine event log through `scripts/lib/machine_events.py`; read [docs/machine-events.md](docs/machine-events.md) before adding an event.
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
| Every script in `scripts/`, `scripts/lib/`, `scripts/package-manager/` and `macos/` is listed in [docs/structure.md](docs/structure.md) or run by a command registered in `command_help.py` | `test_every_script_is_listed_in_structure_doc` |
| Every file the scripts and shell config keep on the Mac outside Git is listed in `scripts/lib/local_files.py` | `test_local_files_are_registered` |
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
