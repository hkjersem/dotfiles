#!/usr/bin/env python3
"""When cadence items last ran, kept in ~/.local/state/dotfiles/runs.jsonl.

Commands report each eligible item's outcome at their completion points with `record()`, or from
Bash with `python3 run_cadence.py record ITEM OUTCOME [--repo PATH]`. Only completed and verified empty runs are written; skipped,
unavailable, cancelled and failed runs are not. A failure to write warns on stderr and never fails
the command that ran.

Every write, appends and rewrites alike, holds runs.lock beside the log, so a run recorded during
`forget` or `move` is not lost. Repositories are keyed by their main working tree, so a run in a
linked worktree counts for the repository it belongs to.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import command_help  # noqa: E402

OUTCOMES = ("completed", "empty", "skipped", "unavailable", "cancelled", "failed")
RECORDED = ("completed", "empty")
SKILL_CADENCE = Path(__file__).resolve().parents[2] / "agents" / "skills" / "cadence.txt"
SKILL = "skill"
# Skill names as the skills scripts validate them; the cap keeps due dates within the calendar.
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")
SKILL_MODE = re.compile(r"[a-z0-9][a-z0-9-]*")
MAX_DAYS = 3650


def skill_cadence(path: Optional[Path] = None) -> Dict[str, command_help.Cadence]:
    """Repo-authored skills with a cadence, by skill name; raises ValueError for a malformed line.

    `skill:mode` lists a mode of a skill, such as `repo-audit:deep`, with its own cadence.
    """
    path = path or SKILL_CADENCE
    skills: Dict[str, command_help.Cadence] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return skills
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("|")
        skill, _, mode = parts[0].partition(":")
        if (len(parts) != 3 or not is_skill(path.parent, skill)
                or (parts[0] != skill and not SKILL_MODE.fullmatch(mode))
                or parts[1] not in ("machine", "repo") or not parts[2].isdigit()
                or not 1 <= int(parts[2]) <= MAX_DAYS or parts[0] in skills):
            raise ValueError(f"{path}:{number}: expected skill-name[:mode]|repo or machine|1-{MAX_DAYS} days "
                             f"for a repo-authored skill listed once: {line}")
        how = f"the {skill} skill in {mode} mode" if mode else f"the {skill} skill"
        skills[parts[0]] = command_help.Cadence(parts[1], int(parts[2]),
                                                f"{how}, or dotfiles-due --done {parts[0]}", parts[0])
    return skills


def is_skill(root: Path, name: str) -> bool:
    """Whether `name` is a skill folder directly in `root` whose SKILL.md stays inside it."""
    if not SKILL_NAME.fullmatch(name):
        return False
    skill = root / name / "SKILL.md"
    return skill.is_file() and skill.resolve().is_relative_to(root.resolve())


def items() -> Dict[str, Tuple[str, command_help.Cadence]]:
    """Every cadence item by ID, with the command or `skill` it belongs to.

    A malformed skill list warns and leaves skills out, so recording a command never fails on it.
    """
    found = {name: (command.name, item) for name, (command, item) in command_help.cadence_items().items()}
    try:
        skills = skill_cadence()
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        warn(f"skills without cadence: {exc}")
        skills = {}
    found.update((f"{SKILL} {name}", (SKILL, item)) for name, item in skills.items())
    return found


def state_dir() -> Path:
    # DOTFILES_STATE_HOME replaces the whole folder; the test runner uses it to keep tests off the real log.
    if os.environ.get("DOTFILES_STATE_HOME"):
        return Path(os.environ["DOTFILES_STATE_HOME"])
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "dotfiles"


def log_path() -> Path:
    return state_dir() / "runs.jsonl"


def warn(message: str) -> None:
    print(f"Warning: {message}", file=sys.stderr)


def git(path: str, *args: str, git_dir: bool = False) -> Optional[str]:
    try:
        result = subprocess.run(["git", "--git-dir" if git_dir else "-C", path, *args], capture_output=True,
                                text=True, stdin=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def common_dir(path: str) -> Optional[str]:
    """The shared Git directory of the repository containing `path`, which may also be a Git directory."""
    # Git directories are read with --git-dir, which safe.bareRepository=explicit allows.
    git_dir = os.path.isfile(os.path.join(path, "HEAD")) and os.path.isdir(os.path.join(path, "objects"))
    common = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", git_dir=git_dir)
    return os.path.realpath(common) if common else None


def repository(path: str) -> Optional[str]:
    """The main working tree of the repository containing `path`, which may also be its Git directory.

    A Git directory not named .git keys by its core.worktree (submodules), otherwise by itself, as
    `git worktree list` does for bare and --separate-git-dir repositories.
    """
    common = common_dir(path)
    if not common:
        return None
    if os.path.basename(common) == ".git":
        return os.path.dirname(common)
    tree = git(common, "config", "core.worktree", git_dir=True)
    return os.path.realpath(os.path.join(common, tree)) if tree else common


def created(repo: str) -> Optional[datetime.date]:
    """When the repository's Git directory was created on this Mac, by clone or init; None if unknown.

    Items that never ran in a repository count their first interval from this date.
    """
    common = common_dir(repo) if os.path.isdir(repo) else None
    try:
        birth = os.stat(common).st_birthtime if common else None
    except (OSError, AttributeError):
        return None
    return datetime.datetime.fromtimestamp(birth).date() if birth else None


def root_commits(path: str) -> List[str]:
    """Parentless commits reachable from HEAD; none for shallow or unborn repositories."""
    if git(path, "rev-parse", "--is-shallow-repository") != "false":
        return []
    roots = git(path, "rev-list", "--max-parents=0", "HEAD")
    return sorted(roots.split()) if roots else []


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


@contextlib.contextmanager
def locked() -> Iterator[Path]:
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / "runs.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield directory / "runs.jsonl"
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def parse(text: str) -> Tuple[List[dict], List[str]]:
    entries: List[dict] = []
    warnings: List[str] = []
    lines = text.split("\n")
    truncated = bool(lines[-1])
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict) or entry.get("event") not in ("run", "add"):
                raise ValueError("unknown entry")
            entries.append(entry)
        except ValueError:
            last = number == len(lines) and truncated
            warnings.append(f"{log_path()}: skipped {'a truncated last line' if last else f'unreadable line {number}'}")
    return entries, warnings


def load() -> Tuple[List[dict], List[str]]:
    try:
        text = log_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], []
    except (OSError, UnicodeDecodeError) as exc:
        return [], [f"cannot read {log_path()}: {exc}"]
    return parse(text)


def append(entry: dict) -> bool:
    try:
        with locked() as path:
            with open(path, "ab+") as handle:
                handle.seek(0, os.SEEK_END)
                prefix = b""
                if handle.tell():
                    handle.seek(-1, os.SEEK_END)
                    # Never extend a truncated last line; start a fresh one.
                    prefix = b"" if handle.read(1) == b"\n" else b"\n"
                handle.write(prefix + json.dumps(entry, sort_keys=True).encode() + b"\n")
        return True
    except OSError as exc:
        warn(f"could not record the run in {log_path()}: {exc}")
        return False


def rewrite(change) -> Tuple[List[dict], List[str]]:
    """Replace the log with `change(entries)` under the lock; returns the new entries and warnings."""
    with locked() as path:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        entries, warnings = parse(text)
        updated = change(entries)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".runs.", delete=False,
                                         encoding="utf-8") as handle:
            try:
                handle.writelines(json.dumps(entry, sort_keys=True) + "\n" for entry in updated)
                handle.close()
                os.replace(handle.name, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(handle.name)
                raise
        return updated, warnings


def record(item: str, outcome: str, repo: Optional[str] = None) -> bool:
    """Record one item's outcome; True when a run was written."""
    known = items()
    if item not in known:
        raise ValueError(f"unknown cadence item: {item}")
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome: {outcome}")
    scope = known[item][1].scope
    if (scope == "repo") != (repo is not None):
        raise ValueError(f"{item} is {scope}-scoped; {'pass' if scope == 'repo' else 'omit'} the repository")
    if outcome not in RECORDED:
        return False
    entry = {"event": "run", "item": item, "outcome": outcome, "at": now()}
    if repo is not None:
        main = repository(repo)
        if main is None:
            warn(f"not recording {item}: {repo} is not in a Git repository")
            return False
        entry.update(repo=main, roots=root_commits(main))
    return append(entry)


