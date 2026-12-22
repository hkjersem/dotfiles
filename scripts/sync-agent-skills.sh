#!/usr/bin/env bash
#
# Sync Git-tracked skills and the global third-party skills manifest.
#
# Usage:
#   bash scripts/sync-agent-skills.sh [--dry-run] [--quiet]
#   bash scripts/sync-agent-skills.sh --update
#
# --update runs `npx skills update --project` in each work or personal
# collection that exists; `npx skills update -g` covers ~/.agents/skills.
# Skills commands run with SKILLS_NO_CONFIG=1, so the user's skills config
# cannot redirect collection commands to ~/.agents/skills or change what the
# manifests install.
#
# Repo-authored skills are linked into ~/.agents/skills. Existing paths are
# never overwritten: conflicting names are reported and left unchanged.
#
# agents/skills/skills.txt declares third-party skills:
#   source|skill-name            shared: ~/.agents/skills on every machine
#   source|skill-name(work)      work machines only, in the work collection
#                                registered in Copilot's work home
#   source|skill-name(personal)  shared on personal machines; on work machines
#                                in the personal collection, linked for Claude
#                                and Codex and registered in Copilot's clean home
# Disable and uninstall a managed skill by commenting it with:
#   # disabled: source|skill-name
# A skill is only moved or uninstalled where its lock entry has the declared
# source; copies from another source are reported and left unchanged.
#
# agents/skills/sources.txt lists optional directories (~/path) owned by other
# repositories. Each subdirectory with a SKILL.md is linked like a repo-authored
# skill; directories missing on this machine are skipped.

set -u

DOTFILES="${DOTFILES:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
AUTHORED_DIR="$DOTFILES/agents/skills"
MANIFEST="$DOTFILES/agents/skills/skills.txt"
SOURCES="$DOTFILES/agents/skills/sources.txt"
CANONICAL_DIR="$HOME/.agents/skills"
LOCK_FILE="$HOME/.agents/.skill-lock.json"
source "$DOTFILES/scripts/lib/skills-utils.sh" || exit 1
# shellcheck source=scripts/machine-profile.sh
source "$DOTFILES/scripts/machine-profile.sh" || exit 1
# shellcheck source=scripts/lib/output.sh
source "$DOTFILES/scripts/lib/output.sh" || exit 1

DRY_RUN=0
QUIET=0
UPDATE=0
CHANGES=0
CONFLICTS=0
ERRORS=0

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --quiet) QUIET=1 ;;
        --update) UPDATE=1 ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done
if [ "$DRY_RUN" -eq 1 ] && [ "$UPDATE" -eq 1 ]; then
    echo "--update cannot be combined with --dry-run" >&2
    exit 2
fi

info() {
    [ "$QUIET" -eq 1 ] || printf '  %s\n' "$1"
}

# Changes are reported even with --quiet, so updates name what they linked or removed.
report() {
    printf '  %s\n' "$1"
}

changed() {
    CHANGES=$((CHANGES + 1))
    report "linked: $1"
}

conflict() {
    CONFLICTS=$((CONFLICTS + 1))
    printf '  %s %s\n' "$ERR_WARN" "$1" >&2
}

# Warnings about content the sync leaves alone; they do not fail the run.
notice() {
    printf '  %s %s\n' "$ERR_WARN" "$1" >&2
}

error() {
    ERRORS=$((ERRORS + 1))
    printf '  %s %s\n' "$ERR_FAIL" "$1" >&2
}

