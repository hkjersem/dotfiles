# Roadmap

Dotfiles that set up Apple Silicon Macs for development and keep them current
across several machines. The roadmap tracks deferred improvements and recurring
reviews that keep the repo in step with the tools and agents it configures,
favouring portable, auditable changes over one-off fixes on a single machine.

## How this roadmap works

- Each item has a brief in [roadmap/](roadmap/). Its front matter (`title`, `status`,
  `summary`, optional `kind`, `depends_on`, `blocked`, `when`, `due`) is the only
  record of status. To work on an item, read its brief; this file is only the map.
- Statuses: idea, planned (committed, decisions open), ready (fully specified),
  active (being implemented), verifying (built; checks or acceptance outstanding),
  done, dropped. Being listed, even as ready, does not authorise implementation.
- The block between the roadmap markers is generated; change briefs, not its
  lines. Now: active and verifying. Next: planned and ready items without a
  `when` condition, unordered. Later: ideas, and committed items the owner
  parked with `when`. Real sequencing is `depends_on`; there is no ranking.
  Routines (`kind: routine`) recur `every` interval and never finish: doing one
  means a dated line in its `## Log`, a new `last_done` and removing any `due`
  (which overrides the computed date). `due` is a target date; nothing runs by
  itself, `ready` lists what is due.
- The owner decides commitment, readiness, parking, acceptance and dropping, and
  assigns work; agents propose. `active` reports who is working on an item; it
  is not a lock, so ask before taking over an active item.
- Done and dropped briefs move to [roadmap/archive/](roadmap/archive/) after the owner
  accepts them. Shipped behaviour belongs in the maintained docs, not in briefs.

<!-- roadmap:start -->
<!-- Generated from brief front matter by the roadmap skill;
     edits here are overwritten on sync. -->

## Now

_Nothing in progress._

## Next

- [Back up and restore machine-local settings](roadmap/machine-settings-backup.md) · planned · One registry of settings kept outside Git, a ZIP backup command and a conflict-safe restore.
- [Repository status across folders](roadmap/repos-status.md) · planned · A read-only repos-status reporting local-only and out-of-step work across all local repositories, then retiring and restoring chosen repositories from it.

## Routines

- [Agent ecosystem review](roadmap/agent-ecosystem-review.md) · ready · routine · Check where the agents we use read instructions, skills, hooks and MCP config, and keep sync and audit in step. · every 1m · due: 2027-01-08
- [Maintenance cost review](roadmap/maintenance-cost-review.md) · ready · routine · Measure what each command costs to keep, against how much it is used, and propose what to delete, merge or shrink. · every 1m · due: 2027-01-14
- [Tool updates review](roadmap/tool-updates-review.md) · ready · routine · Read upstream changelogs for the tools this repo installs and wraps, and act on changes that affect it. · every 1m · due: 2027-01-08

## Later

- [Agent chat search](roadmap/agent-chat-search.md) · idea · Read-only search of Copilot, Claude Code and Codex chat text, with snippets and filters by agent, project and age.
- [agent-resume for Codex and Claude Code](roadmap/agent-resume.md) · idea · One agent-resume command that resumes stopped Codex and Claude Code sessions, replacing codex-resume.
- [Claude app and cloud chat inventory](roadmap/agent-chat-inventory.md) · idea · investigation · Find safe, metadata-only ways to list Claude desktop, Cowork and account-backed histories that clean-agents cannot see. · **blocked:** No metadata-only source for Claude desktop or account histories is established.
- [clean-privacy](roadmap/clean-privacy.md) · idea · Replace the legacy clearlogs alias with a previewed, confirmed cleanup of download history, CLI histories, Quick Look cache and the clipboard.
- [Explore clean_mac storage inspection](roadmap/clean-mac.md) · idea · investigation · Design a simplified terminal disk-space explorer and review usual Mac storage hotspots before offering cleanup.
- [Move to a new Mac](roadmap/machine-migration.md) · idea · Encrypted migration bundle of settings and chosen home items, with a left-behind report. · after: machine-settings-backup, repos-status
- [Shell history sync between Macs](roadmap/shell-history-sync.md) · idea · investigation · Merge zsh history between my Macs on demand over the local network, with no cloud service.
- [Stack skill packs](roadmap/stack-skill-packs.md) · idea · Offer stack-specific skills (Vue, Nuxt, React, iOS) only in sessions launched in a matching repository, across Copilot, Codex and Claude Code.
<!-- roadmap:end -->

