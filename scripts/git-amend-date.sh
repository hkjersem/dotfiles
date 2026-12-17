#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for arg in "$@"; do
  case "$arg" in
    -h|--help)
      python3 "$SCRIPT_DIR/dotfiles-help.py" --render-help "git amend-date" <<'EOF'
Usage: git amend-date <age | date> [commit]
       git amend-date --shift <age> [commit]
       git amend-date --relative <age> [commit]
       git amend-date verify [n]

{summary}

An age is one or more non-negative integers with m, h, d or w (minutes, hours,
days, weeks), largest unit first and each unit once, e.g. 2h15m or 1d12h.
A day is exactly 24 hours. Bare ages mean ago from now; --shift
subtracts from each existing date independently. Explicit dates use Git's
date parser, e.g. "2026-10-30T12:00:00+01:00".
--relative sets both dates to the first parent's committer date plus the age,
using the seconds from command start and the parent's time zone. Requires a
parent; 0m can produce a date earlier than the parent.

Defaults to HEAD; an optional hash or revision selects an ancestor on the
current branch. Rewrites that commit and its descendants, preserving their
dates except the selected commit's. Older-commit rewrites refuse merges
and require an attached branch. Other branches are not moved.

Previews dates and asks [y/N]. Warns if earlier than a parent or reachable
from local remote-tracking refs (no fetch; pushed status may be stale).
Commit contents, messages, identities, working tree and index are preserved.
No commit hooks run. Signed commits anywhere in the rewrite are refused.
Hashes change; published commits require coordinated rewriting.

verify checks author and committer dates against the corresponding dates of
every parent, following HEAD's first-parent history. Equal dates are valid.
Checks all commits by default, or the most recent n commits (including their
parents outside the selection). Exits 1 for violations or 2 for errors, without
changing history. Shallow repositories may require more history to verify.
Shows safe --relative whole-minute ranges against all parents and the
first-parent child, allowing for any command-start second. Suggests one
command for the oldest fixable commit or explains why it cannot. If there is
no room, it also considers the first parent, even outside the selected n.
Suggestions set both dates and may move a date earlier; they require confirmation.
Exact-date suggestions use the commit's committer time zone for both dates.
Simulates suggested fixes in memory and reports a count for the checked commits
only when it is certain across start seconds. Reports blocked or uncertain
cases, including when the bounded simulation cannot finish.
Verify again after applying: hashes change and other dates may need fixes.

  --shift     Move each existing date back by the given age
  --relative  Set both dates relative to the first parent's committer date
  -h, --help  Show help

{examples}
EOF
      exit $?
      ;;
  esac
done

if [[ ${1:-} == verify ]]; then
  if [[ $# -gt 2 || ( $# == 2 && ! $2 =~ ^[0-9]+$ ) || ${2:-1} =~ ^0+$ ]]; then
    echo "Error: verify expects an optional positive commit count." >&2
    exit 2
  fi
  exec python3 "$SCRIPT_DIR/git-amend-date.py" --verify "${2:-}"
fi

mode=--ago-seconds
case ${1:-} in
  --shift) mode=--shift-seconds; shift ;;
  --relative) mode=--relative-seconds; started_at=$(date +%s); shift ;;
esac
if [[ $# -lt 1 || $# -gt 2 || -z $1 || $1 == -* || ${2:-HEAD} == -* || ( $# == 2 && -z $2 ) ]]; then
  echo "Error: expected an age or quoted date and optional commit; see git amend-date -h." >&2
  exit 2
fi
commit=${2:-HEAD}
# shellcheck source=lib/pm-utils.sh
source "$SCRIPT_DIR/lib/pm-utils.sh"
if seconds=$(parse_age_seconds "$1"); then
  if [[ $mode == --relative-seconds ]]; then
    exec python3 "$SCRIPT_DIR/git-amend-date.py" "$mode" "$seconds" "$commit" "$started_at"
  fi
  exec python3 "$SCRIPT_DIR/git-amend-date.py" "$mode" "$seconds" "$commit"
fi
age_like='^[[:space:]]*([0-9]+[[:alpha:]][[:space:]]*)*[0-9]+[[:alpha:]]?[[:space:]]*$'
if [[ $mode != --ago-seconds || $1 =~ $age_like ]]; then
  echo "Error: use an age such as 30m, 1h, 1d, 2w or 2h15m." >&2
  exit 2
fi
exec python3 "$SCRIPT_DIR/git-amend-date.py" --date "$1" "$commit"
