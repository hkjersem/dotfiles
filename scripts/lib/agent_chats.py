"""Read-only saved-chat metadata; never read messages from transcript files or query message tables.

The only transcript content read is the first, session-metadata line of an unarchived Codex
subagent rollout, for the parent thread ID the database does not record."""

from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from typing import Optional

from lib import copilot_homes
from lib.agent_sessions import UUID, agent_home, record_home, restoration_record
from lib.agent_storage import storage_info
from lib.filesystem import display
from lib.processes import process_snapshot
import output


@dataclass(frozen=True)
class Chat:
    agent: str
    session: str
    project: str
    title: str
    updated: Optional[float]
    source: str
    flags: str = ""
    home: Optional[Path] = None


def timestamp(value):
    """Provider ISO dates without an offset (SQLite datetime) are UTC."""
    try:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            result = float(value)
        else:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            result = result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result
            result = result.timestamp()
        if not math.isfinite(result) or result <= 0:
            return None
        datetime.fromtimestamp(result, timezone.utc)
        return result
    except (ValueError, OverflowError, OSError):
        return None


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def metadata_file(path):
    before = storage_info(path)
    if not stat.S_ISREG(before.st_mode):
        raise OSError(f"Not a regular metadata file: {path}")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError as error:
        raise OSError(f"Metadata disappeared while opening: {path}") from error
    with os.fdopen(fd, "rb") as stream:
        if identity(os.fstat(stream.fileno())) != identity(before):
            raise OSError(f"Metadata changed while opening: {path}")
        yield stream
        try:
            current = storage_info(path)
        except FileNotFoundError as error:
            raise OSError(f"Metadata disappeared while reading: {path}") from error
        if (identity(os.fstat(stream.fileno())) != identity(before)
                or identity(current) != identity(before)):
            raise OSError(f"Metadata changed while reading: {path}")


def read_metadata(path):
    with metadata_file(path) as stream:
        value = stream.read((8 << 20) + 1)
        if len(value) > 8 << 20:
            raise OSError(f"Metadata file too large: {path}")
        return value.decode("utf-8")


def children(path):
    try:
        info = storage_info(path)
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(info.st_mode):
        raise OSError(f"Not a metadata directory: {path}")
    return sorted(path.iterdir())


def database_rows(path, table, required, optional=()):
    """Copy DB and WAL before querying so SQLite cannot write provider SHM files."""
    paths = (path, Path(str(path) + "-wal"))
    before = {}
    with tempfile.TemporaryDirectory(prefix="dotfiles-chat-metadata-") as directory:
        target = Path(directory) / path.name
        for source in paths:
            try:
                before[source] = identity(storage_info(source))
            except FileNotFoundError:
                before[source] = None
                if source == path:
                    raise
                continue
            try:
                with metadata_file(source) as stream, (Path(directory) / source.name).open("wb") as dest:
                    shutil.copyfileobj(stream, dest)
            except FileNotFoundError as error:
                raise OSError(f"Metadata disappeared during snapshot: {source}") from error
        for source, expected in before.items():
            try:
                current = identity(storage_info(source))
            except FileNotFoundError:
                current = None
            if current != expected:
                raise OSError(f"Database changed during snapshot: {source}")
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            if not set(required).issubset(columns):
                raise OSError(f"Unsupported {table} metadata schema: {path}")
            selected = (*required, *(name for name in optional if name in columns))
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(f"SELECT {','.join(selected)} FROM {table}")]


def workspace(path):
    """Read only the loader's scalar workspace metadata, not transcript events."""
    values = {}
    lines = read_metadata(path).splitlines()
    for position, line in enumerate(lines):
        match = re.fullmatch(r"(cwd|name|updated_at|user_named|client_name|last_client_name):\s*(.*)", line)
        if not match:
            continue
        key, value = match.groups()
        if value.startswith('"'):
            value = json.loads(value)
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1].replace("''", "'")
        elif value.startswith(("|", ">")):
            if key != "name" or not re.fullmatch(r"[|>][+-]?", value):
                raise OSError(f"Unsupported multiline workspace metadata: {path}")
            block = []
            for continuation in lines[position + 1:]:
                if continuation and not continuation.startswith(" "):
                    break
                block.append(continuation.strip())
            # Titles are displayed on one line, independent of YAML folding/chomping.
            value = " ".join(" ".join(block).split())
        values[key] = value
    return values


