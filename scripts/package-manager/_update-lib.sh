#!/usr/bin/env bash
# _update-lib.sh — shared logic for pnpm-update.sh and npm-update.sh
# Sourced by wrappers. Not executed directly.
#
# Wrappers must define before calling run_plan:
#   ROOT                — project root (absolute path, cd'd into)
#   OUTDATED            — JSON {pkg: {current, latest}} (normalised)
#   COOLDOWN_MINUTES    — integer minutes or "" (wrappers convert their config to minutes)
#   COOLDOWN_SOURCE     — human-readable label for the cooldown origin
#   COOLDOWN_EXCLUDE    — array of package patterns to skip cooldown for
#   CONFIG_RELEASE_AGE  — raw config value in minutes (pnpm augmentation; npm sets "")
#   DRY_RUN AUTO_YES FORCE_CHECK ALLOW_MAJOR FILTER_PKG CLI_COOLDOWN ACTIONS
#   (set by _parse_args "$@")
#
# Wrappers must define these hooks:
#   _find_location_extra "$pkg"  — return "catalog" or "" (default: "")
#   _apply_catalog "$pkg" "$ver" — write catalog entry (default: warn + skip)
#   _pm_install                  — run the package manager install command

# shellcheck source=../lib/pm-utils.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/pm-utils.sh"

# shellcheck source=../lib/output.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/output.sh"

# ── Arg parsing ───────────────────────────────────────────────────────────────
# Call: _parse_args "$@" — sets globals used throughout the pipeline.
_parse_args() {
  DRY_RUN=false
  AUTO_YES=false
  FORCE_CHECK=false
  ALLOW_MAJOR=false
  CLI_COOLDOWN=""
  FILTER_PKG=""
  ACTIONS=false

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --dry-run|-n)  DRY_RUN=true; shift ;;
      --yes|-y)      AUTO_YES=true; shift ;;
      --force|-f)    FORCE_CHECK=true; shift ;;
      --major|-m)    ALLOW_MAJOR=true; shift ;;
      --actions)     ACTIONS=true; shift ;;
      --cooldown)
        if [[ $# -lt 2 ]]; then
          echo -e "${RED}Error: --cooldown requires a value${RESET}" >&2; exit 1
        fi
        CLI_COOLDOWN="$2"; shift 2 ;;
      --cooldown=*)  CLI_COOLDOWN="${1#*=}"; shift ;;
      --help|-h)     _show_help; exit 0 ;;
      -*) shift ;;
      *)  FILTER_PKG="$1"; shift ;;
    esac
  done

  if [[ "$ACTIONS" == true ]]; then
    if [[ "${PM_NAME:-}" != pnpm ]]; then
      echo -e "${RED}Error: --actions needs a pnpm project; ${PM_NAME:-this package manager} cannot update GitHub Actions${RESET}" >&2; exit 1
    fi
    if [[ "$FORCE_CHECK" == true || -n "$CLI_COOLDOWN" ]]; then
      echo -e "${RED}Error: --force and --cooldown do not apply to --actions; pnpm applies its own minimumReleaseAge${RESET}" >&2; exit 1
    fi
  fi

  # Resolve CLI cooldown → minutes
  if [[ -n "$CLI_COOLDOWN" ]]; then
    local cooldown_seconds
    if [[ "$CLI_COOLDOWN" == 0 ]]; then
      cooldown_seconds=0
    elif ! cooldown_seconds=$(parse_age_seconds "$CLI_COOLDOWN"); then
      echo "Error: --cooldown requires a duration such as 30m, 24h, 7d or 0 (disable)." >&2; exit 1
    fi
    COOLDOWN_MINUTES=$((cooldown_seconds / 60))
    COOLDOWN_SOURCE="--cooldown flag"
  fi
}

# Help for pmu, shared by the package-manager wrappers
_show_help() {
  python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/dotfiles-help.py" --render-help pmu <<'EOF'
Usage: pmu [--dry-run] [--yes] [--force] [--major] [--cooldown AGE] [--actions] [<package>]

{summary}

Arguments:
  <package>          Only update this package, or this action with --actions

Options:
  -n, --dry-run      Show planned updates without making changes
  -y, --yes          Skip confirmation prompt
  -f, --force        Check all exact pins directly via npm
  -m, --major        Allow major version bumps
  --cooldown AGE     Override cooldown (e.g. 24h, 7d, 1d12h; 0 disables)
  --actions          Update GitHub Actions instead of packages (pnpm 12.7+)
  -h, --help         Show this help

{examples}
EOF
}

# ── Root finder ───────────────────────────────────────────────────────────────
# Walk up from $PWD to the nearest folder with a packageManager field or one of
# the given marker files. Sets $ROOT without changing the working directory.
_find_root() {
  ROOT="$PWD"
  local _d="$PWD" _pm_field _marker
  while [[ "$_d" != "/" ]]; do
    if [[ -f "$_d/package.json" ]]; then
      _pm_field=$(jq -r '.packageManager // empty' "$_d/package.json" 2>/dev/null | cut -d@ -f1 || true)
      if [[ -n "$_pm_field" ]]; then ROOT="$_d"; break; fi
    fi
    for _marker in "$@"; do
      [[ -f "$_d/$_marker" ]] && { ROOT="$_d"; break 2; }
    done
    _d="$(dirname "$_d")"
  done
  [[ -f "$ROOT/package.json" ]] || { echo -e "${RED}No package.json found in $ROOT${RESET}" >&2; exit 1; }
}

# The project root as package manager PM sees it: its lockfile, or for pnpm a
# fresh workspace without one. Bun 1.2+ writes the text bun.lock.
_find_pm_root() {
  case "$1" in
    pnpm) _find_root pnpm-lock.yaml pnpm-workspace.yaml ;;
    npm)  _find_root package-lock.json ;;
    bun)  _find_root bun.lockb bun.lock ;;
  esac
}

