#!/usr/bin/env bash
# Remove packages with workspace-aware targeting for pnpm.
# Ambiguous pnpm workspace declarations error instead of guessing.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_detect-pm.sh
source "$SCRIPT_DIR/_detect-pm.sh"
# shellcheck source=_update-lib.sh
source "$SCRIPT_DIR/_update-lib.sh"

show_help() {
  python3 "$SCRIPT_DIR/../dotfiles-help.py" --render-help pmr <<'EOF'
Usage: pmr <package...> [flags]

{summary}

Options:
  --root      With pnpm, remove from the workspace root package.json
  -h, --help  Show this help
Other flags pass through to the package manager.

pnpm behavior:
  - In a workspace member, removes from that member.
  - In the workspace root, re-targets removals when an existing dependency is
    found in exactly one workspace package.
  - Ambiguous declarations error instead of guessing.
  - Use --root to force removing from the workspace root package.json.
  - Use pnpm --filter <workspace> remove ... to target a specific workspace.

{examples}
EOF
}

run_default_remove() {
  local pm="$1"
  shift
  case "$pm" in
    pnpm|bun) exec "$pm" remove "$@" ;;
    npm)      exec npm uninstall "$@" ;;
  esac
}

_target_root() {
  exec pnpm remove "$@"
}

# Only a declaration in exactly one package.json is removed without --root.
_target_for_package() {
  local pkg="$1" target
  target="$(resolve_existing_target "$pkg" find_all_declared_locations)"
  case "$target" in
    unknown)
      echo "Could not infer where to remove $pkg from the workspace root. Use --root or pnpm --filter <workspace> remove ..." >&2
      return 1
      ;;
    ambiguous|catalog)
      echo "Found multiple remove targets for $pkg. Use --root or pnpm --filter <workspace> remove ..." >&2
      return 1
      ;;
  esac
  echo "$target"
}

[[ $# -gt 0 && ( "$1" == "--help" || "$1" == "-h" ) ]] && { show_help; exit 0; }
pm="$(_detect_pm)"

if [[ "$pm" != "pnpm" ]]; then
  run_default_remove "$pm" "$@"
fi

pnpm_target_setup
pnpm_target_parse "--ignore-workspace-root-check|--recursive|--offline|--ignore-scripts|--no-optional" "$@"

if [[ ${#TARGET_SPECS[@]} -eq 0 ]]; then
  echo "pmr requires at least one package" >&2
  exit 1
fi

$TARGET_FORCE_ROOT && _target_root "${TARGET_ARGS[@]}"
pnpm_target_from_context remove
pnpm_target_from_packages remove remove
