#!/usr/bin/env bash
#
# Audit check for npx skills (github.com/vercel-labs/skills).
# Verifies that every skill in SKILLS_DIR is correctly symlinked into each
# preferred agent provider's skills directory.
#
# Designed to be sourced by scripts/audit.sh (shares its output helpers and
# ISSUES/WARNINGS counters) or run standalone as a one-off check.
#
# Only runs when SKILLS_DIR exists — i.e. npx skills has been used globally.
#
# Usage (standalone):
#   bash scripts/audit-skills.sh [options]
#
# With no options, runs a read-only audit: checks lockfile consistency and
# symlink state, reports issues and warnings, but makes no changes.
#
# Options:
#   --fix-symlinks   Create or repair missing/wrong symlinks in each provider's
#                    skills directory, pointing back to SKILLS_DIR. Also removes
#                    dangling symlinks left behind by uninstalled skills and
#                    managed links in legacy provider directories.
#   --fix-lockfile   Remove ghost entries from the lockfile (.skill-lock.json)
#                    for skills whose folder no longer exists on disk.
#   --clean-stale    Remove listed agent directories only when their skills
#                    subtrees contain verified managed links and empty dirs.
#   --quiet          Suppress per-check output; print repairs made and a one-line summary.

# ── CONFIGURATION ─────────────────────────────────────────────────────────────

# Runtime canonical location — contains installed third-party skills and
# symlinks to skills authored in this dotfiles repository or in the external
# source directories listed in agents/skills/sources.txt.
SKILLS_DIR="$HOME/.agents/skills"
LOCK_FILE="$(dirname "$SKILLS_DIR")/.skill-lock.json"

# Preferred agent providers to check. Format: "agent-id:absolute-path-to-skills-dir"
# A provider is only checked when its PARENT directory exists on disk (i.e. the
# agent is installed). To skip a provider entirely, comment it out or remove it.
PREFERRED_PROVIDERS=(
    "claude-code:$HOME/.claude/skills"
)

# Former provider directories for agents that now read SKILLS_DIR directly
# (Codex, Copilot CLI) or that no agent in use reads (Gemini CLI, universal).
# Managed links left there would show each skill twice; --fix-symlinks removes
# them. Real content and foreign links are preserved.
LEGACY_PROVIDERS=(
    "codex:$HOME/.codex/skills"
    "github-copilot:$HOME/.copilot/skills"
    "gemini-cli:$HOME/.gemini/skills"
    "universal:$HOME/.config/agents/skills"
)

# Agent home directories to flag when they contain ONLY a skills/ subdirectory.
# If a listed directory exists and has nothing besides skills/, the audit warns
# that the agent may not be installed and the directory is safe to delete.
# An entry may name other skill subdirectories after a colon, space-separated;
# they replace the default skills/.
AUTO_DELETE_CANDIDATES=(
    "$HOME/.gemini:skills antigravity/skills antigravity/global_skills"
    "$HOME/.codebuddy"
    "$HOME/.commandcode"
    "$HOME/.continue"
    "$HOME/.cline"
    "$HOME/.cursor"
    "$HOME/.factory"
    "$HOME/.junie"
    "$HOME/.kilocode"
    "$HOME/.kiro"
    "$HOME/.kode"
    "$HOME/.mcpjam"
    "$HOME/.neovate"
    "$HOME/.openhands"
    "$HOME/.pi"
    "$HOME/.pochi"
    "$HOME/.qoder"
    "$HOME/.qwen"
    "$HOME/.roo"
    "$HOME/.trae"
    "$HOME/.zencoder"
    "$HOME/.codeium"
    "$HOME/.config/agents"
    "$HOME/.config/crush"
    "$HOME/.config/goose"
    "$HOME/.config/opencode"
)

# ── STANDALONE VS SOURCED ─────────────────────────────────────────────────────
# When sourced by audit.sh the parent script's helpers and ISSUES/WARNINGS
# counters are already defined. When run directly we set up our own.

