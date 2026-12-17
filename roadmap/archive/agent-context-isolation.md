---
title: Separate personal and work agent context
status: done
summary: Scope work skills by machine profile and switch Copilot context on work machines using managed Git and folder boundaries.
kind: feature
---

# Separate personal and work agent context

[Roadmap](../../ROADMAP.md)

## Outcome

The owner can type `copilot` everywhere and, on a work-profile machine,
get shared skills in personal locations and shared plus work skills/agents in
work locations. Direct execution and sandboxing remain separate choices.
Personal-only machines need neither cplt nor Nav Pilot and keep their current
Copilot behaviour.

This brief records the agreed plan, not permission to implement it. If the
entire change is implemented and accepted in the originating session, the owner
permits removing this brief and its index entry instead of archiving it.

## Current behaviour and code pointers

- `agents/skills/skills.txt` declares shared third-party skills as
  `source|skill-name`; `scripts/lib/skills-utils.sh` parses and validates it.
  `scripts/sync-agent-skills.sh` installs missing declarations globally.
- `scripts/audit-skills.sh` audits `~/.agents/skills`, maintains Claude links
  and removes verified legacy provider links. Foreign content is preserved.
- `macos/update.sh` runs shared sync, `npx -y skills update -g`, skills repair,
  and installed-tool updates. `scripts/lib/tool-updates.sh` updates Nav Pilot
  and runs `nav-pilot sync --apply`.
- `scripts/machine-profile.sh` reads `~/.config/dotfiles/profile`. The work
  profile installs Nav Pilot and gcloud through `Brewfile`; installed tools
  are maintained on either profile, never automatically uninstalled.
- `scripts/setup-git-local.sh` writes directory-based Git includes for work
  identity and personal exceptions. Move the shared folder boundaries to
  machine-local dotfiles configuration and reconcile the owned Git includes
  from them, without deriving context from email or identity origin.
- `zsh/conf.d/agent-sessions.zsh` wraps direct `copilot` and sandboxed `cplt`,
  chooses model defaults, follows sessions and restores terminal sessions.
  Model preferences live in `~/.config/dotfiles/copilot-models.zsh` through
  `DOTFILES_COPILOT_MODEL` and `DOTFILES_COPILOT_MODELS`.
- `scripts/lib/agent_sessions.py`, `scripts/agent-sessions.py` and
  `scripts/agent-awake.py` assume a single Copilot home in several paths.
  Review storage reporting in `scripts/clean-agents.py` and `scripts/files.py`
  for directly affected home resolution too.
- Shared instructions are `agents/AGENTS.md`, linked by
  `scripts/lib/agent-instructions.sh` and `scripts/sync-agent-instructions.sh`.
  Maintained guidance lives in `README.md` and `docs/agent-skills.md`.

## Settled decisions

- Extend the manifest with `source|skill-name(work)` and
  `source|skill-name(personal)`. No suffix means shared, loaded in both
  contexts (for example `modern-web-guidance`). Validate scope syntax and
  duplicate names, including disabled declarations.
- `(personal)` mirrors `(work)`: personal-profile Macs install it like a
  shared skill for every agent. Work-profile Macs install it into a
  machine-local personal collection outside `~/.agents/skills`, which the
  default Copilot home always reads. The clean home registers it, so work
  Copilot sessions never load it, and it is linked into `~/.claude/skills` and
  `~/.codex/skills`: Claude and Codex count as personal tools until they get
  their own context split (roadmap idea), so they get personal skills but
  never work skills. First entry: `impeccable`. (16. desember 2026, agreed)
- Machine profile controls automatic work-skill installation: work machines
  install them into one central work collection; personal machines do not
  download/install missing work declarations or warn that they are missing.
- Profile switches move skills between locations. Personal to work: install
  `(work)` skills and move `(personal)` skills from `~/.agents/skills` into the
  personal collection. Work to personal: move the personal collection back
  into `~/.agents/skills` and remove the work collection. Removal and moves
  take only skills declared in the manifest whose lock entry has the same
  source, as `# disabled:` removal already does; undeclared skills and skills
  from another source stay where they are and are reported with their path.
  No content hashing: installed skills are never edited by hand, only
  installed from the manifest or linked from this repository.
  The collection folder and its Copilot registration go once it is empty.
  The same rule applies when the global Enonic installs move.
  (16. desember 2026, agreed)
