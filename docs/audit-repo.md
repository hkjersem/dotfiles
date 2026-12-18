# Repository triage

[README](../README.md#repository-triage)

## Workspace disk usage

When additional worktrees exist, the default audit lists registered paths and
branches without scanning their contents, with a hint to run `--workspaces`
for more detail. Otherwise, this section is hidden.

`audit-repo --workspaces` adds a size-ranked report of all registered worktrees
of the audited repository, including its main checkout and linked worktrees
outside that directory. It does not discover unrelated clones or scan home
directories. The opt-in scan includes generated artifacts but excludes `.git`
metadata, using the same native allocated-size scanner as `files sizes`.

Assessments reuse the stale-branch plan and shared worktree checks from
`prune-branches`, including local/ignored files, hidden index flags and
worktree-only history. The audited checkout and locked worktrees are kept;
detached HEADs are flagged for review. Remote assessments use the last fetched
refs, and unclassified worktrees are not described as safe to remove. With
`--no-package-manager`, remote classification stays disabled while local
worktree checks and sizing still run. No fetching or deletion is added.

Permission-denied entries give incomplete sizes and warnings; missing
registered paths are shown explicitly. Age is not used as evidence of safety.
Large worktrees can take time; delayed terminal progress is shown. Existing
`prune-branches` remains responsible for any approved cleanup.

## CI results

With GitHub Actions workflows and a remote, the build section reads the current
branch's last 20 runs through `gh run list`, which contacts GitHub even with
`--no-package-manager`; `--offline` skips it. A passing latest run is a check; a failed, timed-out or
unstartable latest run is an issue, with the number of consecutive failed runs
and the date the streak began, so a branch that has been red for days stands
out. Cancelled or skipped runs and newer in-progress runs are reported as notes.
Without `gh`, on a detached HEAD, or when `gh` cannot read the runs (for example
when not logged in), the check is skipped with a note. Only the remote's last
recorded results are shown; local commits are not tested.

## Package-manager execution

Use `--no-package-manager` for local checks without running a package manager or
Node. It skips vulnerability and outdated queries, the current Node version and
pnpm's global cooldown lookup; skipped checks are reported, not counted as clean.
It also skips stale-branch classification, which can run configured Git hooks
and merge drivers. Git lazy fetching and optional index writes are disabled;
missing local objects fail the check instead of being downloaded.
`--offline` does the same and also skips the CI results, so the audit makes
no network calls.
File-based package metadata, project/home cooldown configuration, Git signals,
roadmap validation, test discovery and build configuration checks remain.

Without that flag, the command runs the package manager selected by the target
repository. Corepack can download and execute the selected version or URL.
Package queries can contact registries and write caches, even though no project
tests run and project files are not changed. `--skip-security` skips only the
vulnerability query; it does not disable outdated or configuration commands.

## Documentation checks

Documentation checks cover tracked and untracked files that Git doesn't ignore.
They flag conventional files with the wrong case or in the wrong place (`README.md`,
`AGENTS.md`, `CLAUDE.md`, `LICENSE`, `.github/copilot-instructions.md` and
similar), a `DESIGN.md` without design tokens, paths that differ only in case,
and Markdown links whose case differs from the file. macOS ignores case, so
these work locally but break on Linux and on Git hosts.

They also check that the repository has what people and agents look for, and
that agent instructions fit what the agents load:

- A root README (any extension) is missing: a warning.
- No root `AGENTS.md`: a note, or a warning when `CLAUDE.md`,
  `.github/copilot-instructions.md`, `.github/instructions/`, `GEMINI.md` or a
  `.claude/`, `.codex/` or `.cursor/` folder shows that agents work there.
- A `CLAUDE.md` next to an `AGENTS.md` that neither imports it nor links to it:
  Claude Code reads `CLAUDE.md` instead and misses the shared instructions.
  Imports resolve from the importing file, so a `.claude/CLAUDE.md` needs
  `@../AGENTS.md`.
- An `AGENTS.md`, `CLAUDE.md` or Copilot instruction file over 200 lines,
  following Claude Code's advice. Linked instruction files are never opened,
  since their target may lie outside the repository.
- `AGENTS.md` files from the root down to a folder over 32 KiB in total
  (`AGENTS.override.md` replaces its folder's `AGENTS.md`). Codex stops adding
  files at that size by default. The global file adds to this but lies outside
  the repository; each chain is reported once, at its shallowest folder.

The [agent ecosystem review](../roadmap/agent-ecosystem-review.md) keeps these
limits current.

## Roadmap checks

The audit uses the roadmap skill's read-only `check` validation for managed
roadmaps. Candidate roadmap files require Python 3 to inspect; repositories
without any candidate do not need it. It shares discovery with `roadmaps`: a
`roadmap.md` or `roadmaps.md` (any casing) at the root or in `docs/`, `tasks/`
or `planning/`, containing `<!-- roadmap:start -->`. Briefs live in `roadmap/`
beside the index, or at the repository root. Directory names are also matched
case-insensitively, retaining their actual spelling.

It checks markers, brief front matter, statuses, dependencies, archive placement,
links and whether the generated lists match the briefs. Errors fail the audit;
other roadmap formats are left alone. It never syncs or migrates a roadmap.
An unreadable roadmap or unavailable validator fails the check. `.env` briefs
are not read; their presence makes roadmap validation incomplete and fails it.

## Source files and packages

Source-file statistics use tracked files, excluding known generated artifacts,
symlinks, and missing files. `.env` files are never read by any check, since
they may hold secrets. Files the audit has no permission to read are left out
of the statistics with a note, but an unreadable documentation file fails the
documentation check.

A project is labelled a workspace only when `pnpm-workspace.yaml` or
`package.json` `workspaces` lists packages. With a root `package.json`, it also
checks package metadata, cooldowns, and JS/TS tooling; these checks require jq.
Without `--no-package-manager`, npm and pnpm provide structured vulnerability
and outdated-package results.
Bun and other managers' audit/outdated results are not parsed by this tool.

It also reports a Node runtime vendored into `node_modules` by
`devEngines.runtime.onFail: "download"`. A build linked out of the global
package-manager store is flagged, because sandboxes commonly deny executing that
tree and every child process resolving a bare `node` through
`node_modules/.bin` then fails. Setting `runtimeOnFail: ignore` in
`pnpm-workspace.yaml` keeps the version manager's Node instead.

## Reading the results

When every check ran, without `--skip-security`, `--no-package-manager` or
`--offline`, the audit is recorded for the main repository in the
`dotfiles-due` run log, whatever it found. It changes nothing in the
repository; see [dotfiles-due](dotfiles-due.md).

Findings are triage indicators, not a security verdict or measured test
coverage. Git-history signals (churn, ownership concentration, fix and
firefighting commits) and missing conventionally named test files are warnings,
since they suggest a closer look rather than prove a defect; ownership
concentration is expected in a solo project.

`--since` controls churn and fix/revert history; ownership uses all history,
and velocity uses the last 12 complete calendar months, including inactive
months. JSONC and inherited TypeScript settings are reported as unevaluated.
