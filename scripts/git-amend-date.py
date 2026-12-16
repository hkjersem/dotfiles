#!/usr/bin/env python3
"""Rewrite commit dates and descendant parent hashes without touching the index."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import output


DATE = re.compile(rb"^(author|committer) (.*) ([0-9]+) ([+-][0-9]{4})$")
MONTHS = ("januar", "februar", "mars", "april", "mai", "juni",
          "juli", "august", "september", "oktober", "november", "desember")
SIMULATION_MAX_STATES = 5000
SIMULATION_MAX_WORK = 1500000
SIMULATION_MAX_DEPTH = 64


def git(*args, data=None, env=None):
    result = subprocess.run(["git", *args], input=data, capture_output=True, env=env)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return result.stdout


def fields(raw):
    headers, separator, message = raw.partition(b"\n\n")
    if not separator:
        raise ValueError("commit has no header separator")
    lines = headers.split(b"\n")
    dates = {}
    for line in lines:
        match = DATE.fullmatch(line)
        if match:
            dates[match[1]] = (int(match[3]), match[4])
    if set(dates) != {b"author", b"committer"}:
        raise ValueError("commit has unsupported date fields")
    return lines, message, dates


def formatted(stamp, offset):
    text = offset.decode()
    minutes = (int(text[1:3]) * 60 + int(text[3:])) * (-1 if text[0] == "-" else 1)
    value = datetime.fromtimestamp(stamp, timezone(timedelta(minutes=minutes)))
    return f"{value.day}. {MONTHS[value.month - 1]} {value.year}, kl. {value:%H.%M.%S} {text}"


def explicit_date(value):
    env = dict(os.environ, GIT_AUTHOR_NAME="Date parser", GIT_AUTHOR_EMAIL="date@example.invalid",
               GIT_AUTHOR_DATE=value)
    ident = git("var", "GIT_AUTHOR_IDENT", env=env).rstrip()
    match = re.search(rb" ([0-9]+) ([+-][0-9]{4})$", ident)
    if not match:
        raise ValueError("Git did not return a valid date")
    return int(match[1]), match[2]


def read_commits(oids):
    if not oids:
        return {}
    data = git("cat-file", "--batch", data=b"".join(oid + b"\n" for oid in oids))
    commits = {}
    offset = 0
    for oid in oids:
        end = data.find(b"\n", offset)
        header = data[offset:end] if end >= 0 else data[offset:]
        parts = header.split()
        if end < 0 or len(parts) != 3 or parts[1] != b"commit" or not parts[2].isdigit():
            detail = header.decode(errors="replace")
            if parts[-1:] == [b"missing"] and git("rev-parse", "--is-shallow-repository").strip() == b"true":
                detail += "; shallow repository, fetch more history"
            raise ValueError(f"cannot read commit {oid.decode()}: {detail}")
        offset = end + 1
        size = int(parts[2])
        end = offset + size
        if data[end:end + 1] != b"\n":
            raise ValueError(f"incomplete commit data for {oid.decode()}")
        lines, message, dates = fields(data[offset:end])
        commits[oid] = (lines, message, dates)
        offset = end + 1
    return commits


def commit_parents(lines):
    return [line.split(b" ", 1)[1] for line in lines if line.startswith(b"parent ")]


def has_signature(lines):
    return any(line.startswith((b"gpgsig ", b"gpgsig-sha256 ")) for line in lines)


def verify(count):
    args = ["log", "--first-parent", "--format=%H"]
    if count:
        args.append("--max-count=" + count)
    args.append("HEAD")
    selected = git(*args).splitlines()
    commits = read_commits(selected)
    parents = {oid: commit_parents(commits[oid][0]) for oid in selected}
    extra = list(dict.fromkeys(parent for values in parents.values() for parent in values
                               if parent not in commits))
    commits.update(read_commits(extra))
    violations = 0
    affected = set()
    output.section("Commit date verification")
    for oid in selected:
        _, message, dates = commits[oid]
        for parent in parents[oid]:
            parent_dates = commits[parent][2]
            for kind in (b"author", b"committer"):
                if dates[kind][0] < parent_dates[kind][0]:
                    violations += 1
                    affected.add(oid)
                    subject = message.split(b"\n", 1)[0].decode(errors="replace")
                    output.row("fail", f"{oid[:12].decode()} {kind.decode()}",
                               f"Earlier than parent {parent[:12].decode()}: {subject}")
    if violations:
        output.row("fail", "Out of order", f"{len(affected)} of {len(selected)} commit(s); "
                   f"{violations} date comparison(s)")
        attached = git("rev-parse", "--symbolic-full-name", "HEAD").strip().startswith(b"refs/heads/")
        cache = dict(commits)
        candidate = suggest_fix(selected, parents, commits, affected, attached, cache)
        report_fix_count(selected, parents, commits, attached, cache, candidate)
        return 1
    output.row("ok", "Chronological", f"{len(selected)} commit(s) checked")
    return 0


def fix_candidate(oid, parent_ids, child, commits, reasons, prefer_relative_backdate=False,
                  parent_of=None, emit=True):
    dates = commits[oid][2]
    parent_dates = [stamp for parent in parent_ids for stamp, _ in commits[parent][2].values()]
    lower = max(parent_dates, default=0)
    upper = min(stamp for stamp, _ in commits[child][2].values()) if child else None
    if reasons and emit:
        output.row("warn", oid[:12].decode(), "Cannot suggest a fix: " + "; ".join(reasons))
    if upper is not None and lower > upper:
        if emit:
            output.row("warn", oid[:12].decode(), "No date fits between parents and child.")
        return None, True

    existing = max(stamp for stamp, _ in dates.values())
    if parent_ids:
        base = commits[parent_ids[0]][2][b"committer"][0]
        base -= base % 60
        minimum = max(0, (lower - base + 59) // 60)
        maximum = min(99999999, (upper - base - 59) // 60) if upper is not None else 99999999
        if minimum <= maximum:
            if emit:
                prefix = f"Fix parent of {parent_of[:12].decode()}: " if parent_of else ""
                output.row("info", oid[:12].decode(),
                           f"{prefix}safe --relative {minimum}m–{maximum}m")
            preferred = max(minimum, (existing - base + 59) // 60)
            if preferred <= maximum and not reasons:
                return ("--relative", preferred, b"", False), False
            if prefer_relative_backdate and upper is not None and existing > upper and not reasons:
                earliest_existing = min(stamp for stamp, _ in dates.values())
                preferred = min(maximum, max(minimum, (earliest_existing - base + 59) // 60))
                return ("--relative", preferred, b"", True), False
        elif emit:
            output.row("info", oid[:12].decode(), "No safe whole-minute --relative range.")
    elif emit:
        output.row("info", oid[:12].decode(), "Root commit: --relative is unavailable.")
    if reasons:
        return None, False
    stamp = max(existing, lower)
    if upper is not None:
        stamp = min(stamp, upper)
    offset = dates[b"committer"][1]
    return ("--date", stamp, offset, stamp < existing), False


def suggest_fix(selected, parents, commits, affected, attached, cache, emit=True):
    signed = False
    merge = False
    candidates = []
    for index, oid in enumerate(selected):
        lines, _, _ = commits[oid]
        signed = signed or has_signature(lines)
        merge = merge or len(parents[oid]) > 1
        if oid not in affected:
            continue
        reasons = []
        if signed:
            reasons.append("the rewrite includes a signed commit")
        if index and merge:
            reasons.append("the rewrite includes a merge")
        if index and not attached:
            reasons.append("an older commit requires a checked-out branch")
        child = selected[index - 1] if index else None
        candidate, no_room = fix_candidate(oid, parents[oid], child, commits, reasons, emit=emit)
        if candidate:
            candidates.append((index, oid, *candidate))
        if not no_room:
            continue

        parent = parents[oid][0]
        parent_lines = commits[parent][0]
        parent_ids = commit_parents(parent_lines)
        parent_reasons = []
        if signed or has_signature(parent_lines):
            parent_reasons.append("the rewrite includes a signed commit")
        if merge or len(parent_ids) > 1:
            parent_reasons.append("the rewrite includes a merge")
        if not attached:
            parent_reasons.append("an older commit requires a checked-out branch")
        if parent_reasons:
            if emit:
                output.row("warn", parent[:12].decode(),
                           f"Cannot fix parent of {oid[:12].decode()}: " + "; ".join(parent_reasons))
            continue
        missing = [item for item in parent_ids if item not in commits]
        unseen = list(dict.fromkeys(item for item in missing if item not in cache))
        cache.update(read_commits(unseen))
        commits.update((item, cache[item]) for item in missing)
        candidate, _ = fix_candidate(parent, parent_ids, oid, commits, [], prefer_relative_backdate=True,
                                     parent_of=oid, emit=emit)
        if candidate:
            candidates.append((index + 1, parent, *candidate))
    if candidates:
        _, oid, mode, value, offset, moves_back = max(candidates, key=lambda item: item[0])
        if emit:
            argument = f"--relative {value}m" if mode == "--relative" else f'"@{value} {offset.decode()}"'
            detail = oid[:12].decode() + (" (moves a date earlier)" if moves_back else "")
            output.row("info", "Suggested fix", detail)
            output.note(f'git amend-date {argument} {oid.decode()}')
            output.note("Re-run verify; descendant hashes change.")
        return oid, mode, value, offset
    return None


def report_fix_count(selected, parents, commits, attached, cache, candidate):
    remaining = min(SIMULATION_MAX_STATES, max(61, SIMULATION_MAX_WORK // max(1, len(selected))))
    memo = {}
    positions = {oid: index for index, oid in enumerate(selected)}

    def simulate(state, changed, depth, next_fix=None):
        nonlocal remaining
        if remaining <= 0:
            return "limit", None
        remaining -= 1
        affected = {
            oid for oid in selected
            if any(state[oid][2][kind][0] < state[parent][2][kind][0]
                   for parent in parents[oid] for kind in (b"author", b"committer"))
        }
        if not affected:
            return "fixed", 0
        if depth >= SIMULATION_MAX_DEPTH:
            return "limit", None
        # A suggested fix cannot introduce a checked adjacent violation, so
        # future candidates can only involve currently affected commits or their parents.
        relevant = set(affected)
        for oid in affected:
            index = positions[oid]
            if index:
                relevant.add(selected[index - 1])
            relevant.update(parents[oid])
            if parents[oid]:
                relevant.update(commit_parents(state[parents[oid][0]][0]))
        key = (tuple(sorted(affected)),
               tuple(sorted((oid, value) for oid, value in changed.items() if oid in relevant)))
        if key in memo:
            return memo[key]
        fix = next_fix or suggest_fix(selected, parents, state, affected, attached, cache, emit=False)
        if not fix:
            return "blocked", None
        oid, mode, value, offset = fix
        seconds = range(60) if mode == "--relative" else (0,)
        if mode == "--relative":
            parent = commit_parents(state[oid][0])[0]
            stamp, offset = state[parent][2][b"committer"]
            base = stamp - stamp % 60 + value * 60
        else:
            base = value
        outcomes = set()
        for second in seconds:
            stamp = base + second
            lines, message, _ = state[oid]
            dates = {b"author": (stamp, offset), b"committer": (stamp, offset)}
            updated = dict(state)
            updated[oid] = (lines, message, dates)
            next_changed = dict(changed)
            next_changed[oid] = (stamp, offset)
            status, count = simulate(updated, next_changed, depth + 1)
            if status == "limit":
                return status, count
            outcomes.add((status, count + 1 if status == "fixed" else None))
            if len(outcomes) > 1:
                return "timing", None
        result = outcomes.pop()
        memo[key] = result
        return result

    if not candidate:
        output.row("warn", "Fix count", "Cannot finish with suggested fixes.")
        return
    try:
        status, count = simulate(dict(commits), {}, 0, candidate)
    except (OSError, ValueError, OverflowError) as error:
        output.row("warn", "Fix count", f"Could not simulate: {error}")
        return
    if status == "fixed":
        detail = "1 fix is enough for the checked commits" if count == 1 else f"{count} fixes for the checked commits"
        output.row("ok", "Fix count", detail)
    elif status == "blocked":
        output.row("warn", "Fix count", "Cannot finish with suggested fixes.")
    elif status == "timing":
        output.row("warn", "Fix count", "Depends on command start times or may be blocked.")
    else:
        output.row("warn", "Fix count", "Unknown: simulation limit reached.")


def amend(mode, value, commit="HEAD", started_at=None):
    reference = git("rev-parse", "--symbolic-full-name", "HEAD").strip().decode()
    old = git("rev-parse", "--verify", "HEAD").strip()
    selected = git("rev-parse", "--verify", "--end-of-options", commit + "^{commit}").strip()
    if selected != old and not reference.startswith("refs/heads/"):
        raise ValueError("older commits require a checked-out branch; nothing was changed")
    plan = []
    current = old
    while True:
        lines, message, dates = fields(git("cat-file", "commit", current.decode()))
        parents = commit_parents(lines)
        if selected != old and len(parents) > 1:
            raise ValueError("older-commit rewrites cannot include merges; nothing was changed")
        if has_signature(lines):
            raise ValueError("signed commits are not supported; nothing was changed")
        plan.append((current, lines, message))
        if current == selected:
            break
        if not parents:
            raise ValueError("commit is not an ancestor of HEAD; nothing was changed")
        current = parents[0]
    if mode == "--date":
        target = explicit_date(value)
        targets = {kind: target for kind in dates}
    elif mode == "--ago-seconds":
        stamp = int(time.time()) - int(value)
        offset = datetime.fromtimestamp(stamp).astimezone().strftime("%z").encode()
        targets = {kind: (stamp, offset) for kind in dates}
    elif mode == "--relative-seconds":
        if not parents:
            raise ValueError("relative dates require a parent commit; nothing was changed")
        _, _, parent_dates = fields(git("cat-file", "commit", parents[0].decode()))
        stamp, offset = parent_dates[b"committer"]
        # Replace the parent's seconds with the command-start seconds.
        stamp = stamp - stamp % 60 + int(value) + int(started_at) % 60
        targets = {kind: (stamp, offset) for kind in dates}
    else:
        targets = {kind: (stamp - int(value), offset) for kind, (stamp, offset) in dates.items()}
    if any(stamp < 0 for stamp, _ in targets.values()):
        raise ValueError("dates before the Unix epoch are not supported")
    subject = message.split(b"\n", 1)[0].decode(errors="replace")
    output.section(f"{selected[:12].decode()} {subject}")
    for label, values in (("Before", dates), ("After", targets)):
        output.table_header("%s", label)
        if values[b"author"] == values[b"committer"]:
            output.note("Both       " + formatted(*values[b"author"]))
        else:
            for kind in (b"author", b"committer"):
                output.note(f"{kind.decode().capitalize():<10} " + formatted(*values[kind]))
    if len(plan) > 1:
        output.note(f"Rewrites {len(plan)} hashes on {reference.removeprefix('refs/heads/')}; "
                    "other branches stay unchanged.")
    for parent in parents:
        _, _, parent_dates = fields(git("cat-file", "commit", parent.decode()))
        for kind in (b"author", b"committer"):
            if targets[kind][0] < parent_dates[kind][0]:
                output.row("warn", kind.decode().capitalize(),
                           f"Earlier than parent {parent[:12].decode()}")
                output.note("Parent: " + formatted(*parent_dates[kind]))
    published = git("for-each-ref", "--format=%(refname:short)",
                    "--contains=" + selected.decode(), "refs/remotes").decode().splitlines()
    if published:
        output.row("warn", "Already pushed", ", ".join(published))
        output.note("Based on local remote-tracking refs; coordinate before force-pushing.")
    elif git("remote").strip() and not git("for-each-ref", "--format=%(refname)", "refs/remotes").strip():
        output.row("warn", "Pushed status unknown", "No local remote-tracking refs; no fetch was run.")
    sys.stdout.flush()
    library = Path(__file__).resolve().parent / "package-manager/_update-lib.sh"
    confirmation = subprocess.run([
        "/bin/bash", "-c",
        'source "$1" || exit 2; confirm_apply "Change these commit dates?" false false',
        "amend-date-confirm", str(library),
    ])
    if confirmation.returncode == 1:
        return 0
    if confirmation.returncode:
        raise ValueError("confirmation failed")
    if git("rev-parse", "--symbolic-full-name", "HEAD").strip().decode() != reference:
        raise ValueError("the checked-out branch changed during confirmation; nothing was changed")
    rewritten = {}
    for oid, lines, message in reversed(plan):
        replacement = []
        for line in lines:
            match = DATE.fullmatch(line)
            if oid == selected and match:
                stamp, offset = targets[match[1]]
                line = match[1] + b" " + match[2] + b" " + str(stamp).encode() + b" " + offset
            elif line.startswith(b"parent "):
                parent = line.split(b" ", 1)[1]
                line = b"parent " + rewritten.get(parent, parent)
            replacement.append(line)
        updated = b"\n".join(replacement) + b"\n\n" + message
        rewritten[oid] = git("hash-object", "-t", "commit", "-w", "--stdin", data=updated).strip()
    new = rewritten[old]
    git("update-ref", "-m", "amend-date: change commit dates", reference, new.decode(), old.decode())
    output.row("ok", "Updated", f"{selected[:12].decode()} -> {rewritten[selected][:12].decode()}")
    return 0


def main():
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:
        print("Usage: git-amend-date.py <--ago-seconds|--shift-seconds|--relative-seconds|--date|--verify> <value> [commit] [start-time]\n\n"
              "Internal helper; use git amend-date instead.\n\n  -h, --help  Show help")
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--verify":
        try:
            return verify(sys.argv[2])
        except (OSError, ValueError, OverflowError) as error:
            print(f"Error: {error}", file=sys.stderr)
            return 2
    if not (len(sys.argv) in (3, 4) and sys.argv[1] in ("--ago-seconds", "--shift-seconds", "--date")
            or len(sys.argv) == 5 and sys.argv[1] == "--relative-seconds"):
        print("Error: internal helper requires a mode and value.", file=sys.stderr)
        return 2
    try:
        return amend(*sys.argv[1:])
    except (OSError, ValueError, OverflowError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