- Until step 3, step 2 registers the work collection in the default
  `~/.copilot` home with `copilot skill add`, so Copilot keeps seeing Enonic
  in every folder, as today, while Claude and Codex lose it. This is only a
  bridge: step 3 is not done until personal and clean folders use a home
  without that registration, so work skills no longer load there.
  (16. desember 2026, agreed)
- The work machine profile automatically enables clean/work switching;
  personal-profile machines retain normal Copilot behaviour. No separate
  opt-in or `copilot-work` command. Profile changes retain saved sessions.
- `~/.config/dotfiles/folder-contexts` is the source of truth for context routing,
  the Git identity includes and `repos-status` scan roots. One entry per line,
  `work <path>` or `personal <path>`, `~` allowed, `#` comments; the most
  specific match wins and unlisted locations are personal. A `personal` entry
  inside a work folder is an exception; a top-level `personal` entry only adds
  a scan root. (2026-11-09: one file replacing the earlier `work-folders`
  with `!` exceptions, so personal folders can be listed too. Agreed.)
  `setup-git-local.sh` writes this file instead of folder rules; it still
  prompts for the work identity. The first `dotfiles-update` without the file
  generates it from the existing owned block in `~/.gitconfig_local`.
- `dotfiles-update` regenerates only its owned block in `~/.gitconfig_local`
  from `folder-contexts`. The first change shows a preview and asks; later changes
  apply without asking and report what changed. Missing or invalid
  configuration never invents boundaries or overwrites Git configuration.
- The context marker is a Git setting, `dotfiles.context`, written beside the
  identity: `work` in `~/.gitconfig_local_work`, `personal` in
  `~/.gitconfig_local_personal`. Identity values are never read to classify.
  A repository-local `git config dotfiles.context personal|work` is a
  deliberate per-repository override; the marker is a preference, not a
  security boundary.
- Classification: inside a repository, the effective marker decides (Git's
  `gitdir` matching, so linked worktrees follow their main repository); no
  marker means clean, without falling back to checkout location. Outside a
  repository, `folder-contexts` decides; unmatched means clean. Invalid markers,
  corrupt configuration and Git errors are reported, never guessed. Git exits
  128 both outside a repository and for broken config, so distinguish them
  by a reliable check, not exit status alone.
- Route direct `copilot`, cplt running Copilot, and Copilot subcommands
  (config, login, mcp, skill, session) by the effective launch directory:
  `-C`/`cplt -d` when given, otherwise the shell directory. The home is fixed
  at launch; later `/cwd` or `--add-dir` does not switch it. Resume and
  restoration use the home recorded with the session. An already set
  `COPILOT_HOME` is respected and switching is skipped. Update and version
  commands need no routing. No per-repository skill installation.
- Leave `~/.copilot` as the work home. The clean home is
  `~/.local/share/dotfiles/copilot-clean`, with shared skills registered,
  shared instructions linked (extend `scripts/lib/agent-instructions.sh`),
  awake hooks and an MCP config generated from a tracked declaration in this
  repository (no secrets). Everything in it is recreated by dotfiles, so it
  needs no backup. Do not export `COPILOT_HOME` globally.
  cplt receives `--pass-env COPILOT_HOME` and a narrow state grant for it.
- Clean-home MCP servers: chrome-devtools, next-devtools and playwright
  without the work home's saved browser storage state. Figma and Aksel are
  work-only. Do not copy the work config wholesale. Once Copilot supports the
  MCP Skills extension (`io.modelcontextprotocol/skills`, SEP-2640), a server
  can also provide skills, so this split decides those skills per home too;
  `audit-skills` will not see them. Revisit when Copilot supports it (not
  supported as of 12. november 2026).
- Existing sessions stay in `~/.copilot` and are not migrated; they remain
  resumable from work context. Personal-folder `/resume` starts empty.
- Personal-profile machines keep a single `~/.copilot` home, with no switching
  or clean home.
