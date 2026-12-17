#!/usr/bin/env python3
"""Print the Copilot home a session started in a folder uses; called by the copilot and cplt wrappers."""

import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import command_help  # noqa: E402
import copilot_homes  # noqa: E402


class Parser(command_help.ArgumentParser):
    def format_help(self):
        return super().format_help().replace("usage:", "Usage:", 1)


def main(arguments):
    parser = Parser(
        prog="copilot-home.py",
        description="Print the Copilot home for a folder: ~/.copilot for work folders, and on work Macs "
                    "the clean home for personal and unlisted folders. An exported COPILOT_HOME wins.",
        allow_abbrev=False,
    )
    parser.add_argument("path", nargs="?", default=".", help="folder the session starts in (default: current)")
    parser.add_argument("--work", action="store_true", help="use the work home regardless of the folder")
    options = parser.parse_args(arguments)
    path = os.path.abspath(os.path.expanduser(options.path))
    if not os.path.isdir(path):
        print(f"Error: not a folder: {options.path}", file=sys.stderr)
        return 1
    try:
        print(copilot_homes.home_for(path, work=options.work))
    except copilot_homes.HomeError as error:
        print(f"Error: could not choose a Copilot home for {path}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
