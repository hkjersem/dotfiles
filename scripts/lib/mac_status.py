"""This Mac's current status for other local apps, in status.json beside the machine event log.

Local Relay, which is reachable from the internet, shows it. As in machine_events, every field is declared here,
in FIELDS, and `write()` refuses anything else: names, paths, chat titles, account details and error text cannot
get in. The format is documented in docs/machine-events.md; keep the two together.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Optional

import agent_awake
import machine_events
import run_cadence

VERSION = 1
SCRIPTS = Path(__file__).resolve().parents[1]
CLOCK = re.compile(r"[0-2][0-9]:[0-5][0-9]")
# Where the tools that decide whether an item applies live; background jobs have a shorter PATH.
TOOL_FOLDERS = ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin"))


def whole(value):
    if type(value) is not int or value < 0:
        raise ValueError("expected a whole number")
    return value


def yes_or_no(value):
    if type(value) is not bool:
        raise ValueError("expected true or false")
    return value


def moment(value):
    if not isinstance(value, datetime):
        raise ValueError("expected a time")
    return machine_events.utc(value)


def day(value):
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError("expected a date")
    return value.isoformat()


def clock(value):
    if not isinstance(value, str) or not CLOCK.fullmatch(value):
        raise ValueError("expected HH:MM")
    return value


def read_state(value):
    if value not in ("ok", "unreadable", "not_checked", "not_installed"):
        raise ValueError("unknown limits state")
    return value


def maintenance_item(value):
    # Only names this repository declares, never text from a run or another repository.
    if value not in run_cadence.items():
        raise ValueError("unknown maintenance item")
    return value


def optional(field):
    return lambda value: None if value is None else checked(field, value)


WINDOW = optional({"used_percent": whole, "resets_at": optional(moment)})
LIMITS = {"state": read_state, "checked_at": optional(moment), "windows": {"5h": WINDOW, "weekly": WINDOW}}
FIELDS = {
    "codex_resume": optional({"recurring": yes_or_no, "every_minutes": optional(whole), "morning": optional(clock),
                              "start_weekly_window": yes_or_no, "last_check_at": optional(moment),
                              "waiting_chats": optional(whole)}),
    "limits": optional({"codex": LIMITS, "claude": LIMITS}),
    "agent_awake": optional({"installed": yes_or_no, "keeping_awake": yes_or_no}),
    "maintenance": optional({"due": [{"item": maintenance_item, "due_since": optional(day)}]}),
}


def checked(field, value):
    """value as JSON data, or ValueError when it is not exactly what field declares."""
    if isinstance(field, dict):
        if not isinstance(value, dict) or set(value) != set(field):
            raise ValueError(f"expected exactly these fields: {', '.join(field)}")
        return {name: checked(part, value[name]) for name, part in field.items()}
    if isinstance(field, list):
        if not isinstance(value, list):
            raise ValueError("expected a list")
        return [checked(field[0], part) for part in value]
    return field(value)


def status_path() -> Path:
    return machine_events.events_path().with_name("status.json")


def write(now: datetime, sections: dict) -> None:
    """Replace the status. Raises ValueError for anything FIELDS does not allow, and OSError when it cannot be
    written; the earlier status then stays."""
    status = {"v": VERSION, "updated_at": machine_events.utc(now), **checked(FIELDS, sections)}
    path = status_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Readable only by the user, as mkstemp creates it, and never half-written.
    descriptor, temporary = tempfile.mkstemp(prefix=".status.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(json.dumps(status, indent=1) + "\n")
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def agent_awake_section() -> dict:
    installed = agent_awake.installed()
    settings = subprocess.run(["/usr/bin/pmset", "-g"], capture_output=True, text=True, timeout=10, check=True)
    disabled = any(line.split()[:2] == ["SleepDisabled", "1"] for line in settings.stdout.splitlines())
    return {"installed": installed, "keeping_awake": installed and disabled}


@contextmanager
def tools_on_path():
    before = os.environ.get("PATH", "")
    os.environ["PATH"] = os.pathsep.join([*filter(None, [before]), *TOOL_FOLDERS])
    try:
        yield
    finally:
        os.environ["PATH"] = before


def maintenance_section(today: Optional[date] = None) -> dict:
    """What dotfiles-due lists for this Mac. Repositories are left out: their names are private, and a background
    job that opens them can make macOS ask for folder access."""
    spec = importlib.util.spec_from_file_location("dotfiles_due", SCRIPTS / "dotfiles-due.py")
    dotfiles_due = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dotfiles_due)
    entries, _ = run_cadence.load()
    with tools_on_path():
        rows = dotfiles_due.item_rows("machine", None, run_cadence.last_runs(entries), today or date.today())
    return {"due": [{"item": row["item"], "due_since": date.fromisoformat(row["next_due"]) if row["next_due"] else None}
                    for row in rows if row["applies"] and row["due"]]}