def add(path: str) -> Optional[str]:
    """Start tracking the repository containing `path`; its main working tree, or None."""
    main = repository(path)
    if main is None:
        return None
    entry = {"event": "add", "repo": main, "roots": root_commits(main), "at": now()}
    return main if append(entry) else None


def forget(path: str) -> int:
    """Remove a repository and its records; the number of entries removed."""
    removed = []

    def change(entries):
        removed.extend(entry for entry in entries if entry.get("repo") == path)
        return [entry for entry in entries if entry.get("repo") != path]

    rewrite(change)
    return len(removed)


class MoveRefused(Exception):
    pass


def move(old: str, new: str) -> int:
    """Move a repository's records to a new path; refuses when the new path already has records."""
    moved = []

    def change(entries):
        if any(entry.get("repo") == new for entry in entries):
            raise MoveRefused(f"{new} already has records; forget it first or pick another path")
        result = []
        for entry in entries:
            if entry.get("repo") == old:
                entry = dict(entry, repo=new)
                moved.append(entry)
            result.append(entry)
        return result

    rewrite(change)
    return len(moved)


def last_runs(entries: List[dict]) -> Dict[Tuple[str, Optional[str]], str]:
    """The latest run time of each (item, repository); machine items have no repository."""
    latest: Dict[Tuple[str, Optional[str]], str] = {}
    for entry in entries:
        if entry.get("event") != "run" or entry.get("outcome") not in RECORDED:
            continue
        key = (entry.get("item"), entry.get("repo"))
        if str(entry.get("at", "")) > latest.get(key, ""):
            latest[key] = str(entry.get("at"))
    return latest


