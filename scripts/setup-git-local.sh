#!/usr/bin/env bash
# Writes the work and personal Git identities (~/.gitconfig_local_work and
# ~/.gitconfig_local_personal, each with a dotfiles.context marker) and, on first
# setup, the work folder and its personal exceptions in
# ~/.config/dotfiles/folder-contexts. work-context.py then generates the managed
# includeIf block in ~/.gitconfig_local; content outside it is preserved.
# Called during install. Safe to re-run — prompts before overwriting.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONTEXTS="$SCRIPT_DIR/lib/folder_contexts.py"
WORK_CONTEXT="$SCRIPT_DIR/work-context.py"
OUTPUT="$HOME/.gitconfig_local"
OUTPUT_WORK="$HOME/.gitconfig_local_work"
OUTPUT_PERSONAL="$HOME/.gitconfig_local_personal"

die() { echo "Error: $*" >&2; exit 1; }

read_answer() {
    IFS= read -r -p "$1" "$2" || die "Input cancelled; no Git configuration was changed."
}

confirm() {
    local answer
    while true; do
        read_answer "$1" answer
        case "$answer" in
            y|Y) return 0 ;;
            n|N|"") return 1 ;;
            *) echo "Please enter y or n." >&2 ;;
        esac
    done
}

normalize_directory() {
    local directory="$1"
    # shellcheck disable=SC2088  # matches the literal text the user typed
    case "$directory" in
        '~') directory="$HOME" ;;
        '~/'*) directory="$HOME/${directory#\~/}" ;;
        /*) ;;
        *) echo "Error: use an absolute directory or a path starting with ~/." >&2; return 1 ;;
    esac
    while [[ "$directory" != / && "$directory" == */ ]]; do
        directory="${directory%/}"
    done
    printf '%s\n' "$directory"
}

personal_email="$(git config --global user.email)" \
    || die "Set your personal identity with git config --global user.email first."
personal_name="$(git config --global user.name)" \
    || die "Set your personal identity with git config --global user.name first."
[[ -n "$personal_email" && -n "$personal_name" ]] || die "The global Git name and email must not be empty."

for file in "$OUTPUT" "$OUTPUT_WORK" "$OUTPUT_PERSONAL"; do
    if [[ ( -e "$file" || -L "$file" ) && ! -f "$file" ]]; then
        die "$file is not a regular file."
    fi
done
python3 "$CONTEXTS" check || exit 1
work_entries="$(python3 "$CONTEXTS" work-entries)" || exit 1

echo ""
echo "Git local config setup"
echo "----------------------"
echo "The global default is $personal_name <$personal_email> (from your global Git configuration)."
echo "Use this to configure a work identity for work folders on this machine."
echo ""

if [[ -f "$OUTPUT" || -f "$OUTPUT_WORK" ]]; then
    if [[ -n "$work_entries" ]]; then
        echo "Work folders:"
        printf '  %s\n' "$work_entries"
    else
        echo "No work folders are listed."
    fi
    echo ""
    confirm "Reconfigure? [y/N] " || { echo "Skipping."; exit 0; }
    echo ""
fi

if ! confirm "Configure a work identity? [y/N] "; then
    if [[ -n "$work_entries" ]]; then
        echo "Work folders are still listed, so nothing changed."
        echo "Remove them with work-context --unset <folder>."
    else
        echo "No work identity configured; nothing changed."
    fi
    exit 0
fi

work_dir=""
exceptions=()
if [[ -n "$work_entries" ]]; then
    echo "Keeping the listed work folders; change them with work-context --set or --unset."
else
    read_answer "Work directory [~/Developer]: " work_dir
    work_dir="$(normalize_directory "${work_dir:-~/Developer}")" || exit 1
fi

read_answer "Work email: " work_email
[[ -n "$work_email" ]] || die "Work email must not be empty."
read_answer "Work name [$personal_name]: " work_name
work_name="${work_name:-$personal_name}"

if [[ -n "$work_dir" ]]; then
    echo ""
    echo "Add personal repo exceptions inside $work_dir (leave blank to finish):"
    while true; do
        read_answer "  Exception path (e.g. ~/Developer/personal-project): " exc
        [[ -z "$exc" ]] && break
        exc="$(normalize_directory "$exc")" || exit 1
        exceptions+=(personal "$exc")
    done
    entries=(work "$work_dir" "${exceptions[@]+"${exceptions[@]}"}")
    python3 "$CONTEXTS" add --check "${entries[@]}" || exit 1
fi

umask 077
temporary="$(mktemp -d "$HOME/.gitconfig-setup.XXXXXX")" || die "Could not create temporary configuration files."
trap 'rm -f "$temporary/work" "$temporary/personal"; rmdir "$temporary"' EXIT

git config --file "$temporary/work" user.name "$work_name" \
    && git config --file "$temporary/work" user.email "$work_email" \
    && git config --file "$temporary/work" dotfiles.context work \
    && git config --file "$temporary/personal" user.name "$personal_name" \
    && git config --file "$temporary/personal" user.email "$personal_email" \
    && git config --file "$temporary/personal" dotfiles.context personal \
    || die "Could not generate Git identities."

mv -f "$temporary/work" "$OUTPUT_WORK" \
    && mv -f "$temporary/personal" "$OUTPUT_PERSONAL" \
    || die "Could not save the Git identities."

if [[ -n "$work_dir" ]]; then
    python3 "$CONTEXTS" add "${entries[@]}" || die "Could not save the work folders."
fi

python3 "$WORK_CONTEXT" --apply --yes || die "Could not save the Git rules in $OUTPUT."

echo ""
echo "Updated the Git identities. Check a folder with work-context or git whoami."