def copilot_chats(home, warnings):
    chats = {}
    database = home / "session-store.db"
    try:
        rows = database_rows(database, "sessions", ("id", "cwd", "summary", "updated_at"))
        for row in rows:
            session = row["id"]
            if not isinstance(session, str) or not session:
                raise OSError(f"Invalid session ID in {database}")
            chats[session] = Chat("copilot", session, row["cwd"] or "", row["summary"] or "",
                                  timestamp(row["updated_at"]), "session updated_at")
    except FileNotFoundError:
        pass
    except (OSError, sqlite3.Error) as error:
        warnings.append(str(error))
    for folder in children(home / "session-state"):
        try:
            if folder.name.startswith("."):
                continue
            if not stat.S_ISDIR(storage_info(folder).st_mode):
                continue
            path = folder / "workspace.yaml"
            try:
                values = workspace(path)
            except FileNotFoundError:
                values = {}
            old = chats.get(folder.name)
            date = timestamp(values.get("updated_at"))
            updated = max((value for value in (date, old.updated if old else None)
                           if value is not None), default=None)
            named = values.get("user_named") == "true"
            markers = any(entry.name == ".hold" or entry.name.startswith("inuse.")
                          for entry in folder.iterdir())
            flags = "; ".join(text for condition, text in (
                (named, "named"), (markers, "activity marker (unverified)"),
            ) if condition)
            chats[folder.name] = Chat("copilot", folder.name,
                                     values.get("cwd") or (old.project if old else ""),
                                     values.get("name") or (old.title if old else ""),
                                     updated, "session/workspace updated_at", flags)
        except (OSError, ValueError, UnicodeError) as error:
            warnings.append(f"{folder}: {error}")
    try:
        rows = database_rows(home / "data.db", "sessions", ("id", "updated_at"),
                             ("title", "session_type", "archived_at", "is_running",
                              "execution_location", "is_cloud_worker", "remote_lifecycle_owned"))
        for row in rows:
            session = row["id"]
            if not isinstance(session, str) or not session:
                raise OSError(f"Invalid app session ID in {home / 'data.db'}")
            location = row.get("execution_location")
            nonlocal_session = (location not in (None, "local") or row.get("is_cloud_worker")
                                or row.get("remote_lifecycle_owned"))
            key = session if location == "local" and not nonlocal_session else ("app", session)
            old = chats.get(key)
            app_updated = timestamp(row["updated_at"])
            updated = max((value for value in (app_updated, old.updated if old else None)
                           if value is not None), default=None) if app_updated else None
            flags = [old.flags] if old and old.flags else []
            flags.append("app registered")
            if row.get("archived_at"):
                flags.append("archived")
            if row.get("is_running"):
                flags.append("app reports running")
            if row.get("session_type") == "project":
                flags.append("app project session")
            if nonlocal_session:
                flags.append("app non-local")
            elif location is None:
                flags.append("app location unknown")
            chats[key] = Chat(
                "copilot", session, old.project if old else "",
                (old.title if old and old.title else row.get("title")) or "",
                updated, "runtime/app updated_at" if old else "app updated_at",
                "; ".join(flags),
            )
    except FileNotFoundError:
        pass
    except (OSError, sqlite3.Error) as error:
        warnings.append(str(error))
    return list(chats.values())


def claude_chats(home, warnings):
    chats = {}
    for project in children(home / "projects"):
        try:
            if not stat.S_ISDIR(storage_info(project).st_mode):
                continue
            try:
                index = json.loads(read_metadata(project / "sessions-index.json"))
                entries = index["entries"]
                if not isinstance(entries, list):
                    raise ValueError("entries is not a list")
                for entry in entries:
                    session = entry["sessionId"]
                    if not isinstance(session, str) or not session:
                        raise ValueError("invalid sessionId")
                    chats[(project, session)] = Chat(
                        "claude", session, entry.get("projectPath") or "",
                        entry.get("customTitle") or entry.get("summary") or "",
                        timestamp(entry.get("modified")), "sessions-index modified",
                        "sidechain" if entry.get("isSidechain") else "",
                    )
            except FileNotFoundError:
                pass
            for transcript in children(project):
                if transcript.suffix != ".jsonl":
                    continue
                info = storage_info(transcript)
                if not stat.S_ISREG(info.st_mode):
                    raise OSError(f"Not a regular transcript: {transcript}")
                key = (project, transcript.stem)
                if key not in chats:
                    chats[key] = Chat("claude", transcript.stem, "", "",
                                      timestamp(info.st_mtime), "transcript mtime (fallback)",
                                      f"project metadata unavailable; storage: {project.name}")
        except (OSError, ValueError, KeyError, TypeError, UnicodeError) as error:
            warnings.append(f"{project}: {error}")
    return list(chats.values())


