#!/usr/bin/env python3
"""A read-only, searchable reference for custom shell commands."""

import argparse
from dataclasses import dataclass
import shutil
import sys
import textwrap

sys.dont_write_bytecode = True
import output


HELP = """Usage: dotfiles-help [topic | command | search words] [options]
       pmh [command | search words] [options]

{summary}

pmh shows the packages topic.
Use a command name for examples and cautions, or search by what you want to do.

  -h, --help  Show this help
  --packages  Limit results to package-manager commands
  --agent-guide  Show commands supported by the dotfiles skill, with script and reference paths
  --list      List completion candidates as name:description, one per line

{examples}

Each script command also has its own --help. pm -h is native manager help.
"""

TOPICS = {
    "packages": "Package-manager commands",
    "node": "Node versions and global packages",
    "files": "Inspect and copy files",
    "cleanup": "Clean caches, artifacts and branches",
    "repos": "Repositories and roadmaps",
    "agents": "Agent sessions, sleep and scheduling",
    "setup": "Machine setup and maintenance",
    "shell": "Everyday shell shortcuts",
    "git": "Useful configured Git aliases",
    "zsh": "Interactive shell and fuzzy-finder tips",
}


@dataclass(frozen=True)
class Cadence:
    """A recurring maintenance item: the command, or one of its targets, run every `days`.

    `scope` is `machine` or `repo`. `run` is the command line that counts as a run, including any
    flags it needs. `requires` names an executable without which the item does not apply to a Mac.
    """
    scope: str
    days: int
    run: str
    target: str = ""
    requires: str = ""


@dataclass(frozen=True)
class Command:
    name: str
    topic: str
    purpose: str
    caution: str
    examples: tuple[str, ...]
    changes: bool = False
    group: str = ""
    agent_run: str = ""
    agent_reference: str = ""
    cadence: tuple[Cadence, ...] = ()