sync_authored_skills() {
    local source skill_name destination

    [ -d "$AUTHORED_DIR" ] || return

    if [ "$DRY_RUN" -eq 0 ]; then
        mkdir -p "$CANONICAL_DIR" || {
            error "could not create $CANONICAL_DIR"
            return
        }
    fi

    for destination in "$CANONICAL_DIR"/*; do
        skills_dangling_authored "$destination" "$AUTHORED_DIR" || continue
        skill_name=$(basename "$destination")
        if [ "$DRY_RUN" -eq 1 ]; then
            CHANGES=$((CHANGES + 1))
            info "would unlink: $skill_name (repo-authored skill no longer present)"
        elif rm "$destination"; then
            CHANGES=$((CHANGES + 1))
            report "unlinked: $skill_name (repo-authored skill no longer present)"
        else
            error "could not remove dangling link $skill_name"
        fi
    done

    for source in "$AUTHORED_DIR"/*; do
        [ -d "$source" ] || continue
        [ -f "$source/SKILL.md" ] || {
            error "$(basename "$source") has no SKILL.md"
            continue
        }

        skill_name=$(basename "$source")
        skills_valid_name "$skill_name" || {
            error "invalid authored skill name: $skill_name"
            continue
        }
        destination="$CANONICAL_DIR/$skill_name"

        if [ -L "$destination" ] && skills_same_path "$destination" "$source"; then
            info "ok: $skill_name"
            continue
        fi

        if [ -e "$destination" ] || [ -L "$destination" ]; then
            conflict "$skill_name already exists at $destination; left unchanged"
            continue
        fi

        if [ "$DRY_RUN" -eq 1 ]; then
            changed "$skill_name -> $source (dry run)"
        elif ln -s "$source" "$destination"; then
            changed "$skill_name -> $source"
        else
            error "could not link $skill_name"
        fi
    done
}

sync_external_skills() {
    local i skill_name source destination link

    for ((i = 0; i < ${#SKILLS_EXTERNAL_PROBLEMS[@]}; i++)); do
        conflict "${SKILLS_EXTERNAL_PROBLEMS[$i]}"
    done

    if [ -d "$CANONICAL_DIR" ]; then
        for link in "$CANONICAL_DIR"/*; do
            skills_dangling_external "$link" || continue
            skill_name=$(basename "$link")
            if [ "$DRY_RUN" -eq 1 ]; then
                CHANGES=$((CHANGES + 1))
                info "would unlink: $skill_name (external skill no longer present)"
            elif rm "$link"; then
                CHANGES=$((CHANGES + 1))
                report "unlinked: $skill_name (external skill no longer present)"
            else
                error "could not remove dangling link $skill_name"
            fi
        done
    fi

    [ "${#SKILLS_EXTERNAL_NAMES[@]}" -gt 0 ] || return
    if [ "$DRY_RUN" -eq 0 ]; then
        mkdir -p "$CANONICAL_DIR" || {
            error "could not create $CANONICAL_DIR"
            return
        }
    fi

    for ((i = 0; i < ${#SKILLS_EXTERNAL_NAMES[@]}; i++)); do
        skill_name="${SKILLS_EXTERNAL_NAMES[$i]}"
        source="${SKILLS_EXTERNAL_PATHS[$i]}"
        destination="$CANONICAL_DIR/$skill_name"

        if [ -L "$destination" ] && skills_same_path "$destination" "$source"; then
            info "ok: $skill_name (external)"
            continue
        fi
        if [ -e "$destination" ] || [ -L "$destination" ]; then
            conflict "$skill_name already exists at $destination; external skill not linked"
            continue
        fi
        if [ "$DRY_RUN" -eq 1 ]; then
            changed "$skill_name -> $source (dry run)"
        elif ln -s "$source" "$destination"; then
            changed "$skill_name -> $source"
        else
            error "could not link $skill_name"
        fi
    done
}

install_skill() {
    local location="$1" source="$2" skill_name="$3" root dir lock
    dir=$(skills_location_dir "$location")
    lock=$(skills_location_lock "$location")
    if ! command -v npx >/dev/null 2>&1; then
        error "npx is required to install $skill_name"
        return 1
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        info "would install: $skill_name from $source$(skills_location_suffix "$location")"
        return 0
    fi
    # The manifest loop reads from stdin, so child commands must not inherit it
    # and consume entries that have not been processed yet.
    if [ "$location" = global ]; then
        SKILLS_NO_CONFIG=1 npx -y skills add "$source" --skill "$skill_name" -g -y </dev/null
    else
        root=$(skills_location_root "$location")
        mkdir -p "$root" \
            && (cd "$root" && SKILLS_NO_CONFIG=1 npx -y skills add "$source" --skill "$skill_name" \
                --project --agent github-copilot -y </dev/null)
    fi || {
        error "could not install $skill_name from $source$(skills_location_suffix "$location")"
        return 1
    }
    if [[ -f "$dir/$skill_name/SKILL.md" && -f "$lock" ]] \
        && skills_valid_lockfile "$lock" \
        && [[ "$(skills_location_source "$location" "$skill_name")" == "$source" ]]; then
        CHANGES=$((CHANGES + 1))
        report "installed: $skill_name ($source)$(skills_location_suffix "$location")"
    else
        error "$skill_name installation could not be verified$(skills_location_suffix "$location")"
        return 1
    fi
}

uninstall_skill() {
    local location="$1" source="$2" skill_name="$3" dir
    dir=$(skills_location_dir "$location")
    if [ "$location" = global ] && [ -L "$dir/$skill_name" ]; then
        conflict "$skill_name is a canonical symlink; left unchanged"
        return 1
    fi
    if ! command -v npx >/dev/null 2>&1; then
        error "npx is required to uninstall $skill_name"
        return 1
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        info "would uninstall: $skill_name from $source$(skills_location_suffix "$location")"
        return 0
    fi
    if [ "$location" = global ]; then
        SKILLS_NO_CONFIG=1 npx -y skills remove "$skill_name" -g -y </dev/null
    else
        (cd "$(skills_location_root "$location")" && SKILLS_NO_CONFIG=1 npx -y skills remove "$skill_name" -y </dev/null)
    fi || {
        error "could not uninstall $skill_name from $source$(skills_location_suffix "$location")"
        return 1
    }
    if skills_location_has "$location" "$skill_name"; then
        error "$skill_name still exists after uninstall$(skills_location_suffix "$location")"
        return 1
    fi
    CHANGES=$((CHANGES + 1))
    report "uninstalled: $skill_name ($source)$(skills_location_suffix "$location")"
}

sync_third_party_skills() {
    local line source skill_name wanted i blocker scoped_skipped=0

    [ -f "$MANIFEST" ] || return

    while IFS= read -r line || [ -n "$line" ]; do
        # skills_check_manifest has already rejected invalid entries.
        skills_parse_entry "$line" || continue
        source="$SKILLS_ENTRY_SOURCE"
        skill_name="$SKILLS_ENTRY_NAME"

        if [ "$SKILLS_ENTRY_SCOPE" != shared ] && [ -z "$PROFILE" ]; then
            scoped_skipped=$((scoped_skipped + 1))
            continue
        fi
        if [ "$SKILLS_ENTRY_DISABLED" -eq 1 ]; then
            wanted=none
        else
            wanted=$(skills_placement "$SKILLS_ENTRY_SCOPE" "$PROFILE")
        fi

        skills_plan_entry "$skill_name" "$source" "$wanted"
        # Checked before installing, so a blocked move never leaves two copies.
        for ((i = 0; i < ${#SKILLS_PLAN_STALE[@]}; i++)); do
            [ "${SKILLS_PLAN_STALE[$i]}" = global ] || continue
            if blocker=$(skills_global_removal_blocker "$skill_name"); then
                SKILLS_PLAN_CONFLICT="$blocker would be deleted by uninstalling $skill_name from $CANONICAL_DIR"
            fi
        done
        if [ -n "$SKILLS_PLAN_CONFLICT" ]; then
            conflict "$SKILLS_PLAN_CONFLICT; left unchanged"
            continue
        fi

        if [ "$wanted" != none ]; then
            if [ "$SKILLS_PLAN_HAVE" -eq 0 ]; then
                install_skill "$wanted" "$source" "$skill_name" || continue
            elif [[ -f "$(skills_location_dir "$wanted")/$skill_name/SKILL.md" ]]; then
                info "ok: $skill_name ($source)$(skills_location_suffix "$wanted")"
            else
                error "$skill_name has no readable SKILL.md; left unchanged"
                continue
            fi
        elif [ "${#SKILLS_PLAN_STALE[@]}" -eq 0 ]; then
            if [ "$SKILLS_ENTRY_DISABLED" -eq 1 ]; then
                info "disabled: $skill_name"
            else
                info "skipped: $skill_name (work skill on a personal machine)"
            fi
        fi

        for ((i = 0; i < ${#SKILLS_PLAN_STALE[@]}; i++)); do
            uninstall_skill "${SKILLS_PLAN_STALE[$i]}" "$source" "$skill_name"
        done
    done < "$MANIFEST"

    if [ "$scoped_skipped" -gt 0 ]; then
        notice "$scoped_skipped work or personal skill(s) skipped: no machine profile (run dotfiles-profile personal or dotfiles-profile work)"
    fi
}

# On work machines, Claude and Codex count as personal tools: they see the
# personal collection through links, never the work collection. Links into the
# personal collection that are no longer wanted are removed on any profile.
sync_personal_links() {
    local personal_dir link_dir link skill skill_name

    personal_dir=$(skills_location_dir personal)
    while IFS= read -r link_dir; do
        [ -d "$(dirname "$link_dir")" ] || continue
        if [ -d "$link_dir" ]; then
            for link in "$link_dir"/*; do
                [ -L "$link" ] || continue
                [[ "$(readlink "$link")" == "$personal_dir/"* ]] || continue
                skills_personal_link_wanted "$MANIFEST" "$(basename "$link")" "$PROFILE" && continue
                if [ "$DRY_RUN" -eq 1 ]; then
                    info "would unlink: $link"
                elif rm "$link"; then
                    CHANGES=$((CHANGES + 1))
                    report "unlinked: $link"
                else
                    error "could not remove $link"
                fi
            done
        fi

        [ "$PROFILE" = work ] && [ -d "$personal_dir" ] || continue
        # A folder that resolves to the global store would put the link there,
        # where Copilot reads it too.
        if skills_same_path "$link_dir" "$CANONICAL_DIR"; then
            conflict "$link_dir resolves to $CANONICAL_DIR; personal skills not linked there"
            continue
        fi
        for skill in "$personal_dir"/*; do
            skill_name=$(basename "$skill")
            skills_personal_link_wanted "$MANIFEST" "$skill_name" "$PROFILE" || continue
            link="$link_dir/$skill_name"
            if [ -L "$link" ] && skills_same_path "$link" "$skill"; then
                continue
            fi
            # A link left from when the skill was installed globally.
            if [ -L "$link" ] && [ ! -e "$link" ] && skills_managed_link "$link" "$CANONICAL_DIR"; then
                if [ "$DRY_RUN" -eq 0 ] && ! rm "$link"; then
                    error "could not replace $link"
                    continue
                fi
            elif [ -e "$link" ] || [ -L "$link" ]; then
                conflict "$link already exists; personal skill $skill_name not linked"
                continue
            fi
            if [ "$DRY_RUN" -eq 1 ]; then
                changed "$link -> $skill (dry run)"
            elif mkdir -p "$link_dir" && ln -s "$skill" "$link"; then
                changed "$link -> $skill"
            else
                error "could not link $link"
            fi
        done
    done < <(skills_personal_link_dirs)
}

register_work_collection() {
    local dir want=0
    dir=$(skills_location_dir work)
    if [ "$PROFILE" = work ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
        want=1
    fi
    if skills_work_registered; then
        [ "$want" -eq 0 ] || return 0
        if [ "$DRY_RUN" -eq 1 ]; then
            info "would unregister the work collection from Copilot"
            return 0
        fi
        command -v copilot >/dev/null 2>&1 || { error "copilot is required to unregister $dir"; return 1; }
        # Always pass the full directory: given a skill name, copilot deletes that skill.
        if COPILOT_HOME="$HOME/.copilot" copilot skill remove "$dir" >/dev/null </dev/null; then
            CHANGES=$((CHANGES + 1))
            report "unregistered: work collection from Copilot"
        else
            error "could not unregister $dir from Copilot"
            return 1
        fi
    elif [ "$want" -eq 1 ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            info "would register the work collection with Copilot"
            return 0
        fi
        command -v copilot >/dev/null 2>&1 || { error "copilot is required to register $dir"; return 1; }
        if COPILOT_HOME="$HOME/.copilot" copilot skill add "$dir" >/dev/null </dev/null \
            && skills_work_registered; then
            CHANGES=$((CHANGES + 1))
            report "registered: work collection with Copilot"
        else
            error "could not register $dir with Copilot"
            return 1
        fi
    fi
}

# Reports undeclared skills and removes a collection once nothing is left in it:
# only its empty skills folder and a lock file without skills.
finish_collection() {
    local location="$1" root dir lock skill_name
    root=$(skills_location_root "$location")
    dir=$(skills_location_dir "$location")
    lock=$(skills_location_lock "$location")
    [ -d "$root" ] || return 0

    while IFS= read -r skill_name; do
        [ -n "$skill_name" ] || continue
        notice "$skill_name in the $location collection is not in the manifest; left at $dir/$skill_name"
    done < <(skills_collection_undeclared "$MANIFEST" "$location")

    [ "$DRY_RUN" -eq 0 ] || return 0
    [ -z "$(ls -A "$dir" 2>/dev/null)" ] || return 0
    if [ -f "$lock" ] && [ "$(jq '.skills | length' "$lock" 2>/dev/null)" != 0 ]; then
        return 0
    fi
    rmdir "$dir" 2>/dev/null
    rmdir "$root/.agents" 2>/dev/null
    rm -f "$lock"
    if rmdir "$root" 2>/dev/null; then
        CHANGES=$((CHANGES + 1))
        report "removed: empty $location collection"
    fi
}

if [[ -f "$MANIFEST" || -f "$LOCK_FILE" ]]; then
    command -v jq >/dev/null 2>&1 || { error "jq is required for skill source verification"; exit 1; }
fi
if [ "$UPDATE" -eq 1 ]; then
    status=0
    for location in work personal; do
        root=$(skills_location_root "$location")
        [ -f "$root/skills-lock.json" ] || continue
        (cd "$root" && SKILLS_NO_CONFIG=1 npx -y skills update --project -y </dev/null) || {
            printf '  %s could not update the %s collection\n' "$ERR_FAIL" "$location" >&2
            status=1
        }
    done
    exit "$status"
fi

for location in "${SKILLS_LOCATIONS[@]}"; do
    lock=$(skills_location_lock "$location")
    if [[ -f "$lock" ]] && ! skills_valid_lockfile "$lock"; then
        error "invalid skill lockfile $lock; nothing changed"
        exit 1
    fi
done
# Work and personal skills are placed by the machine profile; without one they
# are left alone. load_machine_profile reports an unreadable or invalid profile.
PROFILE=""
if load_machine_profile; then
    PROFILE="$DOTFILES_PROFILE"
fi
skills_check_manifest "$MANIFEST" "$AUTHORED_DIR" || exit 1
skills_read_sources "$SOURCES" || { error "invalid $SOURCES; nothing changed"; exit 1; }
skills_collect_external "$AUTHORED_DIR" "$MANIFEST"

sync_authored_skills
sync_third_party_skills
sync_external_skills
if [ -n "$PROFILE" ]; then
    sync_personal_links
    register_work_collection
    finish_collection work
    finish_collection personal
fi

if [ "$QUIET" -eq 1 ]; then
    if [ "$ERRORS" -gt 0 ] || [ "$CONFLICTS" -gt 0 ]; then
        printf '  Agent skills: %d change(s), %d conflict(s), %d error(s)\n' \
            "$CHANGES" "$CONFLICTS" "$ERRORS"
    elif [ "$CHANGES" -gt 0 ]; then
        printf '  Agent skills: %d change(s)\n' "$CHANGES"
    fi
else
    printf '  Agent skills: %d change(s), %d conflict(s), %d error(s)\n' \
        "$CHANGES" "$CONFLICTS" "$ERRORS"
fi

[ "$ERRORS" -eq 0 ] && [ "$CONFLICTS" -eq 0 ]