CODEX_SUBAGENT_KEPT = {
    "parent active": "subagent of an active thread",
    "parent not recorded": "subagent, parent not recorded",
    "parent unreadable": "subagent, parent unreadable",
}
ROLLOUT_METADATA_LIMIT = 4 * 1024 * 1024


def codex_kept_reasons(flags):
    """Why Codex chat cleanup keeps an unarchived thread: pinned, or a subagent whose parent is not archived or gone."""
    flags = flags.split("; ") if flags else []
    reasons = ["pinned"] if "pinned" in flags else []
    if "subagent thread" in flags:
        parent = next((flag for flag in flags if flag.startswith("parent ")), None)
        if parent not in ("parent archived", "parent missing"):
            reasons.append(CODEX_SUBAGENT_KEPT.get(parent, "subagent thread"))
    return reasons


def rollout_parent(home, session, path):
    """Parent thread ID from the session-metadata line of a Codex rollout under home; None when not recorded."""
    if not isinstance(path, str) or not path:
        raise ValueError("rollout path not recorded")
    roots = [os.path.realpath(home / name) for name in ("sessions", "archived_sessions")]
    for candidate in (path, path + ".zst"):
        real = os.path.realpath(candidate)
        if not any(real.startswith(root + os.sep) for root in roots) or not os.path.isfile(real):
            continue
        if real.endswith(".zst"):
            from compression import zstd
            opener = zstd.open
        else:
            opener = open
        # Bytes, so only a literal LF ends the line and nothing after it is decoded.
        with opener(real, "rb") as handle:
            line = handle.readline(ROLLOUT_METADATA_LIMIT)
        if not line.endswith(b"\n"):
            raise ValueError("first rollout line is incomplete or too long")
        record = json.loads(line.decode("utf-8"))
        payload = record.get("payload") if isinstance(record, dict) and record.get("type") == "session_meta" else None
        if not isinstance(payload, dict) or payload.get("id") != session:
            raise ValueError("first rollout line is not this thread's session metadata")
        parent = payload.get("parent_thread_id")
        return parent if isinstance(parent, str) and parent else None
    raise ValueError("rollout not found under the Codex home")


def codex_parent_flag(home, row, source, archived):
    """Parent status of an unarchived subagent thread, from its source or rollout metadata."""
    spawn = source["subagent"].get("thread_spawn") if isinstance(source["subagent"], dict) else None
    parent = spawn.get("parent_thread_id") if isinstance(spawn, dict) else None
    if not isinstance(parent, str) or not parent:
        try:
            parent = rollout_parent(home, row["id"], row.get("rollout_path"))
        except Exception:  # Any failure keeps the thread; zstd errors share no base with OSError.
            return "parent unreadable"
    if parent is None:
        return "parent not recorded"
    if parent not in archived:
        return "parent missing"
    return "parent archived" if archived[parent] else "parent active"


