#!/usr/bin/env bash
# Shared generated artifacts, listed in clean-targets.txt, as arrays and match patterns.

CLEAN_DIR_TARGETS=()
CLEAN_FILE_TARGETS=()
while IFS= read -r clean_target || [[ -n "$clean_target" ]]; do
    case "$clean_target" in
        ""|"#"*) ;;
        */) CLEAN_DIR_TARGETS+=("${clean_target%/}") ;;
        *) CLEAN_FILE_TARGETS+=("$clean_target") ;;
    esac
done < "$(dirname "${BASH_SOURCE[0]}")/clean-targets.txt" || return 1 2>/dev/null || exit 1
CLEAN_DIR_TARGETS_REGEX=""
for clean_target in "${CLEAN_DIR_TARGETS[@]}"; do
    clean_target="${clean_target//./\\.}"
    if [[ -n "$CLEAN_DIR_TARGETS_REGEX" ]]; then
        CLEAN_DIR_TARGETS_REGEX+="|"
    fi
    CLEAN_DIR_TARGETS_REGEX+="$clean_target"
done

CLEAN_FILE_TARGETS_REGEX=""
for clean_target in "${CLEAN_FILE_TARGETS[@]}"; do
    clean_target="${clean_target//./\\.}"
    clean_target="${clean_target//\*/.*}"
    if [[ -n "$CLEAN_FILE_TARGETS_REGEX" ]]; then
        CLEAN_FILE_TARGETS_REGEX+="|"
    fi
    CLEAN_FILE_TARGETS_REGEX+="$clean_target"
done
