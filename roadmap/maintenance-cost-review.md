---
title: Maintenance cost review
status: ready
summary: Measure what each command costs to keep, against how much it is used, and propose what to delete, merge or shrink.
kind: routine
every: 1m
last_done: 2026-12-18
due: 2027-01-14
---

# Maintenance cost review

[Roadmap](../ROADMAP.md)

## Outcome

Every line in this repository has to be kept working across tool updates,
macOS releases and new agents. Agents make adding code cheap, so the cost of
keeping it grows faster than before (James Shore,
[You Need AI That Reduces Your Maintenance Costs](https://www.jamesshore.com/v2/blog/2026/you-need-ai-that-reduces-your-maintenance-costs)).
This review weighs each command's cost against its use and proposes
deletions, merges and simplifications. The owner decides; nothing is removed
during a run without the owner's agreement. Larger work becomes separate
roadmap items.

It complements the [Tool updates review](tool-updates-review.md), which asks
whether the code still matches upstream tools. This one asks whether the code
should exist.

## Steps

1. Group the files by command or feature: the script, its `scripts/lib/`
   helpers, its tests in `scripts/tests/` and its docs in `docs/` and
   `agents/skills/dotfiles/references/`. Include untracked files. Start from
   the groups in the previous run's Log and add new ones.
2. For each group, record lines of code, tests and docs, and commits and
   changed lines over the last 60 days (`git log --numstat`). Count physical
   lines of tracked and untracked text files, give each shared helper to one
   group, and list every group in the Log so totals add up and runs compare.
3. Count retained `~/.zsh_history` entries per command and per flag, matching
   only the command word and flag names. Aggregate locally and output only
   those counts, never history lines or argument values. The shell drops
   duplicate lines (`HIST_IGNORE_ALL_DUPS` in `zsh/conf.d/history.zsh`), so a
   count is distinct invocations, not uses: a command run daily the same way
   counts once. This repository is the owner's toolset for every Mac and
   repository, and each Mac has its own history and its own use: one Mac
   runs `codex-resume --recurring` constantly and uses `nosync` for iCloud.
   History also misses runs by agents, LaunchAgents and scripts, and
   commands added in the last two months, such as `roadmaps`, have not had
   time to build up use. Low counts are a question for the owner, never a
   reason to delete by themselves.
4. Apply the `repo-audit` skill's maintenance cost focus to the groups:
   deletion candidates, duplicate mechanisms, workarounds whose cause is
   gone, unstable boundaries and tests coupled to internals. Patching real
   boundaries (paths, `launchctl`, network, other processes) is fine.
   Patching a script's own functions is a lead, not a finding: some wrap
   side effects on purpose. Report it only where a specific change was made
   harder, and prefer extending existing fakes over new test setups.
   For file reports, cleanup and agent commands, trace shared scanning, size,
   path validation, activity checks, metadata readers and deletion mechanisms.
   Propose extraction only where callers share a contract; keep strict cleanup
   failures separate from best-effort activity tracking. Compare maintained
   tools or libraries with custom code, including dependency, platform, licence
   and migration costs. Do not install replacements during the review.
   Check that Codex app-server access goes through one shared client, not
   per-command JSON-RPC code.
   Check command descriptions and skill discovery against the shared
   `dotfiles-help` registry rather than maintaining duplicate catalogues.
   Check skill budgets in the installed Copilot: whether it warns that the
   skill list exceeds its character budget and which skills it redacts
   (descriptions count, not only `SKILL.md` bodies), and the size of each
   repo-authored `SKILL.md`. Verify the current budget, then propose shorter
   descriptions or moving detail into `references/`.
   Run the `doc-sync` skill on this repository in report-only mode, and the
   `agents-md-repair` skill as an audit of the root `AGENTS.md`, which must
   fit the loading limits its Length section lists. Report their findings
   with the others; fixes happen only on request.
   Check the file list in `scripts/lib/local_files.py` in both directions:
   files the scripts write that it lacks, including paths built from
   variables or outside the usual folders, and entries no script uses any
   more. On each Mac reviewed, compare `dotfiles-status --all` with what is in
   `~/.config/dotfiles`, `~/.local/state`, `~/.cache`, `~/Library/Logs` and
   `~/Library/LaunchAgents`. Read names only, never file contents.
   Check run cadence with `dotfiles-due --all --json` on each Mac reviewed:
   new commands or skills that should have a cadence in the registry, items
   always overdue (lengthen the interval or drop the cadence) and items run
   far more often than their interval. The run log records only this Mac's
   successful runs, so it complements history counts rather than replacing
   them.
5. Report a short table (group, cost, use, churn) and, for each finding,
   propose delete, merge, shrink, decouple tests or keep, with the lines it
   would save and what could break. Changes happen only on request.
6. Add a dated line to the Log with totals, notable groups and the outcome,
   so the next run can compare.

## Log

- 2026-10-26: First run, read-only; many files had uncommitted work, so
  nothing was changed. History covers August 2025 to now (2,603 retained
  entries; duplicates are dropped, so counts below are distinct
  invocations on this Mac only).
  - Totals: 13,050 lines of code, 9,217 of tests and 655 of docs across all
    groups below. October alone added about 18,000 lines and removed 4,600.
  - Groups (code/tests/docs lines; commits and changed lines in 60 days;
    history count):
    - pm\* wrappers: 2,419/1,086/144; 17, 1,980; `pm` 34, `pmi` 20,
      `pmu` 11, `pmr` 5, `pma` 2, `pmc` 1, `pmx` 1, `pml` 0.
    - codex-resume: 1,396/1,757/153; 35, 6,262; 37 (`--time` 11, `--now` 5,
      `--reset` 3, `--check` 3, `--recurring` 0). A Swift helper of 1,924
      lines was added and removed in October.
    - setup, update and audit: 1,353/1,141/0; 22, 2,046.
    - roadmap skill: 1,368/470/0; 5, 1,946.
    - skills and instructions sync: 1,305/706/82; 15, 2,215.
    - audit-repo: 1,142/555/67; 12, 1,940; 4.
    - Node, corepack and npm helpers: 946/896/0; 11, 1,599;
      `npm-release-age` 45, `npm-globals-diff` 6, `install-node` 2.
    - prune-branches: 895/582/99; 7, 1,724; 5.
    - agent-awake: 881/283/110; not yet committed; 0.
    - wipe, wipe-clean, copy-clean: 423/214/0; 3, 631; `copy-clean` 14,
      `wipe` 3, `wipe-clean` 1.
    - agent-sessions.zsh: 337/592/0; 5, 949; runs on every agent start.
    - output libraries: 186/168/0; 1, 208.
    - nosync: 162/366/0; 5, 972; 2.
    - roadmaps: 158/103/0; 4, 316; 1.
    - shell help and flag highlighting: 79/298/0; 4, 360.
  - Findings, all proposals for the owner:
    - codex-resume has the most churn: 6,262 of 23,148 changed lines (27%),
      with 11% of the code. The pm\* wrappers are the largest group. Keep
      codex-resume: the owner confirmed `--recurring` runs constantly on
      another Mac. Why it churns (Codex API changes or its own design) was
      not investigated.
    - Lead: `test_codex_resume.py` has 165 patches; about 45 replace the
      script's own functions (`resume_through_queue` 14,
      `wait_until_scheduled_time` 9, `latest_chat` 7 and others). No
      specific change was shown to be harder because of them. If one is,
      extend the existing `FAKE_APP_SERVER` in that file rather than adding
      new fakes.
    - Few history entries on this Mac: `pml` (0; 109 lines plus tests),
      `pmc` (1), `wipe-clean` (1). The owner keeps all three: `pml` is
      brand new, `pmc` should be used more, and `wipe-clean` is useful.
      Keep `nosync` (used on the iCloud Mac) and `roadmaps` (new, expected
      to be used).
    - Tests outweigh code in agent-sessions, nosync and the shell help and
      highlight checks. That is acceptable where they guard behaviour on
      every shell start, but worth a look for duplicate cases.
    - No duplicate mechanisms found; the clean commands already share
      `scripts/lib/clean-targets.sh`.
    - Outcome: nothing to remove among the commands. The zsh-autosuggestions
      and zsh-syntax-highlighting clones, which oh-my-zsh now bundles, were
      dropped from `install-zsh-plugins.sh` and deleted by hand on both
      Macs. This run only
      measured size, churn and use; it did not look for dead paths or
      outdated workarounds inside the scripts. The owner wants that deeper
      pass, limited to the pm\* wrappers, audit-repo, codex-resume and
      setup/update/audit, once their uncommitted work is finished.
- 2026-12-18: Second run, read-only on a clean tree; includes the deeper
  pass the owner asked for (pm\*, Node helpers, audit-repo,
  setup/update/audit, codex-resume) and the file, cleanup and agent
  commands. History: 3,031 retained entries, August 2025 to now.
  - Totals: 26,959 lines of code, 24,976 of tests and 7,842 of docs
    (docs now include README, AGENTS.md and the roadmap, so they do not
    compare with the first run). 236 commits and 59,567 changed lines in
    60 days. Code roughly doubled since the first run, mostly from new
    commands (clean-agents, clean-caches, files, dotfiles-due,
    work-context, Copilot homes) and growth in codex-resume.
  - Groups (code/tests/docs; commits, changed lines in 60 days; history):
    - codex-resume (with `codex_app_server.py`): 2,266/2,779/260; 53,
      8,417; 48 (`--chat` 22, `--time` 20, `--message` 16, `--now` 7,
      `--reset` 5, `--check` 4).
    - clean-agents: 1,762/1,798/651; 13, 4,659; 34.
    - clean-caches, clean-docker: 1,405/2,242/0; 18, 4,149; 14, 8.
    - files: 873/1,389/188; 18, 3,456; 29.
    - pm\* wrappers: 2,451/1,142/160; 20, 1,383; `pm` 40, `pmi` 20,
      `pmu` 9, `pmr` 5, `pmc` 3, `pma` 2, `pmh` 1, `pmx` 1, `pml` 1.
    - shell help and flag highlighting: 1,042/1,026/0; 52, 2,568;
      `dotfiles-help` 22.
    - skill evals: 599/2,092/0; 15, 2,421.
    - agent-sessions: 1,056/1,684/0; 19, 2,367; 2.
    - agent-awake: 1,132/585/150; 5, 1,957; 3.
    - prune-branches: 1,379/1,089/134; 17, 1,833; 13.
    - skills and instructions sync: 1,789/1,060/298; 28, 1,824.
    - setup, update and audit: 1,552/1,468/0; 26, 1,023.
    - audit-repo (with `audit-workspaces.py`): 1,584/1,054/145; 21,
      1,338; 5.
    - nosync, symlink: 379/539/0; 12, 1,430; 2, 0.
    - dotfiles-due: 714/430/99; 8, 1,385; 4.
    - git-amend-date: 532/673/0; 6, 1,297; 241 (`git amend-date`).
    - other authored skills: 11/0/1,767; 28, 1,284.
    - work-context: 784/402/0; 3, 1,276; 5.
    - roadmaps: 384/517/0; 13, 1,261; 5.
    - shared libraries: 665/464/0; 13, 1,243.
    - Copilot homes: 599/204/0; 2, 803.
    - search, zoxide commands: 393/383/0; 6, 818; `search` 8, `z*` 9.
    - roadmap skill: 949/555/467; 9, 275.
    - Node, corepack and npm helpers: 961/948/0; 11, 618;
      `npm-release-age` 45, `npm-globals-diff` 7, `install-node` 2.
    - wipe, wipe-clean, copy-clean: 668/0/0; 13, 447; 3, 5, 15.
    - history-delete: 194/171/0; 3, 393; 4.
    - repo rules and test runner: 223/282/0; 14, 383.
    - shell config: 613/0/0; 35, 185.
    - docs and roadmap: 0/0/3,523; 142, 6,810.
  - Findings, all proposals for the owner (about 650 lines could go):
    - Duplicate mechanisms: the dependency-location scan in
      `_update-lib.sh` exists four times and the project-root search four
      times (~85 lines); cooldown settings are parsed in `pm-utils.sh`,
      `pnpm-update.sh` and `audit-repo.sh` with different rules for
      `3 days` (~40 lines); `pmi` and `pmr` share a near-identical
      skeleton (~70); the audit section/ok/warn helpers and the
      audit-ignore loader are copied across `audit.sh`, `audit-skills.sh`
      and `audit-repo.sh` (~50); codex-resume and `agent_chats.py` read
      Codex state differently, and codex-resume ignores `CODEX_HOME`,
      `.zst` rollouts and newer `state_N` databases while swallowing
      SQLite errors (~40); restoration records are read twice in
      `agent-sessions.py` and `agent_chats.py` (~20).
    - Gap: `pmu` never reads pnpm's global `minimumReleaseAge` that
      `ensure-pm-config.sh` sets.
    - Dead code: `jq` guards in `audit-repo.sh` after an earlier hard
      exit; `dotfiles-install --no-defaults`; the `files.py` directory
      reader wrapper kept only for test patches (~45 lines in all).
    - Migration leftovers to drop once each Mac is clean: the orphan list
      and `~/.nvm` check in `audit.sh`, `LEGACY_PROVIDERS` in
      `audit-skills.sh` (~30).
    - Unverified, check first: whether `brew bundle check`/`cleanup`
      can replace the custom brew drift check (~30); whether npm 11.10+
      `min-release-age` makes the npm part of `pmu`'s cooldown filter
      redundant; stale macOS defaults in `osxdefaults.sh`
      (`LSQuarantine`, Safari `SandboxBroker`, `mDNSResponderHelper`).
    - Tests coupled to internals: `test_codex_resume.py` has 201 patches
      of its own module (58 for path constants built at import, the rest
      functions such as `resume_through_queue` 14 and
      `app_server_request` 10); they block the Codex state merge above.
      `test_audit_repo.py`'s git fake keys on argument shape, and
      `test_machine_profile.py` copies a hand-kept file list. Decouple
      only alongside the merges.
    - Keep: the Codex app server already goes through one client; the
      `pml` unlink and fnm corepack workarounds still apply; psutil,
      Send2Trash and the Docker SDK would not pay for themselves.
    - Skill budgets: no `skill_budget` warning in the 70 most recent
      Copilot sessions (Copilot 1.0.128); every skill is listed. Largest
      authored `SKILL.md`: tidy-diff 12.8 KB, doc-sync 12.2 KB,
      orchestrate 11.6 KB; longest description doc-sync (652 characters).
    - doc-sync (report-only): no misleading drift; two stale comments
      (`prune-branches.sh:7` usage line, `clean-targets.sh` in
      `repos-status.md`), `nosync` and `wipe` missing from the README,
      and the Node 26 LTS item's `when` condition is met.
      agents-md-repair: `AGENTS.md` (83 lines, 11.2 KB) fits every limit;
      the structure and enforced-rules tables could shrink.
    - Cadence: `doc-sync` and `agents-md-repair` were never recorded,
      `clean-agents --only copilot-packages` never run, and a repository
      under `~/Developer/fagtorsdag` is tracked.
    - Outcome: on the owner's request, fixed afterwards: `pmu` now falls
      back to pnpm's global `minimumReleaseAge`; one validating
      `release_age_minutes` in `pm-utils.sh` replaces the separate
      cooldown parsers in `pmu` and `audit-repo`; codex-resume reads the
      newest `state_N.sqlite`; the doc drift above and the README gaps.
      Checked and left alone: codex-resume ignoring `CODEX_HOME` (it
      targets the desktop app, which uses `~/.codex`), the `jq` guards
      (only two are redundant) and `dotfiles-install --no-defaults` (a
      documented no-op). Both Macs were clean, so the orphan list and
      `~/.nvm` check were removed; `LEGACY_PROVIDERS` stays as a guard
      against tools that still link into those folders. `dotfiles-due`
      joined the `dotfiles` skill's agent guide. The larger merges and
      unverified tool claims remain proposals. Next run moved to
      14. januar 2027 for the holidays.