def codex_chats(home, warnings):
    databases = [path for path in children(home) if re.fullmatch(r"state_\d+\.sqlite", path.name)]
    if not databases:
        if children(home / "sessions") or children(home / "archived_sessions"):
            warnings.append(f"Codex rollouts exist but no supported state database was found: {home}")
        return []
    database = max(databases, key=lambda path: int(path.stem.split("_")[1]))
    rows = database_rows(database, "threads", ("id", "cwd", "title", "updated_at", "archived"),
                         ("updated_at_ms", "name", "is_pinned", "source", "rollout_path"))
    archived = {row["id"]: bool(row["archived"]) for row in rows}
    chats = []
    for row in rows:
        if not isinstance(row["id"], str) or not row["id"]:
            raise OSError(f"Invalid thread ID in {database}")
        updated = timestamp(row.get("updated_at_ms") / 1000) if isinstance(
            row.get("updated_at_ms"), (float, int)) else None
        source = row.get("source")
        try:
            source = json.loads(source) if isinstance(source, str) else source
        except ValueError:
            source = None
        subagent = isinstance(source, dict) and "subagent" in source
        parent = codex_parent_flag(home, row, source, archived) if subagent and not row["archived"] else None
        chats.append(Chat("codex", row["id"], row["cwd"], row.get("name") or row["title"],
                          updated or timestamp(row["updated_at"]), "thread updated_at",
                          "; ".join(text for condition, text in (
                              (row["archived"], "archived"), (row.get("is_pinned"), "pinned"),
                              (subagent, "subagent thread"), (parent, parent),
                          ) if condition)))
    return chats


def project_roots(paths):
    """Absolute and symlink-resolved forms of each --project folder."""
    roots = set()
    for path in paths:
        absolute = os.path.abspath(os.path.expanduser(path))
        roots.update((absolute, os.path.realpath(absolute)))
    return roots


def home_relative(path):
    home = str(Path.home())
    absolute = os.path.abspath(os.path.expanduser(path))
    return display("~" + absolute[len(home):] if absolute == home or absolute.startswith(home + "/") else absolute)


def home_key(home):
    """Comparable form of an agent home, for matching chats to restoration records."""
    return os.path.realpath(os.path.expanduser(str(home)))


def project_context(args):
    """Context-line parts describing --project, --exact, --exclude-project, --context and --missing-folder."""
    return ([f"project: {home_relative(path)}{'' if args.exact else ' and below'}" for path in args.project]
            + [f"excluding: {home_relative(path)} and below" for path in args.exclude_project]
            + ([f"context: {args.context} folders"] if args.context else [])
            + (["missing start folders"] if args.missing_folder else []))


def folder_missing(folder):
    """True when no start folder was recorded or it no longer exists. Any other status failure,
    such as denied access, raises, so an unreadable folder is never taken for a deleted one."""
    if not folder:
        return True
    if not os.path.isabs(folder):
        return False
    try:
        return not copilot_homes.folder_exists(folder)
    except copilot_homes.HomeError as error:
        raise OSError(f"Folder status unavailable: {display(error)}") from None


def start_contexts(folders):
    """Work or personal context of each start folder; None when neither applies."""
    # Like the files scans: shown only on a terminal, after two seconds, at most five times a second.
    shown, next_update = [], time.monotonic() + 2

    def progress(done, total):
        nonlocal next_update
        if time.monotonic() >= next_update and sys.stdout.isatty():
            next_update = time.monotonic() + 0.2
            output.progress(f"Classifying start folders: {done:,} of {total:,}")
            shown.append(True)

    try:
        return copilot_homes.recorded_contexts(folders, progress)
    except copilot_homes.HomeError as error:
        raise OSError(f"Folder context unavailable: {error}") from None
    finally:
        if shown:
            output.progress_done()


def filter_projects(chats, args):
    """Keep chats matching --project (all when absent), minus those under --exclude-project,
    and only those started in a --context folder or, with --missing-folder, a missing one."""
    if args.project:
        roots = project_roots(args.project)
        chats = [chat for chat in chats if in_projects(chat.project, roots, args.exact)]
    if args.exclude_project:
        excluded = project_roots(args.exclude_project)
        chats = [chat for chat in chats if not in_projects(chat.project, excluded)]
    if args.missing_folder:
        missing = {folder: folder_missing(folder) for folder in {chat.project for chat in chats}}
        chats = [chat for chat in chats if missing[chat.project]]
    if args.context:
        contexts = start_contexts(chat.project for chat in chats)
        chats = [chat for chat in chats if contexts[chat.project] == args.context]
    return chats


def subagents_kept(chats):
    """Unarchived Codex subagent threads that chat cleanup keeps."""
    return sum(chat.agent == "codex" and "subagent thread" in chat.flags.split("; ")
               and "archived" not in chat.flags.split("; ") and bool(codex_kept_reasons(chat.flags))
               for chat in chats)


