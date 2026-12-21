#!/usr/bin/env bash
# Install packages with workspace-aware targeting for pnpm.
# Unknown packages at a workspace root fall back to root add.
# Existing catalog entries are only rewritten when the version is explicit.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_detect-pm.sh
source "$SCRIPT_DIR/_detect-pm.sh"
# shellcheck source=_update-lib.sh
source "$SCRIPT_DIR/_update-lib.sh"

show_help() {
  python3 "$SCRIPT_DIR/../dotfiles-help.py" --render-help pmi <<'EOF'
Usage: pmi [<package...>] [flags]

{summary}

Options:
  --root      With pnpm, install into the workspace root package.json
  -D          Add as a dev dependency
  -E          Pin the exact version
  -g          Install globally
  -h, --help  Show this help
Other flags pass through to the package manager.

pnpm behavior:
  - In a workspace member, installs into that member.
  - In the workspace root, re-targets installs when an existing dependency is
    found in exactly one workspace package or in pnpm-workspace.yaml catalog.
  - Unknown packages at the workspace root fall back to a root install.
  - Catalog entries are only rewritten when the requested spec includes a version.
  - Use --root to force installing into the workspace root package.json.
  - Use pnpm --filter <workspace> add ... to target a specific workspace.

{examples}
EOF
}

_target_root() {
  if [[ -f "$ROOT/pnpm-workspace.yaml" ]]; then
    exec pnpm --workspace-root add "$@"
  fi
  exec pnpm add "$@"
}

spec_has_explicit_version() {
  local spec="$1"
  if [[ "$spec" == @* ]]; then
    [[ "$spec" =~ ^@[^/]+/[^@]+@.+$ ]]
  else
    [[ "$spec" =~ ^[^@/][^@]*@.+$ ]]
  fi
}

_find_location_extra() {
  local pkg="$1"
  pnpm_catalog_contains_package "$pkg" && { echo "catalog"; return; }
  echo ""
}

# Unknown packages go to the root; existing catalog entries change only for an
# explicit version.
_target_for_package() {
  local pkg="$1" spec="$2" target
  target="$(resolve_existing_target "$pkg")"
  case "$target" in
    unknown) target="root" ;;
    catalog) spec_has_explicit_version "$spec" || target="root" ;;
    ambiguous)
      echo "Found multiple install targets for $pkg. Use --root or pnpm --filter <workspace> add ..." >&2
      return 1
      ;;
  esac
  echo "$target"
}

_target_catalog() {
  local spec pkg ver
  for spec in "${TARGET_SPECS[@]}"; do
    pkg="$(pkg_name_from_spec "$spec")"
    ver="$(resolve_registry_version "$spec")"
    pnpm_apply_catalog_version "$pkg" "$ver"
    echo "catalog: $pkg -> $ver"
  done
  exec pnpm install
}

run_default_install() {
  local pm="$1"
  shift
  if [[ $# -eq 0 ]]; then
    exec "$pm" install
  fi
  case "$pm" in
    pnpm|bun) exec "$pm" add "$@" ;;
    npm)      exec npm install "$@" ;;
  esac
}

[[ $# -gt 0 && ( "$1" == "--help" || "$1" == "-h" ) ]] && { show_help; exit 0; }
pm="$(_detect_pm)"

if [[ "$pm" != "pnpm" ]]; then
  run_default_install "$pm" "$@"
fi

pnpm_target_setup

if [[ $# -eq 0 ]]; then
  if [[ -n "$CURRENT_PACKAGE_DIR" && "$CURRENT_PACKAGE_DIR" != "$ROOT" ]]; then
    exec pnpm --dir "$CURRENT_PACKAGE_DIR" install
  fi
  exec pnpm install
fi

pnpm_target_parse "--save-prod|--save-dev|--save-optional|--save-peer|--save-exact|--prefer-offline|--offline|--ignore-scripts|--no-optional" "$@"

if $TARGET_FORCE_ROOT; then
  [[ ${#TARGET_ARGS[@]} -gt 0 ]] || exec pnpm install
  _target_root "${TARGET_ARGS[@]}"
fi

pnpm_target_from_context add
[[ ${#TARGET_SPECS[@]} -gt 0 ]] || exec pnpm add "${TARGET_ARGS[@]}"
pnpm_target_from_packages add install
