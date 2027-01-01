"""Events on this Mac that other local apps may read, in ~/.local/state/machine-events/events.jsonl.

Local Relay, which is reachable from the internet, reads this file and mac_status's status.json beside it, and
nothing else from the dotfiles.
So every event type is declared in TYPES with a fixed title and the only data fields it may carry, and
`record()` refuses anything else: chat titles, paths, account details and error text cannot get in.
The format is documented in docs/machine-events.md; keep the two together.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
from typing import Optional
import uuid

VERSION = 1
# Each type's source, title and data fields, with the kind of value each field holds.
TYPES = {
    "codex.quota.5h.started": ("codex-resume", "New 5-hour Codex quota started", {"resets_at": datetime}),
    "codex.quota.weekly.started": ("codex-resume", "New weekly Codex quota started", {"resets_at": datetime}),
    "claude.quota.5h.started": ("codex-resume", "New 5-hour Claude quota started", {"resets_at": datetime}),
    "claude.quota.weekly.started": ("codex-resume", "New weekly Claude quota started", {"resets_at": datetime}),
    "claude.limits.unavailable": ("codex-resume", "Claude limits can't be read", {"failing_since": datetime}),
    "codex.limits.unavailable": ("codex-resume", "Codex limits can't be read", {"failing_since": datetime}),
    "codex.reset.banked": ("codex-resume", "New banked Codex reset", {"expires_at": Optional[datetime]}),
    "codex.reset.expiring": ("codex-resume", "Banked Codex reset expires soon", {"expires_at": datetime}),
}


def events_path() -> Path:
    # The test runner sets DOTFILES_STATE_HOME to keep tests off the real log.
    state = os.environ.get("DOTFILES_STATE_HOME")
    return (Path(state) if state else Path.home() / ".local" / "state") / "machine-events" / "events.jsonl"


def utc(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("an event time needs a time zone")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def encode(kind, value) -> object:
    if value is None and kind == Optional[datetime]:
        return None
    if isinstance(value, datetime):
        return utc(value)
    raise ValueError(f"unexpected event data of type {type(value).__name__}")


def recorded(handle, event_type: str, time: datetime, within: timedelta) -> bool:
    """Whether the open log already has an event of this type this close to time; unreadable lines are skipped."""
    handle.seek(0)
    for line in handle:
        try:
            event = json.loads(line)
            if event["type"] == event_type and abs(
                    datetime.fromisoformat(event["time"].replace("Z", "+00:00")) - time) <= within:
                return True
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return False


def record(event_type: str, time: datetime, data: dict, unless_within: Optional[timedelta]) -> bool:
    """Append one event that happened at time. False when the log already has one of its type within
    unless_within of it, as when two runs saw the same event; None always appends, for a caller that keeps
    track itself. Raises ValueError for anything TYPES does not
    allow, and OSError when the log cannot be written."""
    if event_type not in TYPES:
        raise ValueError(f"unknown event type: {event_type}")
    source, title, fields = TYPES[event_type]
    if set(data) != set(fields):
        raise ValueError(f"{event_type} takes exactly these data fields: {', '.join(fields)}")
    event = {"v": VERSION, "id": str(uuid.uuid4()), "time": utc(time), "source": source, "type": event_type,
             "title": title, "data": {name: encode(kind, data[name]) for name, kind in fields.items()}}
    path = events_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+b") as handle:
        # Locked on the log itself, so the folder gets no lock file.
        fcntl.flock(handle, fcntl.LOCK_EX)
        if unless_within is not None and recorded(handle, event_type, time, unless_within):
            return False
        prefix = b""
        if handle.seek(0, os.SEEK_END):
            handle.seek(-1, os.SEEK_END)
            # Never extend a truncated last line; start a fresh one.
            prefix = b"" if handle.read(1) == b"\n" else b"\n"
        handle.write(prefix + json.dumps(event).encode() + b"\n")
    return True