def show_folders(chats):
    """One row per start folder: chat count, newest activity, agents, context and Codex subagents."""
    groups = {}
    for chat in chats:
        groups.setdefault(chat.project, []).append(chat)
    contexts = start_contexts(groups)
    subagents = any(chat.agent == "codex" and "subagent thread" in chat.flags.split("; ") for chat in chats)
    output.section("Start folders")
    columns = "%5s  %-10s  %-20s  %-17s  " + ("%-12s  " if subagents else "") + "%s"
    output.table_header(columns, "Chats", "Newest", "Agents", "Context",
                        *(("Subagents",) if subagents else ()), "Folder")
    for folder in sorted(groups, key=lambda folder: (not folder, home_relative(folder)
                                                     if os.path.isabs(folder) else folder)):
        group = groups[folder]
        dates = [chat.updated for chat in group if chat.updated is not None]
        newest = datetime.fromtimestamp(max(dates)).strftime("%d.%m.%Y") if dates else "unknown"
        context = contexts[folder] or ""
        if folder_missing(folder):
            context = f"missing, {context}" if context else "missing"
        count = sum(chat.agent == "codex" and "subagent thread" in chat.flags.split("; ") for chat in group)
        kept = subagents_kept(group)
        subagent_column = ((f"{count}, {kept} kept" if kept else str(count or "")),) if subagents else ()
        print("  " + columns % (len(group), newest, ",".join(sorted({chat.agent for chat in group})),
                                context or "unclassified", *subagent_column,
                                "(not recorded)" if not folder else home_relative(folder)
                                if os.path.isabs(folder) else f"{display(folder)} (relative)"))
    return len(groups)


def in_projects(project, roots, exact=False):
    """True when a chat's recorded folder is one of the roots, or inside one unless exact; unknown folders never match."""
    if not project:
        return False
    path = os.path.normpath(project)
    return any(path == root or not exact and path.startswith(root.rstrip("/") + "/") for root in roots)


def restoration_protections(warnings):
    """Conservatively retain every identifiable terminal restoration record, keyed by agent, home_key and ID."""
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not state.is_absolute():
        raise OSError("XDG_STATE_HOME must be an absolute path")
    directory = state / "agent-sessions"
    markers = [path for path in children(directory)
               if re.fullmatch(UUID + r"(?:\.[0-9]+)?", path.name)]
    if not markers:
        return {}
    try:
        starts = {str(pid): process.started for pid, process in process_snapshot().items()}
    except (OSError, subprocess.SubprocessError) as error:
        warnings.append(f"Terminal process status unavailable: {error}")
        starts = {}
    protections = {}

    def read_record_file(path):
        with metadata_file(path) as stream:
            data = stream.read((64 << 10) + 1)
            if len(data) > 64 << 10:
                raise OSError(f"Restoration metadata too large: {path}")
            return data.decode("utf-8").splitlines(), os.fstat(stream.fileno()).st_mtime_ns

    for marker in markers:
        name, _, claim = marker.name.partition(".")
        try:
            lines, _ = read_record_file(marker)
            observations = []
            for path in (directory / f"{name}.current", Path.home() / ".cache/agent-sessions" / name):
                try:
                    content, stamp = read_record_file(path)
                    observations.append((stamp, content))
                except FileNotFoundError:
                    continue
                except (OSError, UnicodeError) as error:
                    warnings.append(f"Restoration metadata unavailable: {display(error)}")
            record = restoration_record(lines, observations)
            if record is None:
                raise OSError(f"Invalid restoration record: {marker}")
            if record.invalid_observation or not record.observed:
                warnings.append(f"Unresolved restoration identity: {marker}")
            live = (record.pid in starts and
                    (not record.started or starts[record.pid] == " ".join(record.started.split())))
            reason = ("claimed restoration record" if claim else
                      "live terminal record" if live else "terminal restoration record")
            home = home_key(record_home(record))
            for session in record.observed:
                protections.setdefault((record.agent, home, session), set()).add(reason)
        except (OSError, UnicodeError) as error:
            warnings.append(f"Restoration metadata unavailable: {display(error)}")
    return protections


