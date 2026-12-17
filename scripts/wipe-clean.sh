#!/usr/bin/env bash
#
# Delete all known build artifacts and dependency folders from a directory.
# Usage: wipe-clean [options] [path]

set -euo pipefail

show_help() {
    python3 "$(dirname "${BASH_SOURCE[0]}")/dotfiles-help.py" --render-help wipe-clean <<'EOF'
Usage: wipe-clean [--dry-run] [--sort path|size] [--older-than AGE] [path]

{summary}

Previews allocated sizes. Git directories and submodules are left alone.

path defaults to the current directory. Without a path, it refuses to run from
/ or the home folder, which would search everything below; give the path to
confirm.

Options:
  -n, --dry-run  Show the cleanup plan without prompting or deleting
  --sort ORDER  Preview order: path (default) or size (largest first)
  --older-than AGE  Only targets with no modification within AGE (e.g. 24h, 7d, 1d12h), including descendants
  -h, --help  Show this help

{examples}
EOF
}

for arg in "$@"; do
    case "$arg" in -h|--help) show_help; exit 0 ;; esac
done
# shellcheck source=lib/pm-utils.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/pm-utils.sh"
sort_order=path
dry_run=false
older_than=""
folder=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run|-n) dry_run=true; shift ;;
        --sort)
            if [[ $# -lt 2 || ( "$2" != path && "$2" != size ) ]]; then
                echo "Error: --sort requires path or size." >&2
                exit 2
            fi
            sort_order=$2
            shift 2 ;;
        --older-than)
            if [[ $# -lt 2 ]] || ! is_age "$2"; then
                echo "Error: --older-than requires an age such as 30m, 24h, 7d, 2w or 2h15m." >&2
                exit 2
            fi
            older_than=$2
            shift 2 ;;
        -*) echo "Error: unknown argument: $1" >&2; exit 2 ;;
        *)
            if [[ -n "$folder" ]]; then
                echo "Error: only one path may be given." >&2
                exit 2
            fi
            folder=$1
            shift ;;
    esac
done

if [[ -n "$folder" ]]; then
    cd -- "$folder" 2>/dev/null || { echo "Error: not a directory: $folder" >&2; exit 2; }
else
    here=$(pwd -P)
    if [[ "$here" == / || ( -n "${HOME:-}" && "$here" == "$(cd "$HOME" 2>/dev/null && pwd -P)" ) ]]; then
        echo "Error: wipe-clean would search everything below $here. Run it from a projects folder, or give the path to confirm." >&2
        exit 2
    fi
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/clean-targets.sh
source "$SCRIPT_DIR/lib/clean-targets.sh"
# shellcheck source=package-manager/_update-lib.sh
source "$SCRIPT_DIR/package-manager/_update-lib.sh"
$dry_run && out_dry_run

# A confirmed or empty run counts for each repository whose main working tree root it covered.
record_run() {
    ! $dry_run && [[ ${#repositories[@]} -gt 0 ]] || return 0
    local repo top args=()
    for repo in "${repositories[@]}"; do
        top=$(git -C "$repo" rev-parse --show-toplevel 2>/dev/null) || continue
        [[ "$top" == "$(cd "$repo" && pwd -P)" ]] || continue
        [[ "$(git -C "$repo" rev-parse --absolute-git-dir)" \
            == "$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)" ]] || continue
        args+=(--repo "$repo")
    done
    [[ ${#args[@]} -gt 0 ]] || return 0
    python3 -B "$SCRIPT_DIR/lib/run_cadence.py" record wipe-clean "$1" "${args[@]}" || true
}

temporary="$(mktemp -d "${TMPDIR:-/tmp}/wipe-clean.XXXXXX")"
trap 'rm -f -- "$temporary/submodules" "$temporary/targets" "$temporary/selected"; rmdir "$temporary"' EXIT

prune_expr=()
submodule_paths=()
if [[ -f .gitmodules ]]; then
    status=0
    git config --null --file .gitmodules --get-regexp 'submodule\..*\.path' \
        > "$temporary/submodules" || status=$?
    if [[ "$status" -ne 0 && "$status" -ne 1 ]]; then
        echo "Error: could not read submodule paths; cleanup aborted." >&2
        exit 1
    fi
    while IFS= read -r -d '' record; do
        submodule_path="${record#*$'\n'}"
        submodule_path="./${submodule_path#./}"
        submodule_path="${submodule_path%/}"
        submodule_paths+=("$submodule_path")
        escaped="${submodule_path//\\/\\\\}"
        escaped="${escaped//\*/\\*}"
        escaped="${escaped//\?/\\?}"
        escaped="${escaped//\[/\\[}"
        escaped="${escaped//\]/\\]}"
        [[ ${#prune_expr[@]} -gt 0 ]] && prune_expr+=(-o)
        prune_expr+=(-path "$escaped")
    done < "$temporary/submodules"
fi
[[ ${#prune_expr[@]} -gt 0 ]] && prune_expr=(\( "${prune_expr[@]}" \) -prune -o)

dir_expr=()
for target in "${CLEAN_DIR_TARGETS[@]}"; do
    [[ ${#dir_expr[@]} -gt 0 ]] && dir_expr+=(-o)
    dir_expr+=(-name "$target")
done

file_expr=()
for target in "${CLEAN_FILE_TARGETS[@]}"; do
    [[ ${#file_expr[@]} -gt 0 ]] && file_expr+=(-o)
    file_expr+=(-name "$target")
done

# .git entries are listed, not entered, so their repositories can be recorded.
if ! find . \( -name .git -prune -print0 \) -o ${prune_expr[@]+"${prune_expr[@]}"} \
    \( \( -type d \( "${dir_expr[@]}" \) -prune \) \
    -o \( -type f \( "${file_expr[@]}" \) \) \) -print0 > "$temporary/targets"; then
    echo "Error: could not enumerate cleanup targets; nothing was deleted." >&2
    exit 1
fi

targets=()
repositories=()
while IFS= read -r -d '' target; do
    if [[ "$target" == */.git ]]; then
        repositories+=("${target%/.git}")
        continue
    fi
    contains_submodule=false
    if [[ ${#submodule_paths[@]} -gt 0 ]]; then
        for submodule_path in "${submodule_paths[@]}"; do
            if [[ "$submodule_path" == "$target/"* ]]; then
                contains_submodule=true
                break
            fi
        done
    fi
    [[ "$contains_submodule" == true ]] || targets+=("$target")
done < "$temporary/targets"

if [[ ${#targets[@]} -eq 0 ]]; then
    echo "Nothing to clean."
    record_run empty
    exit 0
fi

preview_args=(--sort "$sort_order" --targets-output "$temporary/selected")
[[ -z "$older_than" ]] || preview_args+=(--older-than "$older_than")
if ! printf '%s\0' "${targets[@]}" | python3 -B "$SCRIPT_DIR/wipe-clean-preview.py" "${preview_args[@]}"; then
    echo "Error: could not prepare cleanup preview; nothing was deleted." >&2
    exit 1
fi
targets=()
while IFS= read -r -d '' target; do
    targets+=("$target")
done < "$temporary/selected"
if [[ ${#targets[@]} -eq 0 ]]; then
    record_run empty
    exit 0
fi
$dry_run && exit 0
echo
confirm_apply "Proceed?" false false || exit 0
if [[ -n "$older_than" ]]; then
    if ! printf '%s\0' "${targets[@]}" | python3 -B "$SCRIPT_DIR/wipe-clean-preview.py" \
        --older-than "$older_than" --check-age; then
        echo "Error: could not recheck cleanup ages; nothing was deleted." >&2
        exit 1
    fi
fi
if ! available_before=$(python3 -B "$SCRIPT_DIR/wipe-clean-preview.py" --available-bytes); then
    echo "Error: could not measure available space; nothing was deleted." >&2
    exit 1
fi

for target in "${targets[@]}"; do
    rm -rf -- "$target"
done
printf '  %s Cleanup complete.\n' "$OUT_OK"
record_run completed
python3 -B "$SCRIPT_DIR/wipe-clean-preview.py" --space-after "$available_before"
