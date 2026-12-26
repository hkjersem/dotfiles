#!/usr/bin/env python3
"""Show the files the dotfiles keep outside Git, and follow their logs by short name."""

from __future__ import annotations

import argparse
import datetime
import os
import stat
import sys
from pathlib import Path
from typing import List, NamedTuple, Optional

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS / "lib"))
sys.path.insert(0, str(SCRIPTS))
import command_help  # noqa: E402
import local_files  # noqa: E402
import output  # noqa: E402
from lib.filesystem import human_size  # noqa: E402
from lib.folder_contexts import display  # noqa: E402

DETAILS = """Lists settings, background jobs, state, logs and caches with size and last change.
Files that do not exist on this Mac are counted, and listed with --all.

The Backup column shows what the planned backup will do: "planned" files will be
copied, and "recreate" files are made again by a command, listed with --all.
Nothing is backed up yet. For problems, use dotfiles-audit; for maintenance that
is due, dotfiles-due."""
FORMAT = "%-34s %9s  %-10s  %-8s  %s"


class Usage(NamedTuple):
    size: int
    changed: float


def usage(path: Path) -> Optional[Usage]:
    """Total length of the files at path and the newest change among them, or None when it does not exist."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(info.st_mode):
        return Usage(info.st_size, info.st_mtime)
    size, changed = 0, info.st_mtime

    def fail(error):
        raise error

    for folder, _, names in os.walk(path, onerror=fail):
        for name in names:
            try:
                entry = os.lstat(os.path.join(folder, name))
            except FileNotFoundError:
                continue  # Removed while we read, as agent holds are.
            size += entry.st_size
            changed = max(changed, entry.st_mtime)
    return Usage(size, changed)


def show(everything: bool) -> int:
    missing = 0
    unreadable = False
    for kind, heading in local_files.KINDS.items():
        rows = []
        for entry in local_files.FILES:
            if entry.kind != kind:
                continue
            path = entry.resolve()
            try:
                found = usage(path)
            except OSError as error:
                unreadable = True
                size, changed = "-", "unreadable"
                print(f"Warning: cannot read {display(path)}: {error.strerror}", file=sys.stderr)
            else:
                if found is None:
                    missing += 1
                    if not everything:
                        continue
                    size, changed = "-", "missing"
                else:
                    size = human_size(found.size)
                    changed = datetime.datetime.fromtimestamp(found.changed).strftime("%d.%m.%Y")
            backup = "planned" if entry.backup else "recreate" if entry.recreate else "no"
            rows.append((FORMAT % (entry.purpose, size, changed, backup, display(path)), entry.recreate))
        if not rows:
            continue
        output.section(heading)
        output.table_header(FORMAT, "What", "Size", "Changed", "Backup", "Path")
        for line, recreate in rows:
            print(f"  {line}")
            if everything and recreate:
                output.note(f"Recreate with {recreate}")
    print()
    if missing and not everything:
        output.note(f"{missing} more not on this Mac; --all lists them.", indent=2)
    output.note("Follow a log: dotfiles-status --tail "
                + "|".join(entry.tail for entry in local_files.FILES if entry.tail), indent=2)
    return 1 if unreadable else 0


def follow(name: str) -> int:
    logs = {entry.tail: entry for entry in local_files.FILES if entry.tail}
    if not name:
        for entry in logs.values():
            print(f"{entry.tail:<14} {entry.purpose}")
        return 0
    if name not in logs:
        print(f"Error: no log named {name}. Choose {', '.join(logs)}.", file=sys.stderr)
        return 2
    path = logs[name].resolve()
    if not path.exists():
        print(f"Error: {display(path)} does not exist yet.", file=sys.stderr)
        return 1
    output.context(display(path), "Ctrl+C stops", stream=sys.stderr)
    # -F keeps following when the file is replaced.
    os.execv("/usr/bin/tail", ["tail", "-n", "20", "-F", str(path)])


def main(argv: Optional[List[str]] = None) -> int:
    parser = command_help.ArgumentParser(
        prog="dotfiles-status", description=command_help.description("dotfiles-status") + "\n\n" + DETAILS,
        formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False,
        epilog=command_help.help_epilog("dotfiles-status"))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--all", action="store_true",
                       help="also list files missing on this Mac, and how to recreate files")
    modes.add_argument("--tail", nargs="?", const="", metavar="NAME",
                       help="show the last 20 lines of a log and follow it; without NAME, list the names")
    args = parser.parse_args(argv)
    return show(args.all) if args.tail is None else follow(args.tail)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