def claude_cleanup_setting():
    """Claude Code deletes old transcripts itself; report the user setting that controls it."""
    try:
        settings = json.loads((Path.home() / ".claude/settings.json").read_text())
    except FileNotFoundError:
        settings = {}
    except (OSError, ValueError):
        return "Claude cleanup setting: ~/.claude/settings.json unreadable."
    days = settings.get("cleanupPeriodDays", 30) if isinstance(settings, dict) else 30
    desktop = settings.get("desktopSessionCleanupPeriodDays") if isinstance(settings, dict) else None
    text = f"Claude Code removes its own transcripts after {days} days (cleanupPeriodDays)"
    text += f", desktop sessions after {desktop} days." if desktop is not None else "; desktop sessions are kept."
    return text + " Managed settings may override this."


def report_chats(args):
    now = time.time()
    chats, warnings = [], []
    agents = ("copilot", "claude", "codex") if args.agent == "all" else (args.agent,)
    copilot_found = []
    for agent in agents:
        try:
            homes = copilot_homes.chat_homes() if agent == "copilot" else [agent_home(agent)]
        except copilot_homes.HomeError as error:
            warnings.append(f"{agent}: {error}")
            continue
        for home in homes:
            home = home.expanduser()
            try:
                if not home.is_absolute():
                    raise OSError(f"{agent} home must be an absolute path")
                storage_info(home)
            except FileNotFoundError:
                continue
            except OSError as error:
                warnings.append(f"{agent}: {error}")
                continue
            if agent == "copilot":
                copilot_found.append(home)
            try:
                chats.extend(replace(chat, home=home) for chat in {
                    "copilot": copilot_chats, "claude": claude_chats, "codex": codex_chats}[agent](home, warnings))
            except (OSError, sqlite3.Error) as error:
                warnings.append(f"{agent}: {error}")
    chats = filter_projects(chats, args)
    protections = {}
    if args.protection:
        try:
            protections = restoration_protections(warnings)
        except OSError as error:
            warnings.append(f"Restoration metadata unavailable: {error}")
    known = sorted((chat for chat in chats if chat.updated is not None
                    and (args.older_than is None or chat.updated < now - args.older_than)),
                   key=lambda chat: (chat.updated, chat.agent, chat.session))
    unknown = sorted((chat for chat in chats if chat.updated is None),
                     key=lambda chat: (chat.agent, chat.session))
    output.context("saved agent chats", *project_context(args),
                   "read-only; no conversations changed")
    output.note("Metadata dates are not proof of inactivity or safe deletion.", indent=0)
    output.note("Titles/projects may be unavailable; messages are not read (Codex subagent parents come from rollout metadata).", indent=0)
    output.section("Providers")
    columns = "%-9s %7s %8s %8s %9s"
    output.table_header(columns, "Provider", "Total", "Matching", "Unknown", "Fallback")
    for agent in agents:
        discovered = [chat for chat in chats if chat.agent == agent]
        matched = [chat for chat in known if chat.agent == agent]
        undated = sum(chat.agent == agent for chat in unknown)
        fallback = sum("fallback" in chat.source for chat in matched)
        print("  " + columns % (agent, len(discovered), len(matched), undated, fallback))
        signals = []
        for flag in ("archived", "pinned", "named"):
            count = sum(flag in chat.flags.split("; ") for chat in matched)
            if count:
                signals.append(f"{count} {flag}")
        if agent in ("copilot", "codex"):
            flag = "app project session" if agent == "copilot" else "subagent thread"
            count = sum(flag in chat.flags.split("; ") for chat in matched)
            if count:
                kept = subagents_kept(matched)
                signals.append(f"{count} {flag}" + ("" if count == 1 else "s")
                               + (f" ({kept} kept by cleanup)" if kept else ""))
        if signals:
            output.note("Observed among matches: " + ", ".join(signals) + ".")
        if agent == "copilot" and len(copilot_found) > 1:
            output.note("By home: " + ", ".join(
                f"{copilot_homes.label(home)} {sum(chat.home == home for chat in matched)} matching"
                f" of {sum(chat.home == home for chat in discovered)}" for home in copilot_found) + ".")
    output.note("Matching excludes unknown dates; Fallback counts matching file-mtime dates.", indent=2)
    output.note("Missing named/pinned/archived signals do not establish their absence.", indent=2)
    folders = None
    if args.folders and (known or unknown):
        folders = show_folders(known + unknown)
    elif args.verbose:
        for title, group in (("Older chats" if args.older_than is not None else "Dated chats", known),
                             ("Unknown activity date (not age-filtered)", unknown)):
            if not group:
                continue
            output.section(title)
            columns = "%-20s %-8s %-32s %s"
            output.table_header(columns, "Activity", "Provider", "Project", "Title")
            for chat in group:
                date = datetime.fromtimestamp(chat.updated).strftime("%d.%m.%Y kl. %H.%M") if chat.updated else "unknown"
                project = display(chat.project or "(unavailable)")
                title = display(chat.title or "(title unavailable)")
                short_project = project[:29] + "..." if len(project) > 32 else project
                print("  " + columns % (date, chat.agent, short_project, title))
                output.note(f"ID: {display(chat.session)}")
                if chat.agent == "copilot" and len(copilot_found) > 1:
                    output.note(f"Home: {copilot_homes.label(chat.home)}")
                if project != short_project:
                    output.note(f"Project: {project}")
                output.note(f"Date source: {chat.source}" + (f"; {display(chat.flags)}" if chat.flags else ""))
                if chat.agent == "codex" and "subagent thread" in chat.flags.split("; ") \
                        and "archived" not in chat.flags.split("; "):
                    kept = "; ".join(codex_kept_reasons(chat.flags))
                    output.note(f"Cleanup: keeps it ({kept})" if kept
                                else "Cleanup: may archive it once older than the cutoff (parent archived or gone)")
                if args.protection:
                    reasons = protections.get((chat.agent, home_key(chat.home), chat.session))
                    output.note("Protection: " + ("; ".join(sorted(reasons)) if reasons
                                                   else "unresolved; no tracked record found"))
    if not known and not unknown:
        output.section("Chats")
        output.note("No matching chats found.", indent=2)
    if warnings:
        output.section("Incomplete inspection")
        for warning in warnings:
            output.row("warn", "Metadata unavailable", display(warning))
    output.section("Summary")
    output.note(f"Matching: {len(known)} dated; unknown: {len(unknown)} (not age-filtered); "
                f"discovered: {len(chats)}." + (f" Start folders: {folders}." if folders else ""), indent=2)
    if args.protection:
        reviewed = known + unknown
        protected = sum((chat.agent, home_key(chat.home), chat.session) in protections for chat in reviewed)
        output.note(f"Terminal-record protection: {protected} observed; "
                    f"{len(reviewed) - protected} unresolved.", indent=2)
        output.note("Report only: activity, schedules, queues and dependencies are not verified here.", indent=2)
        output.note("A missing terminal record does not establish inactivity; expired records remain protected.", indent=2)
    if "copilot" in agents:
        output.note("Copilot: app and runtime metadata where available; editor and cloud histories may be missing.", indent=2)
    if "claude" in agents:
        output.note("Claude app and cloud histories are not fully inventoried.", indent=2)
        output.note(claude_cleanup_setting(), indent=2)
    if "codex" in agents:
        output.note("Codex local threads may include app and subagents; remote and cloud histories may be missing.", indent=2)
    if warnings:
        output.note(f"Incomplete inspection: {len(warnings)} metadata warning(s); counts may be partial.", indent=2)
    command = "clean-agents --chats"
    if args.older_than is not None:
        for unit, seconds in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
            if args.older_than % seconds == 0:
                command += f" --older-than {args.older_than // seconds}{unit}"
                break
    if args.agent != "all":
        command += f" --agent {args.agent}"
    for project in args.project:
        command += f" --project {shlex.quote(project)}"
    if args.exact:
        command += " --exact"
    for project in args.exclude_project:
        command += f" --exclude-project {shlex.quote(project)}"
    if args.context:
        command += f" --context {args.context}"
    if args.missing_folder:
        command += " --missing-folder"
    if args.protection:
        command += " --protection"
    if not args.verbose:
        output.note(f"View individual matches: {command} --verbose", indent=2)
    output.note("Clean up: clean-agents --only copilot-chats|codex-chats --older-than AGE --dry-run; "
                "Claude cleans up itself.", indent=2)
    return int(bool(warnings))
