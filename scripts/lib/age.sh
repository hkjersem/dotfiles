#!/usr/bin/env bash
# age.sh — command-line duration helpers shared by Bash scripts.
# Sourced by pm-utils.sh, prune-branches.sh, wipe-clean.sh and git-amend-date.sh.

# Command-line durations: units combined largest first, each at most once
# (30m, 2h15m, 1w2d); filesystem.age_arg accepts the same syntax.
_AGE_PATTERN='^([0-9]+w)?([0-9]+d)?([0-9]+h)?([0-9]+m)?$'

# Duration syntax only, without parse_age_seconds' size limit; for values that
# filesystem.age_arg parses.
is_age() {
  [[ -n $1 && $1 =~ $_AGE_PATTERN ]]
}

# Whether a value was meant as a duration, valid or not (2h15, 15m2h, "2h 15m"),
# so callers that also take Git dates can reject it instead of passing it on.
looks_like_age() {
  local pattern='^[[:space:]]*[0-9]+[mhdw]([0-9mhdw]|[[:space:]])*$'
  [[ $1 =~ $pattern ]]
}

# Strict duration in seconds; no implicit units, at most 8 digits per number.
parse_age_seconds() {
  local total=0 number i
  local -a unit_seconds=(604800 86400 3600 60)
  is_age "$1" || return 1
  for i in 0 1 2 3; do
    number=${BASH_REMATCH[i + 1]%?}
    [[ -n $number ]] || continue
    [[ ${#number} -le 8 ]] || return 1
    total=$((total + 10#$number * unit_seconds[i]))
  done
  echo "$total"
}
