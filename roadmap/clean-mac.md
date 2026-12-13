---
title: Explore clean_mac storage inspection
status: idea
summary: Design a simplified terminal disk-space explorer and review usual Mac storage hotspots before offering cleanup.
kind: investigation
---

# Explore clean_mac storage inspection

[Roadmap](../ROADMAP.md)

## Outcome

Discuss a `clean_mac` command that helps explain where disk space goes and
guides deliberate cleanup. Inspiration:
[Disk Space Analyzer: Inspector](https://apps.apple.com/us/app/disk-space-analyzer-inspector/id446243721),
especially largest-folder/file lists and directory drill-down, not a full GUI
or a copy of the app.

Explore usual suspects such as Downloads, Trash, user caches/logs, developer
storage and large user-selected folders. Classify user documents and recovery
data separately from regenerable artifacts; inclusion is an inspection
candidate, never permission to delete. Whether `clean_mac` only reports,
opens Finder, drills down interactively or delegates selected cleanup remains
an owner decision.

The owner's storage report on 4. november 2026 highlighted Arc and Chrome
profile caches and VS Code's staged updater (`com.microsoft.VSCode.ShipIt`)
under `~/Library/Caches`. Investigate application-aware cleanup, including
running-app/updater checks, rather than broad cache-directory deletion.
Treat permission-denied scans as incomplete; do not request broader access
as a workaround. Recursive size rows overlap through their parents and must
not be added together as separate savings.

Include the legacy `cleanup`, `cleanupds` and `cleanupad` commands in this
investigation. Consider an explicitly selected Finder-metadata category with
scoped preview and confirmation, rather than immediate recursive deletion.
Verify exact `.DS_Store` and AppleDouble matching; the legacy `.AppleD*`
pattern is too broad to reuse blindly. Keep existing commands unchanged until
a replacement is ready, then decide their retirement with the owner.

Two more legacy aliases in `bash/aliases` belong here:

- `emptytrash` runs `sudo rm -rfv` on every volume's `.Trashes` and on
  `~/.Trash`, without preview. Replace it with a previewed, confirmed Trash
  cleanup for the current user that needs no sudo.
- `nrr` (`wipe node_modules`) overlaps `wipe-clean`, which previews and
  supports `--older-than`. Retire it in favour of `wipe-clean`.

### Browser caches

Browsers have no command-line cache cleaner, so keep a fixed `BROWSERS` list
in code, like `CLEANERS` in `scripts/lib/cache_cleaners.py`; cache layouts
belong to the browser makers, not to machine-local settings. Each entry has a
name, the app's bundle identifier (to check it is not running), its engine
and its cache folder under `~/Library/Caches`. Profiles are discovered inside
that folder. The engine decides what is deleted:

| Engine | Examples | Delete per profile, browser closed |
|---|---|---|
| Chromium | Chrome, Arc, Edge, Brave, Vivaldi | `Cache`, `Code Cache`, `GPUCache`, Arc's `image_cache` |
| Gecko | Firefox, Zen | `cache2`, `startupCache` |
| WebKit | Safari, Orion | Report only; Safari needs Full Disk Access |

Delete only these named subfolders, never a whole cache folder, a profile in
`Application Support` or unknown folders such as Chrome's `Storage`.
Unlisted browsers get size reporting only. Measured on 18. november 2026:
Arc 3.9 GB, Google 1.6 GB, Firefox 0.8 GB. Verify each engine's layout
against installed browsers before implementing.

### Claude virtual machine

Claude desktop keeps the Linux virtual machine Cowork runs in under
`~/Library/Application Support/Claude/vm_bundles` (11 GB on 18. november
2026, last updated 27. juli 2026). It can be removed while Claude is closed;
Claude downloads it again (about 1.2 GB) for the next local Cowork task. The
compressed download `claudevm.bundle/rootfs.img.zst` stays after unpacking and
is pure waste. Offer `vm_bundles` as an explicitly selected category, with
the last-used date, only when Claude is not running. Never touch the rest of
the Claude folder: it holds sign-in, settings, MCP configuration and local
Cowork history (`local-agent-mode-sessions`). Verify the layout against the
installed version before deleting, since it is not a documented interface.

### Simulators

Report Xcode simulator storage (`~/Library/Developer/CoreSimulator`, 2.6 GB
on 18. november 2026) as its own row, separating device data, installed
runtimes and devices Xcode marks unavailable. Offer only deletion of
unavailable devices through `xcrun simctl delete unavailable` as an explicitly
selected category; never erase usable simulators or runtimes, since unused is
not disposable. `clean-caches` already handles default Xcode DerivedData.
Handle missing Xcode or Command Line Tools and native failures explicitly, and
mock `simctl` in tests.

## Reuse and constraints

Evaluate [dua](https://github.com/Byron/dua-cli) before implementing an
interactive explorer: directory drill-down, selection/deletion, allocated versus
logical bytes, hard links, errors, symlinks, iCloud placeholders and APFS.
Compare delegation to the installed tool with borrowing licensed code and
extending existing `files` reports. Research belongs to this item's investigation;
do not install dua or replace commands just to capture the option.

Compose `files sizes`, `files large`, `files caches`, `files leftovers`,
`clean-caches` and workspace audit instead of duplicating their scanners,
cache configuration or safety rules. Use native allocated metadata,
terminal-theme colours, progress, explicit permissions/incomplete totals,
no-follow traversal and portable machine-local settings. Account for TCC,
iCloud/File Provider placeholders, APFS sharing/snapshots and mounted volumes;
do not claim a scan's allocated totals equal reclaimable space.

Start with read-only scope and performance measurements. Any later destructive
action must preserve explicit selection, `--dry-run`, shared single-key `[y/N]`
confirmation and per-category safety checks. Do not silently run all cleanup
commands or request full-disk access as a workaround for permission failures.
