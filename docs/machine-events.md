# Machine events

[README](../README.md)

A general log of things that happen on this Mac and that other local apps may
show. Any dotfiles command can record events in it, and new types can be added
at any time:

```text
~/.local/state/machine-events/events.jsonl
```

Local Relay is the intended reader. It is reachable from the internet, so this
file and the [Mac status](#mac-status) beside it are the only things from the
dotfiles it should read. macOS does not enforce that, since Relay runs as the
same user; Relay's own code has to keep to these two paths. The folder holds
nothing else. It is separate from
`~/.local/state/dotfiles/`, whose run log contains repository paths.

## Format

One JSON object per line, in UTF-8, only ever appended. The file does not exist
until the first event.

```json
{"v": 1, "id": "5f0c5d0e-6a53-4c0b-9a0e-0d6f0e6f7c11", "time": "2026-12-25T17:00:00Z", "source": "codex-resume", "type": "codex.quota.weekly.started", "title": "New weekly Codex quota started", "data": {"resets_at": "2027-01-01T17:00:00Z"}}
```

| Field | Meaning |
|---|---|
| `v` | Format version, now `1`. It changes only if these shared fields do |
| `id` | Random UUID, unique per event |
| `time` | When it happened, in UTC to the second |
| `source` | The command that recorded it |
| `type` | What happened, from general to specific. Filter on this |
| `title` | Fixed English text for the type, for showing types a reader does not know |
| `data` | Fields that depend on the type |

## Reading it

- Open it read-only, and never create, change or rotate it.
- Remember imported events by `id`. `time` is when the event happened, and a line
  can be written later, so lines are not always in `time` order.
- Ignore a last line without a newline until it is complete, and skip lines that
  are not valid JSON or have another `v`.
- Show unknown types by their `title`, and ignore unknown `data` fields.
- On the first import, existing events are history, not news to notify about.

## What it leaves out

[`scripts/lib/machine_events.py`](../scripts/lib/machine_events.py) lists every
type with its title and allowed `data` fields, and refuses the rest. Events
never contain chat titles or ids, messages, paths, account details or error
text.

## Adding an event

Add its type to `TYPES` there and to the table below, with only data that could
be shown publicly. Name it from general to specific, such as `area.thing.what`,
and call `machine_events.record()` from the command. Readers show types they
don't know by `title`, so they need no change first.

## Event types

| Type | Source | When | `data` |
|---|---|---|---|
| `codex.quota.5h.started` | `codex-resume` | A message started a new 5-hour Codex quota | `resets_at`: when it resets, in UTC |
| `codex.quota.weekly.started` | `codex-resume` | A message started a new weekly Codex quota | `resets_at`: when it resets, in UTC |
| `claude.quota.5h.started` | `codex-resume` | A new 5-hour Claude quota started, from any use on the account | `resets_at`: when it resets, in UTC |
| `claude.quota.weekly.started` | `codex-resume` | The weekly Claude quota reset, which happens at a fixed time | `resets_at`: when it resets next, in UTC |
| `claude.limits.unavailable` | `codex-resume` | Claude's limits could not be read for about an hour, as when the sign-in expired | `failing_since`: the first failed check, in UTC |
| `codex.limits.unavailable` | `codex-resume` | The same for Codex, which also stops its resumes | `failing_since`: the first failed check, in UTC |
| `codex.reset.banked` | `codex-resume` | Codex granted a banked reset; `time` is when | `expires_at`: when it expires, in UTC, or `null` if it doesn't |
| `codex.reset.expiring` | `codex-resume` | An unused banked reset has 24 hours left; `time` is when that began, or the grant if later | `expires_at`: when it expires, in UTC |

[codex-resume](codex-resume.md#machine-events) explains when these are
recorded and when they are missed.

## Mac status

`~/.local/state/machine-events/status.json` says how this Mac is doing now, for
a view-only panel. Each recurring `codex-resume` check replaces it when it begins
and ends, and so does turning the check off. Nothing else updates it, so without
the recurring check it stays as it was.

```json
{
  "v": 1,
  "updated_at": "2027-01-01T07:45:10Z",
  "codex_resume": {"recurring": true, "every_minutes": 15, "morning": "09:00", "start_weekly_window": true, "last_check_at": "2027-01-01T07:45:09Z", "waiting_chats": 2},
  "limits": {
    "codex": {"state": "ok", "checked_at": "2027-01-01T07:45:02Z", "windows": {"5h": {"used_percent": 0, "resets_at": null}, "weekly": {"used_percent": 12, "resets_at": "2027-01-08T01:13:18Z"}}},
    "claude": {"state": "ok", "checked_at": "2027-01-01T07:45:04Z", "windows": {"5h": {"used_percent": 48, "resets_at": "2027-01-01T09:00:00Z"}, "weekly": {"used_percent": 7, "resets_at": "2027-01-08T04:00:00Z"}}}
  },
  "agent_awake": {"installed": true, "keeping_awake": true},
  "maintenance": {"due": [{"item": "dotfiles-update", "due_since": "2026-12-28"}]}
}
```

| Field | Meaning |
|---|---|
| `updated_at` | When the file was written. All times are UTC |
| `codex_resume.recurring` | Whether the recurring check is set up. `every_minutes` is `null` when it is not |
| `codex_resume.morning` | The `--morning` time, in the Mac's own time zone, or `null` |
| `codex_resume.start_weekly_window` | Whether it starts unused weeks |
| `codex_resume.last_check_at` | The last check that looked for stopped chats, or `null` |
| `codex_resume.waiting_chats` | Chats stopped at a usage limit, or `null` if they could not be read |
| `limits.<agent>.state` | `ok`, `unreadable` (the last read failed), `not_checked` or `not_installed` |
| `limits.<agent>.windows` | `5h` and `weekly`, each `null` when not reported. `resets_at` is `null` for a window that has not started |
| `agent_awake.keeping_awake` | Whether agent-awake kept the Mac awake when the file was written |
| `maintenance.due` | What `dotfiles-due` lists for this Mac, without repositories. `due_since` is a date, or `null` if it has never run |

Reading it:

- Open it read-only, each time anew: it is replaced, never changed in place.
- Any section can be `null` when it could not be read. Ignore unknown fields, and
  the whole file if `v` is not `1`.
- Always show its age. When `recurring` is true but `updated_at` is more than two
  intervals old, plus ten minutes, show the check as not running: the Mac may
  have been asleep, or a check may still be following replies.
- Treat a window whose `resets_at` has passed as ended, not as still used.

[`scripts/lib/mac_status.py`](../scripts/lib/mac_status.py) declares every field
and refuses the rest, so the file follows the same rules as the log: no chat
titles, paths, repository names, account details or error text.