# Members may have their own packageManager field or lockfile.
_find_pnpm_workspace_root() {
  local d="$PWD"
  while [[ "$d" != "/" ]]; do
    if [[ -f "$d/pnpm-workspace.yaml" ]]; then
      ROOT="$d"
      [[ -f "$ROOT/package.json" ]] || { echo -e "${RED}No package.json found in $ROOT${RESET}" >&2; exit 1; }
      return
    fi
    d="$(dirname "$d")"
  done
  _find_pm_root pnpm
}

# ── YAML helper ───────────────────────────────────────────────────────────────
_yaml_strip() { echo "$1" | sed "s/^[[:space:]]*-[[:space:]]*//;s/^['\"]//;s/['\"]$//;s/[[:space:]]*$//"; }

# ── Semver helpers ────────────────────────────────────────────────────────────
# Returns the "breaking" version prefix under caret-range semver rules:
#   4.1.2  → "4"      major > 0
#   0.4.26 → "0.4"    major = 0, minor is breaking
#   0.0.5  → "0.0.5"  major = minor = 0
breaking_prefix() {
  local major minor patch
  major=$(echo "$1" | cut -d. -f1)
  minor=$(echo "$1" | cut -d. -f2)
  patch=$(echo "$1" | cut -d. -f3 | grep -oE '^[0-9]+' || echo "0")
  if   [[ "$major" -gt 0 ]]; then echo "$major"
  elif [[ "$minor" -gt 0 ]]; then echo "0.$minor"
  else                            echo "0.0.${patch}"
  fi
}

# Returns true (exit 0) if $1 is strictly newer than $2 per semver
semver_newer() {
  node -e 'const parse=v=>{const m=v.match(/^(\d+)\.(\d+)\.(\d+)(?:-(.+))?$/);return m?[+m[1],+m[2],+m[3],m[4]||null]:null};const cmp=(a,b)=>{for(let i=0;i<3;i++)if(a[i]!==b[i])return a[i]-b[i];if(!a[3]&&!b[3])return 0;if(!a[3])return 1;if(!b[3])return -1;return a[3]<b[3]?-1:1};const[a,b]=[process.argv[1],process.argv[2]].map(parse);process.exit(a&&b&&cmp(a,b)>0?0:1)' "$1" "$2" 2>/dev/null
}

latest_in_prefix() {
  local pkg="$1" prefix="$2" result
  result=$(npm view "${pkg}@^${prefix}" version --json 2>/dev/null) || true
  [[ -z "$result" || "$result" == "null" ]] && echo "" && return
  echo "$result" | jq -r 'if type == "array" then last else . end' 2>/dev/null || echo ""
}

latest_stable() {
  local pkg="$1" result
  result=$(npm view "$pkg" versions --json 2>/dev/null) || true
  [[ -z "$result" || "$result" == "null" ]] && echo "" && return
  echo "$result" | jq -r '
    if type == "array" then
      map(select(contains("-") | not)) | last // empty
    elif contains("-") then
      empty
    else
      .
    end
  ' 2>/dev/null || echo ""
}

# ── Cooldown helpers ──────────────────────────────────────────────────────────

version_age_minutes() {
  local pkg="$1" ver="$2" times="${3:-}" published epoch now
  [[ -z "$times" ]] && { times=$(npm view "$pkg" time --json 2>/dev/null) || true; }
  [[ -z "$times" ]] && echo "" && return
  published=$(echo "$times" | jq -r ".\"${ver}\" // empty" 2>/dev/null) || true
  [[ -z "$published" ]] && echo "" && return
  now=$(date +%s)
  epoch=$(node -e "process.stdout.write(String(Math.floor(new Date('${published}').getTime()/1000)))" 2>/dev/null) || true
  [[ -z "$epoch" ]] && echo "" && return
  echo $(( (now - epoch) / 60 ))
}

