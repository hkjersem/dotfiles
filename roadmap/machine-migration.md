---
title: Move to a new Mac
status: idea
summary: Encrypted migration bundle of settings and chosen home items, with a left-behind report.
kind: feature
depends_on: [machine-settings-backup, repos-status]
---

# Move to a new Mac

[Roadmap](../ROADMAP.md)

## Outcome

A `--migrate` mode for the settings backup bundles the registered settings
plus home items the owner has chosen to keep (for example `.ssh`, `.kube`,
`.enonic`) into an encrypted disk image (`hdiutil`, AES-256), and prints a
left-behind report: unchosen home items and `repos-status --local-files`
findings. Keep/skip choices live in a machine-local
`~/.config/dotfiles/migrate` list; the first run suggests choices from
unmanaged home items, including `home:` entries in `audit-ignore`.

The report also lists installed apps to reinstall by hand: the bundles in
`/Applications` and `~/Applications`, excluding Apple apps (`com.apple.*`
bundle IDs, except Xcode, which is listed) and any app dotfiles setup installs itself (today only `Brewfile`
casks; the exclusion must follow setup as it grows). Each app shows its version
and source: App Store (`Contents/_MASReceipt`), Homebrew cask not in `Brewfile`,
or other, such as Chrome or Arc. Apps are listed, never copied.

Suggested keep items, offered on the first run when present: shell history
(`~/.zsh_history`), agent histories (`~/.copilot/session-state`, Claude Code
and Codex), `~/.gnupg`, fonts in `~/Library/Fonts` that are not in
`fonts.zip`, and user LaunchAgents and crontab (listed with the dotfiles
command that recreates them where one exists, such as `codex-resume` and
`agent-awake`, rather than copied). Docker volumes are reported with their
size and an export hint, never exported automatically.

The run ends with a "Did you check" list for what a script cannot move:
- log in again: `gh`, `gcloud`, `nais`, `kubectl`, Docker;
- licences for apps not bought through the App Store;
- app settings outside iCloud and VS Code Settings Sync, such as Raycast,
  Rectangle and Arc;
- macOS privacy permissions such as Full Disk Access and Accessibility;
- passwords and certificates in the local login keychain;
- old Mac: sign out of the App Store and Music, remove it from the Apple
  Account, then erase it.

Each checklist line that can be detected is shown only when it applies (for
example the `gh` line only when `gh` is logged in, or Raycast only when it is
installed).

Not covered: Brewfile tools (reinstalled by setup), Documents, Desktop,
Downloads and Keychain. Repositories are not copied; they are cloned again.