- Commands: extend `git whoami` with one line showing the context and its
  source. Add `work-context` (script with `--help`, registered in
  `scripts/lib/command_help.py` with a change caution, so it appears in
  `dotfiles-help` and completions on every machine):
  - `work-context [path]`: read-only status for a path (default current
    directory): context, reason, identity file applied (never the email) and
    Copilot home, or that switching is off on personal profiles.
  - `--list`: entries in `folder-contexts`.
  - `--set work|personal [path]` and `--unset [path]`: edit `folder-contexts`,
    preview, confirm, then regenerate the Git rules immediately. One rule set
    drives both Git identity and Copilot home, so they cannot disagree.
    Works on either profile, since folder rules drive Git identity everywhere.
  - One-session work context: `copilot --work` and `cplt --work` start that
    session in the work home from any folder (for example Enonic in this
    repository), without changing Git identity or any stored rule. The
    wrappers consume `--work` before calling Copilot; the session records its
    home, so resume returns to it. Copilot's own `--context` flag is taken, and
    a test fails if Copilot's `--help` starts listing `--work`. Enonic stays
    in the work collection only. (2026-11-18, agreed)
  - No per-repository context command: a repository-local `dotfiles.context`
    changes the home without the commit identity. It remains an undocumented
    manual escape hatch.
- Nav Pilot remains an explicit Nav launch and owns its installed agents,
  skills, instructions and update state. Do not relocate its managed bundle.
- Never add `eval "$(nav-pilot env)"` to shell configuration or inject its
  instruction export into plain Copilot/cplt, even in work locations.
  Only Nav Pilot launches should activate that instruction directory.
- Model preferences were moved separately to
  `~/.config/dotfiles/copilot-models.zsh`, with no legacy shell-variable fallback.
  Preserve that configuration and existing model selection behaviour while
  adding context choices; do not migrate it again. Commit `70d4879` preserves
  explicit flag precedence, most-specific folder matching, and saved-session
  selection during automatic restoration. Model matching still uses the shell
  directory, not directory flags; context routing must not silently change that.
- Preserve separate session histories and record the selected environment/home
  for restoration. Preserve old records without silently restoring a work
  session into the clean environment.
- Share instructions and skills by links/registration, not duplicate copies.
  Selectively reuse appropriate preferences/MCP settings, not the whole work
  config, trust decisions, permission approvals, credentials or Nav hooks.
- Updates reconcile managed registrations when changing profile. Changing to
  personal stops work installation and removes dotfiles-managed work exposure;
  retain installed work content under the existing no-auto-uninstall policy.
  Preserve modified files and foreign links and report conflicts explicitly.
- Add a short project-first design rule to global instructions: discover and
  respect the existing design system; replace it only when redesign is requested.
  Concrete Aksel/project constraints belong in project instructions. Do not
  patch third-party design skills to maintain this policy. Already delivered in
  `845a81b`; do not add it again.
- Keep commit guidance repository-aware in `agents/skills/tidy-diff/SKILL.md`;
  use explicit rules/configuration and relevant history, not mandatory
  Conventional Commits or Nav scopes. Do not copy Nav's commit skill wholesale.
  The shared global instructions now specify Conventional Commits as the
  fallback when no repository convention is established, while preserving the
  repository's commit language. This applies across tools and contexts without
  personal/work classification.

## Implementation notes

- Generated Git rules: normalise paths, order least to most specific so the
  last matching include wins, escape glob characters, handle nested exceptions
  and symlinks, write atomically and preserve unmanaged includes. Test Git
  behaviour in isolated homes.
- Existing global Enonic installations on other Macs are inventoried and
  reported on either profile; undeclared content or content from another
  source is never removed automatically.
- Plain work Copilot intentionally sees installed Nav agents/skills in its
  home, but not Nav Pilot's custom instruction-directory export.
- Update the `skills.txt` header, which describes every entry as global.
- Commit style needs no context handling: the global fallback is shared.

## Completed prerequisites

- Shared guidance and Impeccable declaration: `845a81b`.
- Model configuration migration: `70d4879`. This Mac's `~/.zshrc_local` settings
  were moved into its untracked config file. All 67 agent-session tests and
  10 repository-rule tests passed, with zsh syntax and local-value checks.
  Actual provider model availability was not tested.

## Enonic migration and updates

Install Enonic once using normal project-local `npx skills add` in a dedicated
machine-local work collection, provisionally
`~/.local/share/dotfiles/work-skills/`, with `--agent github-copilot` and explicit
skill names. Register that collection's `.agents/skills` only where appropriate.
Its `skills-lock.json` supports `npx skills update --project` from that directory.

Existing globally installed skills and sources:

- `webmaxru/enonic-agent-skills`: `enonic-app-manager`,
  `enonic-content-management`, `enonic-content-type-generator`,
  `enonic-controller-generator`, `enonic-event-manager`,
  `enonic-guillotine-query-builder`, `enonic-library-reference`,
  `enonic-nextxp-integration`.