## Ideas

<!-- One-liners not yet worth a brief: "- **Name**: why. When: entry condition." -->

- **Corepack `devEngines.packageManager`**: corepack 0.36 reads it when `packageManager` is missing, but `audit-repo.sh` and `_detect-pm.sh` don't. When: a project uses it.
- **Bundled JavaScript dependency audits**: check whether `audit-repo`'s npm/pnpm findings miss vulnerable dependencies embedded in framework bundles, and whether an existing tool or narrow supplemental check can report them accurately. When: revisiting `audit-repo` security coverage.
- **Bun 1.4 support**: use `bun audit fix`, and check the `bun outdated` parsing after the Rust rewrite. When: Bun is installed on a machine.
- **pnpm install cooldown gap**: `pmu --cooldown` shorter than the project's `minimumReleaseAge` can pick a version that `pnpm install` then refuses; pnpm 11.29+ accepts `--minimum-release-age`, usable only behind a version check. When: `pmu --cooldown` hits it.
- **codex-resume queue start**: the experimental `thread/queue/start` or `codex queue` could send right away instead of waiting for the app. `--reset` also ignores `rateLimitsByLimitId`. When: next codex-resume change.
- **COPILOT_HOME warning**: setting it stops Copilot from reading `~/.agents/skills`, so the audit could warn when it is set. When: next time `audit-skills.sh` changes.
- **Context split for Claude and Codex**: on work Macs, give them the same work and personal homes as Copilot (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`) so work skills reach them only in work folders; until then they get personal skills and no work skills. When: work skills are wanted in Claude or Codex.
- **Manage agent hooks, MCP and plugins**: Claude, Codex and Copilot all support user-level hooks and MCP. Keep files that hold secrets out of Git. When: a hook or MCP server is wanted on every machine.
- **Codex skill descriptions**: since Codex 0.176 the starting skill catalog omits descriptions unless `[features] omit_skill_descriptions = false` is set in `~/.codex/config.toml`, so Codex may load our skills less often. When: Codex misses a skill it should load.
- **Eval grader timeout**: a grader stuck in `find /` outlived `skill-evals.py`'s timeout, so the timeout should kill the whole process group. When: next `skill-evals.py` change, or a run hangs again.
- **Sharper repo-audit evals**: `repo-audit:1` and `:6` separate the arms by only +8 and +6 because the model finds their planted issues unaided; give them fixtures that need the skill's method. When: the `repo-audit` skill next changes.
- **Skill trigger evals**: check that each authored skill's description makes agents load it for the right prompts and not for near-misses; `skill-evals.py` only warns when the with-skill arm skips the skill. When: a skill fails to load in real use, or its description changes.

## Not doing

<!-- Rejected directions and why, so they are not proposed again. -->

- **dotbot-brew / dotbot-git plugins**: these would make `./install` slow, need network access and rely on small, barely maintained plugins. Setup and update already run `brew bundle` and `install-zsh-plugins.sh`, and keeping links separate from installs is deliberate.
- **Shell start-up rewrite (lazy loading, zimfw)**: an interactive shell starts in about 0.1 s with the compinit and zcompile shortcuts in place, so there is little to gain.
- **direnv (per-directory environment)**: the machine profile covers each Mac and Git identity already switches by directory, so per-project variables add a tool without a current need.
