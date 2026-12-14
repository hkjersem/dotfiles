"""Confirmed cleanup of older Copilot chats (native delete, Trash backup) and Codex threads (archive)."""

from dataclasses import dataclass
from datetime import datetime
import itertools
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess

from lib.agent_chats import (children, codex_chats, database_rows, home_relative, restoration_protections,
                             timestamp, workspace)
from lib.agent_sessions import UUID, agent_home
from lib.codex_app_server import AppServer, RejectedError
from lib.agent_storage import storage_info
from lib.filesystem import display
import output


HELPER = Path(__file__).resolve().parent / "copilot-sessions.mjs"
SCHEDULE_MARKER = b'"session.schedule_created"'
# Lifted only for sessions passed with --include-session; every other reason always protects.
SOFT_REASONS = ("named", "schedule events")


@dataclass(frozen=True)
class Candidate:
    session: str
    project: str
    title: str
    updated: float
    fingerprint: tuple
    reasons: tuple


def schedule_evidence(folder):
    """Look only for the event type marker; transcript content is never decoded or shown."""
    for path in children(folder):
        if path.suffix != ".jsonl" or not stat.S_ISREG(storage_info(path).st_mode):
            continue
        with path.open("rb") as stream:
            tail = b""
            while chunk := stream.read(1 << 20):
                if SCHEDULE_MARKER in tail + chunk:
                    return True
                tail = chunk[-len(SCHEDULE_MARKER):]
    return False


def copilot_plan(cutoff, include, warnings):
    """Older Copilot CLI chats: (selected, kept) with exclusion reasons, fail-closed on unknowns."""
    home = agent_home("copilot")
    if not home.is_absolute():
        raise OSError("COPILOT_HOME must be an absolute path")
    try:
        app = {row["id"] for row in database_rows(home / "data.db", "sessions", ("id",))}
    except FileNotFoundError:
        app = set()
    except (OSError, sqlite3.Error) as error:
        raise OSError(f"Copilot app sessions unavailable: {error}") from error
    try:
        titles = {row["id"]: row["summary"] for row in
                  database_rows(home / "session-store.db", "sessions", ("id", "summary"))}
    except (OSError, sqlite3.Error):
        titles = {}
    protections = restoration_protections(warnings)
    selected, kept = [], []
    for folder in children(home / "session-state"):
        if not re.fullmatch(UUID, folder.name):
            continue
        try:
            info = storage_info(folder)
            if not stat.S_ISDIR(info.st_mode):
                continue
            entries = children(folder)
            values = workspace(folder / "workspace.yaml")
            journal = folder / "events.jsonl"
            journal_info = storage_info(journal) if journal.exists() else None
            declared = timestamp(values.get("updated_at"))
            updated = max(declared, journal_info.st_mtime) if declared and journal_info else declared
            if updated is not None and updated >= cutoff:
                continue
            reasons = []
            if updated is None:
                reasons.append("unknown activity date")
            # Older chats predate last_client_name; their creator is then the only recorded client.
            creator, last = values.get("client_name"), values.get("last_client_name")
            if creator != "github/cli" or last not in (None, "github/cli"):
                reasons.append(f"not CLI-only ({creator or 'unknown'}, last {last or 'unknown'})")
            elif any(entry.name.startswith("vscode.") for entry in entries):
                reasons.append("not CLI-only (VS Code files)")
            if folder.name in app:
                reasons.append("registered in the Copilot app")
            if any(entry.name.startswith("inuse.") or entry.name == ".hold" for entry in entries):
                reasons.append("in use (lock present)")
            for reason in sorted(protections.get(("copilot", folder.name), ())):
                reasons.append(reason)
            if values.get("user_named") == "true":
                reasons.append("named")
            if not reasons or set(reasons) <= set(SOFT_REASONS):
                if schedule_evidence(folder):
                    reasons.append("schedule events")
            if folder.name in include:
                reasons = [reason for reason in reasons if reason not in SOFT_REASONS]
            fingerprint = (info.st_ino, journal_info.st_size if journal_info else None,
                           journal_info.st_mtime_ns if journal_info else None)
            candidate = Candidate(folder.name, values.get("cwd") or "",
                                  values.get("name") or titles.get(folder.name) or "",
                                  updated or 0, fingerprint, tuple(reasons))
            (kept if reasons else selected).append(candidate)
        except (OSError, ValueError, UnicodeError) as error:
            warnings.append(f"{display(folder)}: {display(error)}")
    return (sorted(selected, key=lambda c: (c.updated, c.session)),
            sorted(kept, key=lambda c: (c.updated, c.session)))