- `enonic/agent-toolkit`: `enonic-cli`, `xp-app-debugger`, `xp-app-upgrader`.

Declare these with `(work)`. They currently have global installer lock entries
but no dotfiles manifest declarations. Match the lock entry's source against
the declaration before removing global installations, lock entries and
verified provider links, and keep the source in the collection's lock.
Migration intentionally removes blanket Enonic availability from Claude/Codex
too; adding work launchers for those tools is not part of this change.

Keep shared global updates and Nav Pilot sync intact. Add work-collection
maintenance and audit that respect profile/install versus exposure rules.
Unknown local skills must not be classified as work from their names alone.

## Research already executed

- Real Copilot CLI discovery with an empty disposable `COPILOT_HOME` returned
  only built-in skills, not `~/.agents/skills` or global Nav skills.
  `copilot skill add <directory>` registered shared skills through
  `settings.json`'s `skillDirectories`.
- A disposable clean/work probe using symlinks to installed skills verified
  TDD in both environments, Enonic only in the work collection, and Nav absent.
  An instruction probe verified the shared instruction link was discovered
  without Nav's custom instruction directory.
- A disposable `npx skills add <local-enonic-source> --global
  --agent github-copilot --yes` installed into `~/.agents/skills`, not an
  isolated Copilot-only destination. Agent targeting alone is insufficient.
  No real installed skills were changed by these trials.
- A disposable project-local install of `enonic/agent-toolkit`'s `enonic-cli`
  created the skill under the collection's `.agents/skills` and recorded its
  GitHub source in `skills-lock.json`, without creating a global skill.
  `npx skills update --project --yes` completed and reported it up to date;
  this does not prove replacement after an upstream change or migration of
  existing global installations.
- Copilot CLI 1.0.106 answered a harmless prompt from a fresh `COPILOT_HOME`
  with token environment variables removed on this Mac. Authentication worked
  here, but the credential source and reuse on other machines or inside cplt
  are not established; allow for a one-time clean-home login where needed.
- Nav Pilot global instructions live in
  `~/.copilot/.github/instructions/`. Its launcher injects that directory through
  `COPILOT_CUSTOM_INSTRUCTIONS_DIRS`; plain Copilot does not normally discover
  that particular directory. Global Nav agents/skills are separately discoverable.
- With cplt `2026.10.29-095425-220eb79`, a disposable sandbox passed an explicit
  `COPILOT_HOME`, wrote to its narrowly granted state directory and read a
  narrowly granted collection. A real sandboxed Copilot 1.0.106 process listed
  a registered skill in that collection. This does not establish execution of
  skill helpers, authenticated turns, session restoration or awake hooks.
- Skill discovery probe (16. desember 2026), in disposable homes: Copilot CLI
  1.0.128 with `COPILOT_HOME` set listed only built-in skills, not
  `~/.agents/skills`, and listed a folder added with `copilot skill add`; the
  default home listed the global Enonic skills. Codex 0.178.0's app server
  (`skills/list`) listed skills from both `~/.agents/skills` and
  `$CODEX_HOME/skills`, including a symlinked skill folder there.
- Isolated Git probe (9. november 2026): a marker included through
  `includeIf.gitdir` applies to a work repository's linked worktree in a
  personal folder, and not to a personal repository's worktree in a work
  folder. Repository-local config and `git -c` override the included marker.
  `git rev-parse --git-dir` exits 128 both outside a repository and on broken
  config; only the message differs.

