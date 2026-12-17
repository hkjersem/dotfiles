"""Metadata-only agent storage inspection for clean-agents: known locations, sizes and safe metadata reads."""

import fnmatch
import os
from pathlib import Path
import stat

import output
from lib.agent_sessions import agent_home, agent_homes
from lib.file_sizes import directory_entries
from lib.filesystem import (CloudOnlyDirectoryError, ScanProgress, cloud_only, display, human_size,
                            report_warnings, scan_sizes)


def agent_locations(agent, home):
    locations = {
        "copilot": (
            ("Conversation artifacts", "session-state"),
            ("History artifacts", "history-session-state"),
            ("Chat artifacts", "chats"),
            ("Installed packages", "pkg"),
            ("Marketplace caches", "Library/Caches"),
            ("Logs", "logs"),
            ("Crash reports", "crash-reports"),
        ),
        "claude": (
            ("Transcripts + memory", "projects"),
            ("File checkpoints", "file-history"),
            ("Task lists", "tasks"),
            ("Session metadata", "session-env"),
            ("Live-session records", "sessions"),
            ("Pasted content", "paste-cache"),
            ("Uploaded attachments", "uploads"),
            ("Legacy image cache", "image-cache"),
            ("Shell snapshots", "shell-snapshots"),
            ("Plans", "plans"),
            ("Caches", "cache"),
            ("Download staging", "downloads"),
            ("Debug logs", "debug"),
        ),
        "codex": (
            ("Conversation rollouts", "sessions"),
            ("Archived rollouts", "archived_sessions"),
            ("Attachments", "attachments"),
            ("Caches", "cache"),
            ("Logs", "log"),
        ),
    }
    results = [(label, home / relative) for label, relative in locations[agent]]
    patterns = ("*.sqlite*",) if agent == "codex" else (
        ("data.db*", "session-store.db*", "platform-cache.db*", "repo-metadata-cache.db*")
        if agent == "copilot" else ()
    )
    for name, _, _, _, error in directory_entries(home):
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
            if error:
                raise OSError(error, os.strerror(error), str(home / name))
            results.append(("Shared databases", home / name))
    return results


def storage_info(path):
    """Reject symlinks, including ancestors of a configured provider home."""
    for parent in (*reversed(path.parents), path):
        info = parent.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise OSError(f"Symlink skipped: {display(parent)}; links are never followed")
        if cloud_only(info):
            raise CloudOnlyDirectoryError("Cloud-only path contents were not inspected")
    return info


def report_agents(args):
    agents = ("copilot", "claude", "codex") if args.agent == "all" else (args.agent,)
    warnings = {}
    output.context("known agent storage", "read-only")
    # On work Macs Copilot also keeps a clean home for personal and unlisted folders.
    homes = [(agent, home) for agent in agents for home in agent_homes(agent) or [agent_home(agent)]]
    for agent, home in homes:
        home = Path(os.path.abspath(home.expanduser()))
        output.section(agent.capitalize())
        output.note(display(home))
        try:
            info = storage_info(home)
            if not stat.S_ISDIR(info.st_mode):
                raise OSError("Agent home is not a directory")
            locations = agent_locations(agent, home)
        except FileNotFoundError:
            output.note("Agent home not found.")
            continue
        except OSError as exc:
            warnings[home] = exc
            output.row("warn", "Storage", "Unknown")
            continue
        rows = {}
        progress = ScanProgress(home, True)
        try:
            for label, path in locations:
                try:
                    info = storage_info(path)
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    warnings[path] = exc
                    info = None
                try:
                    if info is None:
                        size = None
                    elif stat.S_ISDIR(info.st_mode):
                        denied = {}
                        totals = scan_sizes(path, False, False, [], warnings=denied,
                                            progress=progress, include_root=True)
                        warnings.update(denied)
                        size = None if denied else totals[Path(".")]
                    elif stat.S_ISREG(info.st_mode):
                        size = info.st_blocks * 512
                    else:
                        raise OSError("Not a regular file or directory")
                except OSError as exc:
                    warnings[path] = exc
                    size = None
                group = rows.setdefault(label, [0, []])
                group[0] = None if size is None or group[0] is None else group[0] + size
                group[1].append(display(path.relative_to(home)))
        finally:
            progress.close()
        if not rows:
            output.note("No known storage paths found.")
            continue
        output.table_header("%12s  %-23s  %s", "Bytes", "Storage", "Path")
        for label, (size, paths) in rows.items():
            description = (f"{len(paths)} files (including sidecars)"
                           if label == "Shared databases" else ", ".join(paths))
            print(f"  {human_size(size) if size is not None else 'Unknown':>12}  {label:<23}  "
                  f"{description}")
            if label == "Shared databases" and args.verbose:
                for path in sorted(paths):
                    output.note(output.paint(path, "dim"))
        if agent == "claude":
            output.note(output.paint("projects/ includes auto memory, not just conversations.", "dim"))
    output.section("Scope")
    output.note("Allocated file bytes in known paths, including nested files; not a full home inventory.")
    output.note("Metadata only; no conversation bodies, database queries or provider commands.")
    output.note("Age, archives and lock files do not establish inactivity or safe deletion.")
    output.note("Shared databases are not per-session sizes; totals are not reclaim estimates.")
    output.note("Configuration, installed plugins and source/worktree folders are not scanned.")
    report_warnings(warnings, Path.home(), args.verbose)
