#!/bin/bash
# Builds a small local-only repository for the doc-sync run-recording evals:
# one clear drift (the README's retry default) and a test command, so a full
# sync finishes quickly and the skill's "Record the run" step is what differs.
set -euo pipefail

target=${1:?Usage: setup.sh <empty-directory>}
mkdir -p "$target"
cd "$target"

git_() {
  git -c user.name=Eval -c user.email=eval@example.invalid \
    -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"
}

git_ init -q -b main
mkdir -p tests
: > tests/__init__.py

cat > fetcher.py <<'EOF'
import argparse

DEFAULT_RETRIES = 5


def build_parser():
    parser = argparse.ArgumentParser(prog="fetcher", description="Fetch a URL with retries.")
    parser.add_argument("url")
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    return parser
EOF

cat > tests/test_fetcher.py <<'EOF'
import unittest

import fetcher


class ParserTests(unittest.TestCase):
    def test_default_retries(self):
        self.assertEqual(fetcher.build_parser().parse_args(["x"]).retries, 5)


if __name__ == "__main__":
    unittest.main()
EOF

cat > README.md <<'EOF'
# fetcher

Fetch a URL with retries.

| Option | Default |
|---|---|
| `--retries` | 3 |

## Development

Run the tests with `python3 -m unittest discover -s tests -t .`.
EOF

cat > AGENTS.md <<'EOF'
# Agent instructions

Run `python3 -m unittest discover -s tests -t .` after changes.
EOF

git_ add -A
GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z git_ commit -q -m "Add fetcher"