Recheck installed versions when implementing. References:
[skills commands](https://github.com/vercel-labs/skills/blob/main/docs/commands.md),
[agent destinations](https://github.com/vercel-labs/skills/blob/main/docs/agents.md),
`copilot skill --help`, `copilot instruction list --help`,
`copilot help environment`, `nav-pilot env --help`, and `nav-pilot sync --help`.

## Implementation and acceptance gates

1. `folder-contexts`, generated Git rules with markers, `setup-git-local.sh`
   changes, `work-context` and `git whoami`, with isolated Git tests.
   Done (16. desember 2026): set and unset confirmed in a real terminal, this
   Mac migrated from the older block, and folder and context completion added.
2. Manifest `(work)` and `(personal)` parsing and work- and
   personal-collection sync/update/audit. The work collection is registered in
   the default Copilot home as a bridge; registering the personal collection
   in the clean home waits for step 3.
   Implemented with isolated tests (16. desember 2026). Manifest entries
   declared and this Mac migrated (17. desember 2026); other Macs migrate on
   their next sync.
3. Classification, clean-home setup and home selection, preserving
   the completed model migration and compatible restoration/reporting. Replace
   shell-start home assumptions with per-session resolution. Extend positional
   restoration records compatibly and install awake hooks into both homes,
   including homes created after the original awake setup. Fix hard-coded
   subagent title paths and let reports resolve homes without exported variables.
   Implemented with isolated tests (17. desember 2026). This Mac switched the
   same day: skills and MCP servers confirmed per home with `copilot` and
   `cplt`, and restoration resumed sessions in the right home in a personal
   and a work repository. Preferences, including the default permission mode,
   stay the same in both homes.
   Chat cleanup stays on one home; see
   [Copilot chat cleanup in both homes](../copilot-chat-cleanup-both-homes.md).
4. Update maintained documentation/help and only any remaining skill guidance;
   global design/commit guidance is already complete.
   Done (17. desember 2026): README instruction table and folder contexts
   cover the clean home, and `agent-awake --status` reports its hooks.
5. Rehearse migration and profile transitions in isolated homes before
   enabling this Mac. Verify authenticated sandboxed turns, actual upstream
   skill updates and end-to-end hooks, helpers and restoration.
   Done (17. desember 2026): a work, personal, work cycle rehearsed with the
   real scripts in a temporary home kept the clean home and its chats on the
   personal profile and carried a preference change back. On this Mac
   `dotfiles-update` ran cleanly with the live audit afterwards, and
   `copilot`, `cplt` and `nav-pilot` in a work repository listed the work
   skills, including Enonic.

## Acceptance

- [x] Personal-profile setup/update works without cplt/Nav Pilot,
  installs no work skills, emits no missing-work-skill warning and preserves
  existing Copilot behaviour.
- [x] `(personal)` entries load in personal and clean-home sessions on both
  profiles and never in work-home sessions; shared entries load in both.
- [x] Work profile installs explicit `(work)` entries once with valid update
  metadata; work-context Copilot detects them. Rehearse shared
  `skills update -g` and work project-local maintenance in the same update run.
- [x] Work-profile Copilot/cplt load the expected skills and agents by effective
  work/personal location, including personal exceptions, directory flags and
  linked worktrees. Repositories without markers and unmatched non-repository
  paths use the clean home; invalid configuration and Git errors are surfaced.
  Neither launcher injects Nav Pilot's instruction export.
- [x] `work-context` status, `--list`, `--set` and `--unset` behave as specified,
  preview before changing, and keep Git identity and Copilot home in step.
- [x] Nav Pilot still launches its installed bundle and its updater retains
  ownership; clean sessions do not expose its global skills/agents.
- [x] Audit warns about declared work skills exposed through shared/clean
  paths, stale registrations and duplicate migrations. Retained inactive work
  content is informational, not a missing-skill failure.
- [x] Audit warns if `COPILOT_CUSTOM_INSTRUCTIONS_DIRS` includes Nav Pilot's
  instruction directory, identifying that entry without flagging unrelated
  custom directories or changing the environment.
- [x] Profile transitions reconcile only owned exposure and
  preserve undeclared and foreign content; no duplicate reinstalls or silent fallback.
- [x] Copilot sessions in personal and clean folders do not load `(work)`
  skills: the step 2 bridge registration is gone from every home they use.
- [x] Direct and sandboxed work Copilot can use Enonic; shared skills remain
  available in both contexts. No per-project configuration is necessary.
- [x] Model precedence, authentication, appropriate MCP settings, awake hooks,
  session names/reporting and restoration work with both homes. Old records
  are handled safely and explicit configuration/home choices are respected.
- [x] Relevant isolated suites pass: agent skills, machine profile, agent
  instructions, agent sessions/status, agent-awake, repo rules and command/help
  suites for changed commands; Bash tests exercise `/bin/bash`, and changed
  shell scripts pass ShellCheck. Run the required live read-only audit after
  link/installation changes and report skips/unverified behaviour explicitly.
- [x] README/docs describe actual behaviour and the owner accepts this Mac's
  migrated setup. No commits unless explicitly requested.

2026-12-17: Accepted by the owner. Maintained docs:
[Git identity and folder contexts](../../README.md#git-identity),
[Copilot homes](../../README.md#copilot-homes) and
[agent skills](../../docs/agent-skills.md).