COMMANDS = (
    Command("pm", "packages", "Run a project's detected npm, pnpm or Bun",
            "Passes arguments straight through; pm -h is native help, not wrapper help.",
            ("pm run dev", "pm -h"), True),
    Command("pmx", "packages", "Download and execute a package without adding a dependency",
            "Runs package code through npx, pnpm dlx or bunx; it may download to a cache.",
            ("pmx prettier --check .",), True),
    Command("pmi", "packages", "Install dependencies or add a package",
            "Changes dependencies. In pnpm workspaces, --root explicitly selects the root.",
            ("pmi", "pmi -D typescript", "pmi react@19"), True),
    Command("pmr", "packages", "Remove a dependency",
            "Changes dependencies; ambiguous pnpm workspace targets fail rather than guessing.",
            ("pmr lodash", "pmr --root lodash"), True),
    Command("pmu", "packages", "Preview or apply dependency updates with release-age cooldowns",
            "Asks before applying; --yes skips confirmation. --major permits breaking updates; --actions needs pnpm 12.7+.",
            ("pmu --dry-run", "pmu react", "pmu --major", "pmu --actions"), True,
            agent_run="bash ~/.dotfiles/scripts/package-manager/run.sh",
            agent_reference="references/package-managers.md"),
    Command("pml", "packages", "Try changes in a local library, then undo the link",
            "Changes dependency links. Supports npm and pnpm 11+; undo before committing.",
            ("pml ../library", "pml --undo ../library"), True),
    Command("pmc", "packages", "Clean manifest clutter and unused pnpm catalog entries",
            "Can change manifests and catalogs; preview first.",
            ("pmc --dry-run", "pmc"), True),
    Command("pma", "packages", "Audit vulnerabilities and apply supported fixes",
            "Applies fixes immediately by default; Bun only reports. --deep refreshes the pnpm lockfile.",
            ("pma --dry-run", "pma"), True,
            agent_run="bash ~/.dotfiles/scripts/package-manager/audit.sh",
            agent_reference="references/package-managers.md"),
    Command("pmh", "packages", "Remember the package-manager wrappers",
            "Read-only. A shortcut for dotfiles-help --packages.",
            ("pmh", "pmh pml", "pmh update")),
    Command("install-node", "node", "Install a Node version and migrate global packages",
            "Changes fnm installations and removes older same-major versions.",
            ("install-node lts", "install-node 22"), True),
    Command("npm-globals-diff", "node", "Compare global npm packages between Node versions",
            "Read-only; the second version defaults to the current Node.",
            ("npm-globals-diff 22", "npm-globals-diff lts 22")),
    Command("npm-release-age", "node", "Check how recently an npm package was released",
            "Read-only; queries the npm registry.",
            ("npm-release-age react", "npm-release-age react@19 --all")),
    Command("files", "files", "Find disk space usage, large files, duplicates and leftovers",
            "Read-only, including files caches and files leftovers; never deletes anything. "
            "--clean skips generated artifacts and Enonic node storage; --clean-git also skips Git metadata. "
            "Leftovers matches mktemp/workspace names, agent logs and Claude Desktop sessions, "
            "not project agent configuration.",
            ("files sizes", "files large -r", "files duplicates -r", "files caches",
             "files caches --include-configured", "files leftovers")),
    Command("nosync", "files", "Inspect or prevent iCloud syncing for folders",
            "Changes folder attributes unless --inspect is given. --gitignore uses Git ignore rules; "
            "--clean-targets uses the shared generated-directory list. Both support --exclude "
            "to omit exact relative paths and their contents.",
            ("nosync --inspect", "nosync node_modules",
             "nosync --gitignore --inspect",
             "nosync --clean-targets --exclude .venv --inspect"), True),
    Command("symlink", "files", "Create a symbolic link to an existing folder",
            "Creates a link with an absolute target; refuses an existing destination, including folders and broken links.",
            ("symlink ~/Developer/my-project ~/Desktop/my-project",), True),
    Command("copy-clean", "files", "Copy or ZIP a project without generated artifacts",
            "Creates a copy or archive; excludes the artifacts also targeted by wipe-clean.",
            ("copy-clean", "copy-clean --zip", "copy-clean --ignore-git"), True),
    Command("clean-caches", "cleanup", "Preview global developer caches and select cleaners",
            "Deletes selected caches after confirmation. Expensive cleaners require --deep.",
            ("clean-caches --dry-run", "clean-caches --only npm,pnpm"), True,
            cadence=(Cadence("machine", 30, "clean-caches --only <names>"),)),
    Command("clean-docker", "cleanup", "Inspect Docker storage and clean selected cache, images or stopped containers",
            "Deletes only selected categories after confirmation. Volumes are always retained. "
            "unused-images also removes unused tagged images; later runs may need pulling or rebuilding. "
            "stopped-containers deletes writable container data.",
            ("clean-docker --inspect", "clean-docker --dry-run",
             "clean-docker --only build-cache --older-than 30d",
             "clean-docker --only unused-images --dry-run",
             "clean-docker --only stopped-containers --older-than 30d --dry-run"), True,
            cadence=(Cadence("machine", 30, "clean-docker --only build-cache", "build-cache", "docker"),
                     Cadence("machine", 30, "clean-docker --only dangling-images", "dangling-images", "docker"))),
    Command("clean-agents", "cleanup", "Inspect agent storage, clean older chats and older Copilot packages",
            "Chat cleanup deletes Copilot chats (copy in the Trash) and archives Codex threads after "
            "confirmation. Package cleanup requires closed Copilot sessions and updates.",
            ("clean-agents --inspect", "clean-agents --inspect --agent claude",
             "clean-agents --chats --older-than 30d",
             "clean-agents --chats --older-than 30d --protection",
             "clean-agents --chats --agent codex --verbose",
             "clean-agents --dry-run --only copilot-chats --older-than 30d",
             "clean-agents --dry-run --only copilot-chats --older-than 30d --project .",
             "clean-agents --dry-run --only copilot-chats --older-than 30d --context personal",
             "clean-agents --chats --folders --missing-folder",
             "clean-agents --only codex-chats --older-than 30d",
             "clean-agents --dry-run", "clean-agents --only copilot-packages",
             "clean-agents --dry-run --keep-version 1.0.104"), True,
            cadence=(
                Cadence("machine", 30, "clean-agents --only copilot-packages", "copilot-packages", "copilot"),
                Cadence("machine", 30, "clean-agents --only copilot-chats --older-than 30d", "copilot-chats",
                        "copilot"),
                Cadence("machine", 30, "clean-agents --only codex-chats --older-than 30d", "codex-chats", "codex"),
            )),
    Command("wipe-clean", "cleanup", "Remove build artifacts and dependency folders",
            "Deletes after confirmation. Preview the paths first; --older-than limits by age.",
            ("wipe-clean --dry-run", "wipe-clean --older-than 30d"), True,
            cadence=(Cadence("repo", 90, "wipe-clean, from the repository root or a folder above it"),)),
    Command("wipe", "cleanup", "Delete nested files or folders matching a name",
            "Deletes immediately without confirmation; skips node_modules and .git.",
            ("wipe --help", "wipe '*.log' --file"), True),
    Command("prune-branches", "cleanup", "Preview stale Git branches and linked worktrees",
            "Fetches and asks before deleting. Never deletes never-pushed branches; preview first. "
            "Successful non-preview runs count for dotfiles-due with no age filter or one of 30 days or less.",
            ("prune-branches --dry-run", "prune-branches --older-than 30d"), True,
            agent_run="bash ~/.dotfiles/scripts/prune-branches.sh",
            agent_reference="references/prune-branches.md",
            cadence=(Cadence("repo", 30, "prune-branches"),)),
    Command("audit-repo", "repos", "Triage Git activity, workspaces, tests and dependencies",
            "Read-only on the repository; a fully completed audit is recorded for dotfiles-due. Audit, outdated and CI-result checks may use the network.",
            ("audit-repo", "audit-repo --workspaces", "audit-repo --skip-security", "audit-repo --offline"),
            agent_run="bash ~/.dotfiles/scripts/audit-repo.sh",
            agent_reference="references/audit-repo.md",
            cadence=(Cadence("repo", 30, "audit-repo"),)),
    Command("roadmaps", "repos", "Separate overdue, due-today and upcoming items; show acceptance, active and ready-to-start work",
            "Read-only by default; --sync writes generated indexes for explicitly supplied paths.",
            ("roadmaps", "roadmaps .", "roadmaps --check", "roadmaps --check --strict .",
             "roadmaps --sync ."), True,
            agent_run="python3 ~/.dotfiles/scripts/roadmaps.py",
            agent_reference="references/roadmaps.md"),
    Command("gclone", "repos", "Clone a Git repository and enter its folder",
            "Downloads the repository and changes the current directory.",
            ("gclone https://github.com/owner/repo.git",), True),
    Command("agent-sessions", "agents", "List tracked terminal sessions and restoration status",
            "Run agent-sessions without arguments to view the list. Read-only; does not resume or delete sessions.",
            ("agent-sessions",)),
    Command("agent-awake", "agents", "Keep the Mac awake while an agent works",
            "Opt-in per Mac. Installation adds agent hooks and a root helper; requires sudo.",
            ("agent-awake --status", "agent-awake --install"), True),
    Command("codex-resume", "agents", "Send or schedule a message to a Codex desktop chat",
            "Can start agent work. Scheduled and recurring runs create user LaunchAgents. "
            "--start-weekly-window can message an idle chat.",
            ("codex-resume --limits", "codex-resume --time 15:30"), True,
            agent_run="python3 ~/.dotfiles/scripts/codex-resume.py",
            agent_reference="references/codex-resume.md"),
    Command("dotfiles-help", "setup", "Find custom commands by topic, name or task",
            "Read-only; examples are printed, never executed. This is a curated reference, not every plugin command.",
            ("dotfiles-help", "dotfiles-help packages", "dotfiles-help disk space")),
    Command("dotfiles-audit", "setup", "Check installed tools against repository declarations",
            "Read-only; some version checks use the network.",
            ("dotfiles-audit",)),
    Command("dotfiles-due", "setup", "See which maintenance commands and roadmap routines are due",
            "Read-only by default; --add, --forget, --move and --done change only the run log in ~/.local/state/dotfiles.",
            ("dotfiles-due", "dotfiles-due --all", "dotfiles-due --agenda", "dotfiles-due --json",
             "dotfiles-due --add .", "dotfiles-due --move ~/old/path .", "dotfiles-due --done doc-sync"), True,
            agent_run="python3 ~/.dotfiles/scripts/dotfiles-due.py",
            agent_reference="references/dotfiles-due.md"),
    Command("dotfiles-status", "setup", "See the files dotfiles keep outside Git and follow their logs",
            "Read-only. --tail follows a log until Ctrl+C.",
            ("dotfiles-status", "dotfiles-status --all", "dotfiles-status --tail codex-resume")),
    Command("dotfiles-update", "setup", "Update installed development tools",
            "Updates tools; the shell wrapper skips macOS preferences by default. A run where every step succeeded, without --skip-os-updates, is recorded for dotfiles-due.",
            ("dotfiles-update", "dotfiles-update --skip-os-updates"), True,
            cadence=(Cadence("machine", 7, "dotfiles-update"),)),
    Command("dotfiles-install", "setup", "Reapply symlinks and bootstrap tools",
            "Changes links and installed tools; does not apply macOS preferences.",
            ("dotfiles-install",), True),
    Command("dotfiles-defaults", "setup", "Apply the repository's macOS preferences",
            "Changes system preferences; review --help before applying.",
            ("dotfiles-defaults --help",), True),
    Command("dotfiles-profile", "setup", "Show or choose this Mac's personal/work profile",
            "May prompt if unset. Saves a machine-local setting; does not uninstall tools.",
            ("dotfiles-profile", "dotfiles-profile --choose"), True),
    Command("work-context", "setup", "See or change which folders use the work context",
            "Read-only without flags. --set, --unset and --apply change ~/.config/dotfiles/folder-contexts and the generated Git rules in ~/.gitconfig_local after a preview; emails are never printed.",
            ("work-context", "work-context --list", "work-context --set personal ~/Developer/side-project",
             "work-context --apply"), True),
    Command("mkd", "shell", "Create a directory and enter it",
            "Creates folders and changes the current directory.",
            ("mkd new-project",), True),
    Command("o", "shell", "Open the current folder or a path in Finder",
            "Opens a Finder window.",
            ("o", "o ~/Downloads"), True),
    Command("zla", "shell", "List a zoxide-matched folder with la's listing options",
            "Read-only; does not change directory. With no name, opens the fzf picker.",
            ("zla frontend",)),
    Command("zcode", "shell", "Open a zoxide-matched folder in VS Code",
            "Opens VS Code without changing directory. With no name, opens the fzf picker.",
            ("zcode frontend",), True),
    Command("zopen", "shell", "Open a zoxide-matched folder in Finder",
            "Opens Finder without changing directory. With no name, opens the fzf picker.",
            ("zopen frontend",), True),
    Command("zfork", "shell", "Open a zoxide-matched folder in Fork",
            "Requires Fork on this Mac; never installs it or falls back to another app. "
            "With no name, opens the fzf picker.",
            ("zfork frontend",), True),
    Command("cpwd", "shell", "Copy the current directory path to the clipboard",
            "Replaces the clipboard contents.",
            ("cpwd",), True),
    Command("c", "shell", "Copy piped text to the clipboard without newlines",
            "Replaces the clipboard contents.",
            ("printf 'hello' | c",), True),
    Command("path", "shell", "Show each PATH directory on a separate line",
            "Read-only.",
            ("path",)),
    Command("reload", "shell", "Reload shell configuration in a fresh login shell",
            "Replaces the current shell; use after changing aliases or completions.",
            ("reload",), True),
    Command("server", "shell", "Serve the current folder over HTTP",
            "Exposes files over the network, not just localhost. Stop with Ctrl-C.",
            ("server 8080",), True),
    Command("..", "shell", "Go up one directory", "Changes the current directory.",
            ("..",), True, "Navigation"),
    Command("...", "shell", "Go up two directories", "Changes the current directory.",
            ("...",), True, "Navigation"),
    Command("....", "shell", "Go up three directories", "Changes the current directory.",
            ("....",), True, "Navigation"),
    Command("-", "shell", "Return to the previous directory", "Alias for cd -.",
            ("-",), True, "Navigation"),
    Command("cd.", "shell", "Enter the real path behind the current symlink",
            "Changes the current directory using readlink -f.",
            ("cd.",), True, "Navigation"),
    Command("l", "shell", "List hidden entries with details and readable sizes",
            "Alias for ls -lahA; excludes the . and .. entries.", ("l",), group="Listing"),
    Command("la", "shell", "List hidden entries with details and readable sizes",
            "Alias for ls -lAh; same options as l.", ("la",), group="Listing"),
    Command("ll", "shell", "List hidden entries with details",
            "Alias for ls -lA.", ("ll",), group="Listing"),
    Command("lt", "shell", "List entries by modification time, newest last",
            "Alias for ls -lhAtr; includes hidden entries.", ("lt",), group="Listing"),
    Command("ld", "shell", "List immediate non-hidden directories",
            "Expands */; zsh reports no matches if there are none.", ("ld",), group="Listing"),
    Command("tree", "shell", "Show a two-level tree respecting .gitignore",
            "Adds -A -C -L 2 --gitignore to tree; requires the tree tool.",
            ("tree",), group="Listing"),
    Command("tree1", "shell", "Show one level of directories",
            "Runs tree -d -L 1.", ("tree1",), group="Listing"),
    Command("tree2", "shell", "Show two levels of directories",
            "Runs tree -d -L 2.", ("tree2",), group="Listing"),
    Command("G", "shell", "Filter output case-insensitively",
            "Zsh global alias for | grep -i. Quote a literal 'G' argument to prevent expansion.",
            ("files sizes G cache",), group="Pipes and text"),
    Command("H", "shell", "Show the first lines of output",
            "Zsh global alias for | head. Quote a literal 'H' argument to prevent expansion.",
            ("files sizes H", "files sizes H -n 5"), group="Pipes and text"),
    Command("T", "shell", "Show the last lines of output",
            "Zsh global alias for | tail. Quote a literal 'T' argument to prevent expansion.",
            ("files sizes T",), group="Pipes and text"),
    Command("L", "shell", "Read output one screen at a time",
            "Zsh global alias for | less. Press q to exit; quote a literal 'L' argument.",
            ("dotfiles-help shell L",), group="Pipes and text"),
    Command("search", "shell", "Search file contents with concise match snippets",
            "Respects .gitignore and excludes .git and shared clean targets "
            "(dependencies, builds, caches). -g filters paths without re-enabling those exclusions; "
            "--no-clean includes clean targets. Leading spaces and tabs are trimmed for display; "
            "--no-trim preserves them. Long lines show 200-character snippets; -M 0 shows full lines.",
            ('search "foo"', 'search -in "foo" src',
             'search -g "*.py" -g \'!test_*\' "foo"', 'search --no-clean "foo"')),
    Command("urlencode", "shell", "Encode text for use in a URL",
            "Uses Python quote_plus; spaces become +.", ("urlencode 'hello world'",), group="Pipes and text"),
    Command("ip", "shell", "Look up the public IP address",
            "Makes a DNS query to OpenDNS.", ("ip",), group="Network and system"),
    Command("localip", "shell", "Show the IPv4 address of en0",
            "Only checks en0; other network interfaces may differ.", ("localip",), group="Network and system"),
    Command("systail", "shell", "Stream macOS system logs",
            "Runs log stream --style syslog. Stop with Ctrl-C.", ("systail",), group="Network and system"),
    Command("week", "shell", "Show the ISO week number",
            "Read-only; runs date +%V.", ("week",), group="Network and system"),
    Command("afk", "shell", "Sleep the display",
            "Locks only if macOS requires a password immediately after display sleep.",
            ("afk",), True, "Network and system"),
    Command("flush", "shell", "Flush the directory and DNS caches",
            "Uses sudo and signals mDNSResponder; requires administrator access.",
            ("flush",), True, "Network and system"),
    Command("rsync", "shell", "Copy and synchronise files with verbose, readable output",
            "Adds -vh. Other options can overwrite or delete files; inspect the full command.",
            ("rsync --dry-run -a source/ destination/",), True, "Copying and privileges"),
    Command("_", "shell", "Run a command with sudo",
            "Elevates privileges; inspect the command before running it.",
            ("_ -l",), True, "Copying and privileges"),
    Command("sudo", "shell", "Allow alias expansion after sudo",
            "The trailing space in this alias permits expansion of the following alias.",
            ("sudo -l",), True, "Copying and privileges"),
    Command("g", "git", "Use git with a shorter command name",
            "Passes all arguments to Git; effects depend on the command.",
            ("g st", "g hist"), True, "Daily inspection"),
    Command("nrr", "shell", "Delete nested node_modules folders",
            "Runs wipe node_modules immediately, without confirmation. Prefer wipe-clean --dry-run to preview project artifact cleanup, or clean-caches --dry-run for global caches; both cover more than node_modules.",
            ("wipe-clean --dry-run", "clean-caches --dry-run"), True, "Destructive and session actions"),
    Command("rr", "shell", "Recursively force-delete supplied paths",
            "Alias for rm -rf; no confirmation or Trash. Prefer targeted cleanup commands.",
            ("rr ./unwanted-file",), True, "Destructive and session actions"),
    Command("cleanupds", "shell", "Delete nested .DS_Store files",
            "Deletes immediately below the current directory.",
            ("cleanupds",), True, "Destructive and session actions"),
    Command("cleanupad", "shell", "Delete nested entries named .AppleD*",
            "Recursively deletes matching entries immediately; not limited to directories.",
            ("cleanupad",), True, "Destructive and session actions"),
    Command("cleanup", "shell", "Run cleanupds and then cleanupad",
            "Deletes matching metadata immediately below the current directory.",
            ("cleanup",), True, "Destructive and session actions"),
    Command("emptytrash", "shell", "Attempt to empty local and mounted-volume Trash",
            "Legacy sudo rm alias; permanent deletion, no confirmation. zsh unmatched globs can abort parts of it.",
            ("emptytrash",), True, "Destructive and session actions"),
    Command("clearlogs", "shell", "Delete legacy system logs and download quarantine history",
            "Legacy destructive alias; may fail on current macOS. Not recommended for routine cleanup.",
            ("clearlogs",), True, "Destructive and session actions"),
    Command("rebootapps", "shell", "Restart user applications",
            "Can terminate apps and lose unsaved work; does not reboot the Mac.",
            ("rebootapps",), True, "Destructive and session actions"),
    Command("rebootuserspace", "shell", "Restart the user-space environment",
            "Uses sudo; disrupts sessions and can lose unsaved work. Not a normal shell reload.",
            ("rebootuserspace",), True, "Destructive and session actions"),
    Command("quit", "shell", "Exit the current shell",
            "Ends the shell session.", ("quit",), True, "Destructive and session actions"),
    Command("h", "shell", "Show shell command history",
            "Read-only; history can contain sensitive arguments. Ctrl-R searches it with fzf.",
            ("h",), group="History"),
    Command("history-delete", "shell", "Delete a numbered event from this shell and saved history",
            "Zsh only. Shows the command and asks [y/N] before deleting. Event numbers may change; other open shells can retain and re-save it. Ambiguous duplicates are refused. Native h flags remain unchanged.",
            ("history-delete 222",), True, "History"),
    Command("git st", "git", "See a compact status with the current branch",
            "Configured alias for status -sb; read-only.", ("git st",), group="Daily inspection"),
    Command("git hist", "git", "Explore a compact commit graph",
            "Read-only; press q if the pager opens.", ("git hist -20",), group="Daily inspection"),
    Command("git last", "git", "Show the last commit",
            "Read-only; add -p to see the patch.", ("git last -p",), group="Daily inspection"),
    Command("git whoami", "git", "Check the effective Git identity, its config source and context",
            "Read-only; useful before committing in personal and work directories. The context line shows the dotfiles.context marker.",
            ("git whoami",), group="Daily inspection"),
    Command("git outgoing", "git", "See local commits not yet pushed",
            "Read-only; requires a configured upstream. Does not fetch.",
            ("git outgoing",), group="Remote changes"),
    Command("git incoming", "git", "Fetch remotes and see upstream commits not in your branch",
            "Updates/prunes remote-tracking refs; does not merge. Requires an upstream.",
            ("git incoming",), True, "Remote changes"),
    Command("git incoming-origin", "git", "See origin default-branch commits missing locally",
            "Fetches/prunes remotes; requires origin/HEAD. Does not merge.",
            ("git incoming-origin",), True, "Remote changes"),
    Command("git whatsnew", "git", "Inspect commits since the previous HEAD position",
            "Uses HEAD@{1}..; that position may be a checkout or commit, not necessarily the last pull.",
            ("git whatsnew",), group="Remote changes"),
    Command("git unstage", "git", "Remove a file from staging without discarding its edits",
            "Changes the index using reset HEAD --; working-tree edits remain. Requires HEAD.",
            ("git unstage README.md",), True, "Working changes"),
    Command("git amend-date", "git", "Change or verify commit dates",
            "Verify is read-only and suggests a fix where possible. Changes preview dates and ask [y/N]; warns when earlier than a parent or found in local remote-tracking refs. Preserves staged changes and commit content. Older commits rewrite descendants on the current branch; merges and signed rewrites are refused. No commit hooks run.",
            ("git amend-date 1d", "git amend-date 2h", "git amend-date 2h15m", "git amend-date --shift 1d",
             "git amend-date --relative 30m",
             "git amend-date 1d HEAD~1", "git amend-date verify 10",
             'git amend-date "2026-10-30T12:00:00+01:00"'), True, "Working changes"),
    Command("git co", "git", "Check out a branch or restore paths",
            "Alias for checkout. Path arguments can discard unstaged edits; use git switch for branch-only intent.",
            ("git co feature-branch",), True, "Working changes"),
    Command("git br", "git", "List or manage branches",
            "Alias for branch; listing is read-only, creation/deletion flags change refs.",
            ("git br", "git br -vv"), True, "Working changes"),
    Command("git stats", "git", "Count non-merge commits per author",
            "Read-only; includes HEAD and accepts log filters.",
            ("git stats --since='6 months ago'",), group="Repository insights"),
    Command("git churn", "git", "Find files changed most often in the last year",
            "Read-only; counts path appearances in history, not changed lines.",
            ("git churn",), group="Repository insights"),
    Command("git bugspots", "git", "Find paths often touched by fix-related commits",
            "Read-only heuristic based on commit messages, not proof of defects.",
            ("git bugspots",), group="Repository insights"),
    Command("git pulse", "git", "Count commits per month",
            "Read-only; counts are not a measure of developer productivity.",
            ("git pulse",), group="Repository insights"),
    Command("Ctrl-R", "zsh", "Fuzzy-search command history",
            "fzf binding labelled history; selection puts a command on the line. Inspect it before Enter.",
            ("Press Ctrl-R, type part of a previous command, select with Enter.",), group="History and completion"),
    Command("Up/Down", "zsh", "Search history for text already typed",
            "Configured history-substring-search bindings; searches anywhere in the command.",
            ("Type pmu, then press Up or Down.",), group="History and completion"),
    Command("Tab", "zsh", "Complete commands, paths and supported flags",
            "fzf-tab provides the picker. Dotfiles command flags come from safe --help output.",
            ("Type dotfiles-help git, add a space, then press Tab.",), group="History and completion"),
    Command("Ctrl-T", "zsh", "Find a file and insert its path",
            "fzf picker labelled files; when rg is installed it includes hidden files but skips .git and respects ignore rules.",
            ("Type a command followed by a space, then press Ctrl-T.",), group="Files and directories"),
    Command("Alt-C", "zsh", "Fuzzy-find and enter a directory",
            "fzf picker labelled directories; this config also binds the character emitted by Option-C (ç). Terminal key settings may differ.",
            ("Press Alt-C (Option-C on many Mac layouts), then choose a directory.",), True, "Files and directories"),
    Command("z", "zsh", "Jump to a frequently used directory from anywhere",
            "Matches directories visited in any location and updates zoxide's local frecency database.",
            ("z api",), True, "Files and directories"),
    Command("zi", "zsh", "Interactively choose a frequently used directory",
            "Opens the fzf picker for matching visited directories; selection changes the current directory and updates local ranking.",
            ("zi",), True, "Files and directories"),
    Command("leading-space", "zsh", "Keep a command out of saved shell history",
            "HIST_IGNORE_SPACE is enabled. Not a secrecy guarantee: arguments may still appear in process lists and logs.",
            ("Start the command line with a space.",), group="History and completion"),
)


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"Error: {message}\n")


