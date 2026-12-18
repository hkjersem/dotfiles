# Deep clean-slate audit

A deep audit assumes nothing said about the project is true until code or
behaviour shows it. Documentation, agent instructions, comments, commit
messages, roadmaps and stated reasons are claims. Code, configuration, test
assertions and observed results are evidence. Besides finding defects, it asks
whether each part should exist and whether the approach serves the project's
goals.

Stay within the operating boundaries in SKILL.md: deep means broader coverage,
not broader permissions. Scratch files go in a temporary folder outside the
target repository, never in it, even briefly.

## 1. Build a model from the source

Before relying on the docs, read manifests, entry points, configuration,
setup and install scripts, routes, jobs and the test layout. Write a short
model: what the project does, its main workflows, where data comes from and
goes, and what it depends on outside the repository.

Then read the docs and instructions and list their material claims: goals,
invariants, assumptions, the reasons given for design choices, and how to
set up and run the project. Each claim is a hypothesis to check, not a fact.
Stated goals can rarely be proven from code; check what the code does
against them and leave the goals themselves as questions for the owner.

## 2. Choose the workflows

Bound the audit by workflows, not by how many files or documents exist. Pick
the workflows that matter most: what users or the owner do most often, what
writes or deletes data, setup on a fresh machine or clone, and recovery from
failure. Name the chosen workflows and why; everything else is outside the
scope and reported as such.

## 3. Investigate by area

Each area has a question, the evidence a finding needs, and a point to stop.
Skip an area that does not apply and say so.

| Area | Question | Stop when |
|---|---|---|
| Setup and operation | Can a fresh clone or machine get running from what the repository contains? Are prerequisites hidden, steps not idempotent, or declared and actual state able to drift? | The setup path is traced once from start to finish |
| Correctness | Does each chosen workflow do what it should, from entry point to outcome, including error, cancellation and partial-failure paths? Do tests assert the behaviour they claim? | Each chosen workflow is traced, or the blocker is named |
| Claims and assumptions | Is each material claim verified, contradicted or unverifiable? Which assumptions does the code rely on without checking them? | Every listed claim has a status and evidence |
| Consolidation and reuse | Do two mechanisms do one job? Are there parallel helpers, overlapping commands, modules or skills, dead paths, or code a dependency now provides? Is one rule, list or format implemented in several scripts or languages, and does a test check that the copies agree? Use the [maintenance cost focus](../SKILL.md#maintenance-cost-focus) | Candidates are weighed against use, or use is listed as a question |
| Performance | Where does time or load go on the chosen workflows? | Static leads are listed and any authorised measurement is done |
| Instructions and docs | Do agent instruction files fit what each agent loads, and do they earn that context? Where would the docs mislead a reader? | Each instruction file and doc that the chosen workflows rely on has been checked |

**Performance.** Separate leads from measurements. Reading code gives leads,
such as:

- web services: database queries inside loops (N+1), unbounded or unindexed
  queries, sequential awaits that could run in parallel, route or page data
  fetched in waterfalls, over-fetching, missing or wrong caching, large
  client bundles;
- command-line tools and scripts: start-up time, a subprocess or network call
  per item, repeated scans of the same files, work done on every run that
  could be cached.

A lead becomes a finding when the code path is clearly on a hot workflow and
the cost follows from it, such as one query per row of a list. Report the
expected impact as an estimate unless it was measured. Measuring needs
authorisation to run the project; say what measurement would settle each lead.

**Instructions and docs.** Judge verbosity and context cost with the
`agents-md-repair` skill's criteria, and doc drift with the `doc-sync`
skill's; report the results here and leave repairs to those skills. Check
`.github/copilot-instructions.md` and `.github/instructions/*.instructions.md`
alongside `AGENTS.md`, `CLAUDE.md` and `GEMINI.md`.

## 4. Use subagents when available

Fan out one subagent per area or per chosen workflow. The tool-specific
mechanics are in `~/.dotfiles/agents/skills/orchestrate/references/tools.md`
when it exists. Give each a brief containing:

- the question and the scope (paths, workflows);
- the boundaries: read-only, no network, no repository code execution unless
  authorised, scratch files only outside the repository, and no subagents of
  its own;
- the evidence required: target-relative path and line, or command output;
- the depth required: trace each claim to the code that decides it, not to the
  first matching name or comment, and read enough of the surrounding code to
  rule out a guard or fallback elsewhere;
- the stop condition from the table;
- what to return: claims checked with their status, findings, and leads.

Subagents do not see this conversation or the repository's instructions unless
the brief includes them. Fast scouts tend to return shallow reports with
confident but wrong claims, so treat their reports as leads: open the cited
lines and confirm each finding before reporting it, merge findings that share a
cause, and resolve contradictions between areas. Before reporting, have a
reviewer challenge the top findings, preferably a subagent on a different
model family; most agents can choose one without the user naming a model.

Without a subagent tool, work through the areas in turn with the same briefs.

## 5. Report

Use the three parts from SKILL.md, preceded by:

- **Model:** a few lines on what the project does and the chosen workflows.
- **Claims:** a table of material claims with source, status (verified,
  contradicted, unverifiable) and evidence. List only claims that matter to
  the chosen workflows.

Lead the findings with the five that matter most, then list the rest by area.
Each finding's next action is one of: fix, delete, merge, simplify, measure,
or ask the owner. End with **Questions for the owner**: goals, assumptions and
removals that only the owner can settle.
