---
title: Tool updates review
status: ready
summary: Read upstream changelogs for the tools this repo installs and wraps, and act on changes that affect it.
kind: routine
every: 1m
last_done: 2026-12-22
due: 2027-01-08
---

# Tool updates review

[Roadmap](../ROADMAP.md)

## Outcome

Each run lists new releases since the previous run for the tools the repo
installs, wraps or audits. For each release it notes changes that affect the
repo: new features that could replace custom code, deprecations, changed paths
or flags, and fixes that make workarounds unnecessary. Small fixes are done
during the run if the owner asks; larger work becomes separate roadmap items.

`dotfiles-update` already installs new versions. This review checks whether the
repo's scripts still match them.

## Steps

1. Refresh this brief's scope. Run `git log --since=<previous run> --stat` and
   compare the list below with `Brewfile`, `scripts/lib/tool-updates.sh`,
   `scripts/install-zsh-plugins.sh` and the `scripts/` wrappers. Add tools the
   repo now installs, wraps or audits, and remove those it no longer uses.
   Do the same for the [live checks](#live-checks): add a row for each new
   integration with another tool's internal API, file format or
   undocumented behaviour, and remove rows for integrations that are gone.
2. Find the previous run's date in the Log below. Read releases published since
   then (`gh release list -R <owner/repo>`, `npm view <pkg> time`), focusing on
   these tools and the files that depend on them:
   - `skills` CLI (`vercel-labs/skills`): `scripts/sync-agent-skills.sh`,
     `scripts/audit-skills.sh`, `macos/update.sh`
   - fnm, corepack, pnpm, Yarn, Bun, npm: `scripts/install-node.sh`,
     `scripts/corepack-defaults.sh`, `scripts/ensure-pm-config.sh`,
     `scripts/package-manager/`
   - Homebrew and `brew bundle`: `Brewfile`, `macos/applications.sh`,
     `macos/update.sh`
   - oh-my-zsh, zsh plugins and fzf: `scripts/install-zsh-plugins.sh`,
     `zsh/conf.d/`
   - dotbot: `install`, `install.conf.yaml`. The submodule is pinned; move the
     pin to a release older than the cooldown with
     `git -C dotbot checkout <tag>` and commit the submodule change.
   - Copilot, Claude Code and Codex storage integrations: `clean-agents.py`,
     `scripts/lib/agent_sessions.py`, `agent-awake.py` and `docs/cleanup.md`.
     Check package roots, launcher/version selection, activity signals,
     chat metadata schemas and native retention/deletion controls. Look for
     native APIs that can replace custom cleanup; a new API is not permission
     to invoke deletion. Validate changes in isolated fixtures; only the
     read-only live checks below touch live agent storage.
     Chat cleanup (`scripts/lib/chat_cleanup.py`,
     `scripts/lib/copilot-sessions.mjs`) relies on: Copilot's
     `sessions.checkInUse`/`bulkDelete` in `copilot-sdk`, `workspace.yaml`
     `client_name`/`last_client_name`/`user_named`, the
     `session.schedule_created` event name, `inuse.*`/`.hold` markers and the
     `sessions` table in `data.db`; Codex's `thread/archive`,
     `thread/loaded/list`, `thread/queue/list` and the bundled CLI path in
     ChatGPT.app; Claude's `cleanupPeriodDays` and
     `desktopSessionCleanupPeriodDays`.
   - Native developer-cache cleaners: `scripts/lib/cache_cleaners.py` and
     `scripts/lib/orphan_caches.py`. Check changed store formats, configured
     paths, lock/retention semantics and newly supported native cleanup.
   - Codex desktop app and its bundled CLI: `scripts/codex-resume.py`,
     `docs/codex-resume.md`. Look for changes to the queue API
     (`thread/queue/*`), the rate-limit API, session logs and the chat
     database.
   - Banked Claude resets: check whether Claude Code has a supported way for a
     script to list them, such as `claude limit-reset --list`, the status line
     or the `get_usage` reply. Follow
     [anthropics/claude-code#108851](https://github.com/anthropics/claude-code/issues/108851).
     If it does, propose `claude.reset.banked` and `claude.reset.expiring`
     [machine events](../docs/machine-events.md) like Codex's. Never pose as
     Claude Code to read them from its private API. Remove this step once they
     are recorded or the owner drops them.
3. Check the version baselines against the projects in `~/Developer` (skip
   `fagtorsdag` and `worktrees`). Read `packageManager`, `devEngines`,
   `engines.node`, `.nvmrc` and `.node-version`, and compare them with the
   previous run's baseline in the Log:
   - pnpm: the oldest pinned version against the floor in `AGENTS.md`. Propose
     raising the floor when old pins are gone; only the owner decides. A pin
     below the floor needs a fix or an exception.
   - Node: pinned majors against the majors fnm has installed. Flag majors
     that are end-of-life or within six months of it, and majors whose newest
     npm no longer supports them (`update-node-versions.sh` warns about this).
   - Yarn, Bun and npm pins: flag majors the wrappers or corepack defaults do
     not cover.
4. Run every [live check](#live-checks), also when no release looked relevant:
   changelogs rarely mention internal APIs, and unit tests use fakes that
   cannot notice upstream changes.
5. For every wrapper and integration above, check whether a new native
   feature now covers what the custom code does. If it does, propose
   retiring the custom code rather than keeping both; note any gap the
   native feature leaves. The owner decides.
6. Ignore releases that change nothing the repo uses.
7. Report findings briefly. For each one, either propose a change or say it
   needs nothing.
8. Add a dated line to the Log listing the releases reviewed, the baselines
   and the outcome.

## Live checks

Read-only checks against the installed tools, one per integration that relies
on another tool's internal API, file format or undocumented behaviour. Each
fails clearly when the tool changes underneath us. Apart from the test
message `codex-resume` sends, none changes chats, settings or other state.

| Integration | Relies on | Check and expected result |
|---|---|---|
| Copilot chat cleanup | `copilot-sdk` runtime connection, `sessions.checkInUse` | Runtime script below: prints the newest runtime and `{'inUse': [], ...}` |
| Codex chat cleanup | App server `thread/loaded/list` | Runtime script below: prints a thread count |
| codex-resume | App server queue, rate limits, session logs, chat database | `codex-resume --limits` and `--list`, then `codex-resume --now --chat <id> --message "Reply with OK only."`: the app takes the message and the reply finishes. If no 5-hour window was running, `~/.local/state/machine-events/events.jsonl` gets a `codex.quota.5h.started` event. In `account/rateLimits/read`, `rateLimitResetCredits` still has `availableCount` and `credits` with `id`, `grantedAt`, `expiresAt` and `status` |
| Claude quota events | Claude Code's undocumented `get_usage` control request | From `scripts/lib`, `python3 -B -c 'import claude_limits as c; print(c.read_windows(c.claude_cli()))'` prints `five_hour`, if one is running, and `seven_day`, matching Settings > Usage |
| codex-resume weekly start | Local chat catalogue, active threads, queues and weekly reset | From the repo root, `python3 -B -c 'import runpy; r = runpy.run_path("scripts/codex-resume.py"); print(r["idle_weekly_chat"](r["local_now"]()) is not None)'` reports `False` during a local reply and skips archived chats without errors. During an unused week two `codex-resume --limits` readings a minute apart show 0% and a weekly reset advancing one minute. |
| Chat metadata, all three agents | Copilot `workspace.yaml` and `data.db`, Claude Code transcripts and settings, Codex session index | `clean-agents --chats --verbose`: no warnings, recent chats have titles and dates. Then `clean-agents --dry-run --only copilot-chats --older-than 30d` and `codex-chats`: the kept reasons make sense |
| agent-awake hooks, all three agents | Each agent's hook configuration and turn events | `agent-awake --status`: helper and hooks installed, the reviewing agent's own hold shows as working, and each agent used since the last review has a recent hold |
| Work and personal skill collections | Project-local `npx skills add/remove/update --project` and `skills-lock.json` (`.skills[name].source`); `SKILLS_NO_CONFIG` disabling the default scope; `remove -g` deleting same-name entries in agent skill folders; `copilot skill add/remove <dir>` and `skillDirectories` in `~/.copilot/settings.json` | `bash scripts/sync-agent-skills.sh --dry-run` and `bash scripts/audit-skills.sh`: no conflicts or collection warnings. On a work Mac, `jq .skillDirectories ~/.copilot/settings.json` lists the work collection's skills folder and `copilot` lists its skills |
| Copilot homes | `COPILOT_HOME` selecting config, login and `session-state`; Copilot ignoring `~/.agents/skills` when `COPILOT_HOME` is set, hence `skillDirectories`; no Copilot `--work` flag; cplt `--pass-env` and `--allow-write-state` | `bash scripts/audit.sh`: the Copilot homes section has no warnings. On a work Mac, in a personal folder outside the dotfiles repo run `copilot` and check `/skills` lists personal but not work skills and `/mcp` lists the declared servers; in a work folder the reverse. `cplt` in the same personal folder loads the same skills |

Runtime script, run from `~/.dotfiles/scripts` (needs Node and the Codex app):

```sh
python3 - <<'PY'
import importlib.util, os, sys
from pathlib import Path
sys.path[:0] = [".", "lib"]
spec = importlib.util.spec_from_file_location("clean_agents", "clean-agents.py")
agents = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agents)
runtime = agents.newest_runtime()
home = Path(os.environ.get("COPILOT_HOME", Path.home() / ".copilot"))
print(runtime.name, agents.chat_cleanup.copilot_rpc(runtime, "check", ["00000000-0000-4000-8000-000000000000"], home))
from lib.codex_app_server import AppServer
with AppServer("tool-updates-review") as server:
    print("Codex loaded threads:", len(list(server.paged("thread/loaded/list"))))
PY
```

## Log

- 2026-10-20: `skills` CLI only, 1.6.0 to 1.7.4. Codex moved global skills to
  `~/.agents/skills`, so `audit-skills.sh` stopped linking into
  `~/.codex/skills` and now removes the legacy links. Nothing else needed
  changes. The other tools are not yet reviewed.
- 2026-10-20: Full run covering releases since 2026-07-20. Reviewed: fnm
  1.39.0 (no release); npm 11.19 to 12.2.1; corepack 0.36.0; pnpm 11.23 to
  12.14.0; Yarn 4.18.x; Bun 1.4.0 to 1.4.3; Homebrew 6.0.13 to 7.0.10; about
  190 oh-my-zsh commits; zsh plugins; fzf 0.74.2 to 0.74.5; dotbot (no
  change); Codex 0.145.0 to 0.163.0.
  - Fixed: `update.sh` now runs the oh-my-zsh updater with `-v minimal`,
    because a new banner line slipped past the `grep` filter.
  - Fixed: Node 26 becomes LTS on 2026-10-28, and `fnm --corepack-enabled`
    fails there (fnm#1469). `install-node.sh` now sets
    `FNM_COREPACK_ENABLED=false` and installs corepack itself.
  - Fixed: since pnpm 11.28, `pnpm -r outdated --json` keys can look like
    `name@version (dev)`; `pnpm-update.sh` now maps them to package names.
  - Open: `codex-resume` only finds uncompressed `.jsonl` session logs, but
    most Codex logs are now `.jsonl.zst`. Waits for the owner's codex-resume
    work.
  - Corepack stays on Node 26: it is still maintained, and the shell aliases
    and default management depend on it.
  - pnpm 12 breaks no repo script (verified against its source, not by
    running it).
  - Smaller findings went under Ideas in ROADMAP.md.
  - Checks: `codex-resume --limits` and `--list`, the Swift self-test (80/80)
    and the codex-resume unit tests (59) all pass. The live `--check` and
    `--now` runs are not done yet.
- 2026-10-20: Baseline. pnpm pins range from 10.29.3 to 12.9.1, three
  projects are on pnpm 10, and the oldest pnpm 11 pin is 11.1.1. The `pm*`
  commands pass smoke tests on 10.29.3, 11.1.1, 11.8.0 and 11.28.6; the floor
  in `AGENTS.md` is 10.29. Node: projects pin 24, except `unleash` (22.17);
  fnm has 22.23.3 and 24.22.0. Node 22 reaches end-of-life on 2027-04-30.
  Yarn: `unleash` pins 4.9.2. No project pins Bun or npm.
- 2026-12-22: Full run covering releases since 2026-10-20. Reviewed: skills
  1.7.5 to 1.12.1; corepack 0.37.0; pnpm 11.28.7 to 12.30.1; npm 12.2.x; Bun
  1.4.4 to 1.5.0; Yarn 4.19.0; Homebrew 7.0.11 to 7.0.21; fzf 0.75 and 0.76;
  zoxide 0.11.0; 153 oh-my-zsh commits; dotbot (no release); Copilot CLI to
  1.0.129; Claude Code 2.1.306 to 2.1.353; Codex 0.164 to 0.179.
  - Fixed: `pmu` no longer plans `node` or `pnpm` when `pnpm outdated` lists
    the versions pinned under `devEngines`.
  - Fixed: Bun cooldowns accept every unit Bun documents, and Bun and pnpm
    excludes with exact versions exempt only those versions.
  - Fixed: `agent-awake` releases Claude Code's hold on its new `Interrupt`
    hook, `osxdefaults.sh` uses `lsregister`'s current domain syntax,
    `audit.sh` no longer reports `~/.dotfiles` as untracked, and the oh-my-zsh
    URL and stale comments are updated.
  - Fixed: global `skills` calls run with `SKILLS_NO_CONFIG=1`, so a user
    config cannot change them, and `pma --deep` warns when its lockfile
    refresh fails instead of hiding it.
  - Fixed: the Copilot runtime live check passes the `home` argument
    `copilot_rpc` now needs.
  - Left alone: the `skills update -g` exit status, the skills risk-audit
    prompt, the lock path, `brew bundle check`, the dotbot pin and
    LSQuarantine. Codex's `thread/delete` is permanent, so `clean-agents`
    keeps archiving; Codex now leaves recent logs uncompressed, which eases
    the `.jsonl.zst` gap in `codex-resume`.
  - Live checks pass except `codex-resume --now`, skipped because Codex's
    5-hour limit was used up. `agent-awake` shows Claude's hooks as partial
    until `agent-awake --install` adds `Interrupt`.
  - Baseline: pnpm pins range from 10.29.3 to 12.18.0, and the oldest pnpm 11
    pin is 11.1.1; the floor stays 10.29. Node: projects pin 24 and 26, except
    `unleash` (22, Yarn 4.9.2); fnm has 22.24.0, 24.24.0 and 26.15.1 (default
    and LTS). Node 22 reaches end-of-life on 2027-04-30. No project pins Bun or
    npm.
