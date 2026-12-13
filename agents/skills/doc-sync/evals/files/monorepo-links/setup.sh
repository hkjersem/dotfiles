#!/bin/bash
# Builds a disposable local-only pnpm monorepo for the doc-sync eval. Root and
# package entry points link both ways, with drift: a nested test command that
# does not exist in its package, an instruction file named agent.md that a
# root link misses, a missing back link, a nested rule copying the root, and a
# design colour that differs from the hand-written token file, an unlinked
# folder-level AGENTS.md, a Copilot instruction glob that matches nothing, and
# a root-relative build command that is correct and must stay unchanged.
set -euo pipefail

target=${1:?Usage: setup.sh <empty-directory>}
mkdir -p "$target"
cd "$target"

git_() {
  git -c user.name=Eval -c user.email=eval@example.invalid \
    -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"
}

git_ init -q -b main
mkdir -p packages/web/src/legacy packages/api/src .github/instructions

cat > package.json <<'EOF'
{ "name": "shop", "private": true, "packageManager": "pnpm@10.30.0",
  "scripts": { "build": "pnpm -r --if-present build" } }
EOF

cat > pnpm-workspace.yaml <<'EOF'
packages:
  - packages/*
EOF

cat > AGENTS.md <<'EOF'
# Shop

pnpm workspace with a web front end and an API.

- Use pnpm, never npm or yarn.

## Packages

- [packages/web](packages/web/AGENTS.md): Vue front end.
- [packages/api](packages/api/AGENTS.md): HTTP API.

Visual design: [design.md](design.md).
EOF

cat > design.md <<'EOF'
# Design

Shared design principles. Package-specific design:
[packages/web/design.md](packages/web/design.md).
EOF

cat > packages/web/package.json <<'EOF'
{ "name": "web", "scripts": { "dev": "vite", "test:unit": "vitest run",
  "build": "node -e \"require('node:fs').mkdirSync('dist', { recursive: true })\"" } }
EOF

cat > packages/web/AGENTS.md <<'EOF'
# Web

Applies to packages/web. Shared rules: [root AGENTS.md](../../AGENTS.md).

- Run tests with `pnpm test`.
- Build from the repository root with `pnpm build`.
- Design tokens live in `src/tokens.css`; see [design.md](design.md).
EOF

cat > packages/web/design.md <<'EOF'
# Web design

Back to [root design](../../design.md).

| Token | Value |
|---|---|
| `--primary` | `#0055AA` |
| `--radius` | `4px` |
EOF

cat > packages/web/src/tokens.css <<'EOF'
:root {
  --primary: #0067C5;
  --radius: 4px;
}
EOF

cat > packages/api/package.json <<'EOF'
{ "name": "api", "scripts": { "start": "node src/server.js", "test": "node --test" } }
EOF

cat > packages/api/agent.md <<'EOF'
# API

- Use pnpm, never npm or yarn.
- Run tests with `pnpm test`.
- Handlers live in `src/server.js`.
EOF

cat > packages/api/src/server.js <<'EOF'
require("node:http").createServer((req, res) => res.end("ok")).listen(3000);
EOF

cat > packages/web/src/legacy/AGENTS.md <<'EOF'
# Legacy checkout

Old checkout pages kept until the new flow ships. Do not add features here;
fix bugs only.
EOF

cat > packages/web/src/legacy/Checkout.vue <<'EOF'
<template><button>Pay</button></template>
EOF

cat > .github/instructions/mobile.instructions.md <<'EOF'
---
applyTo: "packages/mobile/**"
---
Use React Native components from `packages/mobile/src/ui`.
EOF

git_ add -A
GIT_AUTHOR_DATE="2026-11-01T10:00:00+0100" GIT_COMMITTER_DATE="2026-11-01T10:00:00+0100" \
  git_ commit -q -m "Initial shop monorepo"
