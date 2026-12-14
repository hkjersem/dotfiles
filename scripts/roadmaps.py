#!/usr/bin/env python3
"""Show what needs attention across roadmaps kept with the roadmap skill.

Each PATH is a repository or a folder whose direct subfolders are repositories.
Without PATHs, they are read one per line from ~/.config/dotfiles/roadmap-paths
(`#` starts a comment, `~` is expanded). Only roadmaps with the skill's
generated-list markers in roadmap.md or roadmaps.md (case-insensitive), at the
repository root or in docs/, tasks/ or planning/, are included. Briefs live in
roadmap/ beside the index, or at the repository root. Overview and check are
read-only; --sync updates only the generated index block. Exits 1 when a
roadmap has errors or cannot be read, or no paths are configured.
Use --check to print detailed validation results instead of the overview;
missing paths and paths without managed roadmaps then also exit 1.
Add --strict with --check for brief-quality warnings; warnings alone do not fail.
--sync requires explicit PATHs; it never uses the configured path list.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import datetime
import importlib.util
import io
import os
import shlex
import sys
from pathlib import Path
from typing import List, Optional, Tuple

SKILL_SCRIPT = Path(__file__).resolve().parents[1] / "agents/skills/roadmap/scripts/roadmap.py"
_spec = importlib.util.spec_from_file_location("roadmap_skill", SKILL_SCRIPT)
rm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rm)

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import output  # noqa: E402
import command_help  # noqa: E402

INDEX_FOLDERS = ("docs", "tasks", "planning")
DUE_SOON_DAYS = 3


def config_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".config", "dotfiles", "roadmap-paths")


def home_short(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def display_text(text: str) -> str:
    """Keep roadmap metadata from emitting terminal controls."""
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)


def conforming(index: str, problems: List[str]) -> bool:
    if not os.path.isfile(index):
        return False
    try:
        with open(index, encoding="utf-8") as handle:
            return rm.START in handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        problems.append(f"{home_short(index)}: cannot read ({exc.__class__.__name__})")
        return False


def repository_roadmaps(root: str, problems: List[str],
                       include_nested: bool = True) -> List[argparse.Namespace]:
    roadmaps = []
    seen = set()
    try:
        root_names = sorted(os.listdir(root))
    except OSError as exc:
        problems.append(f"{home_short(root)}: cannot list ({exc.__class__.__name__})")
        return []
    folders = [""] + [name for name in root_names
                      if include_nested and name.lower() in INDEX_FOLDERS]
    root_briefs = os.path.join(root, next(
        (n for n in root_names if n.lower() == "roadmap"
         and os.path.isdir(os.path.join(root, n))), "roadmap"))
    for folder in folders:
        directory = os.path.join(root, folder)
        if not os.path.isdir(directory):
            continue
        try:
            names = sorted(os.listdir(directory))
        except OSError as exc:
            problems.append(f"{home_short(directory)}: cannot list ({exc.__class__.__name__})")
            continue
        for name in names:
            if name.lower() not in ("roadmap.md", "roadmaps.md"):
                continue
            index = os.path.join(directory, name)
            identity = os.path.realpath(index)
            if identity in seen:
                continue
            if not conforming(index, problems):
                continue
            seen.add(identity)
            brief_name = next((n for n in names
                               if n.lower() == "roadmap"
                               and os.path.isdir(os.path.join(directory, n))), "roadmap")
            brief_dir = os.path.join(directory, brief_name)
            if folder and not os.path.isdir(brief_dir) and os.path.isdir(root_briefs):
                brief_dir = root_briefs
            roadmaps.append(argparse.Namespace(
                root=root, index=os.path.relpath(index, root),
                dir=os.path.relpath(brief_dir, root), strict=False))
    return roadmaps


def find_roadmaps(folder: str, problems: List[str]) -> List[argparse.Namespace]:
    """`folder` itself when it holds a roadmap, else its direct non-hidden
    subdirectories that do."""
    roadmaps = repository_roadmaps(
        folder, problems, include_nested=os.path.exists(os.path.join(folder, ".git")))
    if roadmaps:
        return roadmaps
    try:
        names = sorted(os.listdir(folder))
    except OSError as exc:
        problems.append(f"{home_short(folder)}: cannot list ({exc.__class__.__name__})")
        return []
    return [roadmap for n in names
            if not n.startswith(".") and os.path.isdir(os.path.join(folder, n))
            for roadmap in repository_roadmaps(os.path.join(folder, n), problems)]


def configured_entries() -> Optional[List[str]]:
    """Paths listed in the roadmap-paths file, or None when it does not exist."""
    config = config_path()
    if not os.path.isfile(config):
        return None
    with open(config, encoding="utf-8") as handle:
        return [line.strip() for line in handle
                if line.strip() and not line.strip().startswith("#")]


def discover(entries: List[str], problems: List[str], notes: List[str],
             require: bool = False) -> List[argparse.Namespace]:
    """Distinct roadmaps in `entries`; `require` makes missing paths and empty ones problems."""
    roadmaps: List[argparse.Namespace] = []
    seen = set()
    for entry in entries:
        folder = os.path.abspath(os.path.expanduser(entry))
        if not os.path.isdir(folder):
            (problems if require else notes).append(f"{entry}: not a directory")
            continue
        output.progress(f"Finding roadmaps in {home_short(folder)}…")
        try:
            found = find_roadmaps(folder, problems)
        finally:
            output.progress_done()
        if require and not found:
            problems.append(f"{home_short(folder)}: no managed roadmap found")
        for repo in found:
            index = os.path.realpath(os.path.join(repo.root, repo.index))
            if index not in seen:
                seen.add(index)
                roadmaps.append(repo)
    return roadmaps


def due_routines(roadmaps: List[argparse.Namespace], today: datetime.date) -> Tuple[List[dict], List[str]]:
    """Open committed routines that are due today or earlier, or were never done.

    Each is a dict with repository, slug, title, every, last_done and next_due (ISO dates or None).
    Roadmaps that cannot be read are reported as problems, not raised.
    """
    routines: List[dict] = []
    problems: List[str] = []
    for repo in roadmaps:
        try:
            report, briefs = rm.check_report(repo)
        except (OSError, UnicodeDecodeError) as exc:
            problems.append(f"{home_short(repo.root)}: cannot read the roadmap: {exc}")
            continue
        if report.errors:
            problems.append(f"{home_short(repo.root)}: {len(report.errors)} roadmap error(s); "
                            f"run roadmaps --check {shlex.quote(repo.root)}")
        for brief in briefs:
            if not brief.routine or rm.horizon(brief) != "routines":
                continue
            due = brief.next_due()
            never = due is None and not brief.get("last_done") and rm.parse_every(brief.get("every"))
            if not never and (due is None or due > today):
                continue
            routines.append({
                "repository": repo.root, "slug": brief.slug, "title": brief.title,
                "every": brief.get("every"), "last_done": brief.get("last_done") or None,
                "next_due": due.isoformat() if due else None,
            })
    routines.sort(key=lambda routine: (routine["next_due"] or "", routine["repository"], routine["slug"]))
    return routines, problems


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="roadmaps",
                                     description=command_help.description("roadmaps") + "\n\n" +
                                     __doc__.split("\n\n", 1)[1], allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=command_help.help_epilog("roadmaps", """Sync changes index blocks only, never briefs, statuses or handwritten sections.
