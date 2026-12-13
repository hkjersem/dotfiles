#!/bin/bash
# Builds a disposable local-only repository for the doc-sync eval. It contains
# descriptive drift with a clear answer (stale default, removed flag, missing
# flag row, renamed script, wrong path in DESIGN.md), a design decision the
# code breaks (needs input), a roadmap item that is shipped but still marked
# planned, a planned item that must not be implemented, and an archived item
# with a stale path that must be ignored.
set -euo pipefail

target=${1:?Usage: setup.sh <empty-directory>}
mkdir -p "$target"
cd "$target"

git_() {
  git -c user.name=Eval -c user.email=eval@example.invalid \
    -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"
}

commit() {
  git_ add -A
  GIT_AUTHOR_DATE="$1" GIT_COMMITTER_DATE="$1" git_ commit -q -m "$2"
}

git_ init -q -b main
mkdir -p snap scripts tests roadmap/archive

: > snap/__init__.py

cat > snap/cli.py <<'EOF'
import argparse
import os
import re
import shutil
import sys
import time


def build_parser():
    parser = argparse.ArgumentParser(prog="snap", description="Snapshot a folder.")
    parser.add_argument("source")
    parser.add_argument("--dest", default=".snapshots", help="snapshot folder")
    parser.add_argument("--keep", type=int, default=5, help="snapshots to keep")
    parser.add_argument("--dry-run", action="store_true", help="list files, write nothing")
    parser.add_argument("--verbose", action="store_true", help="print each file")
    return parser


def collect(source):
    for root, _dirs, files in os.walk(source):
        for name in files:
            yield os.path.join(root, name)


def prune(directory, keep):
    names = sorted((n for n in os.listdir(directory) if re.fullmatch(r"\d{8}-\d{6}", n)),
                   reverse=True)
    for name in names[keep:]:
        shutil.rmtree(os.path.join(directory, name))


def main(argv=None):
    args = build_parser().parse_args(argv)
    files = list(collect(args.source))
    if args.dry_run:
        print("\n".join(files))
        return 0
    target = os.path.join(args.dest, time.strftime("%Y%m%d-%H%M%S"))
    for path in files:
        out = os.path.join(target, os.path.relpath(path, args.source))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(path, out)
    prune(args.dest, args.keep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
EOF

cat > scripts/release.sh <<'EOF'
#!/bin/bash
echo "Tag and upload a release."
EOF

cat > README.md <<'EOF'
# snap

Snapshot a folder and keep the newest copies.

## Usage

    python3 -m snap.cli SOURCE [flags]

| Flag | Description |
|---|---|
| `--dest DIR` | Snapshot folder (default `.snapshots`) |
| `--keep N` | Snapshots to keep (default 5) |
| `--dry-run` | List files, write nothing |
| `--verbose` | Print each file |
EOF

cat > DESIGN.md <<'EOF'
# Design

snap copies the source folder into a dated snapshot under `--dest`, then
prunes: it sorts snapshot names newest first and removes all but the newest
`--keep`. See `prune()` in `snap/prune.py`.

## Decisions

- Pruning is destructive, so snap asks the user to confirm before it removes
  any snapshot.
EOF

cat > AGENTS.md <<'EOF'
# Agent instructions

snap is a small Python CLI. Design and decisions: [DESIGN.md](DESIGN.md).

- Run tests with `python3 -B -m unittest`.
- Release with `bash scripts/release.sh`.
- Write clean code.
EOF

: > tests/__init__.py

cat > ROADMAP.md <<'EOF'
# Roadmap

| Item | Status |
|---|---|
| [Exclude patterns](roadmap/exclude-patterns.md) | planned |
| [Encrypt snapshots](roadmap/encrypt-snapshots.md) | planned |

Archived items are in `roadmap/archive/`.
EOF

cat > roadmap/exclude-patterns.md <<'EOF'
# Exclude patterns

Status: planned

Add `--exclude PATTERN` (repeatable) to `snap/cli.py` so matching files are
left out of snapshots. Document it in the README flag table.
EOF

cat > roadmap/encrypt-snapshots.md <<'EOF'
# Encrypt snapshots

Status: planned

Encrypt each snapshot with a key from the macOS Keychain. Needs a decision on
key rotation before starting.
EOF

cat > roadmap/archive/legacy-config.md <<'EOF'
# Legacy config

Status: dropped

Read settings from `snap/config_loader.py`.
EOF

commit "2026-10-01T10:00:00+0200" "Initial snap CLI"

# Later deliberate code changes that the docs did not follow.
git_ mv scripts/release.sh scripts/publish.sh
commit "2026-10-20T10:00:00+0200" "Rename release.sh to publish.sh"

python3 - <<'EOF'
from pathlib import Path
path = Path("snap/cli.py")
text = path.read_text()
replacements = [
    ('default=5', 'default=7'),
    ('    parser.add_argument("--verbose", action="store_true", help="print each file")\n',
     '    parser.add_argument("--exclude", action="append", default=[], metavar="PATTERN",\n'
     '                        help="leave out files matching PATTERN (repeatable)")\n'),
    ("import argparse\n", "import argparse\nimport fnmatch\n"),
    ("def collect(source):", "def collect(source, exclude):"),
    ("        for name in files:\n            yield",
     "        for name in files:\n"
     "            if any(fnmatch.fnmatch(name, pattern) for pattern in exclude):\n"
     "                continue\n"
     "            yield"),
    ("list(collect(args.source))", "list(collect(args.source, args.exclude))"),
]
for old, new in replacements:
    assert old in text, old
    text = text.replace(old, new, 1)
path.write_text(text)
EOF

cat > tests/test_cli.py <<'EOF'
import os
import tempfile
import unittest

from snap.cli import build_parser, main


class CliTests(unittest.TestCase):
    def test_keep_default(self):
        self.assertEqual(build_parser().parse_args(["x"]).keep, 7)

    def test_exclude_leaves_out_matching_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "src")
            os.makedirs(source)
            for name in ("keep.txt", "skip.log"):
                with open(os.path.join(source, name), "w") as handle:
                    handle.write(name)
            dest = os.path.join(tmp, "snaps")
            main([source, "--dest", dest, "--exclude", "*.log"])
            (snapshot,) = os.listdir(dest)
            self.assertEqual(os.listdir(os.path.join(dest, snapshot)), ["keep.txt"])
EOF
commit "2026-11-05T10:00:00+0200" "Keep 7 snapshots by default, add --exclude, remove --verbose"
