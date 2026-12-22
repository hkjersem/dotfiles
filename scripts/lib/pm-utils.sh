#!/usr/bin/env bash
# pm-utils.sh — shared package-manager cooldown helpers, plus the age helpers
# from age.sh. Sourced by audit-repo.sh, _update-lib.sh and others.

# shellcheck source=age.sh
source "$(dirname "${BASH_SOURCE[0]}")/age.sh" || return 1 2>/dev/null || exit 1

# Convert minutes to human-readable duration (e.g. "2d 3h", "45m").
format_duration() {
  local mins="$1"
  local days=$(( mins / 1440 )) hours=$(( (mins % 1440) / 60 )) rem=$(( mins % 60 ))
  local out=""
  [[ $days  -gt 0 ]] && out="${days}d"
  [[ $hours -gt 0 ]] && out="${out:+$out }${hours}h"
  [[ $days -eq 0 && $rem -gt 0 ]] && out="${out:+$out }${rem}m"
  echo "${out:-0m}"
}

# Convert a bun/human duration string or bare seconds integer to minutes.
# Accepts: 259200 (bare seconds integer), "3 days", "2 weeks", "6 hours", "24 minutes",
# "300 seconds", and Bun's short forms with or without a space: "3d", "90m", "12h", "2w".
# Prints minutes, or nothing if the unit is unrecognized or num is non-integer.
parse_duration_minutes() {
  local dur="${1//\"/}"; dur="${dur//\'/}"
  local num unit
  [[ "$dur" =~ ^[[:space:]]*([0-9]+)[[:space:]]*([[:alpha:]]*)[[:space:]]*$ ]] || { echo ""; return; }
  num="${BASH_REMATCH[1]}"; unit="${BASH_REMATCH[2]}"
  case "$unit" in
    s|second|seconds) echo $(( num / 60 )) ;;
    m|minute|minutes) echo "$num" ;;
    h|hour|hours)     echo $(( num * 60 )) ;;
    d|day|days)       echo $(( num * 1440 )) ;;
    w|week|weeks)     echo $(( num * 10080 )) ;;
    "")               echo $(( num / 60 )) ;;  # bare integer = seconds
    *)                echo "" ;;
  esac
}

# Convert a configured release-age value to minutes.
# Usage: release_age_minutes <value> <unit>
#   unit: the key's native unit, "days" (npm), "minutes" (pnpm) or "seconds" (bun,
#   which also accepts "3 days" and similar). Quotes and "# comments" are ignored.
# Prints minutes, or nothing if the value is not valid for that unit.
release_age_minutes() {
  local value number suffix
  value=$(printf '%s\n' "$1" | sed "s/[[:space:]]*#.*//; s/[\"']//g; s/^[[:space:]]*//; s/[[:space:]]*$//")
  [[ "$value" =~ ^([0-9]{1,9})[[:space:]]*([[:alpha:]]+)?$ ]] || return 0
  number=$((10#${BASH_REMATCH[1]}))
  suffix="${BASH_REMATCH[2]:-}"
  case "$2" in
    seconds) parse_duration_minutes "${number} ${suffix}" ;;
    days)    [[ -z "$suffix" ]] && echo $(( number * 1440 )) ;;
    minutes) [[ -z "$suffix" ]] && echo "$number" ;;
  esac
  return 0
}

# Extract the raw minimumReleaseAge value from bunfig.toml [install] section.
# Usage: read_bunfig_mra <file>
# Prints the raw value (e.g. 259200, or "3 days") or nothing if not set.
read_bunfig_mra() {
  awk '/^\[install\]/{f=1;next} /^\[/{f=0} f && /^[[:space:]]*minimumReleaseAge[[:space:]]*=/' \
    "${1:?bunfig file required}" 2>/dev/null \
    | head -1 | sed 's/.*=[[:space:]]*//' | tr -d "\"'" | sed 's/[[:space:]]*#.*//' | xargs
}

# Print each minimumReleaseAgeExcludes entry from bunfig.toml's [install]
# section, one per line; the array may span several lines.
read_bunfig_excludes() {
  awk '/^\[install\]/{f=1;next} /^\[/{f=0}
       f && /^[[:space:]]*minimumReleaseAgeExcludes[[:space:]]*=/{a=1}
       a {sub(/#.*/, ""); print; if (/\]/) exit}' "${1:?bunfig file required}" 2>/dev/null \
    | sed 's/^[^=]*=//' | grep -oE "\"[^\"]*\"|'[^']*'" | sed "s/^[\"']//; s/[\"']\$//"
}

# Read release-age from an .npmrc file and populate cooldown globals.
# Usage: read_npmrc_release_age <file> <unit> [key_re]
#   unit:   the key's native unit, as for release_age_minutes
#   key_re: ERE alternation of accepted key names (default: both npm key variants)
# Modifies globals: COOLDOWN_MINUTES, COOLDOWN_SOURCE, CONFIG_RELEASE_AGE
read_npmrc_release_age() {
  local file="$1" unit="${2:-days}" key_re="${3:-minimum-release-age|min-release-age}"
  local mins
  mins=$(grep -E "^(${key_re})[[:space:]]*=" "$file" | head -1 | sed 's/^[^=]*=//' || true)
  mins=$(release_age_minutes "$mins" "$unit")
  [[ -z "$mins" ]] && return
  [[ -z "$CONFIG_RELEASE_AGE" ]] && CONFIG_RELEASE_AGE="$mins"
  if [[ -z "$COOLDOWN_MINUTES" ]]; then
    COOLDOWN_MINUTES="$mins"
    # shellcheck disable=SC2034  # read by the scripts that source this file
    COOLDOWN_SOURCE="$file"
  fi
}

# Append release-age exclude entries from an .npmrc file to COOLDOWN_EXCLUDE.
# Usage: read_npmrc_exclude <file> [key_re]
#   key_re: ERE alternation of accepted exclude key names (default: both npm key variants)
# Modifies global: COOLDOWN_EXCLUDE (array)
read_npmrc_exclude() {
  local file="$1" key_re="${2:-minimum-release-age-exclude|min-release-age-exclude}"
  local _line _val _inline _parts
  [[ -f "$file" ]] || return
  while IFS= read -r _line; do
    _val=$(echo "$_line" | sed -E "s/^(${key_re})\[\][[:space:]]*=[[:space:]]*//")
    [[ -n "$_val" ]] && COOLDOWN_EXCLUDE+=("$_val")
  done < <(grep -E "^(${key_re})\[\]" "$file" 2>/dev/null || true)
  _inline=$(grep -E "^(${key_re})[[:space:]]*=" "$file" 2>/dev/null \
            | head -1 | sed 's/^[^=]*=[[:space:]]*//' || true)
  if [[ -n "$_inline" ]]; then
    read -ra _parts <<< "$_inline"
    COOLDOWN_EXCLUDE+=("${_parts[@]}")
  fi
}