def codex_plan(cutoff, warnings):
    """Older, unarchived top-level Codex threads; pinned and subagent threads are kept."""
    home = agent_home("codex")
    if not home.is_absolute():
        raise OSError("CODEX_HOME must be an absolute path")
    selected, kept = [], []
    for chat in codex_chats(home, warnings):
        flags = chat.flags.split("; ") if chat.flags else []
        if "archived" in flags or (chat.updated is not None and chat.updated >= cutoff):
            continue
        reasons = [flag for flag in flags if flag in ("pinned", "subagent thread")]
        if chat.updated is None:
            reasons.append("unknown activity date")
        candidate = Candidate(chat.session, chat.project or "", chat.title or "", chat.updated or 0,
                              (chat.updated,), tuple(reasons))
        (kept if reasons else selected).append(candidate)
    return (sorted(selected, key=lambda c: (c.updated, c.session)),
            sorted(kept, key=lambda c: (c.updated, c.session)))


def short_project(path):
    text = home_relative(path)
    return "..." + text[-29:] if len(text) > 32 else text


def show_plan(provider, selected, kept, verbose):
    columns = "%-20s %-32s %s"
    output.section("Selected")
    if selected:
        output.table_header(columns, "Activity", "Project", "Title")
        for chat in selected:
            date = datetime.fromtimestamp(chat.updated).strftime("%d.%m.%Y kl. %H.%M")
            title = " ".join(display(chat.title or "(title unavailable)").split())
            print("  " + columns % (date, short_project(chat.project) if chat.project else "(unavailable)",
                                    title[:60] + "..." if len(title) > 63 else title))
            if verbose:
                output.note(f"ID: {chat.session}")
    else:
        output.note("No older chats qualify.", indent=2)
    if kept:
        output.section("Kept")
        counts = {}
        for chat in kept:
            for reason in chat.reasons:
                key = "not CLI-only" if reason.startswith("not CLI-only") else reason
                counts[key] = counts.get(key, 0) + 1
        output.table_header("%5s  %s", "Chats", "Reason")
        for reason, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            print("  " + "%5s  %s" % (count, reason))
        if sum(counts.values()) > len(kept):
            output.note("A chat kept for several reasons is counted under each.", indent=2)
        if verbose:
            for chat in kept:
                output.note(f"{chat.session}  {display(chat.title or '(title unavailable)')}: "
                            + "; ".join(chat.reasons), indent=2)
        if provider == "copilot" and any(set(c.reasons) <= set(SOFT_REASONS) for c in kept):
            output.note("Named or scheduled chats can be selected with --include-session ID.", indent=2)


def copy_to_trash(home, sessions):
    stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
    name = f"clean-agents copilot {stamp}"
    target = Path.home() / ".Trash" / name
    # Names have one-second resolution; number a repeat within the same second, as Finder does.
    for number in itertools.count(2):
        try:
            target.mkdir(parents=True)
            break
        except FileExistsError:
            target = target.with_name(f"{name} {number}")
    sources = [str(home / "session-state" / session) for session in sessions]
    for start in range(0, len(sources), 100):
        # -c clones on APFS, so the backup costs no space until the originals are deleted.
        subprocess.run(["/bin/cp", "-cR", *sources[start:start + 100], str(target)], check=True)
    return target