# --fix-symlinks is only meaningful when run standalone; sourced runs are always read-only.
FIX_MODE=0
FIX_LOCKFILE_MODE=0
CLEAN_STALE_MODE=0
QUIET_MODE=0
if ! (return 0 2>/dev/null); then
    # Running standalone
    for _arg in "$@"; do
        case "$_arg" in
            --fix-symlinks) FIX_MODE=1 ;;
            --fix-lockfile) FIX_LOCKFILE_MODE=1 ;;
            --clean-stale) CLEAN_STALE_MODE=1 ;;
            --quiet) QUIET_MODE=1 ;;
            *) echo "Unknown option: $_arg" >&2; exit 2 ;;
        esac
    done
    unset _arg

    # shellcheck source=scripts/lib/output.sh
    source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/output.sh" || exit 1

    ISSUES=0
    WARNINGS=0
    CHANGES=0

    SECTION_OUTPUT=()
    SECTION_ISSUES=0
    SECTION_WARNINGS=0
    CURRENT_SECTION=""

    section_start() {
        CURRENT_SECTION="$1"
        SECTION_OUTPUT=()
        SECTION_ISSUES=0
        SECTION_WARNINGS=0
    }

    section_end() {
        [ "$QUIET_MODE" -eq 1 ] && return
        out_section "$CURRENT_SECTION"
        if [[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 && ${#SECTION_OUTPUT[@]} -gt 0 ]]; then
            echo "  $OUT_OK All checks passed"
        else
            printf '%s\n' "${SECTION_OUTPUT[@]}"
        fi
    }

    ok()   { SECTION_OUTPUT+=("  $OUT_OK $1"); }
    warn() { SECTION_OUTPUT+=("  $OUT_WARN $1"); ((WARNINGS++)); ((SECTION_WARNINGS++)); }
    fail() { SECTION_OUTPUT+=("  $OUT_FAIL $1"); ((ISSUES++)); ((SECTION_ISSUES++)); }
    fixed() {
        ok "$1"
        CHANGES=$((CHANGES + 1))
        [ "$QUIET_MODE" -eq 1 ] && echo "  $OUT_OK $1"
        return 0
    }

    _SKILLS_STANDALONE=1
else
    _SKILLS_STANDALONE=0
fi

# ── LOAD IGNORE LIST ───────────────────────────────────────────────────────────

SKILLS_IGNORE=()
DOTFILES="${DOTFILES:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
source "$DOTFILES/scripts/lib/skills-utils.sh" || { return 1 2>/dev/null || exit 1; }
REPO_SKILLS_DIR="$DOTFILES/agents/skills"
SKILLS_MANIFEST="$REPO_SKILLS_DIR/skills.txt"
SKILLS_SOURCES="$REPO_SKILLS_DIR/sources.txt"
SKILLS_IGNORE_FILE="$HOME/.config/dotfiles/audit-ignore"
if [ -f "$SKILLS_IGNORE_FILE" ]; then
    while IFS= read -r line; do
        [[ -z "$line" || "$line" == \#* ]] && continue
        [[ "$line" == skills:* ]] && SKILLS_IGNORE+=("${line#skills:}")
    done < "$SKILLS_IGNORE_FILE"
fi

# Work and personal skills are placed by the machine profile, read from its
# file rather than trusting an exported DOTFILES_PROFILE.
SKILLS_PROFILE=""
# shellcheck source=scripts/machine-profile.sh
if source "$DOTFILES/scripts/machine-profile.sh" && load_machine_profile 2>/dev/null; then
    SKILLS_PROFILE="$DOTFILES_PROFILE"
fi

is_skills_ignored() {
    local name="$1"
    [[ ${#SKILLS_IGNORE[@]} -gt 0 ]] || return 1
    printf '%s\n' "${SKILLS_IGNORE[@]}" | grep -qFx "$name"
}

if ! skills_check_manifest "$SKILLS_MANIFEST" "$REPO_SKILLS_DIR"; then
    section_start "Skills — Manifest"
    fail "invalid or conflicting manifest; no repairs performed"
    section_end
    [[ "$_SKILLS_STANDALONE" -eq 1 ]] && exit 1 || return 1
fi

if ! skills_read_sources "$SKILLS_SOURCES"; then
    section_start "Skills — External"
    fail "invalid sources.txt; no repairs performed"
    section_end
    [[ "$_SKILLS_STANDALONE" -eq 1 ]] && exit 1 || return 1
fi
skills_collect_external "$REPO_SKILLS_DIR" "$SKILLS_MANIFEST"

# ── COLLECT REPO-AUTHORED SKILLS ───────────────────────────────────────────────

REPO_SKILL_NAMES=()
if [ -d "$REPO_SKILLS_DIR" ]; then
    for skill_path in "$REPO_SKILLS_DIR"/*/; do
        [ -f "$skill_path/SKILL.md" ] || continue
        REPO_SKILL_NAMES+=("$(basename "$skill_path")")
    done
fi

# ── SKIP IF NO SKILLS ARE CONFIGURED ───────────────────────────────────────────

HAS_MANIFEST_SKILLS=0
if [ -f "$SKILLS_MANIFEST" ] \
    && grep -Eq '^[[:space:]]*([^#[:space:]]|#[[:space:]]disabled:)' "$SKILLS_MANIFEST"; then
    HAS_MANIFEST_SKILLS=1
fi

# ── COLLECT SKILLS ─────────────────────────────────────────────────────────────

SKILL_NAMES=()
for skill_path in "$SKILLS_DIR"/*/; do
    [ -d "$skill_path" ] || continue
    SKILL_NAMES+=("$(basename "$skill_path")")
done

# ── REPO-AUTHORED SKILLS ───────────────────────────────────────────────────────

if [ "${#REPO_SKILL_NAMES[@]}" -gt 0 ]; then
    section_start "Skills — Repo"

    for skill_name in "${REPO_SKILL_NAMES[@]}"; do
        repo_skill="$REPO_SKILLS_DIR/$skill_name"
        canonical="$SKILLS_DIR/$skill_name"

        if [ -L "$canonical" ] \
            && skills_same_path "$canonical" "$repo_skill"; then
            continue
        fi

        if [ -e "$canonical" ] || [ -L "$canonical" ]; then
            fail "$skill_name (name conflict at $canonical — left unchanged)"
        else
            fail "$skill_name (not linked — run: bash scripts/sync-agent-skills.sh)"
        fi
    done
    for link in "$SKILLS_DIR"/*; do
        skills_dangling_authored "$link" "$REPO_SKILLS_DIR" || continue
        warn "$(basename "$link") (repo-authored skill no longer present — run: bash scripts/sync-agent-skills.sh)"
    done

    [[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 ]] && ok "all repo-authored skills linked"
    section_end
fi

# ── EXTERNAL SKILL SOURCES ─────────────────────────────────────────────────────

if [ "${#SKILLS_SOURCE_DIRS[@]}" -gt 0 ]; then
    section_start "Skills — External"

    for ((source_i = 0; source_i < ${#SKILLS_SOURCE_DIRS[@]}; source_i++)); do
        [ -d "${SKILLS_SOURCE_DIRS[$source_i]}" ] \
            || ok "${SKILLS_SOURCE_LABELS[$source_i]} not present on this machine; skipped"
    done
    for ((problem_i = 0; problem_i < ${#SKILLS_EXTERNAL_PROBLEMS[@]}; problem_i++)); do
        fail "${SKILLS_EXTERNAL_PROBLEMS[$problem_i]}"
    done
    for ((external_i = 0; external_i < ${#SKILLS_EXTERNAL_NAMES[@]}; external_i++)); do
        skill_name="${SKILLS_EXTERNAL_NAMES[$external_i]}"
        canonical="$SKILLS_DIR/$skill_name"
        if [ -L "$canonical" ] \
            && skills_same_path "$canonical" "${SKILLS_EXTERNAL_PATHS[$external_i]}"; then
            continue
        fi
        if [ -e "$canonical" ] || [ -L "$canonical" ]; then
            fail "$skill_name (name conflict at $canonical — left unchanged)"
        else
            fail "$skill_name (not linked — run: bash scripts/sync-agent-skills.sh)"
        fi
    done
    for link in "$SKILLS_DIR"/*; do
        skills_dangling_external "$link" || continue
        warn "$(basename "$link") (external skill no longer present — run: bash scripts/sync-agent-skills.sh)"
    done

    [[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 ]] && ok "all external skills linked"
    section_end
fi

# ── CROSS-MACHINE THIRD-PARTY SKILLS ───────────────────────────────────────────

if [ "$HAS_MANIFEST_SKILLS" -eq 1 ]; then
    section_start "Skills — Manifest"

    MANIFEST_SOURCE_CHECK=1
    if ! command -v jq >/dev/null 2>&1; then
        MANIFEST_SOURCE_CHECK=0
        warn "installed skill sources could not be verified (jq not installed)"
    else
        for location in "${SKILLS_LOCATIONS[@]}"; do
            location_lock=$(skills_location_lock "$location")
            if [ "$location" = global ] && [ ! -f "$location_lock" ]; then
                MANIFEST_SOURCE_CHECK=0
                warn "installed skill sources could not be verified (lockfile missing)"
            elif [ -f "$location_lock" ] && ! skills_valid_lockfile "$location_lock" 2>/dev/null; then
                MANIFEST_SOURCE_CHECK=0
                warn "installed skill sources could not be verified (invalid lockfile $location_lock)"
            fi
        done
    fi
    scoped_skipped=0

    while IFS= read -r line || [ -n "$line" ]; do
        skills_parse_entry "$line" || continue
        expected_source="$SKILLS_ENTRY_SOURCE"
        skill_name="$SKILLS_ENTRY_NAME"

        if [ "$SKILLS_ENTRY_SCOPE" != shared ] && [ -z "$SKILLS_PROFILE" ]; then
            scoped_skipped=$((scoped_skipped + 1))
            continue
        fi
        if [ "$SKILLS_ENTRY_DISABLED" -eq 1 ]; then
            wanted=none
        else
            wanted=$(skills_placement "$SKILLS_ENTRY_SCOPE" "$SKILLS_PROFILE")
        fi

        if [ "$MANIFEST_SOURCE_CHECK" -eq 0 ]; then
            if [ "$wanted" != none ] && ! skills_location_has "$wanted" "$skill_name"; then
                warn "$skill_name (missing$(skills_location_suffix "$wanted") — run: bash scripts/sync-agent-skills.sh)"
            elif [ "$wanted" = none ] && skills_location_has global "$skill_name"; then
                warn "$skill_name (installed but not wanted here; source could not be verified)"
            fi
            continue
        fi

        skills_plan_entry "$skill_name" "$expected_source" "$wanted"
        if [ -n "$SKILLS_PLAN_CONFLICT" ]; then
            fail "$SKILLS_PLAN_CONFLICT"
            continue
        fi
        if [ "$wanted" != none ] && [ "$SKILLS_PLAN_HAVE" -eq 0 ]; then
            warn "$skill_name (missing$(skills_location_suffix "$wanted") — run: bash scripts/sync-agent-skills.sh)"
        elif [ "$wanted" != none ] && [ ! -f "$(skills_location_dir "$wanted")/$skill_name/SKILL.md" ]; then
            fail "$skill_name (no readable SKILL.md$(skills_location_suffix "$wanted"))"
        fi
        for ((stale_i = 0; stale_i < ${#SKILLS_PLAN_STALE[@]}; stale_i++)); do
            stale="${SKILLS_PLAN_STALE[$stale_i]}"
            if [ "$SKILLS_ENTRY_DISABLED" -eq 1 ]; then
                warn "$skill_name (disabled but installed$(skills_location_suffix "$stale") — run: bash scripts/sync-agent-skills.sh)"
            elif [ "$SKILLS_ENTRY_SCOPE" = work ] && [ "$stale" != work ]; then
                warn "$skill_name (work skill exposed$(skills_location_suffix "$stale") — run: bash scripts/sync-agent-skills.sh)"
            else
                warn "$skill_name (also installed$(skills_location_suffix "$stale") — run: bash scripts/sync-agent-skills.sh)"
            fi
        done
    done < "$SKILLS_MANIFEST"

    if [ "$scoped_skipped" -gt 0 ]; then
        warn "$scoped_skipped work or personal skill(s) not checked: no machine profile"
    fi

    [[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 ]] && ok "all manifest skills installed"
    section_end
fi

# ── WORK AND PERSONAL COLLECTIONS ──────────────────────────────────────────────

if [ -n "$SKILLS_PROFILE" ] && command -v jq >/dev/null 2>&1; then
    section_start "Skills — Collections"
    collections_present=0

    for location in work personal; do
        [ -d "$(skills_location_root "$location")" ] || continue
        collections_present=1
        while IFS= read -r skill_name; do
            [ -n "$skill_name" ] || continue
            warn "$skill_name (in the $location collection but not in the manifest; left at $(skills_location_dir "$location")/$skill_name)"
        done < <(skills_collection_undeclared "$SKILLS_MANIFEST" "$location")
    done

    work_dir=$(skills_location_dir work)
    if [ "$SKILLS_PROFILE" = work ] && [ -n "$(ls -A "$work_dir" 2>/dev/null)" ]; then
        skills_work_registered \
            || warn "work collection not registered in Copilot's work home — run: bash scripts/sync-agent-skills.sh"
    elif skills_work_registered; then
        collections_present=1
        warn "work collection still registered in Copilot's work home — run: bash scripts/sync-agent-skills.sh"
    fi

    personal_dir=$(skills_location_dir personal)
    while IFS= read -r link_dir; do
        [ -d "$(dirname "$link_dir")" ] || continue
        if [ -d "$link_dir" ]; then
            for link in "$link_dir"/*; do
                [ -L "$link" ] && [[ "$(readlink "$link")" == "$personal_dir/"* ]] || continue
                collections_present=1
                skills_personal_link_wanted "$SKILLS_MANIFEST" "$(basename "$link")" "$SKILLS_PROFILE" \
                    || warn "$link (link into the personal collection no longer wanted — run: bash scripts/sync-agent-skills.sh)"
            done
        fi
        [ "$SKILLS_PROFILE" = work ] && [ -d "$personal_dir" ] || continue
        if skills_same_path "$link_dir" "$SKILLS_DIR"; then
            fail "$link_dir resolves to $SKILLS_DIR, so personal skills cannot be linked there"
            continue
        fi
        for skill in "$personal_dir"/*; do
            skill_name=$(basename "$skill")
            skills_personal_link_wanted "$SKILLS_MANIFEST" "$skill_name" "$SKILLS_PROFILE" || continue
            link="$link_dir/$skill_name"
            [ -L "$link" ] && skills_same_path "$link" "$skill" && continue
            warn "$skill_name (personal skill not linked into $link_dir — run: bash scripts/sync-agent-skills.sh)"
        done
    done < <(skills_personal_link_dirs)

    if [ "$collections_present" -eq 1 ]; then
        [[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 ]] && ok "work and personal collections consistent"
        section_end
    fi
fi

# ── LOCKFILE CONSISTENCY ───────────────────────────────────────────────────────

if [ -f "$LOCK_FILE" ]; then
    section_start "Skills — Lockfile"

    if ! command -v jq >/dev/null 2>&1; then
        warn "lockfile could not be verified (jq not installed)"
    elif ! skills_valid_lockfile "$LOCK_FILE" 2>/dev/null; then
        fail "lockfile could not be verified (invalid JSON, skill names, or sources); left unchanged"
    else
        # Extract skill names from lockfile
        LOCKED_SKILLS=()
        while IFS= read -r _key; do
            LOCKED_SKILLS+=("$_key")
        done < <(jq -r '.skills | keys[]' "$LOCK_FILE")
        unset _key

        # Ghost entries: in lockfile but folder missing on disk
        for ((locked_i = 0; locked_i < ${#LOCKED_SKILLS[@]}; locked_i++)); do
            locked="${LOCKED_SKILLS[$locked_i]}"
            if [ ! -d "$SKILLS_DIR/$locked" ]; then
                if [ "$FIX_LOCKFILE_MODE" -eq 1 ]; then
                    if [[ -L "$LOCK_FILE" ]]; then
                        fail "$locked (lockfile is a symlink; left unchanged)"
                    elif lock_tmp=$(mktemp "${LOCK_FILE}.tmp.XXXXXX"); then
                        if jq --arg key "$locked" 'del(.skills[$key])' "$LOCK_FILE" > "$lock_tmp" \
                            && mv "$lock_tmp" "$LOCK_FILE"; then
                            fixed "$locked (removed ghost entry from lockfile)"
                        else
                            rm -f "$lock_tmp"
                            fail "$locked (failed to remove ghost entry from lockfile)"
                        fi
                    else
                        fail "$locked (could not create temporary lockfile)"
                    fi
                else
                    fail "$locked (in lockfile but folder missing — run: npx skills remove \"$locked\")"
                fi
            fi
        done

        # Orphaned folders: on disk but not in lockfile
        for ((skill_i = 0; skill_i < ${#SKILL_NAMES[@]}; skill_i++)); do
            skill_name="${SKILL_NAMES[$skill_i]}"
            found=0
            for ((locked_i = 0; locked_i < ${#LOCKED_SKILLS[@]}; locked_i++)); do
                locked="${LOCKED_SKILLS[$locked_i]}"
                [ "$locked" = "$skill_name" ] && found=1 && break
            done
            if [ "$found" -eq 0 ]; then
                canonical_path="$SKILLS_DIR/$skill_name"
                repo_skill="$REPO_SKILLS_DIR/$skill_name"
                if [ -L "$canonical_path" ] \
                    && [ -d "$repo_skill" ] \
                    && skills_same_path "$canonical_path" "$repo_skill"; then
                    continue
                fi
                skills_is_external_link "$canonical_path" && continue
                skills_dangling_external "$canonical_path" && continue
                warn "$skill_name (folder exists but not in lockfile — installed outside npx skills?)"
            fi
        done
    fi

    [[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 ]] && ok "lockfile consistent with disk"

    section_end
fi



section_start "Skills"

for entry in "${PREFERRED_PROVIDERS[@]}"; do
    agent_id="${entry%%:*}"
    skills_dir="${entry#*:}"
    parent_dir="$(dirname "$skills_dir")"

    # Skip providers whose parent directory doesn't exist (agent not installed)
    [ -d "$parent_dir" ] || continue
    if [[ -L "$skills_dir" ]]; then
        if skills_same_path "$skills_dir" "$SKILLS_DIR"; then
            continue
        fi
        fail "$agent_id: skills directory is an external symlink; left unchanged"
        continue
    fi

    # Check for dangling symlinks — skills removed from SKILLS_DIR but still linked
    if [ -d "$skills_dir" ]; then
        for link in "$skills_dir"/*; do
            [ -L "$link" ] || continue
            [ -e "$link" ] && continue  # target exists, not dangling
            skill_name="$(basename "$link")"
            if ! skills_managed_link "$link" "$SKILLS_DIR"; then
                warn "$agent_id: $skill_name (unmanaged dangling symlink; left unchanged)"
                continue
            fi
            if [ "$FIX_MODE" -eq 1 ]; then
                rm "$link" \
                    && fixed "$agent_id: $skill_name (removed dangling symlink)" \
                    || fail "$agent_id: $skill_name (failed to remove dangling symlink)"
            else
                fail "$agent_id: $skill_name (dangling symlink — skill was removed; run --fix-symlinks to clean up)"
            fi
        done
    fi

    for ((skill_i = 0; skill_i < ${#SKILL_NAMES[@]}; skill_i++)); do
        skill_name="${SKILL_NAMES[$skill_i]}"
        canonical="$SKILLS_DIR/$skill_name"
        link="$skills_dir/$skill_name"

        if [ ! -e "$link" ] && [ ! -L "$link" ]; then
            if [ "$FIX_MODE" -eq 1 ]; then
                mkdir -p "$skills_dir" && ln -s "$canonical" "$link" \
                    && fixed "$agent_id: $skill_name (linked)" \
                    || fail "$agent_id: $skill_name (failed to create symlink)"
            else
                fail "$agent_id: $skill_name (not linked)"
            fi
        elif [ ! -L "$link" ]; then
            fail "$agent_id: $skill_name (real file or folder conflicts with canonical skill; left unchanged)"
        elif ! skills_same_path "$link" "$canonical"; then
            if ! skills_managed_link "$link" "$SKILLS_DIR"; then
                fail "$agent_id: $skill_name (unmanaged symlink conflict; left unchanged)"
            elif [ "$FIX_MODE" -eq 1 ]; then
                rm "$link" && ln -s "$canonical" "$link" \
                    && fixed "$agent_id: $skill_name (fixed symlink target)" \
                    || fail "$agent_id: $skill_name (failed to fix symlink target)"
            else
                fail "$agent_id: $skill_name (wrong symlink target: $(readlink "$link"))"
            fi
        fi
        # No output for correctly linked skills
    done
done

for entry in "${LEGACY_PROVIDERS[@]}"; do
    agent_id="${entry%%:*}"
    skills_dir="${entry#*:}"
    [[ -d "$skills_dir" && ! -L "$skills_dir" ]] || continue
    legacy_count=0
    for link in "$skills_dir"/*; do
        skills_managed_link "$link" "$SKILLS_DIR" || continue
        if [ "$FIX_MODE" -eq 1 ]; then
            rm "$link" || fail "$agent_id: $(basename "$link") (failed to remove legacy link)"
        fi
        legacy_count=$((legacy_count + 1))
    done
    [ "$legacy_count" -eq 0 ] && continue
    if [ "$FIX_MODE" -eq 1 ]; then
        fixed "$agent_id: removed $legacy_count legacy link(s) from $skills_dir (reads $SKILLS_DIR directly)"
    else
        warn "$agent_id: $legacy_count legacy link(s) in $skills_dir duplicate $SKILLS_DIR; run --fix-symlinks to remove"
    fi
done

# If everything passed silently, emit one confirmation so section_end has something to show
[[ $SECTION_ISSUES -eq 0 && $SECTION_WARNINGS -eq 0 ]] && ok "all skills correctly linked"

section_end

# ── AUTO-DELETE CANDIDATES ─────────────────────────────────────────────────────

if [ "${#AUTO_DELETE_CANDIDATES[@]}" -gt 0 ]; then
    _stale_section_open=0

    for candidate in "${AUTO_DELETE_CANDIDATES[@]}"; do
        candidate_trees=()
        case "$candidate" in
            *:*)
                read -r -a candidate_trees <<< "${candidate#*:}"
                candidate="${candidate%%:*}"
                ;;
        esac
        [ -d "$candidate" ] || continue

        skills_stale_plan "$candidate" "$SKILLS_DIR" ${candidate_trees[@]+"${candidate_trees[@]}"}
        plan_status=$?

        _will_output=0
        if [ "$plan_status" -eq 0 ] || [ "$plan_status" -eq 2 ]; then
            _will_output=1
        else
            dir_name=$(basename "$candidate")
            ! is_skills_ignored "$dir_name" && _will_output=1
        fi

        if [ "$_will_output" -eq 1 ] && [ "$_stale_section_open" -eq 0 ]; then
            section_start "Skills — Stale Agent Dirs"
            _stale_section_open=1
        fi

        if [ "$plan_status" -eq 2 ]; then
            fail "$candidate (could not inspect contents; left unchanged)"
        elif [ "$plan_status" -eq 0 ]; then
            if [ "$CLEAN_STALE_MODE" -eq 1 ]; then
                skills_clean_stale "$candidate" "$SKILLS_DIR" \
                    && fixed "$candidate (removed managed links and empty directories)" \
                    || fail "$candidate (failed to remove)"
            else
                warn "$candidate — only managed links and empty directories; use --clean-stale to remove"
            fi
        else
            dir_name=$(basename "$candidate")
            if ! is_skills_ignored "$dir_name"; then
                warn "$candidate — real content or unmanaged links preserved; check it manually"
            fi
        fi
    done

    [ "$_stale_section_open" -eq 1 ] && section_end
    unset _stale_section_open candidate_trees
fi

# ── SUMMARY (standalone only) ──────────────────────────────────────────────────

if [ "$_SKILLS_STANDALONE" -eq 1 ]; then
    if [ "$QUIET_MODE" -eq 1 ]; then
        if [ "$ISSUES" -gt 0 ]; then
            echo "  $OUT_FAIL Skills: $ISSUES issue(s) — run without --quiet to see details"
        elif [ "$WARNINGS" -gt 0 ]; then
            echo "  $OUT_WARN Skills: $WARNINGS warning(s), $CHANGES change(s) — run without --quiet to see details"
        elif [ "$CHANGES" -gt 0 ]; then
            echo "  $OUT_OK Skills: $CHANGES change(s)"
        else
            echo "  $OUT_OK Skills ok"
        fi
    else
        out_summary "$ISSUES" "$WARNINGS" "All skills linked — no issues found"
        echo ""
    fi

    [ "$ISSUES" -gt 0 ] && exit 1
    exit 0
fi
