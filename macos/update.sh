#!/usr/bin/env bash
# Update installed software, then audit. Run as dotfiles-update, which passes --no-defaults.

SKIP_DEFAULTS=false
SKIP_OS_UPDATES=false
for arg in "$@"; do
  case "$arg" in
    -h|--help)
      python3 "$(dirname "${BASH_SOURCE[0]}")/../scripts/dotfiles-help.py" --render-help dotfiles-update <<'EOF'
Usage: dotfiles-update [options]

{summary}

Includes macOS and App Store apps, Command Line Tools, Homebrew packages, Node
and npm globals, Zsh plugins and supported installed CLIs, then runs the audit.
It does not pull this repository; run git pull in ~/.dotfiles for that.

Options:
  --skip-os-updates  Skip macOS updates and their restart prompt; still update apps and Command Line Tools
  --no-defaults  Skip applying macOS defaults (osxdefaults.sh); dotfiles-update always passes it
  -h, --help     Show this help

{examples}
EOF
      exit $?
      ;;
    --no-defaults) SKIP_DEFAULTS=true ;;
    --skip-os-updates) SKIP_OS_UPDATES=true ;;
    *) echo "Error: unknown option: $arg (see --help)" >&2; exit 2 ;;
  esac
done

source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/scripts/machine-profile.sh" || exit 1
ensure_machine_profile || exit 1
source "$HOME/.dotfiles/scripts/lib/tool-updates.sh" || exit 1
source "$HOME/.dotfiles/scripts/lib/command-line-tools.sh" || exit 1
source "$HOME/.dotfiles/scripts/lib/output.sh" || exit 1

header() { out_section "$1"; }
subheader() { out_subsection "$1"; }

# A failed step is reported at the end and keeps the update from counting as
# completed; later independent steps still run.
FAILED_STEPS=()
step_failed() { FAILED_STEPS+=("$1"); }

header "System & App Store"
# Update macOS
if [[ "$SKIP_OS_UPDATES" == false ]]; then
    UPDATE_OUT=$(softwareupdate -i -a 2>&1) || step_failed "macOS updates"
    echo "$UPDATE_OUT"
    if echo "$UPDATE_OUT" | grep -qi "restart"; then
        read -r -p "A restart is required to complete installation. Restart now? [y/N] " _response
        if [[ "$_response" =~ ^[Yy]$ ]]; then
            sudo -n true 2>/dev/null && echo "Restarting..." || { echo "Administrator access required to restart. Please enter your password:"; sudo -v; echo "Restarting..."; }
            sudo shutdown -r now
        fi
    fi
fi
# Update App Store apps
if command -v mas &>/dev/null; then
    mas upgrade || step_failed "App Store apps"
fi

header "Node"
# Update node — install latest LTS, migrate globals if version changed
bash ~/.dotfiles/scripts/install-node.sh lts || step_failed "Node LTS"
# install-node.sh may uninstall the version this shell's fnm symlink still
# points at, leaving node/npm/npx/pnpm unresolved until the next `cd`.
# Re-point this shell to the (possibly new) default now.
if command -v fnm &>/dev/null; then
    fnm use --install-if-missing lts-latest >/dev/null || step_failed "fnm use"
fi
# Later npm, corepack and skills updates rely on these cooldowns, so stop here.
bash ~/.dotfiles/scripts/ensure-pm-config.sh || exit 1
npm cache verify -g > /dev/null || step_failed "npm cache verify"
# Other Node majors, then npm and global packages in every installation
bash ~/.dotfiles/scripts/update-node-versions.sh || step_failed "Node versions"
bash ~/.dotfiles/scripts/corepack-defaults.sh || step_failed "corepack defaults"

header "Homebrew"
# Update Homebrew (Cask) & packages
brew analytics off
brew update --quiet || step_failed "brew update"
# After brew update, so Homebrew knows the latest Command Line Tools release.
update_command_line_tools || step_failed "Command Line Tools"
HOMEBREW_NO_ASK=1 brew bundle install --file="$HOME/.dotfiles/Brewfile" --quiet || step_failed "brew bundle"
brew upgrade --yes || step_failed "brew upgrade"
brew cleanup || step_failed "brew cleanup"
# Homebrew may remove cached executables, including Bash itself.
hash -r

header "Zsh"
# Update Zsh plugins
ZSH=~/.oh-my-zsh DISABLE_UPDATE_PROMPT=true zsh ~/.oh-my-zsh/tools/upgrade.sh -v minimal -c 3 \
    || step_failed "oh-my-zsh"
bash ~/.dotfiles/scripts/install-zsh-plugins.sh || step_failed "Zsh plugins"

# Run settings script (skip with --no-defaults)
if [[ "$SKIP_DEFAULTS" == false ]]; then
    header "macOS defaults"
    bash ~/.dotfiles/macos/osxdefaults.sh || step_failed "macOS defaults"
fi

header "Tools & integrations"
update_installed_tool claude subheader || step_failed "Claude Code"
update_installed_tool copilot subheader || step_failed "Copilot CLI"
update_installed_tool codex subheader || step_failed "Codex"

subheader "Folder contexts"
python3 ~/.dotfiles/scripts/work-context.py --apply --quiet || step_failed "folder contexts"

if [ -d ~/.dotfiles/agents/skills ];
then
    subheader "Skills"
    # Each skills step builds on the previous one, so stop the chain at the first failure.
    bash ~/.dotfiles/scripts/sync-agent-skills.sh --quiet \
        && SKILLS_NO_CONFIG=1 npx -y skills update -g \
        && bash ~/.dotfiles/scripts/sync-agent-skills.sh --update \
        && bash ~/.dotfiles/scripts/audit-skills.sh --fix-symlinks --fix-lockfile --quiet \
        || step_failed "skills"
fi

# The clean home registers the skill collections and gets the shared
# instructions, so it follows the skills and comes before the instructions.
subheader "Copilot clean home"
python3 ~/.dotfiles/scripts/sync-copilot-clean-home.py --quiet || step_failed "Copilot clean home"

subheader "Agent instructions"
bash ~/.dotfiles/scripts/sync-agent-instructions.sh --quiet || step_failed "agent instructions"
update_profile_tools subheader || step_failed "profile tools"

header "Cleanup"
# Cleanup
rm -rf ~/.npm/_npx
pnpm store prune || step_failed "pnpm store prune"

# End script
echo ""
if [[ ${#FAILED_STEPS[@]} -eq 0 ]]; then
    echo "Done. Enjoy your updated install."
fi
if [[ ${#FAILED_STEPS[@]} -gt 0 ]]; then
    list="${FAILED_STEPS[0]}"
    for step in "${FAILED_STEPS[@]:1}"; do list+=", $step"; done
    out_row "$OUT_WARN" "Not counted as a completed update" "failed: $list"
elif [[ "$SKIP_OS_UPDATES" == false ]]; then
    # The drift audit below does not affect whether the update counts.
    python3 -B ~/.dotfiles/scripts/lib/run_cadence.py record dotfiles-update completed || true
fi
echo ""
out_title "Audit"
bash ~/.dotfiles/scripts/audit.sh
audit_status=$?
[[ ${#FAILED_STEPS[@]} -eq 0 ]] || exit 1
exit "$audit_status"