def node_command():
    node = shutil.which("node")
    if node is None:
        raise OSError("Node is required to call Copilot's session runtime")
    return node


def copilot_rpc(runtime, action, ids):
    result = subprocess.run([node_command(), str(HELPER), str(runtime)],
                            input=json.dumps({"action": action, "ids": ids}),
                            capture_output=True, text=True, timeout=660)
    if result.returncode != 0:
        raise OSError("Copilot session runtime failed: " + (result.stderr.strip().splitlines() or ["no output"])[-1])
    try:
        reply = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as error:
        raise OSError("Copilot session runtime returned no result") from error
    if not isinstance(reply.get("inUse"), list) or not isinstance(reply.get("freedBytes"), dict):
        raise OSError("Copilot session runtime returned an unexpected result")
    return reply


def apply_copilot(runtime, selected, revalidate, confirm):
    home = agent_home("copilot")
    ids = [chat.session for chat in selected]
    in_use = set(copilot_rpc(runtime, "check", ids)["inUse"])
    if in_use:
        output.note(f"{len(in_use)} selected chat(s) are in use and will be kept.", indent=2)
    if not confirm(f"Delete {len(selected) - len(in_use)} Copilot chat(s)? A copy goes to the Trash."):
        return 0
    if revalidate() != selected:
        raise OSError("Chats changed after preview; nothing deleted")
    ids = [session for session in ids if session not in in_use]
    trash = copy_to_trash(home, ids)
    output.section("Deleting")
    try:
        reply = copilot_rpc(runtime, "delete", ids)
    except (OSError, subprocess.SubprocessError) as error:
        output.row("warn", "Interrupted", display(error))
        reply = {"inUse": [], "freedBytes": {}}
    deleted = failed = 0
    for session in ids:
        if not (home / "session-state" / session).exists():
            deleted += 1
            continue
        failed += 1
        # Copilot leaves a chat it reports in use untouched; any other chat may be partly deleted, so its copy stays.
        if session in reply["inUse"]:
            output.row("warn", "Kept", f"{session}: in use")
            shutil.rmtree(trash / session, ignore_errors=True)
        else:
            output.row("warn", "Kept", f"{session}: not deleted by Copilot; its copy stays in the Trash")
    output.row("ok", "Deleted", f"{deleted} chat(s)")
    output.note(f"Copies: {display(trash)}", indent=2)
    output.note("Restore a chat by moving its folder back to ~/.copilot/session-state.", indent=2)
    return int(bool(failed))


def apply_codex(selected, revalidate, confirm):
    if not confirm(f"Archive {len(selected)} Codex thread(s)? Archived threads can be restored in Codex."):
        return 0
    if revalidate() != selected:
        raise OSError("Threads changed after preview; nothing archived")
    done = {"archived": 0, "kept": 0}
    output.section("Archiving")
    try:
        with AppServer("clean-agents") as server:
            archive_threads(server, selected, done)
    except RuntimeError as error:
        # A thread counts only once its archive request is answered; the one in flight is unknown.
        output.row("warn", "Stopped", display(error))
        done["kept"] += 1
    output.row("ok", "Archived", f"{done['archived']} thread(s)")
    output.note("Restore from Codex's archived chats.", indent=2)
    return int(bool(done["kept"]))


def archive_threads(server, selected, done):
    loaded = set(server.paged("thread/loaded/list"))
    for chat in selected:
        if chat.session in loaded:
            reason = "loaded in Codex"
        else:
            try:
                reason = "queued messages" if server.paged("thread/queue/list", {"threadId": chat.session}) else ""
            except RejectedError as error:
                reason = f"queue unknown ({display(error)})"
        if reason:
            done["kept"] += 1
            output.row("warn", "Kept", f"{chat.session}: {reason}")
            continue
        server.request("thread/archive", {"threadId": chat.session})
        done["archived"] += 1
