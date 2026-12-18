#!/usr/bin/env python3
"""Show which maintenance commands and roadmap routines are due on this Mac and in repositories."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS / "lib"))
sys.path.insert(0, str(SCRIPTS))
import command_help  # noqa: E402
import output  # noqa: E402
import roadmaps  # noqa: E402
import run_cadence  # noqa: E402

DETAILS = """Inside a repository, lists the due items for this Mac and for that repository,
plus its roadmap's due routines. Elsewhere, lists this Mac's items and the
tracked repositories below the current folder that have items due. --all lists
every item for this Mac and every recorded repository with last run and next
due dates, and due routines from ~/.config/dotfiles/roadmap-paths.

Commands record their own successful runs; dry runs, failures and declined
confirmations do not count. A repository is recorded once something runs in
it or it is added with --add; nothing scans for repositories. Runs in a linked
worktree count for its main repository. An item never run in a repository is
first due one interval after the repository was cloned or created on this Mac.
State: ~/.local/state/dotfiles/runs.jsonl."""


def home_short(path: str) -> str:
    return roadmaps.home_short(path)


def run_date(stamp: str) -> Optional[datetime.date]:
    try:
        moment = datetime.datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return (moment.astimezone() if moment.tzinfo else moment).date()


def item_rows(scope: str, repo: Optional[str], latest: Dict, today: datetime.date) -> List[dict]:
    rows = []
    exists = repo is not None and os.path.isdir(repo)
    since = run_cadence.created(repo) if exists else None
    for name, (command, item) in run_cadence.items().items():
        if item.scope != scope:
            continue
        reason = None
        if item.requires and not shutil.which(item.requires):
            reason = f"not on this Mac: {item.requires} not found"
        last = run_date(latest.get((name, repo), ""))
        start = last or since
        next_due = start + datetime.timedelta(days=item.days) if start else None
        rows.append({
            "item": name, "command": command, "target": item.target or None, "run": item.run,
            "every_days": item.days, "applies": reason is None, "reason": reason,
            "requires": item.requires or None,
            "last_run": last.isoformat() if last else None,
            "since": since.isoformat() if since and not last else None,
            "next_due": next_due.isoformat() if next_due else None,
            "due": next_due is None or next_due <= today,
        })
    return rows


def current_repository() -> Optional[str]:
    return run_cadence.repository(os.getcwd())


def below(folder: str, recorded) -> List[str]:
    """Recorded repositories that still exist inside `folder`."""
    folder = os.path.join(os.path.realpath(folder), "")
    return sorted(path for path in recorded if path.startswith(folder) and os.path.isdir(path))


def build(args: argparse.Namespace, today: datetime.date) -> dict:
    entries, warnings = run_cadence.load()
    latest = run_cadence.last_runs(entries)
    recorded = run_cadence.repositories(entries)
    current = current_repository()
    view = "all" if args.all else "current" if current else "below"
    report = {"today": today.isoformat(), "view": view,
              "machine": [row for row in item_rows("machine", None, latest, today)
                          if args.all or (row["applies"] and row["due"])],
              "repositories": [], "routines": [], "suggestions": [], "warnings": list(warnings)}
    paths = sorted(recorded) if args.all else [current] if current else below(os.getcwd(), recorded)
    for path in paths:
        rows = item_rows("repo", path, latest, today)
        if not args.all:
            rows = [row for row in rows if row["applies"] and row["due"]]
        if view == "below" and not rows:
            continue
        report["repositories"].append({
            "path": path, "name": os.path.basename(path), "tracked": path in recorded,
            "missing": not os.path.isdir(path), "current": path == current, "items": rows,
        })
    if view == "below":
        report["checked"] = len(paths)
    if current and current not in recorded:
        roots = run_cadence.root_commits(current)
        missing = [path for path, seen in recorded.items()
                   if not os.path.isdir(path) and len(roots) == 1 and seen == roots]
        if len(missing) == 1:
            report["suggestions"].append({"move": [missing[0], current]})
    problems: List[str] = []
    notes: List[str] = []
    if args.all:
        listed = roadmaps.configured_entries() or []
        found = roadmaps.discover(listed, problems, notes)
    else:
        found = [roadmap for path in paths for roadmap in roadmaps.repository_roadmaps(path, problems)]
    routines, routine_problems = roadmaps.due_routines(found, today)
    report["routines"] = routines
    report["warnings"].extend(problems + routine_problems)
    return report


def due_text(row: dict, today: datetime.date) -> str:
    if not row["next_due"]:
        return "never run"
    due = datetime.date.fromisoformat(row["next_due"])
    days = (due - today).days
    if not row["last_run"]:
        return (f"never run, due since {row['next_due']}" if days <= 0
                else f"never run, first due {row['next_due']}")
    when = ("overdue since " + row["next_due"] if days < 0 else "due today" if days == 0
            else f"next due {row['next_due']}")
    return f"last run {row['last_run']}, {when}"


def print_items(rows: List[dict], today: datetime.date) -> None:
    width = max(len(row["item"]) for row in rows)
    for row in rows:
        if not row["applies"]:
            kind, detail = "info", row["reason"]
        else:
            kind, detail = ("warn" if row["due"] else "ok"), due_text(row, today)
        print(f"  {output.mark(kind)} {row['item']:<{width}}  {detail}")
        if row["applies"] and row["due"]:
            output.note(output.paint(f"{row['run']}  (every {row['every_days']} days)", "cyan"))


def print_report(report: dict, today: datetime.date) -> None:
    output.context(report["today"], "all recorded repositories" if report["view"] == "all"
                   else home_short(os.getcwd()))
    output.section("This Mac")
    if report["machine"]:
        print_items(report["machine"], today)
    else:
        print(f"  {output.mark('ok')} Nothing due")
    if report["view"] == "below":
        checked, listed = report["checked"], len(report["repositories"])
        if checked:
            output.section("Repositories below here")
            print(f"  {output.mark('warn' if listed else 'ok')} {listed} of {checked} tracked "
                  f"repositor{'y' if checked == 1 else 'ies'} with items due")
    for repo in report["repositories"]:
        output.section(f"{repo['name']}  {home_short(repo['path'])}")
        if repo["missing"]:
            print(f"  {output.mark('warn')} Path missing; dotfiles-due --move OLD NEW or --forget OLD")
        if not repo["tracked"]:
            output.note("Not tracked yet; added when something runs here, or with dotfiles-due --add .",
                        indent=2)
        if repo["items"]:
            print_items(repo["items"], today)
        else:
            print(f"  {output.mark('ok')} Nothing due")
    for suggestion in report["suggestions"]:
        old, new = suggestion["move"]
        print(f"\n  {output.mark('info')} Same root commit as missing {home_short(old)}. If this is the "
              "same repository, move its records:")
        output.note(output.paint(f"dotfiles-due --move {shlex.quote(old)} {shlex.quote(new)}", "cyan"))
    if report["routines"]:
        output.section("Roadmap routines")
        for routine in report["routines"]:
            when = (f"due since {routine['next_due']}" if routine["next_due"] else "never done")
            name = roadmaps.display_text(f"{os.path.basename(routine['repository'])}: {routine['slug']}")
            print(f"  {output.mark('warn')} {name}  {when}")
            output.note(roadmaps.display_text(routine["title"]))
    if report["warnings"]:
        print()
        for warning in report["warnings"]:
            print(f"  {output.mark('warn')} {roadmaps.display_text(warning)}")


def agenda() -> int:
    status = 0
    # Each part is optional per Mac: without its configuration or tool it is skipped, not an error.
    if roadmaps.configured_entries() is not None:
        print()
        output.title("Roadmaps")
        sys.stdout.flush()
        status |= subprocess.run([sys.executable, "-B", str(SCRIPTS / "roadmaps.py")]).returncode
    minne = Path.home() / "minne" / "minne"
    if os.access(minne, os.X_OK) and minne.is_file():
        print()
        output.title("Minne")
        sys.stdout.flush()
        status |= subprocess.run([str(minne), "agenda", "--text"]).returncode
    return 1 if status else 0


def recorded_path(path: str, recorded) -> str:
    """A repository's recorded key: the path itself when recorded, else its main working tree.

    The exact key wins so that an old path, now an ordinary folder inside another repository, is not
    resolved to that repository.
    """
    absolute = os.path.abspath(os.path.expanduser(path))
    for candidate in (absolute, os.path.realpath(absolute)):
        if candidate in recorded:
            return candidate
    return run_cadence.repository(path) or absolute


def done(name: str) -> int:
    known = run_cadence.items().get(f"{run_cadence.SKILL} {name}")
    if known is None:
        print(f"Error: {name} is not a skill with a cadence in agents/skills/cadence.txt.", file=sys.stderr)
        return 1
    repo = None
    if known[1].scope == "repo":
        repo = current_repository()
        if repo is None:
            print(f"Error: {name} runs per repository; run --done inside the repository.", file=sys.stderr)
            return 1
    if not run_cadence.record(f"{run_cadence.SKILL} {name}", "completed", repo=repo):
        return 1
    # A run in a mode, such as repo-audit:deep, also covers the skill's ordinary run.
    base = name.partition(":")[0]
    plain = run_cadence.items().get(f"{run_cadence.SKILL} {base}")
    if base != name and plain is not None and plain[1].scope == known[1].scope:
        if not run_cadence.record(f"{run_cadence.SKILL} {base}", "completed", repo=repo):
            return 1
    where = f" for {home_short(repo)}" if repo else ""
    print(f"  {output.mark('ok')} Marked {name} as run today{where}.")
    return 0


def manage(args: argparse.Namespace) -> int:
    if args.done:
        return done(args.done)
    entries, _ = run_cadence.load()
    recorded = run_cadence.repositories(entries)
    try:
        if args.add:
            main_tree = run_cadence.repository(args.add)
            if main_tree is None:
                print(f"Error: {args.add} is not in a Git repository.", file=sys.stderr)
                return 1
            if main_tree in recorded:
                print(f"  {output.mark('ok')} Already tracked: {home_short(main_tree)}")
                return 0
            if run_cadence.add(main_tree) is None:
                return 1
            print(f"  {output.mark('ok')} Tracking {home_short(main_tree)}; items never run here are first "
                  "due one interval after it was cloned or created.")
            return 0
        if args.forget:
            path = recorded_path(args.forget, recorded)
            if path not in recorded:
                print(f"Error: {home_short(path)} is not tracked.", file=sys.stderr)
                return 1
            count = run_cadence.forget(path)
            print(f"  {output.mark('ok')} Forgot {home_short(path)} ({count} record(s) removed).")
            return 0
        old = recorded_path(args.move[0], recorded)
        new = run_cadence.repository(args.move[1])
        if old not in recorded:
            print(f"Error: {home_short(old)} is not tracked.", file=sys.stderr)
            return 1
        if new is None:
            print(f"Error: {args.move[1]} is not in a Git repository.", file=sys.stderr)
            return 1
        count = run_cadence.move(old, new)
        print(f"  {output.mark('ok')} Moved {count} record(s) from {home_short(old)} to {home_short(new)}.")
        return 0
    except run_cadence.MoveRefused as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Error: could not update {run_cadence.log_path()}: {exc}", file=sys.stderr)
        return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = command_help.ArgumentParser(
        prog="dotfiles-due", description=command_help.description("dotfiles-due") + "\n\n" + DETAILS,
        formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False,
        epilog=command_help.help_epilog("dotfiles-due", "Exit status: 0 success; 1 failed change, or with --agenda a failed\nroadmaps or Minne command; 2 usage."))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--all", action="store_true",
                       help="list every item for this Mac and every recorded repository")
    modes.add_argument("--add", metavar="PATH", help="start tracking the repository at PATH")
    modes.add_argument("--forget", metavar="PATH", help="stop tracking a repository and remove its records")
    modes.add_argument("--move", nargs=2, metavar=("OLD", "NEW"),
                       help="move a repository's records to its new path")
    modes.add_argument("--done", metavar="SKILL",
                       help="mark a skill from cadence.txt as run, for the current repository\n"
                            "when it runs per repository")
    parser.add_argument("--json", action="store_true", help="print the same report as JSON")
    parser.add_argument("--agenda", action="store_true",
                        help="after the due items, print the roadmaps overview and Minne's agenda,\n"
                             "each only where this Mac has it set up")
    parser.add_argument("--today", metavar="YYYY-MM-DD", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    changing = args.add or args.forget or args.move or args.done
    if args.json and args.agenda:
        parser.error("--agenda is terminal-only and cannot be combined with --json")
    if changing and (args.json or args.agenda):
        parser.error("--add, --forget, --move and --done cannot be combined with --json or --agenda")
    if changing:
        return manage(args)
    try:
        today = datetime.date.fromisoformat(args.today) if args.today else datetime.date.today()
    except ValueError:
        parser.error("--today must be a YYYY-MM-DD date")
    report = build(args, today)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print_report(report, today)
    return agenda() if args.agenda else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
