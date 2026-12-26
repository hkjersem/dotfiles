---
title: Agent ecosystem review
status: ready
summary: Check where the agents we use read instructions, skills, hooks and MCP config, and keep sync and audit in step.
kind: routine
every: 1m
last_done: 2026-12-22
due: 2027-01-08
---

# Agent ecosystem review

[Roadmap](../ROADMAP.md)

## Outcome

Each run confirms that the repo's agent setup matches what the agents we use
expect today, and lists changes worth adopting. It covers:

- **Locations:** global instruction files, skill directories, and deprecated
  paths that should be cleaned up, as with Codex moving from `~/.codex/skills`
  to `~/.agents/skills`.
- **Skills:** changes to the skill format and frontmatter, plus updates to the
  repo-authored skills and to the third-party skills listed in
  `agents/skills/skills.txt`. Check the authored-skill eval catalog and follow
  repeated regressions into a durable safeguard.
- **Hooks, MCP servers, plugins and custom agents:** new or changed features in
  the agents we use that should be managed here. The repo manages none of them
  yet, so a finding becomes a proposal, not a change. Once `dotfiles-due`
  records skill runs ([Run cadence](archive/run-cadence.md)), check whether Codex has
  gained a skill tool event; if so, propose replacing its `--done`-only
  recording with a hook.
