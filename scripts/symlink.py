#!/usr/bin/env python3
"""Create a symbolic link to an existing folder."""

import argparse
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import command_help
import output


class Parser(command_help.ArgumentParser):
    def format_help(self):
        return super().format_help().replace("usage:", "Usage:", 1)


def main():
    parser = Parser(
        prog="symlink",
        usage="symlink SOURCE LINK",
        description=command_help.description("symlink"),
        epilog=command_help.help_epilog("symlink"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("source", help="Existing folder")
    parser.add_argument("link", help="Path for the new link")
    args = parser.parse_args()

    if not args.source or not args.link:
        parser.error("source and link must not be empty")
    try:
        source = Path(args.source).resolve(strict=True)
        if not source.is_dir():
            parser.error(f"source is not a folder: {args.source}")
        os.symlink(source, args.link, target_is_directory=True)
    except (OSError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    output.section("Symbolic link")
    print(f"  {output.mark('ok')} {args.link} -> {source}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
