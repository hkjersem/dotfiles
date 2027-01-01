"""Claude's usage limits for this Mac's Claude Code sign-in, read without sending a message.

Claude Code answers a `get_usage` control request in its stream-json mode. That request is undocumented; the
tool updates review checks it. The desktop app's sign-in does not cover it: run `claude auth login`.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Optional

TIMEOUT_SECONDS = 30
# The reply's name for each window, and how long it lasts.
WINDOWS = {"five_hour": timedelta(hours=5), "seven_day": timedelta(days=7)}
REQUEST = {"type": "control_request", "request_id": "usage", "request": {"subtype": "get_usage"}}
# No hooks, settings, MCP servers, tools or saved session: only the request runs.
ARGUMENTS = ("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config", "--tools", "")


def claude_cli() -> Optional[str]:
    # Background jobs have a short PATH, so look where the native installer puts it first.
    installed = Path.home() / ".local/bin/claude"
    return str(installed) if os.access(installed, os.X_OK) else shutil.which("claude")


def read_windows(cli: str) -> dict:
    """The running windows, by name, as {"start", "resets", "used"}. Raises RuntimeError when they cannot be
    read."""
    try:
        result = subprocess.run([cli, *ARGUMENTS], input=json.dumps(REQUEST) + "\n", text=True, capture_output=True,
                                timeout=TIMEOUT_SECONDS, cwd=Path.home())
    except subprocess.TimeoutExpired:
        raise RuntimeError("Claude Code did not answer in time") from None
    except OSError as error:
        raise RuntimeError(f"Claude Code could not be started: {error}") from None
    for line in result.stdout.splitlines():
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if isinstance(reply, dict) and reply.get("type") == "control_response":
            break
    else:
        raise RuntimeError("Claude Code did not answer the limits request")
    try:
        answer = reply["response"]
        if answer["subtype"] != "success":
            raise RuntimeError("Claude Code rejected the limits request")
        limits = answer["response"]["rate_limits"]
        if not limits:
            raise RuntimeError("Claude Code has no limits to show; it may need claude auth login")
        windows = {}
        for name, length in WINDOWS.items():
            window = limits[name]
            if window is None or window["resets_at"] is None:
                continue
            resets = datetime.fromisoformat(window["resets_at"].replace("Z", "+00:00"))
            if resets.tzinfo is None:
                raise ValueError("a reset has no time zone")
            # The percentage is rounded, so a little use shows only in the precise one.
            used = max(window["utilization"] or 0, window.get("utilization_precise") or 0)
            resets = resets.astimezone()
            windows[name] = {"start": resets - length, "resets": resets, "used": used}
        return windows
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise RuntimeError(f"Claude Code's limits have an unexpected format ({error!r})") from None