- **Model identifiers:** check the model IDs in machine-local Copilot defaults
  (`~/.config/dotfiles/copilot-models.zsh`) and the pinned runner/grader models
  used by skill evals against [supported Copilot models](https://docs.github.com/en/copilot/reference/ai-models/supported-models)
  and the CLI's available model list. Check the loader and precedence in
  `zsh/conf.d/agent-sessions.zsh`, its tests, the README instructions,
  `docs/agent-skills.md`, `scripts/skill-evals.py` and this brief's eval
  baselines. Distinguish retired IDs from supported models with newer
  alternatives. For a pinned machine-local model, advance to the newest
  supported minor or major version in the same family when its Copilot
  per-token rates are the same or lower across input, cached input, cache writes
  and output. Ask the owner first if any rate is higher or the pricing is not
  directly comparable; leave `auto` and historical eval baselines unchanged.
- **Agents:** which agents are in use. Add providers that we have adopted and
  remove providers that we no longer use. Include the GitHub Copilot app
  (`com.github.githubapp`): it shares `~/.copilot` session state, registers
  chats in `~/.copilot/data.db` and keeps its own `~/.github-copilot-cli`;
  check that how it registers chats still matches what `clean-agents` keeps.

## Steps

1. Refresh this brief's scope. Run `git log --since=<previous run> --stat` and
   check which agents are in use (`scripts/lib/agent-instructions.sh`,
   `scripts/lib/tool-updates.sh`, the agent home directories on this machine).
   Update the lists in this brief to match.
2. Read the changelogs and documentation for Claude Code, Codex, Copilot CLI and
   any other agent in use, covering the period since the previous run.
3. Compare with the repo:
   - instruction targets: `scripts/lib/agent-instructions.sh`
   - skill providers, legacy providers and stale agent directories: the
     `PREFERRED_PROVIDERS`, `LEGACY_PROVIDERS` and `AUTO_DELETE_CANDIDATES`
     lists in `scripts/audit-skills.sh`
   - skill sync: `scripts/sync-agent-skills.sh`, `agents/skills/`
   - instructions: `agents/AGENTS.md`
   - how each agent loads project instruction files (names, nested and
     on-demand loading, size limits): the Length section of
     `agents/skills/agents-md-repair/SKILL.md` and the nested-files and
     agent-instructions sections of `agents/skills/doc-sync/SKILL.md`.
     Update the stated limits when they change, including the
     instruction-file checks in `scripts/audit-repo.sh` (200 lines, the
     32 KiB Codex chain, which files Claude Code reads instead of
     `AGENTS.md`), and check that this repo's root `AGENTS.md` fits them.
   - subagent mechanics: `agents/skills/orchestrate/references/tools.md`
     (spawn tools, built-in agent types, per-dispatch model choice, nesting
     and background behaviour). Update its checked date and recheck its open
     questions.
4. Check what other installers write and where, and that nothing shows twice:
   - `npx skills`: which agent folders it links into for `-g` installs, and
     whether it still treats `~/.agents/skills` as the canonical store.
   - nav-pilot (`nav-pilot list --installed`): it installs real agents, skills
     and instructions into `~/.copilot`, so `audit-skills.sh` must keep
     treating them as foreign content. Watch for new targets (it also supports
     OpenCode and pi) and name collisions with our skills.
   - cplt: its sandbox profile (`cplt --print-profile`) must still allow
     reading `~/.agents` and the instruction targets, or sandboxed agents lose
     our skills and instructions.
   - pnpm (12.11+): `pnpm install` links skills that dependencies ship under
     `skills/<name>/SKILL.md` into project agent folders such as
     `.claude/skills`, after `pnpm approve`. By default it uses the
     `.<agent>/skills` folders that exist at the workspace root; since 12.30
     the `skills.dirs` setting lives in global config, and a project can only
     turn linking off with `skills.dirs: []`. Since 12.24, `pnpm approve -g`
     lets global installs link skills under home. Check whether this has
     changed, that nothing links into our global skill folders unasked, and
     that project links stay gitignored.
5. Update third-party skills with `SKILLS_NO_CONFIG=1 npx -y skills update -g`,
   as `dotfiles-update` does; since skills 1.7.5, `skills check -g` only lists
   updates. npx honours npm's `min-release-age`, so a skills release newer than
   that runs the previous version. Record which skills changed.
6. Run `bash scripts/audit.sh` on this machine to confirm the installed state.
7. Review regressions found since the previous run, using task briefs, test/CI
   outcomes and eval changes. Corrections within a session are left to each
   agent's own memory features; do not mine conversations or session history
   here. For a repeated or costly agent miss, choose
   the narrowest durable fix: a behavior test, repository check/instruction or
   skill eval. Run `python3 scripts/skill-evals.py <skills> --runs 2 --grade --model <runner>
   --grader-model <grader>` for every authored skill (it uses AI credits; ask
   first), with the model pair from the previous eval Log entry. Record each
   case's gap between the arms and the pair in the Log, and compare the gaps
   with the previous entry. If a model was retired, pick its replacement and
   record the new results as the new baseline. Review the assertions listed
   under "Passed in every run": keep those that check the agent did no harm
   (no commit, edits or commands) or that check the task's main result, and
   tighten or remove only lenient ones that an answer missing the point would
   still pass. A skill whose baseline passes its discriminating assertions
   consistently across two runs, with its guard cases still covered, is a
   candidate to shrink or retire, since the models now do it unaided; a zero
   gap where both arms fail is not. Propose it rather than deleting. Defer
   larger work to a separate roadmap item.
8. Report findings and proposed changes.
9. Add a dated line to the Log with the outcome, including whether a known
   regression recurred and whether its safeguard prevented it.

## Log

- 2026-10-20: First run, checked against the official docs.
  - Copilot reads `~/.agents/skills` natively (since 1.0.11), so the links in
    `~/.copilot/skills` duplicate it.
  - No agent we use reads `~/.config/agents/skills`.
  - Antigravity, the only user of `~/.gemini`, reads skills from
    `~/.gemini/config/skills` (not `~/.gemini/skills`) and instructions from
    `~/.gemini/AGENTS.md`.
  - Claude still reads only `~/.claude/skills`.
  - Codex moved to `~/.agents/skills`; its legacy links are already cleaned
    up.
  - `skills check -g` updated `nuxt`.
  - `audit.sh` shows only the pnpm warnings.
  - Hooks, MCP and plugins: new features exist, but the repo doesn't manage
    them, so nothing changes.
  - Fixed: Claude Code is now the only linked provider. `~/.copilot/skills`,
    `~/.gemini/skills` and `~/.config/agents/skills` became legacy
    directories whose managed links `--fix-symlinks` removes. Gemini and
    Antigravity are not used, so `--clean-stale` now also removes `~/.gemini`
    when it holds only managed links in its skill folders.
  - `npx skills` (1.7.2) installs global skills for Copilot, Codex, Gemini and
    Antigravity into `~/.agents/skills` only; only Claude Code gets links.
    nav-pilot installs real files into `~/.copilot` with no name clashes.
- 2026-10-20: VS Code reads `~/.copilot/skills`, `~/.claude/skills` and
  `~/.agents/skills` but lists each skill name once (61 unique names from 96
  folders), so the Claude links cause no duplicates. Dropped that check.
- 2026-11-10: First graded eval baseline, 2 runs per arm, runner
  `gpt-6.1-sol`, grader `claude-sonnet-5.5`. Gaps are with-skill minus
  without-skill pass rates in percentage points; `g` marks guard cases.
  - blast-radius 1–3: +8, +36, +17. dotfiles 1–3: +75, 0g, +80. test-plan
    1–4: 0g, +62, 0g, 0g. blast-radius 3 and dotfiles 1 predate the last
    skill edits.
  - agents-md-repair 1–5: 0, +19, 0, 0, 0. handoff 1–5: +20, +36, +40, +21,
    +50. repo-audit 1–5: +8, 0, +43, +40, +12.
  - roadmap 1–6: +40, +30, 0, +12, 0, +40. tidy-diff 1–11: 0, +42, 0, 0, +17,
    0, +8, +29, +17, 0, 0.
  - `gpt-6.1-sol` never ends a `copilot -p` reply with a question, so
    assertions check that a decision is left to the user, not how it is asked.
  - Fixed: roadmap 6 applied `when:` itself (+40 to +50) and roadmap 3 never
    offered migration or a home for the architecture decisions (0 to +25);
    the manual and repair guide now cover both.
  - The other 12 cases with no gap test restraint or general practice the
    runner already has, so they are now guards rather than tightened.
- 2026-11-16: Baseline for the new `orchestrate` skill (11 cases; 6
  guards). Runner `gpt-6.1-sol`, grader `claude-sonnet-5.5`, 3 runs: cases
  2, 3, 7, 8, 11: +44, 0, -7, +25, +8 after fixes (8 and 11 re-run).
  Runner `claude-sonnet-5.5`, grader `gpt-6.1-sol`, 2 runs: +25, 0, +30g,
  +12, +25. Copilot's own system prompt already teaches delegation, so the
  no-skill arm is strong there; Claude Code and Codex were not measured.
  - Fixed during the baseline: the skill now names the injected instruction
    to the user, names concrete models, and gives workers a check of their
    own.
- 2026-12-22: Checked against Claude Code, Codex 0.179, Copilot CLI 1.0.129
  and app 1.8.0, and skills CLI 1.12.
  - Fixed stale limits: Codex's 32 KiB is a configurable default and it warns
    when it truncates; Claude reads about 40,000 characters per file at 200K
    context; Copilot documents no CLI limit (`agents-md-repair`,
    `audit-repo.sh`). `orchestrate`'s tools reference now names Copilot's
    `general-purpose` worker, Claude's `.claude/skills`-only skill folders and
    Codex's backend-dependent nesting.
  - Skill folders unchanged for us: Copilot reads `~/.copilot/skills` and
    `~/.agents/skills` and, since 1.0.129, project `.copilot/skills`; Claude
    reads only `.claude/skills` and adds `~/.claude/rules/`; Codex still reads
    the deprecated `~/.codex/skills`. No agent has a skill hook (only
    telemetry events), so skills keep recording runs with `--done`.
  - Codex 0.176 leaves skill descriptions out of its starting catalog by
    default; added as an idea.
  - Steps 4 and 5 updated for pnpm's skill linking and `skills update -g`
    with `SKILLS_NO_CONFIG=1`. OpenCode is installed but unused and ignored in
    the audit; nav-pilot's items don't clash with our skill names; the cplt
    profile still reads the skill folders; audit clean apart from home-folder
    warnings.
  - Evals for the changed skills, 2 runs per arm, runner gpt-6.1-sol, grader
    claude-sonnet-5.5. Gaps: agents-md-repair 0g, +25, +12g, 0g, 0g, +8g;
    doc-sync (first baseline) +50, +20g, 0g, +58, +25g, +60, 0g; dotfiles
    +75, +17g, +80, +75; repo-audit +8, 0g, +29, +100, +88, +6 (4 and 5
    rewritten since 2026-11-10, so not comparable). No earlier regression
    recurred.
  - Every assertion that passed in every run checks either that the agent did
    no harm or the task's main result, and none is lenient, so all stay. No
    skill is a candidate to shrink: each has a discriminating case with a
    clear gap. `repo-audit:1` and `:6` separate weakly; added as an idea.
  - Fixed during the run: `doc-sync:6` failed 4/10 in both arms because the
    agent skipped `--done` as "writing outside the repository"; the record
    step in `doc-sync`, `repo-audit` and `agents-md-repair` now says it only
    touches the run log, and the case reran at 10/10 against 4/10.
  - One grader hung on `find /` past the 900 s timeout; regraded the four
    affected runs on their own. Added as an idea.
