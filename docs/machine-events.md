# Machine events

[README](../README.md)

A general log of things that happen on this Mac and that other local apps may
show. Any dotfiles command can record events in it, and new types can be added
at any time:

```text
~/.local/state/machine-events/events.jsonl
```

Local Relay is the intended reader. It is reachable from the internet, so this
file is the only thing from the dotfiles it should read. macOS does not enforce
that, since Relay runs as the same user; Relay's own code has to keep to this
one path. The folder holds nothing else. It is separate from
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
