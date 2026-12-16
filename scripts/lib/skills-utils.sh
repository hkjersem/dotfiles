#!/usr/bin/env bash

skills_valid_name() {
    [[ "$1" =~ ^[a-z0-9][a-z0-9._-]*$ ]]
}

skills_valid_source() {
    [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$ ]]
}

skills_trim() {
    local value="$1"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    printf '%s' "$value"
}

# Usage: skills_parse_entry LINE
# Parses one manifest line: source|name, optionally followed by (work) or
# (personal), optionally prefixed with "# disabled:". Sets SKILLS_ENTRY_SOURCE,
# SKILLS_ENTRY_NAME, SKILLS_ENTRY_SCOPE (shared, work or personal) and
# SKILLS_ENTRY_DISABLED. Returns 0 for an entry, 1 for a blank line or other
# comment, 2 for an invalid entry.
skills_parse_entry() {
    local line rest re='^(.*[^[:space:]])[[:space:]]*\((work|personal)\)$'
    line=$(skills_trim "$1")
    SKILLS_ENTRY_SOURCE=""
    SKILLS_ENTRY_NAME=""
    SKILLS_ENTRY_SCOPE=shared
    SKILLS_ENTRY_DISABLED=0
    [[ -z "$line" ]] && return 1
    if [[ "$line" == "# disabled:"* ]]; then
        # shellcheck disable=SC2034 # read by the calling script
        SKILLS_ENTRY_DISABLED=1
        line=$(skills_trim "${line#\# disabled:}")
    elif [[ "$line" == \#* ]]; then
        return 1
    fi
    [[ "$line" == *"|"* ]] || return 2
    SKILLS_ENTRY_SOURCE=$(skills_trim "${line%%|*}")
    rest=$(skills_trim "${line#*|}")
    if [[ "$rest" =~ $re ]]; then
        rest="${BASH_REMATCH[1]}"
        # shellcheck disable=SC2034 # read by the calling script
        SKILLS_ENTRY_SCOPE="${BASH_REMATCH[2]}"
    fi
    SKILLS_ENTRY_NAME="$rest"
    skills_valid_source "$SKILLS_ENTRY_SOURCE" && skills_valid_name "$SKILLS_ENTRY_NAME" || return 2
}

skills_check_manifest() {
    local manifest="$1" authored="$2" line name status i
    local -a seen=()
    [[ -f "$manifest" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        skills_parse_entry "$line" && status=0 || status=$?
        [[ "$status" -eq 1 ]] && continue
        name="$SKILLS_ENTRY_NAME"
        if [[ "$status" -ne 0 ]]; then
            echo "Invalid skill manifest entry: $(skills_trim "$line")" >&2
            return 1
        fi
        if [[ -d "$authored/$name" ]]; then
            echo "Manifest conflicts with repo-authored skill: $name" >&2
            return 1
        fi
        for ((i = 0; i < ${#seen[@]}; i++)); do
            if [[ "${seen[$i]}" == "$name" ]]; then
                echo "Duplicate skill manifest name: $name" >&2
                return 1
            fi
        done
        seen+=("$name")
    done < "$manifest"
}

skills_same_path() {
    local first second
    first=$(realpath "$1" 2>/dev/null) || return 1
    second=$(realpath "$2" 2>/dev/null) || return 1
    [[ "$first" == "$second" ]]
}

skills_valid_lockfile() {
    jq -e '
        (.skills | type) == "object"
        and all(.skills | keys[]; test("^[a-z0-9][a-z0-9._-]*$"))
        and all(.skills[]; (.source | type) == "string")
    ' "$1" >/dev/null
}

skills_managed_link() {
    [[ -L "$1" ]] || return 1
    python3 -B - "$1" "$2" <<'PY'
import os
import re
import sys

link, canonical = sys.argv[1:]
target = os.path.abspath(os.path.join(os.path.dirname(link), os.readlink(link)))
managed = (os.path.dirname(target) == os.path.abspath(canonical)
           and re.fullmatch(r"[a-z0-9][a-z0-9._-]*", os.path.basename(target)))
sys.exit(0 if managed else 1)
PY
}

# Usage: skills_stale_plan CANDIDATE CANONICAL [SUBTREE...]
# SUBTREEs are skill directories relative to CANDIDATE (default: skills). The
# candidate is stale when everything in it is inside a subtree or is a real
# directory on the way to one, and the subtrees hold only managed links and
# empty directories. Returns 0 stale, 1 not stale, 2 inspection failed.
skills_stale_plan() {
    local candidate="$1" canonical="$2" scan path rel tree in_tree found=0 safe=0
    local -a trees
    shift 2
    if [[ $# -gt 0 ]]; then trees=("$@"); else trees=(skills); fi
    SKILLS_STALE_PATHS=()
    [[ -d "$candidate" && ! -L "$candidate" ]] || return 1
    for tree in "${trees[@]}"; do
        [[ -d "$candidate/$tree" || -L "$candidate/$tree" ]] && found=1
    done
    [[ "$found" -eq 1 ]] || return 1
    scan=$(mktemp) || return 2
    if ! find "$candidate" -depth -mindepth 1 -print0 > "$scan"; then
        rm -f "$scan"
        return 2
    fi
    while IFS= read -r -d '' path; do
        rel="${path#"$candidate"/}"
        in_tree=0
        for tree in "${trees[@]}"; do
            if [[ "$rel" == "$tree" || "$rel" == "$tree/"* ]]; then
                in_tree=1
            elif [[ "$in_tree" -eq 0 && "$tree" == "$rel/"* ]]; then
                in_tree=2
            fi
        done
        if [[ "$in_tree" -eq 0 ]]; then
            safe=1
        elif [[ "$in_tree" -eq 2 ]]; then
            [[ -d "$path" && ! -L "$path" ]] || safe=1
        elif [[ -L "$path" ]]; then
            if [[ "$path" == "$candidate/skills" ]] && skills_same_path "$path" "$canonical"; then
                :
            elif ! skills_managed_link "$path" "$canonical"; then
                safe=1
            fi
        elif [[ ! -d "$path" ]]; then
            safe=1
        fi
        SKILLS_STALE_PATHS+=("$path")
    done < "$scan"
    rm -f "$scan"
    return "$safe"
}

skills_clean_stale() {
    local candidate="$1" canonical="$2" path i
    for ((i = 0; i < ${#SKILLS_STALE_PATHS[@]}; i++)); do
        path="${SKILLS_STALE_PATHS[$i]}"
        if [[ -L "$path" ]]; then
            if [[ "$path" == "$candidate/skills" ]] && skills_same_path "$path" "$canonical"; then
                :
            else
                skills_managed_link "$path" "$canonical" || return 1
            fi
            rm "$path" || return 1
        elif [[ -d "$path" ]]; then
            rmdir "$path" || return 1
        else
            echo "Cleanup path changed; left unchanged: $path" >&2
            return 1
        fi
    done
    rmdir "$candidate"
}

# External skill sources: each non-comment line is a directory written as
# ~/path. Sets SKILLS_SOURCE_LABELS (as written) and SKILLS_SOURCE_DIRS
# (expanded), including directories that do not exist on this machine.
skills_read_sources() {
    local file="$1" line rest re='^~/[A-Za-z0-9._/-]+$'
    SKILLS_SOURCE_LABELS=()
    SKILLS_SOURCE_DIRS=()
    [[ -f "$file" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        line=$(skills_trim "$line")
        [[ -z "$line" || "$line" == \#* ]] && continue
        rest="${line#\~/}"
        rest="${rest%/}"
        if ! [[ "$line" =~ $re ]] || [[ -z "$rest" || "/$rest/" == *"/../"* || "/$rest/" == *"/./"* || "/$rest/" == *"//"* ]]; then
            echo "Invalid skill source (use ~/path): $line" >&2
            return 1
        fi
        SKILLS_SOURCE_LABELS+=("$line")
        SKILLS_SOURCE_DIRS+=("$HOME/$rest")
    done < "$file"
}

skills_manifest_has() {
    local manifest="$1" name="$2" line
    [[ -f "$manifest" ]] || return 1
    while IFS= read -r line || [[ -n "$line" ]]; do
        skills_parse_entry "$line" || continue
        [[ "$SKILLS_ENTRY_NAME" == "$name" ]] && return 0
    done < "$manifest"
    return 1
}

# ── Skill locations ───────────────────────────────────────────────────────────
# Manifest skills live in one of three locations: "global" (~/.agents/skills,
# read by every agent) or the machine-local "work" and "personal" collections.
# Each collection is a project-local `npx skills` install with its own
# skills-lock.json. All three lock files record .skills[name].source.

SKILLS_COLLECTIONS_DIR="$HOME/.local/share/dotfiles"
SKILLS_LOCATIONS=(global work personal)

skills_location_root() {
    case "$1" in
        work) printf '%s' "$SKILLS_COLLECTIONS_DIR/work-skills" ;;
        personal) printf '%s' "$SKILLS_COLLECTIONS_DIR/personal-skills" ;;
    esac
}

skills_location_dir() {
    case "$1" in
        global) printf '%s' "$HOME/.agents/skills" ;;
        *) printf '%s/.agents/skills' "$(skills_location_root "$1")" ;;
    esac
}

skills_location_lock() {
    case "$1" in
        global) printf '%s' "$HOME/.agents/.skill-lock.json" ;;
        *) printf '%s/skills-lock.json' "$(skills_location_root "$1")" ;;
    esac
}

skills_location_label() {
    case "$1" in
        global) printf '%s' "$HOME/.agents/skills" ;;
        *) printf 'the %s collection' "$1" ;;
    esac
}

# Appends " in the work collection" to messages; nothing for the global store.
skills_location_suffix() {
    [[ "$1" == global ]] || printf ' in %s' "$(skills_location_label "$1")"
}

skills_location_has() {
    [[ -e "$(skills_location_dir "$1")/$2" || -L "$(skills_location_dir "$1")/$2" ]]
}

# Prints the locked source of skill $2 in location $1, or nothing.
skills_location_source() {
    local lock
    lock=$(skills_location_lock "$1")
    [[ -f "$lock" ]] || return 0
    jq -r --arg skill "$2" '.skills[$skill].source // empty' "$lock" 2>/dev/null
}

# Usage: skills_placement SCOPE PROFILE
# Prints where a manifest scope belongs on this machine profile: global, work,
# personal, or none (a work skill on a personal machine). Personal skills only
# need their own collection on work machines; elsewhere they are shared.
skills_placement() {
    case "$1:$2" in
        shared:*) printf 'global' ;;
        work:work) printf 'work' ;;
        work:*) printf 'none' ;;
        personal:work) printf 'personal' ;;
        personal:*) printf 'global' ;;
    esac
}

# Agents that read skills from these folders but not from the personal
# collection: personal skills on work machines are linked into them. Each is
# used only when its parent folder exists, i.e. the agent is installed.
skills_personal_link_dirs() {
    printf '%s\n' "$HOME/.claude/skills" "$HOME/.codex/skills"
}

# Agent skills folders that `npx skills remove -g` also clears: it deletes a
# same-name entry there even when it is a real folder or a foreign link.
skills_agent_skill_dirs() {
    printf '%s\n' "$HOME/.claude/skills" "$HOME/.codex/skills" "$HOME/.copilot/skills" \
        "$HOME/.gemini/skills" "$HOME/.config/agents/skills"
}

# Prints the first agent-folder entry a global removal of NAME would delete
# that is not the global copy itself or a link to it. Links into the personal
# collection are also allowed: the sync recreates them afterwards.
skills_global_removal_blocker() {
    local name="$1" canonical personal dir entry
    canonical="$(skills_location_dir global)/$name"
    personal="$(skills_location_dir personal)/"
    while IFS= read -r dir; do
        entry="$dir/$name"
        [[ -e "$entry" || -L "$entry" ]] || continue
        skills_same_path "$entry" "$canonical" && continue
        [[ -L "$entry" && "$(readlink "$entry")" == "$personal"* ]] && continue
        printf '%s\n' "$entry"
        return 0
    done < <(skills_agent_skill_dirs)
    return 1
}

# A personal-collection skill is linked into Claude and Codex only on work
# machines, and only while the manifest enables it as (personal) with the
# source its collection copy was installed from.
skills_personal_link_wanted() {
    local manifest="$1" name="$2" profile="$3"
    [[ "$profile" == work ]] || return 1
    [[ -f "$(skills_location_dir personal)/$name/SKILL.md" ]] || return 1
    skills_manifest_has "$manifest" "$name" || return 1
    [[ "$SKILLS_ENTRY_DISABLED" -eq 0 && "$SKILLS_ENTRY_SCOPE" == personal ]] || return 1
    [[ "$(skills_location_source personal "$name")" == "$SKILLS_ENTRY_SOURCE" ]]
}

# Usage: skills_plan_entry NAME SOURCE WANTED
# Inspects every location for one enabled or disabled manifest skill. WANTED is
# its placement, or none. Sets SKILLS_PLAN_HAVE (1 when WANTED already holds the
# skill from SOURCE), SKILLS_PLAN_STALE (other locations holding it from SOURCE)
# and SKILLS_PLAN_CONFLICT (a description of the first copy from another or
# unknown source, which blocks every change for this skill).
skills_plan_entry() {
    local name="$1" source="$2" wanted="$3" location installed
    SKILLS_PLAN_HAVE=0
    SKILLS_PLAN_STALE=()
    SKILLS_PLAN_CONFLICT=""
    for location in "${SKILLS_LOCATIONS[@]}"; do
        skills_location_has "$location" "$name" || continue
        installed=$(skills_location_source "$location" "$name")
        if [[ "$installed" != "$source" ]]; then
            # shellcheck disable=SC2034 # read by the calling script
            SKILLS_PLAN_CONFLICT="$name exists in $(skills_location_label "$location") from ${installed:-an unknown source}; manifest expects $source"
            return
        fi
        if [[ "$location" == "$wanted" ]]; then
            # shellcheck disable=SC2034 # read by the calling script
            SKILLS_PLAN_HAVE=1
        else
            SKILLS_PLAN_STALE+=("$location")
        fi
    done
}

# Prints the names of skills in a collection that the manifest does not
# declare. They were not installed by the sync, so they are only reported.
skills_collection_undeclared() {
    local manifest="$1" dir skill
    dir=$(skills_location_dir "$2")
    [[ -d "$dir" ]] || return 0
    for skill in "$dir"/*; do
        [[ -e "$skill" || -L "$skill" ]] || continue
        skills_manifest_has "$manifest" "$(basename "$skill")" || basename "$skill"
    done
}

# True when Copilot's default home registers the work collection.
skills_work_registered() {
    local settings="$HOME/.copilot/settings.json"
    [[ -f "$settings" ]] || return 1
    jq -e --arg dir "$(skills_location_dir work)" \
        '(.skillDirectories // []) | index($dir) != null' "$settings" >/dev/null 2>&1
}

# Collects skills from existing source directories after skills_read_sources.
# Sets SKILLS_EXTERNAL_NAMES/PATHS for linkable skills and
# SKILLS_EXTERNAL_PROBLEMS for skipped ones (invalid, duplicate or conflicting).
skills_collect_external() {
    local authored="$1" manifest="$2" dir skill name i j duplicate
    SKILLS_EXTERNAL_NAMES=()
    SKILLS_EXTERNAL_PATHS=()
    SKILLS_EXTERNAL_PROBLEMS=()
    for ((i = 0; i < ${#SKILLS_SOURCE_DIRS[@]}; i++)); do
        dir="${SKILLS_SOURCE_DIRS[$i]}"
        [[ -d "$dir" ]] || continue
        for skill in "$dir"/*; do
            [[ -d "$skill" && -f "$skill/SKILL.md" ]] || continue
            name=$(basename "$skill")
            if ! skills_valid_name "$name"; then
                SKILLS_EXTERNAL_PROBLEMS+=("invalid external skill name: $skill")
                continue
            fi
            if [[ -d "$authored/$name" ]]; then
                SKILLS_EXTERNAL_PROBLEMS+=("$name from ${SKILLS_SOURCE_LABELS[$i]} conflicts with a repo-authored skill; not linked")
                continue
            fi
            if skills_manifest_has "$manifest" "$name"; then
                SKILLS_EXTERNAL_PROBLEMS+=("$name from ${SKILLS_SOURCE_LABELS[$i]} conflicts with a manifest skill; not linked")
                continue
            fi
            duplicate=0
            for ((j = 0; j < ${#SKILLS_EXTERNAL_NAMES[@]}; j++)); do
                [[ "${SKILLS_EXTERNAL_NAMES[$j]}" == "$name" ]] && duplicate=1
            done
            if [[ "$duplicate" -eq 1 ]]; then
                SKILLS_EXTERNAL_PROBLEMS+=("$name is provided by more than one skill source; only the first is linked")
                continue
            fi
            SKILLS_EXTERNAL_NAMES+=("$name")
            SKILLS_EXTERNAL_PATHS+=("$skill")
        done
    done
}

# True for a canonical symlink into a declared source directory whose target
# no longer exists or no longer contains a SKILL.md.
skills_dangling_external() {
    local link="$1" target i
    [[ -L "$link" && ! -f "$link/SKILL.md" ]] || return 1
    target=$(readlink "$link") || return 1
    for ((i = 0; i < ${#SKILLS_SOURCE_DIRS[@]}; i++)); do
        [[ "$target" == "${SKILLS_SOURCE_DIRS[$i]}/"* ]] && return 0
    done
    return 1
}

# Usage: skills_dangling_authored LINK AUTHORED_DIR
# True for a link to a repo-authored skill that has since been removed or renamed.
skills_dangling_authored() {
    local link="$1" target
    [[ -L "$link" && ! -e "$link" ]] || return 1
    target=$(readlink "$link") || return 1
    [[ "$(dirname "$target")" == "$2" ]]
}

skills_is_external_link() {
    local link="$1" i
    [[ -L "$link" ]] || return 1
    for ((i = 0; i < ${#SKILLS_EXTERNAL_PATHS[@]}; i++)); do
        skills_same_path "$link" "${SKILLS_EXTERNAL_PATHS[$i]}" && return 0
    done
    return 1
}
