---
title: Stack skill packs
status: idea
summary: Offer stack-specific skills (Vue, Nuxt, React, iOS) only in sessions launched in a matching repository, across Copilot, Codex and Claude Code.
kind: feature
depends_on: [agent-context-isolation]
---

# Stack skill packs

[Roadmap](../ROADMAP.md)

## Outcome

A session launched in a Vue repository offers the Vue and Nuxt skills, not the
React or iOS ones, and the other way round. Stack skills are grouped into
packs; the launch wrappers detect the stack from cheap file checks and add the
matching packs for that session only. Nothing is persisted and no repository
is changed. Shared, stack-neutral skills stay available everywhere.

## Context

- Only skill names and descriptions are in context until a skill is used, so
  the token cost is modest; the main gain is fewer wrong skill choices and
  shorter skill lists.
- On 4. desember 2026, 9 of the 38 shared skills in `~/.agents/skills` were
  stack-specific (`nuxt`, `nuxt-content`, `nuxt-modules`, `nuxt-seo`, `vue`,
  `vueuse-functions`, `vite`, `vitest`, `vercel-react-best-practices`). Enonic
  is already handled by the work home in
  [agent context isolation](archive/agent-context-isolation.md).
- Not relying on a tool's own skill selection: Copilot's
  `dynamicRetrieval.skills` is not used. If packs prove worth it, dotfiles
  builds the routing itself.
- Separate axis from context isolation: the context decides the home, the
  stack only adds packs. No additional homes.

## Scope

- Pack declaration tracked in this repository: pack name, detection rules and
  member skills. Skills sync keeps pack members out of the always-loaded
  shared directory.
- Detection, from the launch directory up to the repository root:
  `package.json` dependencies (`vue`, `nuxt`, `react`, `next`, ...), workspace
  files (`pnpm-workspace.yaml`, `package.json` workspaces) scanned one level
  into members, `*.xcodeproj`, `*.xcworkspace`, `Package.swift`. Fast, no
  network, no package manager calls.
- Override for cases detection cannot see, such as a new empty project:
  a launch flag adding named packs (for example `--skills vue`), consumed by
  the wrapper like `--work`.
- A read-only way to show which packs a directory would get and why.
- Per tool, for the session only:
  - Copilot: add pack directories through `COPILOT_SKILLS_DIRS` (documented
    in Copilot CLI 1.0.115).
  - Codex: per-skill `enabled` in `config.toml` exists; whether `-c` can
    override it for one launch is unverified.
  - Claude Code: per-launch skill selection is unverified.
  A tool without a verified per-launch mechanism keeps all packs available.
- Resume uses the packs recorded at launch, like the home.

## Open questions

- Is it worth it? Decide from observed wrong skill choices before building.
- Should iOS, design or other packs exist, and which skills count as
  stack-neutral?
- Monorepos with several stacks: union of packs, or only the launch
  directory's package?

## Decisions

- 2026-12-04: Idea brief; do not rely on a tool's own skill-selection setting.
  (agreed)

## Acceptance

- [ ] In isolated fixture repositories, each stack gets exactly its packs,
  shared skills remain, and an unmatched folder gets no packs.
- [ ] The override adds packs; nothing is persisted and no repository changes.
- [ ] Each supported tool's mechanism is verified with a real launch; tools
  without one are documented as unchanged.