def command_info(name):
    return next(command for command in COMMANDS if command.name == name)


def description(name):
    command = command_info(name)
    return f"{command.purpose}.\n\n{command.caution}"


def examples(name):
    command = command_info(name)
    entries = [example for example in command.examples if example != command.name]
    return "Examples:\n" + "\n".join(f"  {example}" for example in entries) if entries else ""


def cadence_items():
    """Recurring items by ID: the command name, plus the target for commands with several."""
    return {f"{command.name} {item.target}".strip(): (command, item)
            for command in COMMANDS for item in command.cadence}


def help_epilog(name, extra=""):
    return "\n\n".join(part for part in (extra, examples(name)) if part)


def detail(command, width, agent_guide=False):
    output.row("warn" if command.changes else "info", output.paint(command.name, "bold"), "")
    for line in textwrap.wrap(command.purpose, width=width):
        output.note(line)
    for line in textwrap.wrap(command.caution, width=width):
        output.note(output.paint(line, "dim"))
    if agent_guide:
        output.note("Run: " + command.agent_run)
        output.note("Read first: ~/.dotfiles/agents/skills/dotfiles/" + command.agent_reference)
    for example in command.examples:
        if example == command.name:
            continue
        prefix = "" if command.topic == "zsh" else "$ "
        for line in textwrap.wrap(prefix + example, width=width, subsequent_indent="  "):
            output.note(output.paint(line, "cyan"))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == "--render-help":
        template = sys.stdin.read()
        print(template.replace("{summary}", description(argv[1]))
              .replace("{examples}", examples(argv[1])).rstrip())
        return 0
    if "-h" in argv or "--help" in argv:
        name = "pmh" if "--packages" in argv else "dotfiles-help"
        print(HELP.replace("{summary}", description(name)).replace("{examples}", examples(name)), end="")
        return 0
    parser = ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--packages", action="store_true")
    parser.add_argument("--agent-guide", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("query", nargs="*")
    args = parser.parse_args(argv)
    topic = "packages" if args.packages else None
    query = list(args.query)
    if len(query) == 1 and " " in query[0]:
        # Completion may insert a qualified lookup as a single quoted word.
        head, tail = query[0].split(" ", 1)
        if head in TOPICS:
            query = [head, tail]
    if query and query[0] in TOPICS:
        selected = query.pop(0)
        if topic and topic != selected:
            print("Error: pmh/--packages only covers the packages topic.", file=sys.stderr)
            return 2
        topic = selected
    commands = [command for command in COMMANDS if topic is None or command.topic == topic]
    if args.agent_guide:
        commands = [command for command in commands if command.agent_run]
    if query:
        names = {" ".join(query), f"{topic} {' '.join(query)}"}
        if topic is None and query == ["z"]:
            names.update(("zi", "zla", "zcode", "zopen", "zfork"))
        exact = [command for command in commands if command.name in names]
        commands = exact or [
            command for command in commands
            if all(word.casefold() in " ".join((
                command.name, command.topic, command.purpose, command.caution, *command.examples,
            )).casefold() for word in query)
        ]
    if not commands:
        if args.list:
            return 0
        print(f"Error: no commands match {' '.join(args.query)!r}. Try dotfiles-help.", file=sys.stderr)
        return 2
    if args.list:
        if topic is None and not query and not args.agent_guide:
            for name, topic_description in TOPICS.items():
                print(f"{name}:Topic - {topic_description}")
        for command in commands:
            name = command.name.removeprefix("git ") if topic == "git" else command.name
            if topic is None and not query and name in TOPICS:
                name = f"{command.topic} {name}"
            print(f"{name}:Command - {command.purpose}")
        return 0
    detailed = bool(topic or query or args.agent_guide)
    output.context("Read-only reference", "examples are not executed")
    if args.agent_guide:
        output.note("Discovery only; a direct request and the command reference govern execution.")
    width = max(20, min(88, shutil.get_terminal_size().columns) - 4)
    for name, topic_description in TOPICS.items():
        grouped = [command for command in commands if command.topic == name]
        if not grouped:
            continue
        if not detailed:
            if name in ("git", "zsh"):
                continue
            output.section(f"{name} - {topic_description}")
            for command in grouped:
                if not command.group:
                    output.row("warn" if command.changes else "info", command.name, command.purpose)
            if any(command.group for command in grouped):
                output.row("info", f"dotfiles-help {name}", "Open the full grouped reference")
            if name == "shell":
                output.row("info", "dotfiles-help git", TOPICS["git"])
                output.row("info", "dotfiles-help zsh", TOPICS["zsh"])
            continue
        groups = dict.fromkeys(command.group for command in grouped)
        for group in groups:
            output.section(f"{name} / {group}" if group else f"{name} - {topic_description}")
            entries = [command for command in grouped if command.group == group]
            for index, command in enumerate(entries):
                if index:
                    print()
                detail(command, width, args.agent_guide)
    if not detailed:
        output.section("Help")
        output.row("info", "dotfiles-help <name>", "Examples and cautions for a command")
        output.row("info", "dotfiles-help <words>", "Search by task, e.g. disk space")
        output.row("info", "<command> --help", "Full options for script commands; Tab completes topics and names")
    return 0


if __name__ == "__main__":
    sys.exit(main())