# Usage: is_cooldown_excluded <pkg> [version]
# Entries are a name or glob (every version), or "name@1.2.3 || 1.2.4" (only
# those exact versions, as pnpm and Bun allow); without a version only the former match.
is_cooldown_excluded() {
  local pkg="$1" version="${2:-}" entry name_part versions listed
  local -a listed_versions
  [[ ${#COOLDOWN_EXCLUDE[@]} -eq 0 ]] && return 1
  for entry in "${COOLDOWN_EXCLUDE[@]}"; do
    if [[ "$entry" == @* ]]; then
      [[ "$entry" =~ ^(@[^/]+/[^@]+) ]] && name_part="${BASH_REMATCH[1]}" || name_part="$entry"
    else
      name_part="${entry%%@*}"
    fi
    # shellcheck disable=SC2053  # entries may be globs such as @scope/*
    [[ "$pkg" == $name_part ]] || continue
    versions="${entry#"$name_part"}"
    [[ -z "$versions" ]] && return 0
    [[ -z "$version" || -z "${versions#@}" ]] && continue
    read -ra listed_versions <<< "${versions#@}"
    for listed in "${listed_versions[@]}"; do
      [[ "$listed" == "$version" ]] && return 0
    done
  done
  return 1
}

# ── Workspace helpers ─────────────────────────────────────────────────────────
# Outputs all glob patterns for workspace members from pnpm-workspace.yaml or
# the root package.json "workspaces" field (npm workspaces).
_workspace_patterns() {
  if [[ -f "$ROOT/pnpm-workspace.yaml" ]]; then
    awk '/^packages:/{f=1;next} /^[a-zA-Z]/{f=0} f && /^[[:space:]]+-/' \
        "$ROOT/pnpm-workspace.yaml" \
      | sed "s/^[[:space:]]*-[[:space:]]*//;s/['\"]//g;s/[[:space:]]*$//"
  else
    jq -r '
      if   .workspaces | type == "array"  then .workspaces[]
      elif .workspaces | type == "object" then (.workspaces.packages // [])[]
      else empty
      end
    ' "$ROOT/package.json" 2>/dev/null
  fi
}

# Outputs absolute paths to all package.json files: root first, then workspace
# members resolved via _workspace_patterns.
_collect_workspace_pkgjsons() {
  echo "$ROOT/package.json"
  local pattern _wd
  while IFS= read -r pattern; do
    [[ -z "$pattern" ]] && continue
    for _wd in $ROOT/$pattern; do
      [[ -f "$_wd/package.json" ]] && echo "$_wd/package.json"
    done
  done < <(_workspace_patterns)
}

find_nearest_package_dir() {
  local d="${1:-$PWD}"
  while [[ "$d" != "/" ]]; do
    [[ -f "$d/package.json" ]] && { echo "$d"; return 0; }
    d="$(dirname "$d")"
  done
  return 1
}

pnpm_catalog_contains_package() {
  local pkg="$1"
  pnpm_catalog_keys | grep -Fxq "$pkg"
}

pnpm_override_contains_package() {
  local pkg="$1"
  [[ -f "$ROOT/pnpm-workspace.yaml" ]] || return 1
  awk '/^overrides:/{f=1;next} /^[a-zA-Z]/{f=0} f' "$ROOT/pnpm-workspace.yaml" \
    | sed -nE "s/^[[:space:]]*['\"]?([^'\":]+)['\"]?[[:space:]]*:.*/\1/p" \
    | grep -Fxq "$pkg"
}

pnpm_catalog_keys() {
  [[ -f "$ROOT/pnpm-workspace.yaml" ]] || return 0
  awk '/^catalog:/{f=1;next} /^[a-zA-Z]/{f=0} f' "$ROOT/pnpm-workspace.yaml" \
    | sed -nE "s/^[[:space:]]*['\"]?([^'\":]+)['\"]?[[:space:]]*:.*/\1/p"
}

pnpm_has_named_catalogs() {
  [[ -f "$ROOT/pnpm-workspace.yaml" ]] || return 1
  grep -qE '^catalogs:[[:space:]]*$' "$ROOT/pnpm-workspace.yaml"
}

pnpm_apply_workspace_section_version() {
  local section="$1" pkg="$2" ver="$3"
  SECTION="$section" PKG="$pkg" VER="$ver" node - "$ROOT/pnpm-workspace.yaml" <<'EOF'
const fs = require('fs');
const file = process.argv[2];
const section = process.env.SECTION;
const pkg = process.env.PKG;
const ver = process.env.VER;
const source = fs.readFileSync(file, 'utf8');
const hasFinalNewline = source.endsWith('\n');
const lines = source.replace(/\n$/, '').split('\n');
const out = [];
let inSection = false;
let changed = false;

for (const line of lines) {
  if (!inSection) {
    if (line.trimEnd() === `${section}:`) {
      inSection = true;
      out.push(line);
      continue;
    }
    out.push(line);
    continue;
  }

  if (/^[A-Za-z]/.test(line)) {
    inSection = false;
    out.push(line);
    continue;
  }

  const match = line.match(/^(\s+['"]?)([^'":]+)(['"]?\s*:\s*)(['"]?)[^'"\r\n]*(\4\s*)$/);
  if (match && match[2] === pkg) {
    out.push(`${match[1]}${match[2]}${match[3]}${match[4]}${ver}${match[5]}`);
    changed = true;
  } else {
    out.push(line);
  }
}

if (changed) {
  fs.writeFileSync(file, out.join('\n') + (hasFinalNewline ? '\n' : ''));
}
EOF
}

pnpm_apply_catalog_version() {
  pnpm_apply_workspace_section_version "catalog" "$1" "$2"
}

pnpm_apply_override_version() {
  pnpm_apply_workspace_section_version "overrides" "$1" "$2"
}

pnpm_remove_catalog_keys() {
  [[ $# -gt 0 ]] || return 0
  local remove_json
  remove_json=$(printf '%s\n' "$@" | jq -R . | jq -s .)
  REMOVE_PKGS_JSON="$remove_json" node - "$ROOT/pnpm-workspace.yaml" <<'EOF'
const fs = require('fs');
const file = process.argv[2];
const remove = new Set(JSON.parse(process.env.REMOVE_PKGS_JSON || '[]'));
const source = fs.readFileSync(file, 'utf8');
const hasFinalNewline = source.endsWith('\n');
const lines = source.replace(/\n$/, '').split('\n');
const out = [];
let inCatalog = false;
let block = [];
let changed = false;

function flushCatalog() {
  if (!inCatalog) return;
  const kept = [block[0]];
  let meaningful = 0;
  for (const line of block.slice(1)) {
    const match = line.match(/^\s+['"]?([^'":]+)['"]?\s*:/);
    if (match && remove.has(match[1])) {
      changed = true;
      continue;
    }
    kept.push(line);
    const trimmed = line.trim();
    if (trimmed !== '' && !trimmed.startsWith('#')) meaningful += 1;
  }
  if (meaningful > 0) {
    out.push(...kept);
  } else {
    changed = true;
  }
  inCatalog = false;
  block = [];
}

for (const line of lines) {
  if (!inCatalog) {
    if (/^catalog:\s*$/.test(line)) {
      inCatalog = true;
      block = [line];
    } else {
      out.push(line);
    }
    continue;
  }

  if (/^[A-Za-z]/.test(line)) {
    flushCatalog();
    out.push(line);
    continue;
  }

  block.push(line);
}
flushCatalog();

if (changed) {
  const next = out.join('\n') + (hasFinalNewline ? '\n' : '');
  fs.writeFileSync(file, next);
}
EOF
}

pkg_name_from_spec() {
  local spec="$1"
  case "$spec" in
    ./*|../*|/*|file:*|link:*|workspace:*|catalog:*|git:*|git+*|http:*|https:*|github:*|gitlab:*|bitbucket:*|jsr:*|npm:*)
      return 1
      ;;
  esac

  if [[ "$spec" == @* ]]; then
    [[ "$spec" =~ ^(@[^/]+/[^@]+) ]] || return 1
    echo "${BASH_REMATCH[1]}"
    return 0
  fi

  local name="${spec%%@*}"
  [[ -n "$name" && "$name" != *"/"* ]] || return 1
  echo "$name"
}

location_to_target() {
  local loc="$1"
  if [[ "$loc" == "catalog" || "$loc" == "unknown" ]]; then
    echo "$loc"
    return
  fi

  local pkgjson="${loc%%:*}"
  if [[ "$pkgjson" == "$ROOT/package.json" ]]; then
    echo "root"
    return
  fi

  local workspace_name
  workspace_name=$(jq -r '.name // empty' "$pkgjson" 2>/dev/null || true)
  if [[ -n "$workspace_name" ]]; then
    echo "workspace:$workspace_name"
  else
    echo "workspace-dir:${pkgjson%/package.json}"
  fi
}

resolve_existing_target() {
  local pkg="$1"
  local finder="${2:-find_all_locations}"
  local resolved_target="" loc target

  while IFS= read -r loc; do
    target="$(location_to_target "$loc")"
    [[ -n "$target" ]] || continue
    if [[ -z "$resolved_target" ]]; then
      resolved_target="$target"
    elif [[ "$resolved_target" != "$target" ]]; then
      echo "ambiguous"
      return
    fi
  done < <("$finder" "$pkg")

  echo "${resolved_target:-ambiguous}"
}

resolve_registry_version() {
  local spec="$1"
  local resolved
  resolved=$(npm view "$spec" version --json 2>/dev/null | jq -r 'if type == "array" then last else . end' 2>/dev/null || true)
  [[ -n "$resolved" && "$resolved" != "null" ]] || {
    echo "Could not resolve version for $spec" >&2
    exit 1
  }
  echo "$resolved"
}

join_lines() {
  local sep="$1"
  shift
  local first=true item
  for item in "$@"; do
    [[ -z "$item" ]] && continue
    if $first; then
      printf "%s" "$item"
      first=false
    else
      printf "%s%s" "$sep" "$item"
    fi
  done
}

# ── Workspace targeting (pmi, pmr) ────────────────────────────────────────────
# pmi and pmr run `pnpm add` or `pnpm remove` in the package the arguments
# belong to. They call these steps in order, with their own handling of --root
# and of runs without packages in between.

# Sets CURRENT_DIR, CURRENT_PACKAGE_DIR and ROOT, then enters ROOT.
pnpm_target_setup() {
  CURRENT_DIR="$PWD"
  CURRENT_PACKAGE_DIR="$(find_nearest_package_dir || true)"
  _find_pnpm_workspace_root
  cd "$ROOT" || exit 1
}

# Usage: pnpm_target_parse <safe-long-flags ERE> ARGS...
# Sets TARGET_ARGS (everything except --root), TARGET_SPECS (the package specs),
# TARGET_FORCE_ROOT, TARGET_EXPLICIT (an option already names the target) and
# TARGET_UNKNOWN_OPTION (a long flag outside the safe list).
pnpm_target_parse() {
  local safe_flags="$1"
  shift
  TARGET_FORCE_ROOT=false
  TARGET_EXPLICIT=false
  TARGET_UNKNOWN_OPTION=false
  TARGET_ARGS=()
  TARGET_SPECS=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --root)
        # shellcheck disable=SC2034  # read by pmi and pmr
        TARGET_FORCE_ROOT=true
        ;;
      --filter|--dir|-F|-C)
        TARGET_EXPLICIT=true
        [[ $# -ge 2 ]] || { echo "Missing value for $1" >&2; exit 1; }
        TARGET_ARGS+=("$1")
        shift
        TARGET_ARGS+=("$1")
        ;;
      --filter=*|--dir=*|--workspace-root|-w|--global|-g)
        TARGET_EXPLICIT=true
        TARGET_ARGS+=("$1")
        ;;
      --help|-h)
        show_help
        exit 0
        ;;
      --*)
        [[ "$1" =~ ^(${safe_flags})$ ]] || TARGET_UNKNOWN_OPTION=true
        TARGET_ARGS+=("$1")
        ;;
      -*)
        TARGET_ARGS+=("$1")
        ;;
      *)
        TARGET_ARGS+=("$1")
        TARGET_SPECS+=("$1")
        ;;
    esac
    shift
  done
}

# Runs `pnpm VERB` where the context already decides the target: an explicit
# target option, the current workspace member, or a project without a
# workspace. Returns only when the target must be inferred from the packages.
pnpm_target_from_context() {
  local verb="$1"
  if $TARGET_EXPLICIT; then
    cd "$CURRENT_DIR" || exit 1
    exec pnpm "$verb" "${TARGET_ARGS[@]}"
  fi
  if [[ -n "$CURRENT_PACKAGE_DIR" && "$CURRENT_PACKAGE_DIR" != "$ROOT" ]]; then
    exec pnpm --dir "$CURRENT_PACKAGE_DIR" "$verb" "${TARGET_ARGS[@]}"
  fi
  if [[ ! -f "$ROOT/pnpm-workspace.yaml" ]]; then
    exec pnpm "$verb" "${TARGET_ARGS[@]}"
  fi
  if $TARGET_UNKNOWN_OPTION; then
    echo "Cannot safely infer a workspace target with the provided options. Use --root or pnpm --filter <workspace> $verb ..." >&2
    exit 1
  fi
}

# Usage: pnpm_target_from_packages <verb> <noun>
# Infers one target for all TARGET_SPECS and runs `pnpm VERB` there. Callers define
#   _target_for_package PKG SPEC  print root, catalog, workspace:<name> or
#                                 workspace-dir:<dir>, or print an error and fail
#   _target_root ARGS...          run the verb in the workspace root
#   _target_catalog               apply TARGET_SPECS to the catalog (pmi only)
pnpm_target_from_packages() {
  local verb="$1" noun="$2" resolved_target="" spec pkg target
  for spec in "${TARGET_SPECS[@]}"; do
    pkg="$(pkg_name_from_spec "$spec" || true)"
    if [[ -z "$pkg" ]]; then
      echo "Cannot infer a workspace target for '$spec'. Use --root or pnpm --filter <workspace> $verb ..." >&2
      exit 1
    fi
    target="$(_target_for_package "$pkg" "$spec")" || exit 1

    if [[ -z "$resolved_target" ]]; then
      resolved_target="$target"
    elif [[ "$resolved_target" != "$target" ]]; then
      echo "Packages resolve to different targets. Use --root or pnpm --filter <workspace> $verb ..." >&2
      exit 1
    fi
  done

  case "$resolved_target" in
    catalog)         _target_catalog ;;
    root)            _target_root "${TARGET_ARGS[@]}" ;;
    workspace:*)     exec pnpm --filter "${resolved_target#workspace:}" "$verb" "${TARGET_ARGS[@]}" ;;
    workspace-dir:*) exec pnpm --dir "${resolved_target#workspace-dir:}" "$verb" "${TARGET_ARGS[@]}" ;;
    *)
      echo "Could not infer $noun target. Use --root or pnpm --filter <workspace> $verb ..." >&2
      exit 1
      ;;
  esac
}

# ── Location detection ────────────────────────────────────────────────────────
# A location is "catalog", "<path/to/package.json>:<depType>", or "unknown".

# Prints "<package.json>:<depType><TAB><spec>" for each non-empty declaration of
# a package, root package.json first, then workspace members.
_declarations() {
  local pkg="$1" pkgjson
  while IFS= read -r pkgjson; do
    jq -r --arg pkg "$pkg" --arg file "$pkgjson" '
      . as $manifest
      | ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies") as $type
      | ($manifest[$type] | if type == "object" then .[$pkg] else empty end) // empty
      | select(. != "")
      | "\($file):\($type)\t\(.)"' "$pkgjson" 2>/dev/null || true
  done < <(_collect_workspace_pkgjsons)
}

# Open ranges such as ">=1" or "*" are not pins; they are used only as a fallback.
_is_open_range() { [[ "$1" =~ ^">" || "$1" == "*" ]]; }

# The first location that pins a package. Calls _find_location_extra first
# (package-manager-specific hook, e.g. catalog in pnpm).
find_location() {
  local pkg="$1" extra loc spec fallback=""

  extra=$(_find_location_extra "$pkg")
  [[ -n "$extra" ]] && echo "$extra" && return

  while IFS=$'\t' read -r loc spec; do
    [[ "$spec" == catalog* ]] && echo "catalog" && return
    if _is_open_range "$spec"; then
      [[ -z "$fallback" ]] && fallback="$loc"
      continue
    fi
    echo "$loc"; return
  done < <(_declarations "$pkg")
  echo "${fallback:-unknown}"
}

# Returns all locations (one per line) where a package is pinned to a concrete version.
# Used by write-back to update every workspace member that pins the package.
find_all_locations() {
  local pkg="$1" extra loc spec found=0 fallback=""

  extra=$(_find_location_extra "$pkg")
  [[ -n "$extra" ]] && echo "$extra" && return

  while IFS=$'\t' read -r loc spec; do
    [[ "$spec" == catalog* ]] && echo "catalog" && return
    if _is_open_range "$spec"; then
      [[ -z "$fallback" ]] && fallback="$loc"
      continue
    fi
    echo "$loc"; found=1
  done < <(_declarations "$pkg")
  [[ $found -eq 0 ]] && echo "${fallback:-unknown}"
  return 0
}

# Returns all concrete write-back locations for a package.
# Unlike find_all_locations, this includes catalog and direct pins together so
# pmu can keep mixed catalog/direct declarations in sync.
find_all_update_locations() {
  local pkg="$1" extra loc spec found=0 fallback=""

  extra=$(_find_location_extra "$pkg")
  if [[ -n "$extra" ]]; then
    echo "$extra"
    found=1
  fi

  while IFS= read -r extra; do
    [[ -z "$extra" ]] && continue
    echo "$extra"
    found=1
  done < <(_find_additional_update_locations "$pkg")

  while IFS=$'\t' read -r loc spec; do
    [[ "$spec" == catalog* ]] && continue
    if _is_open_range "$spec"; then
      [[ -z "$fallback" ]] && fallback="$loc"
      continue
    fi
    echo "$loc"
    found=1
  done < <(_declarations "$pkg")

  [[ $found -eq 0 ]] && echo "${fallback:-unknown}"
  return 0
}

# Every package.json section that declares a package, whatever its spec.
find_all_declared_locations() {
  local pkg="$1" loc spec found=0
  while IFS=$'\t' read -r loc spec; do
    echo "$loc"; found=1
  done < <(_declarations "$pkg")
  [[ $found -eq 0 ]] && echo "unknown"
  return 0
}

# Default hooks — wrappers override as needed
_find_location_extra() { echo ""; }
_find_additional_update_locations() { return 0; }
_apply_catalog()       { echo "  $OUT_WARN Catalog update not supported"; }
_apply_extra_update_location() { return 1; }
_pm_install()          { echo "  $ERR_WARN _pm_install not defined" >&2; }

# ── Augmentation ──────────────────────────────────────────────────────────────
# Re-checks exact-pinned packages that the package manager may suppress via release-age
# Supplements OUTDATED with exact-pinned packages that npm's --json output omits
# (e.g. npm outdated --json silently skips packages where wanted === current), and
# handles cooldown filtering. Injects or updates entries in OUTDATED.
#
# Requires globals: OUTDATED, ROOT, FORCE_CHECK, COOLDOWN_MINUTES, CONFIG_RELEASE_AGE,
#   AUGMENT_ALWAYS (set to true by npm-update.sh to catch packages npm --json omits)
# CONFIG_RELEASE_AGE: the configured release-age from files (minutes); wrappers
#   must convert their native unit to minutes before setting this.
#   Set to "" to disable cooldown augmentation (e.g. if no config was found and
#   --force was not passed).
_augment_outdated() {
  # SHOULD_AUGMENT: re-check packages potentially suppressed by cooldown config.
  # AUGMENT_ALWAYS: always collect exact pins (npm needs this; pnpm does not).
  local SHOULD_AUGMENT=false
  if $FORCE_CHECK; then
    SHOULD_AUGMENT=true
  elif [[ -n "$CONFIG_RELEASE_AGE" && "$CONFIG_RELEASE_AGE" -gt 0 ]]; then
    local effective=${COOLDOWN_MINUTES:-$CONFIG_RELEASE_AGE}
    [[ "$effective" -lt "$CONFIG_RELEASE_AGE" ]] && SHOULD_AUGMENT=true
  fi
  { $SHOULD_AUGMENT || ${AUGMENT_ALWAYS:-false}; } || return 0

  declare -a _aug_pkg=() _aug_pin=() _aug_in_outdated=()

  _aug_add() {
    local pkg="$1" pin="$2" index in_outdated=false
    [[ -z "$pkg" || -z "$pin" ]] && return
    pin="${pin#v}"
    pin="${pin#\^}"; pin="${pin#\~}"; pin="${pin#>=}"; pin="${pin#>}"
    [[ ! "$pin" =~ ^[0-9] ]] && return
    for ((index=0; index<${#_aug_pkg[@]}; index++)); do
      [[ "${_aug_pkg[$index]}" == "$pkg" ]] && return 0
    done
    echo "$OUTDATED" | jq -e ".\"${pkg}\"" &>/dev/null && in_outdated=true
    _aug_pkg+=("$pkg"); _aug_pin+=("$pin")
    _aug_in_outdated+=("$in_outdated")
  }

  # pnpm catalog entries
  if [[ -f "$ROOT/pnpm-workspace.yaml" ]]; then
    while IFS= read -r line; do
      local pkg pin
      pkg=$(echo "$line" | sed "s/^[[:space:]]*//;s/['\"]//g;s/[[:space:]]*:[[:space:]]*.*//" )
      pin=$(echo "$line" | sed "s/.*:[[:space:]]*//" | tr -d "'\"\r" | xargs)
      _aug_add "$pkg" "$pin"
    done < <(awk '/^catalog:/{f=1;next} /^[a-zA-Z]/{f=0} f' "$ROOT/pnpm-workspace.yaml")
  fi

  # Direct exact pins from package.json files (root + all workspace members)
  declare -a _pkgjsons=()
  while IFS= read -r _pj; do _pkgjsons+=("$_pj"); done < <(_collect_workspace_pkgjsons)
  local _pj pkg pin
  for _pj in "${_pkgjsons[@]}"; do
    while IFS=$'\t' read -r pkg pin; do
      [[ "$pin" == catalog* || "$pin" == workspace* ]] && continue
      _aug_add "$pkg" "$pin"
    done < <(jq -r '
      ["dependencies","devDependencies","peerDependencies","optionalDependencies"] as $t |
      $t[] as $dt | (.[$dt] // {}) | to_entries[] | "\(.key)\t\(.value)"
    ' "$_pj" 2>/dev/null)
  done

  [[ ${#_aug_pkg[@]} -eq 0 ]] && return 0

  out_progress "Checking ${#_aug_pkg[@]} exact-pinned packages…"
  local _aug_tmp; _aug_tmp=$(mktemp -d)
  local i
  for i in "${!_aug_pkg[@]}"; do
    npm view "${_aug_pkg[$i]}" version 2>/dev/null > "$_aug_tmp/$i" &
  done
  wait
  for i in "${!_aug_pkg[@]}"; do
    local pkg="${_aug_pkg[$i]}" pin="${_aug_pin[$i]}" latest pm_target
    latest=$(tr -d '"' < "$_aug_tmp/$i" 2>/dev/null | xargs) || continue
    [[ -z "$latest" ]] && continue
    semver_newer "$latest" "$pin" || continue
    if [[ "${_aug_in_outdated[$i]}" == true ]]; then
      pm_target=$(echo "$OUTDATED" | jq -r ".\"${pkg}\".latest" | tr -d '"'"'")
      [[ "$latest" == "$pm_target" ]] && continue
      semver_newer "$latest" "$pm_target" || continue
      OUTDATED=$(echo "$OUTDATED" | jq \
        --arg pkg "$pkg" --arg latest "$latest" \
        '.[$pkg].latest = $latest | .[$pkg].wanted = $latest')
    else
      [[ "$latest" == "$pin" ]] && continue
      OUTDATED=$(echo "$OUTDATED" | jq \
        --arg pkg "$pkg" --arg current "$pin" --arg latest "$latest" \
        '. + {($pkg): {"current": $current, "latest": $latest, "wanted": $latest}}')
    fi
  done
  rm -rf "$_aug_tmp"
}

# ── Main pipeline ─────────────────────────────────────────────────────────────
# Call after OUTDATED, ROOT, cooldown vars, and hooks are set.
# Prints the dry-run line and the context line. Wrappers call it as soon as the
# cooldown config is known, before the slow outdated check.
print_header() {
  $DRY_RUN && out_dry_run
  local -a header=("${PM_NAME:-pnpm}")
  if [[ -n "$COOLDOWN_MINUTES" ]]; then
    if [[ "$COOLDOWN_MINUTES" -gt 0 ]]; then
      header+=("Cooldown: $(format_duration "$COOLDOWN_MINUTES") (${COOLDOWN_SOURCE})")
      [[ ${#COOLDOWN_EXCLUDE[@]} -gt 0 ]] && header+=("Excluded: ${COOLDOWN_EXCLUDE[*]}")
    else
      header+=("Cooldown: disabled (--cooldown 0)")
    fi
  fi
  out_context "${header[@]}"
}

run_plan() {
  # ── Early exit if nothing outdated ─────────────────────────────────────────
  if [[ "$OUTDATED" == "{}" ]]; then
    out_progress_done
    echo "  $OUT_OK All packages are up to date."; exit 0
  fi

  # ── Filter to single package ────────────────────────────────────────────────
  if [[ -n "$FILTER_PKG" ]]; then
    OUTDATED=$(echo "$OUTDATED" | jq --arg pkg "$FILTER_PKG" '{($pkg): .[$pkg]} | with_entries(select(.value != null))')
    if [[ "$OUTDATED" == "{}" ]]; then
      out_progress_done
      echo "  $OUT_OK ${FILTER_PKG} is up to date."; exit 0
    fi
  fi

  # ── Build update plan ───────────────────────────────────────────────────────
  declare -a P_PKG=() P_FROM=() P_TO=() P_NOTE=() P_NOTE2=() P_LOC=() P_MAJOR=()
  declare -a S_PKG=() S_FROM=() S_TO=() S_LOC=()
  declare -a R_PKG=() R_FROM=() R_TO=() R_AGE=()

  local COOLDOWN_ACTIVE=false
  [[ -n "$COOLDOWN_MINUTES" && "$COOLDOWN_MINUTES" -gt 0 ]] && COOLDOWN_ACTIVE=true

  # Pre-fetch npm time data (parallel)
  declare -a _time_pkgs=() _pkg_times=()
  if $COOLDOWN_ACTIVE; then
    while IFS= read -r pkg; do
      is_cooldown_excluded "$pkg" && continue
      _time_pkgs+=("$pkg")
    done < <(echo "$OUTDATED" | jq -r 'keys[]')
    if [[ ${#_time_pkgs[@]} -gt 0 ]]; then
      out_progress "Fetching version history for ${#_time_pkgs[@]} packages…"
      local _times_tmp; _times_tmp=$(mktemp -d)
      for i in "${!_time_pkgs[@]}"; do
        npm view "${_time_pkgs[$i]}" time --json 2>/dev/null > "$_times_tmp/$i" &
      done
      wait
      for i in "${!_time_pkgs[@]}"; do
        _pkg_times[$i]=$(cat "$_times_tmp/$i" 2>/dev/null || echo "")
      done
      rm -rf "$_times_tmp"
    fi
  fi

  out_progress "Planning updates for $(echo "$OUTDATED" | jq 'length') packages…"

  while IFS= read -r pkg; do
    local current; current=$(echo "$OUTDATED" | jq -r ".\"${pkg}\".current" | tr -d '"'"'")
    local latest;  latest=$(echo "$OUTDATED"  | jq -r ".\"${pkg}\".latest"  | tr -d '"'"'")
    [[ "$current" == "null" || "$latest" == "null" ]] && continue

    if [[ "$current" != *-* && "$latest" == *-* ]]; then
      local stable; stable=$(latest_stable "$pkg")
      [[ -z "$stable" ]] && continue
      latest="$stable"
    fi

    local current_prefix; current_prefix=$(breaking_prefix "$current")
    local latest_prefix;  latest_prefix=$(breaking_prefix "$latest")
    local loc;            loc=$(find_location "$pkg")

    if [[ "$loc" != "catalog" && "$loc" != "unknown" ]]; then
      local declared; declared=$(jq -r ".${loc##*:}[\"${pkg}\"] // empty" "${loc%%:*}" 2>/dev/null || true)
      [[ "$declared" =~ ^">" || "$declared" == "*" ]] && continue
    fi

    local tgt="" note="" note2="" is_major=false
    if [[ "$current" == *-* ]]; then
      local current_major; current_major=$(echo "$current" | cut -d. -f1)
      local safe_stable;   safe_stable=$(latest_in_prefix "$pkg" "$current_major")
      if [[ -n "$safe_stable" && "$safe_stable" != *-* && "$safe_stable" != "$current" ]] && semver_newer "$safe_stable" "$current"; then
        tgt="$safe_stable"; note="was prerelease"
      else
        continue
      fi
    elif [[ "$latest_prefix" != "$current_prefix" ]]; then
      if $ALLOW_MAJOR; then
        tgt="$latest"; is_major=true
      else
        local safe; safe=$(latest_in_prefix "$pkg" "$current_prefix")
        if [[ -n "$safe" && "$safe" != "$current" ]]; then
          if [[ "$(printf '%s\n%s' "$current" "$safe" | sort -V | tail -1)" != "$safe" ]]; then
            S_PKG+=("$pkg"); S_FROM+=("$current"); S_TO+=("$latest"); S_LOC+=("$loc")
            continue
          fi
          tgt="$safe"; note="${latest} latest"
        else
          S_PKG+=("$pkg"); S_FROM+=("$current"); S_TO+=("$latest"); S_LOC+=("$loc")
          continue
        fi
      fi
    else
      [[ "$latest" == "$current" ]] && continue
      tgt="$latest"
    fi

    if $COOLDOWN_ACTIVE && ! is_cooldown_excluded "$pkg" "$tgt"; then
      local pkg_times="" time_index
      for ((time_index=0; time_index<${#_time_pkgs[@]}; time_index++)); do
        if [[ "${_time_pkgs[$time_index]}" == "$pkg" ]]; then
          pkg_times="${_pkg_times[$time_index]}"
          break
        fi
      done
      local age; age=$(version_age_minutes "$pkg" "$tgt" "$pkg_times") || age=""
      if [[ -n "$age" && "$age" -lt "$COOLDOWN_MINUTES" ]]; then
        local fallback_tgt=""
        while IFS= read -r candidate; do
          [[ "$candidate" == "$current" ]] && break
          local cand_age; cand_age=$(version_age_minutes "$pkg" "$candidate" "$pkg_times") || continue
          if [[ -n "$cand_age" && "$cand_age" -ge "$COOLDOWN_MINUTES" ]]; then
            fallback_tgt="$candidate"; break
          fi
        done < <(echo "$pkg_times" | jq -r --arg pfx "${current_prefix}." \
          'to_entries | map(select(.key | startswith($pfx) and (contains("-") | not))) | sort_by(.value) | reverse[] | .key' 2>/dev/null)
        if [[ -n "$fallback_tgt" ]]; then
          if [[ "$(printf '%s\n%s' "$current" "$fallback_tgt" | sort -V | tail -1)" == "$fallback_tgt" ]]; then
            local blocked_ver="$tgt"
            tgt="$fallback_tgt"
            note2="${blocked_ver} cooldown ($(format_duration "$age"))"
          else
            R_PKG+=("$pkg"); R_FROM+=("$current"); R_TO+=("$tgt"); R_AGE+=("$age")
            continue
          fi
        else
          R_PKG+=("$pkg"); R_FROM+=("$current"); R_TO+=("$tgt"); R_AGE+=("$age")
          continue
        fi
      fi
    fi

    P_PKG+=("$pkg"); P_FROM+=("$current"); P_TO+=("$tgt")
    P_NOTE+=("$note"); P_NOTE2+=("${note2:-}"); P_LOC+=("$loc"); P_MAJOR+=("$is_major")
  done < <(echo "$OUTDATED" | jq -r 'keys[]')

  # ── Display ─────────────────────────────────────────────────────────────────
  _fmt_loc() {
    local loc="$1"
    if   [[ "$loc" == "catalog" ]]; then echo "[catalog]"
    elif [[ "$loc" == "unknown" ]]; then echo "[?]"
    elif [[ "${loc%%:*}" == "$ROOT/package.json" ]]; then echo "[root]"
    else echo "[$(basename "$(dirname "${loc%%:*}")")]"
    fi
  }

  declare -a C_IDX=() N_IDX=()
  for ((i=0; i<${#P_PKG[@]}; i++)); do
    [[ -z "${P_NOTE[$i]}" && -z "${P_NOTE2[$i]}" ]] && C_IDX+=("$i") || N_IDX+=("$i")
  done

  out_progress_done
  _table_header() {
    out_table_header "%-38s  %-14s  %-14s  %s" "Package" "Current" "Target" "Location"
  }

  if [[ ${#C_IDX[@]} -gt 0 ]]; then
    out_section "Updates"
    _table_header
    local clean_index
    for ((clean_index=0; clean_index<${#C_IDX[@]}; clean_index++)); do
      i="${C_IDX[$clean_index]}"
      local clr=$GREEN; ${P_MAJOR[$i]} && clr=$YELLOW
      printf "  ${clr}%-38s${RESET}  %-14s  %-14s  ${DIM}%s${RESET}\n" \
        "${P_PKG[$i]}" "${P_FROM[$i]}" "${P_TO[$i]}" "$(_fmt_loc "${P_LOC[$i]}")"
    done
  fi

  if [[ ${#N_IDX[@]} -gt 0 ]]; then
    out_section "Updates with notes"
    _table_header
    for i in "${N_IDX[@]}"; do
      printf "  ${YELLOW}%-38s${RESET}  %-14s  %-14s  ${DIM}%s${RESET}\n" \
        "${P_PKG[$i]}" "${P_FROM[$i]}" "${P_TO[$i]}" "$(_fmt_loc "${P_LOC[$i]}")"
      [[ -n "${P_NOTE[$i]}"  ]] && printf "  ${DIM}  ↳ %s${RESET}\n" "${P_NOTE[$i]}"
      [[ -n "${P_NOTE2[$i]}" ]] && printf "  ${DIM}  ↳ %s${RESET}\n" "${P_NOTE2[$i]}"
    done
  fi

  if [[ ${#R_PKG[@]} -gt 0 ]]; then
    out_section "Too recent (cooldown: $(format_duration "$COOLDOWN_MINUTES"))"
    for i in "${!R_PKG[@]}"; do
      printf "  ${YELLOW}%-38s${RESET}  ${DIM}%s → %s  —  %s old${RESET}\n" \
        "${R_PKG[$i]}" "${R_FROM[$i]}" "${R_TO[$i]}" "$(format_duration "${R_AGE[$i]}")"
    done
  fi

  if [[ ${#S_PKG[@]} -gt 0 ]]; then
    out_section "Skipped"
    _table_header
    for i in "${!S_PKG[@]}"; do
      printf "  ${YELLOW}%-38s${RESET}  ${DIM}%-14s  %-14s  %s${RESET}\n" \
        "${S_PKG[$i]}" "${S_FROM[$i]}" "${S_TO[$i]}" "$(_fmt_loc "${S_LOC[$i]}")"
    done
  fi

  echo ""

  if [[ ${#P_PKG[@]} -eq 0 ]]; then
    echo "  $OUT_OK Nothing to update."; exit 0
  fi

  $DRY_RUN && exit 0

  # ── Confirm ─────────────────────────────────────────────────────────────────
  confirm_apply "Apply ${#P_PKG[@]} update(s)?" "$AUTO_YES" true || exit 0

  # ── Apply ────────────────────────────────────────────────────────────────────
  out_section "Updating"

  for i in "${!P_PKG[@]}"; do
    local pkg="${P_PKG[$i]}"; local ver="${P_TO[$i]}"; local loc="${P_LOC[$i]}"

    if [[ "$loc" == "unknown" ]]; then
      echo "  $OUT_WARN Could not locate ${pkg} — skipped"
      continue
    fi

    while IFS= read -r aloc; do
      if [[ "$aloc" == "unknown" ]]; then
        continue
      elif [[ "$aloc" == "catalog" ]]; then
        _apply_catalog "$pkg" "$ver"
        continue
      elif _apply_extra_update_location "$aloc" "$pkg" "$ver"; then
        continue
      fi

      local pkgjson="${aloc%%:*}"
      local prefix; prefix=$(PKG="$pkg" perl -ne 'if (m|^\s+"\Q$ENV{PKG}\E"\s*:\s*"([^0-9v"]*)v?\d+\.|) { print $1; exit }' "$pkgjson")
      PKG="$pkg" PREFIX="$prefix" VER="$ver" perl -i -pe 's|^(\s+"\Q$ENV{PKG}\E"\s*:\s*")[^0-9v"]*v?\d+\.[^"]*"|${1}$ENV{PREFIX}$ENV{VER}"|' "$pkgjson"
      echo -e "  ${CYAN}${pkgjson#$ROOT/}${RESET}  ${pkg}  →  ${prefix}${ver}"
    done < <(find_all_update_locations "$pkg")
  done

  _pm_install
  echo ""
  echo "  $OUT_OK Done! ${#P_PKG[@]} package(s) updated."
}