def repositories(entries: List[dict]) -> Dict[str, List[str]]:
    """Recorded repositories with the root commits last seen for each."""
    found: Dict[str, List[str]] = {}
    for entry in entries:
        repo = entry.get("repo")
        if isinstance(repo, str):
            roots = entry.get("roots")
            found[repo] = [str(root) for root in roots] if isinstance(roots, list) else found.get(repo, [])
    return found


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="run_cadence.py", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="action", required=True)
    record_parser = commands.add_parser("record", help="record one item's outcome")
    known_items = items()
    record_parser.add_argument("item", choices=sorted(known_items))
    record_parser.add_argument("outcome", choices=OUTCOMES)
    record_parser.add_argument("--repo", metavar="PATH", action="append",
                               help="repository path for repo-scoped items; repeat to record several")
    record_parser.add_argument("--prune-older-than", metavar="AGE",
                               help="count a prune-branches run only up to its cadence interval")
    args = parser.parse_args(argv)
    if args.prune_older_than is not None:
        if args.item != "prune-branches":
            record_parser.error("--prune-older-than is only valid for prune-branches")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from lib.filesystem import age_arg

        try:
            age_seconds = age_arg(args.prune_older_than)
        except (argparse.ArgumentTypeError, ValueError) as exc:
            record_parser.error(f"--prune-older-than: {exc}")
        _, cadence = known_items[args.item]
        if age_seconds > datetime.timedelta(days=cadence.days).total_seconds():
            return 0
    try:
        for repo in args.repo or [None]:
            record(args.item, args.outcome, repo)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