Paths may be collections: sync updates every discovered roadmap in those paths.
Exit status: 0 success; 1 errors or no roadmaps in check/sync; 2 usage; 130 Ctrl+C."""))
    parser.add_argument("paths", nargs="*", metavar="PATH",
                        help="a repository, or a folder whose direct subfolders are repositories")
    parser.add_argument("--today", metavar="YYYY-MM-DD", help="treat this date as today")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true",
                       help="report detailed validation results without changing files")
    modes.add_argument("--sync", action="store_true",
                       help="update generated index blocks; requires explicit PATHs")
    parser.add_argument("--strict", action="store_true",
                        help="with --check, add heuristic brief-quality warnings")
    args = parser.parse_args(argv)
    if args.strict and not args.check:
        parser.error("--strict requires --check")
    if args.sync and not args.paths:
        parser.error("--sync requires an explicit path, for example: roadmaps --sync .")
    today = rm.parse_date(args.today) if args.today else datetime.date.today()
    if today is None:
        print("--today must be a YYYY-MM-DD date.")
        return 1

    entries = list(args.paths) or configured_entries()
    if entries is None:
        print(f"No paths given and {home_short(config_path())} does not exist. List repositories, "
              "or folders that contain them, there one per line (`#` starts a comment).")
        return 1

    notes: List[str] = []
    problems: List[str] = []
    roadmaps = discover(entries, problems, notes, require=args.check or args.sync)

    output.context(today.isoformat())
    quiet: List[str] = []
    failed = False
    for repo in roadmaps:
        repo.strict = args.strict
        root = repo.root
        try:
            if args.sync:
                output.section(f"{os.path.basename(root)}  {home_short(root)}")
                messages = io.StringIO()
                with redirect_stdout(messages):
                    status = rm.cmd_sync(repo)
                for line in messages.getvalue().splitlines():
                    print(f"  {output.mark('fail' if status else 'ok')} {line}")
                if status:
                    failed = True
                    continue
            output.progress(f"Checking {home_short(root)}…")
            try:
                report, briefs = rm.check_report(repo)
            finally:
                output.progress_done()
        except (OSError, UnicodeDecodeError) as exc:
            failed = True
            if not args.sync:
                output.section(f"{os.path.basename(root)}  {home_short(root)}")
            print(f"  {output.mark('fail')} cannot read the roadmap: {exc}")
            continue
        if args.check or args.sync:
            if not args.sync:
                output.section(f"{os.path.basename(root)}  {home_short(root)}")
            for kind, messages in (("fail", report.errors), ("warn", report.warnings)):
                for message in messages:
                    message = message.replace("run `sync`", f"run `roadmaps --sync {shlex.quote(root)}`")
                    lines = message.splitlines()
                    print(f"  {output.mark(kind)} {lines[0]}")
                    for line in lines[1:]:
                        output.note(line.strip())
            if report.errors:
                failed = True
            else:
                open_count = sum(not brief.archived for brief in briefs)
                print(f"  {output.mark('ok')} Valid roadmap: {repo.index} "
                      f"({open_count} open, {len(briefs) - open_count} archived)")
            continue
        view = rm.Overview(briefs, today, due_soon_days=DUE_SOON_DAYS)
        verifying = [b for b in view.now if b.status == "verifying"]
        active = [b for b in view.now if b.status != "verifying"]
        name = os.path.basename(root)
        if not (view.overdue or view.due_today or view.upcoming or verifying or active or
                view.can_start or report.errors):
            quiet.append(name)
            continue
        output.section(f"{name}  {home_short(root)}")
        if view.overdue:
            output.subsection(output.paint("Overdue", "yellow"))
            print("\n".join("  " + display_text(line) for line in view.overdue))
        if view.due_today:
            output.subsection(output.paint("Due today", "yellow"))
            print("\n".join("  " + display_text(line) for line in view.due_today))
        if view.upcoming:
            output.subsection(output.paint("Upcoming", "dim"))
            print("\n".join("  " + display_text(line) for line in view.upcoming))
        if verifying:
            output.subsection(output.paint("Awaiting your acceptance", "cyan"))
            print("\n".join(display_text(f"    {b.slug}: {b.title}") for b in verifying))
        if active:
            output.subsection(output.paint("In progress", "cyan"))
            print("\n".join(display_text(
                                f"    {b.slug}: {b.title}"
                                + (f", blocked: {b.get('blocked')}" if b.get("blocked") else ""))
                            for b in active))
        if view.can_start:
            output.subsection(output.paint(f"Ready to start: {len(view.can_start)}", "dim"))
            print("\n".join("  " + display_text(line) for line in view.can_start))
        if report.errors:
            print()
            failed = True
            print(f"  {output.mark('fail')} {len(report.errors)} error(s); "
                  f"run roadmaps --check {shlex.quote(root)}")
    if quiet:
        print(f"\n  {output.mark('ok')} Nothing needs attention: " + ", ".join(quiet))
    if not roadmaps:
        print()
        output.note("No roadmaps found.")
        if args.check or args.sync:
            failed = True
    if notes or problems:
        print()
    for note in notes:
        print(f"  {output.mark('info')} note: {note}")
    for problem in problems:
        print(f"  {output.mark('fail')} error: {problem}")
    return 1 if failed or problems else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
