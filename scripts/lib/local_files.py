"""Every file the dotfiles keep on a Mac outside Git: the one list `dotfiles-status` and the planned backup read.

Add a new file here when a script starts using it; test_local_files_are_registered in
scripts/tests/test_repo_rules.py finds the ones that are missing. Files that belong to another tool, such as an
agent's own settings, do not belong here even when a script changes them.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

KINDS = {
    "settings": "Settings",
    "job": "Background jobs",
    "state": "State",
    "log": "Logs",
    "cache": "Caches",
}


@dataclass(frozen=True)
class LocalFile:
    """`path` is a file or folder, written with ~ when it is in the home folder.

    `xdg` names the variable that replaces the first two parts below ~, for scripts that honour it.
    `backup` says a new Mac needs a copy; `recreate` is the command that makes the file again instead.
    `tail` is the short name `dotfiles-status --tail` follows it by.
    """
    path: str
    kind: str
    purpose: str
    backup: bool = False
    recreate: str = ""
    tail: str = ""
    xdg: str = ""

    def resolve(self) -> Path:
        path = Path(self.path)
        base = os.environ.get(self.xdg) if self.xdg else None
        if base:
            depth = 2 if self.xdg == "XDG_CACHE_HOME" else 3
            return Path(base).joinpath(*path.parts[depth:])
        return path.expanduser()


FILES = (
    LocalFile("~/.config/dotfiles/profile", "settings", "Machine profile", backup=True),
    LocalFile("~/.config/dotfiles/folder-contexts", "settings", "Work and personal folders", backup=True),
    LocalFile("~/.config/dotfiles/roadmap-paths", "settings", "Repositories for roadmaps", backup=True),
    LocalFile("~/.config/dotfiles/audit-ignore", "settings", "Suppressed audit warnings", backup=True),
    LocalFile("~/.config/dotfiles/copilot-models.zsh", "settings", "Copilot model preferences", backup=True),
    LocalFile("~/.zshrc_local", "settings", "Zsh overrides", backup=True),
    LocalFile("~/.bashrc_local", "settings", "Bash overrides", backup=True),
    LocalFile("~/.gitconfig_local", "settings", "Git overrides and folder rules", backup=True),
    LocalFile("~/.gitconfig_local_work", "settings", "Work Git identity", backup=True),
    LocalFile("~/.gitconfig_local_personal", "settings", "Personal Git identity", backup=True),
    LocalFile("~/.npmrc", "settings", "npm settings and cooldown", backup=True),
    LocalFile("~/.bunfig.toml", "settings", "Bun settings and cooldown", backup=True),

    LocalFile("~/Library/LaunchAgents/com.hkjersem.codex-resume.recurring.plist", "job",
              "Recurring codex-resume", recreate="codex-resume --recurring"),
    LocalFile("~/Library/LaunchAgents/com.hkjersem.codex-resume.plist", "job",
              "One-time codex-resume", recreate="codex-resume --time"),
    LocalFile("/Library/LaunchDaemons/com.hkjersem.agent-awake.plist", "job",
              "agent-awake service", recreate="agent-awake --install"),
    LocalFile("/Library/PrivilegedHelperTools/com.hkjersem.agent-awake.sh", "job",
              "agent-awake helper", recreate="agent-awake --install"),

    LocalFile("~/.local/state/dotfiles/runs.jsonl", "state", "Maintenance runs for dotfiles-due",
              backup=True, tail="runs", xdg="XDG_STATE_HOME"),
    LocalFile("~/.local/state/machine-events/events.jsonl", "state", "Machine events for local apps", tail="events"),
    LocalFile("~/.local/state/machine-events/status.json", "state", "Mac status for local apps"),
    LocalFile("~/.local/state/agent-sessions", "state", "Terminal agent sessions", xdg="XDG_STATE_HOME"),
    LocalFile("~/.local/state/dotfiles/copilot-preferences.json", "state", "Last synced Copilot preferences",
              recreate="dotfiles-update", xdg="XDG_STATE_HOME"),
    LocalFile("~/Library/Application Support/codex-resume", "state", "codex-resume progress"),
    LocalFile("~/.local/share/dotfiles", "state", "Copilot homes and skills",
              recreate="dotfiles-update"),

    LocalFile("~/Library/Logs/codex-resume.log", "log", "Codex messages and checks", tail="codex-resume"),
    LocalFile("/var/log/agent-awake.log", "log", "When agents kept the Mac awake", tail="agent-awake"),

    LocalFile("~/.cache/dotfiles", "cache", "Folder sizes and skill evals", xdg="XDG_CACHE_HOME"),
    LocalFile("~/.cache/agent-awake", "cache", "Agent activity and wake requests"),
    LocalFile("~/.cache/agent-sessions", "cache", "Seen agent sessions"),
)
