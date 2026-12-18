#!/usr/bin/env python3
"""Read-only filesystem reports for the files shell command."""

import argparse
from collections import Counter, defaultdict
import ctypes
from datetime import datetime
import fnmatch
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import output  # noqa: E402
from lib import command_help  # noqa: E402
from lib.filesystem import (CloudOnlyDirectoryError, ScanProgress, age_arg, cache_locations,  # noqa: E402
                           clean_targets, cloud_only, display, human_size, latest_mtime,
                           prevent_cloud_downloads, report_warnings, scan_sizes as _scan_sizes)
from lib.file_sizes import directory_entries  # noqa: E402


COMMANDS = {
    "count": "Count files, folders, symlinks and other entries",
    "large": "List files by size, allocated bytes by default, largest first",
    "changed": "List files by modification time, newest first",
    "sizes": "Show allocated file bytes per child folder, including its subfolders",
    "empty": "Find zero-byte files and truly empty folders",
    "types": "Group files by extension, with counts and bytes",
    "duplicates": "Find nonempty files with identical content; never delete",
    "caches": "Rank common developer caches by allocated file bytes; never delete",
    "leftovers": "List possible agent and temporary leftovers with sizes; never delete",
}
MONTHS = (
    "januar", "februar", "mars", "april", "mai", "juni",
    "juli", "august", "september", "oktober", "november", "desember",
)
SIZE_CACHE_VERSION = 3
SIZE_CACHE_TTL = 24 * 60 * 60
# Enonic XP's content-addressed node shards hold millions of hash-named files in every
# repository (system.auditlog grows the largest); snapshots, logs and indexes stay visible.
ENONIC_NODE_EXCLUDES = ("**/repo/blob/*/node", "repo/blob/*/node")


class Info:
    """The stat fields the reports use; a full stat_result costs about twice as much memory."""
    __slots__ = ("st_mode", "st_size", "st_blocks", "st_mtime", "st_mtime_ns", "st_ctime_ns",
                 "st_dev", "st_ino", "st_nlink", "st_flags")

    def __init__(self, info):
        for name in self.__slots__:
            setattr(self, name, getattr(info, name))


class Entry:
    """A scanned entry, stored as one string so large scans stay compact."""
    __slots__ = ("_path", "_start", "info")

    def __init__(self, path, relative, info):
        self._path = str(path)
        self._start = len(self._path) - len(str(relative))
        self.info = info if isinstance(info, Info) else Info(info)

    @property
    def path(self):
        return Path(self._path)

    @property
    def relative(self):
        return Path(self._path[self._start:])

    @property
    def relative_text(self):
        return self._path[self._start:]


def entry_name(entry):
    return display(entry.relative) + (" [cloud-only]" if cloud_only(entry.info) else "")


def size_arg(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMGT]?)(?:i?B)?", value, re.I)
    if not match:
        raise argparse.ArgumentTypeError("use bytes or a size such as 100M or 1.5GiB")
    return int(float(match[1]) * 1024 ** ("", "K", "M", "G", "T").index(match[2].upper()))


def limit_arg(value):
    if not value.isdecimal():
        raise argparse.ArgumentTypeError("use a non-negative integer (0 shows all)")
    return int(value)


def parser():
    result = argparse.ArgumentParser(
        prog="files", usage="files <command> [options] [path]",
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description=command_help.description("files") + "\n\n"
                    "Defaults to the current folder; includes hidden entries.\n"
                    "Never follows symlinks. Leftovers excludes .git and Enonic node storage and hides tool-managed matches.",
        epilog=command_help.help_epilog("files", "Options (after the command; see files <command> --help):\n"
               "  -r, --recursive  Descend into subfolders\n"
               "  -v, --verbose  Show warning paths; add APFS detail for large and matches for leftovers\n"
               "  --local-only  Exclude cloud-only files and folders\n"
               "  --clean  Exclude shared generated-artifact targets and Enonic node storage\n"
               "  --clean-git  Apply --clean and exclude .git entries at every depth\n"
               "  --exclude GLOB  Skip a name or relative-path glob; repeatable\n"
               "  --limit N  Show at most N rows/groups (default 20; 0 means all)\n"
               "  --min SIZE  Minimum size for large in the selected size mode (bytes, K, M, G, T; base 1024)\n"
               "  --direct  Count direct files only for sizes (default includes all subfolders)\n"
               "  --logical  Use logical file lengths instead of allocated bytes for large and sizes\n"
               "  --cached  Reuse the last sizes snapshot (expires after 24 hours); never rescan\n"
               "  --include-configured  Also query installed tools for global cache paths (caches only)\n"
               "  --since AGE  Modification age for changed (m, h, d, w; e.g. 2h15m)\n"
               "  --older-than AGE  No modification within AGE for leftovers, including descendants\n"),
    )
    commands = result.add_subparsers(dest="command", required=True)
    for name, description in COMMANDS.items():
        command = commands.add_parser(name, help=description, description=description, allow_abbrev=False)
        command.add_argument("-v", "--verbose", action="store_true",
                             help="show warning paths" +
                             (" and the APFS allocation caveat" if name == "large" else "") +
                             (" and tool-managed matches" if name == "leftovers" else ""))
        if name == "caches":
            command.add_argument("--include-configured", dest="configured", action="store_true",
                                 help="also query installed tools from HOME; label and deduplicate locations")
            command.add_argument("--limit", type=limit_arg, default=20, metavar="N",
                                 help="maximum rows (default: 20; 0 shows all)")
            continue
        command.add_argument("path", nargs="?", default=".", help="folder to inspect (default: .)")
        command.add_argument("--local-only", action="store_true",
                             help="exclude cloud-only files and folders without downloading them")
        command.add_argument("-r", "--recursive", action="store_true",
                             help="also list nested folders" if name == "sizes" else "descend into subfolders")
        command.add_argument("--clean", action="store_true",
                             help="exclude shared generated-artifact targets and Enonic node storage")
        command.add_argument("--clean-git", action="store_true",
                             help="apply --clean and exclude .git entries at every depth")
        command.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                             help="skip a name or relative-path glob; repeatable")
        if name != "count":
            command.add_argument("--limit", type=limit_arg, default=20, metavar="N",
                                 help="maximum rows/groups (default: 20; 0 shows all)")
        if name == "large":
            command.add_argument("--min", type=size_arg, default=0, metavar="SIZE",
                                 help="minimum size in the selected mode, or e.g. 100M or 1.5GiB")
            command.add_argument("--logical", action="store_true",
                                 help="sort and show logical file lengths instead of allocated bytes")
        if name == "changed":
            command.add_argument("--since", type=age_arg, metavar="AGE", help="modified within e.g. 24h or 7d")
        if name == "leftovers":
            command.add_argument("--older-than", type=age_arg, metavar="AGE",
                                 help="no modification within e.g. 24h or 7d, including descendants")
        if name == "sizes":
            command.add_argument("--direct", action="store_true",
                                 help="count only files directly inside each listed folder")
            command.add_argument("--logical", action="store_true",
                                 help="count logical file bytes instead of allocated bytes")
            command.add_argument("--cached", action="store_true",
                                 help="reuse the last sizes snapshot, up to 24 hours old; never rescan")
    return result


def modified_time(timestamp):
    stamp = datetime.fromtimestamp(timestamp)
    return f"{stamp.day}. {MONTHS[stamp.month - 1]} {stamp.year}, kl. {stamp:%H.%M.%S}"


def walk(root, recursive, excludes, *, clean=False, warnings=None, progress=None, prune_matches=None,
         local_only=False):
    """Yield included entries one at a time; callers keep only what their report needs."""
    inspected = 0
    warnings = warnings if warnings is not None else {}
    targets = clean_targets() if clean else {}
    root_text = str(root)
    start = len(root_text) if root_text.endswith("/") else len(root_text) + 1
    pending = [root_text]
    while pending:
        folder = pending.pop()
        folder_path = Path(folder)
        if progress:
            progress.update(folder_path, inspected)
        try:
            if cloud_only(folder_path.lstat()):
                warnings[folder_path] = CloudOnlyDirectoryError("Cloud-only folder contents were not inspected")
                continue
            with os.scandir(folder) as children:
                for child in children:
                    inspected += 1
                    if progress:
                        progress.update(folder_path, inspected)
                    relative = child.path[start:]
                    if any(fnmatch.fnmatchcase(child.name, pattern)
                           or fnmatch.fnmatchcase(relative, pattern) for pattern in excludes):
                        continue
                    try:
                        info = child.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue  # Removed during the scan, e.g. by a running service.
                    except PermissionError as exc:
                        warnings[Path(child.path)] = exc
                        continue
                    kind = "d" if stat.S_ISDIR(info.st_mode) else "f" if stat.S_ISREG(info.st_mode) else None
                    if any(fnmatch.fnmatchcase(child.name, pattern) for pattern in targets.get(kind, [])):
                        continue
                    if local_only and cloud_only(info):
                        continue
                    yield Entry(child.path, relative, info)
                    if (stat.S_ISDIR(info.st_mode) and recursive
                            and not (prune_matches and prune_matches(Path(relative)))):
                        if cloud_only(info):
                            warnings[Path(child.path)] = CloudOnlyDirectoryError(
                                "Cloud-only folder contents were not inspected")
                        else:
                            pending.append(child.path)
        except FileNotFoundError:
            if folder == root_text:
                raise
        except PermissionError as exc:
            if folder == root_text:
                raise
            warnings[Path(folder)] = exc


def ranked(candidates, limit, key):
    """Return the first `limit` candidates by key (all when 0) and how many there were."""
    total = 0

    def counted():
        nonlocal total
        for candidate in candidates:
            total += 1
            yield candidate

    selected = heapq.nsmallest(limit, counted(), key=key) if limit else sorted(counted(), key=key)
    return selected, total


# mktemp names: tmp. plus at least six random letters or digits, including an uppercase letter
# or digit, and no extension; words such as tmp.backup are application names.
MKTEMP_NAME = re.compile(r"tmp\.(?=[A-Za-z0-9]*[A-Z0-9])[A-Za-z0-9]{6,}")


def leftover_reason(relative):
    name = relative.name
    if name == ".claude" and "local-agent-mode-sessions" in relative.parts[:-1]:
        return "Claude desktop agent session data"
    if fnmatch.fnmatchcase(name, "*.agent.log"):
        return "Agent log"
    if MKTEMP_NAME.fullmatch(name) or any(fnmatch.fnmatchcase(name, pattern) for pattern in
                                          ("wt-*", "agent-workspace*", "agent-work-*", "nav-pilot-e2e-bin*")):
        return "Temporary/workspace name match"
    return None


def tool_managed(relative):
    return ("node_modules" in relative.parts or ".cache" in relative.parts
            or any(relative.is_relative_to(prefix) for prefix in
                   (".local/share/fnm", ".vscode/extensions", "Library/Caches",
                    "Library/Developer/CoreSimulator")))


def report_leftovers(args, root):
    excludes = args.exclude + [".git", *ENONIC_NODE_EXCLUDES]
    warnings = {}
    rows = []
    hidden = 0
    cutoff = time.time() - args.older_than if args.older_than is not None else None
    progress = ScanProgress(root, True)
    try:
        entries = walk(root, args.recursive, excludes, clean=args.clean or args.clean_git,
                       warnings=warnings, progress=progress, prune_matches=leftover_reason,
                       local_only=args.local_only)
        for entry in entries:
            reason = leftover_reason(entry.relative)
            if not reason or not (stat.S_ISREG(entry.info.st_mode) or stat.S_ISDIR(entry.info.st_mode)):
                continue
            if not args.verbose and tool_managed(entry.relative):
                hidden += 1
                continue
            denied = {}
            size = None
            newest = None
            folder = stat.S_ISDIR(entry.info.st_mode)
            try:
                # Translate root-relative exclusions for a separately scanned candidate.
                local_excludes = excludes + [pattern[len(entry.relative.as_posix()) + 1:]
                                             for pattern in excludes
                                             if pattern.startswith(entry.relative.as_posix() + "/")]
                newest = latest_mtime(entry.path, excludes=local_excludes,
                                      clean=args.clean or args.clean_git, progress=progress,
                                      local_only=args.local_only)
                if cutoff is not None and newest > cutoff:
                    continue
                if folder:
                    size = scan_sizes(entry.path, False, False, local_excludes, include_root=True,
                                      clean=args.clean or args.clean_git, warnings=denied,
                                      progress=progress, local_only=args.local_only)[Path(".")]
                    if denied:
                        size = None
                else:
                    size = entry.info.st_blocks * 512
            except FileNotFoundError:
                continue  # The candidate was removed during the scan.
            except (PermissionError, CloudOnlyDirectoryError) as exc:
                denied[entry.path] = exc
            warnings.update(denied)
            # Unknown ages cannot satisfy an explicit age filter.
            if cutoff is None or (newest is not None and not denied):
                rows.append((size, newest, entry.relative, folder, reason, cloud_only(entry.info)))
    finally:
        progress.close()
    context = [display(root), "recursive" if args.recursive else "non-recursive"]
    if args.clean or args.clean_git:
        context.append("clean: generated artifacts excluded; Enonic node storage excluded")
    if args.clean_git:
        context.append("clean-git: .git entries excluded")
    if args.local_only:
        context.append("local only")
    if warnings:
        context.append("incomplete")
    output.context(*context)
    output.section("Possible leftovers")
    output.note("Name matches only, not a deletion recommendation. Git metadata and Enonic node storage are excluded.")
    for size, newest, name, folder, reason, cloud in sorted(
            rows, key=lambda row: (row[0] is None, -(row[0] or 0), row[2]))[:args.limit or None]:
        print(f"  {human_size(size) if size is not None else 'Unknown':>12}  "
              f"{'Folder' if folder else 'File':6}  "
              f"{output.listing_name(display(name), 'folder' if folder else 'file')}"
              f"{' [cloud-only]' if cloud else ''}")
        modified = modified_time(newest) if newest is not None else "Unknown"
        output.note(f"{reason} │ Last modified: {modified}")
    if not rows:
        output.note("No matches.")
    if args.limit and len(rows) > args.limit:
        output.note(f"Showing {args.limit} of {len(rows)}; use --limit 0 to show all.")
    if hidden:
        output.note(f"{hidden} tool-managed matches hidden. " +
                    output.paint("Use --verbose to include.", "dim"))
    report_warnings(warnings, root, args.verbose)


def report_caches(args):
    results = []
    warnings = {}
    locations = [(label, path, "known location") for label, path in cache_locations()]
    skipped, errors = [], []
    if args.configured:
        from lib.cache_cleaners import configured_locations
        configured, skipped, errors = configured_locations()
        locations.extend(configured)
    grouped = {}
    for label, path, source in locations:
        key = Path(os.path.abspath(path))
        if key not in grouped:
            grouped[key] = (label, path, [])
        if source not in grouped[key][2]:
            grouped[key][2].append(source)
    progress = ScanProgress(Path("/"), True)
    home = Path.home()
    try:
        for label, path, sources in grouped.values():
            try:
                info = path.lstat()
                # Check ancestors too: a configured path must not traverse a link.
                for parent in path.parents:
                    if parent.is_symlink():
                        raise OSError(f"Symlink cache ancestor skipped: {display(parent)}")
            except FileNotFoundError:
                continue
            except OSError as exc:
                warnings[path] = exc
                results.append((label, path, None, sources))
                continue
            if not stat.S_ISDIR(info.st_mode):
                if stat.S_ISLNK(info.st_mode):
                    warnings[path] = OSError("Symlink cache skipped; links are never followed")
                    results.append((label, path, None, sources))
                continue
            denied = {}
            try:
                totals = scan_sizes(path, False, False, [], warnings=denied, progress=progress,
                                    include_root=True)
                size = None if denied else totals[Path(".")]
            except PermissionError as exc:
                denied[path] = exc
                size = None
            warnings.update(denied)
            results.append((label, path, size, sources))
    finally:
        progress.close()
    results.sort(key=lambda item: (item[2] is None, -(item[2] or 0), item[0]))
    output.context(display(home), "known and configured developer caches" if args.configured else "known developer caches",
                   *(['incomplete'] if warnings or errors else []))
    output.section("Caches")
    output.table_header("%12s  %-18s  %s", "Bytes", "Cache", "Folder")
    for label, path, size, sources in results[:args.limit or None]:
        name = "~/" + str(path.relative_to(home)) if path.is_relative_to(home) else str(path)
        print(f"  {human_size(size) if size is not None else 'Unknown':>12}  {label:<18}  "
              f"{output.listing_name(display(name), 'folder')}")
        if args.configured:
            for source in sources:
                output.note(display(source), indent=16)
        if label == "Corepack tools":
            output.note("Installed package-manager versions; not a disposable download-only cache.", indent=16)
        elif label.startswith("Cargo"):
            output.note("Report only: may include edited source/offline dependencies; no stable manual GC enabled.",
                        indent=16)
        elif label == "mise downloads":
            output.note("Installer downloads; report only, outside mise cache prune.", indent=16)
        elif label == "pnpm store":
            output.note("Includes all store generations; cleanup previews them separately.", indent=16)
    if not results:
        output.note("No known cache folders found.")
    if args.limit and len(results) > args.limit:
        output.note(f"Showing {args.limit} of {len(results)}; use --limit 0 to show all.")
    if results:
        output.section("Notes")
        output.note("Sizes show disk usage, not how much cleanup would free.")
        if args.configured:
            output.note("Parent folders include nested rows; do not add their sizes together.")
            output.note("Tool location queries may refresh the tools' own metadata.")
        else:
            output.note("Custom tool paths are not queried; use --include-configured to include them.")
        output.note("Preview cleanup: clean-caches --dry-run")
    if skipped or errors:
        output.section("Configured location queries")
        for label, reason in skipped:
            output.row("warn", label, reason)
        for label, reason in errors:
            output.row("fail", label, reason)
    report_warnings(warnings, home, args.verbose)
    if errors:
        raise OSError("configured cache queries failed; inventory is incomplete")


def scan_sizes(root, recursive, direct, excludes, *, logical=False, clean=False, warnings=None,
               progress=None, include_root=False, local_only=False, cloud_paths=None):
    return _scan_sizes(root, recursive, direct, excludes, logical=logical, clean=clean,
                       warnings=warnings, progress=progress, include_root=include_root,
                       local_only=local_only, cloud_paths=cloud_paths,
                       _directory_reader=directory_entries)


def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def digest(entry, progress=None):
    # Refuse symlink swaps and non-regular replacements, and detect writes during hashing.
    fd = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or signature(before) != signature(entry.info):
            raise OSError(f"file changed during scan: {display(entry.path)}")
        value = hashlib.sha256()
        hashed = 0
        while chunk := source.read(1024 * 1024):
            value.update(chunk)
            hashed += len(chunk)
            if progress:
                progress.update(entry.path, hashed, phase="Hashing", unit="bytes read")
        if signature(os.fstat(source.fileno())) != signature(before):
            raise OSError(f"file changed during hashing: {display(entry.path)}")
    return value.digest()


def duplicate_groups(files, warnings=None, progress=None):
    warnings = warnings if warnings is not None else {}
    by_size = defaultdict(list)
    seen = set()
    for entry in sorted(files, key=lambda entry: entry.relative.as_posix()):
        inode = entry.info.st_dev, entry.info.st_ino
        if entry.info.st_size and inode not in seen:
            by_size[entry.info.st_size].append(entry)
            seen.add(inode)
    groups = []
    for candidates in by_size.values():
        if len(candidates) < 2:
            continue
        hashes = defaultdict(list)
        for entry in candidates:
            try:
                hashes[digest(entry, progress)].append(entry)
            except PermissionError as exc:
                warnings[entry.path] = exc
        groups.extend(group for group in hashes.values() if len(group) > 1)
    # Check again after all reads, so a file changed after its hash is not reported as a match.
    verified = []
    for group in groups:
        readable = []
        for entry in group:
            try:
                if progress:
                    progress.update(entry.path, len(readable), phase="Verifying", unit="files checked")
                if signature(entry.path.lstat()) != signature(entry.info):
                    raise OSError(f"file changed during scan: {display(entry.path)}")
                readable.append(entry)
            except PermissionError as exc:
                warnings[entry.path] = exc
        if len(readable) > 1:
            verified.append(readable)
    return sorted(verified, key=lambda group: (-group[0].info.st_size, group[0].relative.as_posix()))


def report_excludes(args):
    return (args.exclude + (list(ENONIC_NODE_EXCLUDES) if args.clean or args.clean_git else [])
            + ([".git"] if args.clean_git else []))


def size_cache_path(root, args):
    settings = [SIZE_CACHE_VERSION, str(root), args.recursive, args.direct, args.logical, args.clean or args.clean_git,
                args.clean_git, args.local_only,
                sorted(set(report_excludes(args)))]
    if args.clean or args.clean_git:
        settings.append((Path(__file__).resolve().parent / "lib" / "clean-targets.txt").read_text())
    key = hashlib.sha256(json.dumps(settings).encode()).hexdigest()
    base = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")))
    return base / "dotfiles" / "files-sizes" / f"{key}.json"


def save_size_cache(path, totals, warnings, cloud_paths):
    snapshot = {
        "created": time.time(),
        "totals": {str(name): size for name, size in totals.items()},
        "warnings": {str(name): error.strerror or str(error) for name, error in warnings.items()},
        "cloud_paths": sorted(str(name) for name in cloud_paths),
    }
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(snapshot, file)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def clean_size_cache(directory):
    try:
        children = directory.iterdir()
        for path in children:
            if not re.fullmatch(r"[0-9a-f]{64}\.json", path.name):
                continue
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime >= SIZE_CACHE_TTL:
                    path.unlink()
            except FileNotFoundError:
                continue
    except FileNotFoundError:
        return


def load_size_cache(path):
    try:
        snapshot = json.loads(path.read_text())
        created = snapshot["created"]
        totals = snapshot["totals"]
        warnings = snapshot["warnings"]
        cloud_paths = snapshot["cloud_paths"]
        if (type(created) not in (int, float) or not 0 <= time.time() - created < SIZE_CACHE_TTL
                or not isinstance(totals, dict) or not isinstance(warnings, dict)
                or not isinstance(cloud_paths, list) or any(not isinstance(name, str) for name in cloud_paths)
                or any(not isinstance(name, str) or type(size) is not int or size < 0
                       for name, size in totals.items())
                or any(not isinstance(name, str) or not isinstance(message, str)
                       for name, message in warnings.items())):
            raise ValueError("invalid or expired snapshot")
        return ({Path(name): size for name, size in totals.items()},
                {Path(name): PermissionError(message) for name, message in warnings.items()},
                {Path(name) for name in cloud_paths}, created)
    except (FileNotFoundError, ValueError, KeyError, TypeError) as exc:
        raise OSError("no usable sizes cache (missing, expired or invalid); run without --cached to refresh") from exc


def report(args):
    if args.command == "caches":
        report_caches(args)
        return
    root = Path(os.path.abspath(os.path.expanduser(args.path)))
    sizes = args.command == "sizes"
    cached = sizes and args.cached
    if not cached and (root.is_symlink() or not root.is_dir()):
        raise OSError(f"not a real directory (symlink roots are not followed): {display(root)}")
    if args.command == "leftovers":
        report_leftovers(args, root)
        return
    excludes = report_excludes(args)
    warnings = {}
    cloud_paths = set()
    cache_path = size_cache_path(root, args) if sizes else None
    if sizes:
        clean_size_cache(cache_path.parent)
    progress = ScanProgress(root, not cached)
    rows = []
    groups = []
    total = None
    cloud_count = 0
    files = []
    folders = []
    try:
        if cached:
            totals, warnings, cloud_paths, created = load_size_cache(cache_path)
        elif sizes:
            totals = scan_sizes(root, args.recursive, args.direct, excludes, logical=args.logical,
                                clean=args.clean or args.clean_git, warnings=warnings, progress=progress,
                                local_only=args.local_only, cloud_paths=cloud_paths)
            save_size_cache(cache_path, totals, warnings, cloud_paths)
        else:
            def included():
                nonlocal cloud_count
                for entry in walk(root, args.recursive, excludes, clean=args.clean or args.clean_git,
                                  warnings=warnings, progress=progress, local_only=args.local_only):
                    cloud_count += cloud_only(entry.info)
                    yield entry

            def regular(entries):
                return (entry for entry in entries if stat.S_ISREG(entry.info.st_mode))

            # Stream entries and keep only what each report shows, so home-sized scans stay small.
            limit = getattr(args, "limit", 0)
            if args.command == "count":
                counts = Counter()
                for entry in included():
                    mode = entry.info.st_mode
                    counts["Files" if stat.S_ISREG(mode) else "Folders" if stat.S_ISDIR(mode)
                           else "Symlinks" if stat.S_ISLNK(mode) else "Other"] += 1
                rows = [(name, counts[name]) for name in ("Files", "Folders", "Symlinks", "Other")]
            elif args.command == "large":
                def file_size(entry):
                    return entry.info.st_size if args.logical else entry.info.st_blocks * 512

                selected, total = ranked((entry for entry in regular(included())
                                          if file_size(entry) >= args.min), limit,
                                         lambda entry: (-file_size(entry), entry.relative_text))
                rows = [(human_size(file_size(entry)), entry_name(entry)) for entry in selected]
            elif args.command == "changed":
                cutoff = time.time() - args.since if args.since is not None else None
                selected, total = ranked((entry for entry in regular(included())
                                          if cutoff is None or entry.info.st_mtime >= cutoff), limit,
                                         lambda entry: (-entry.info.st_mtime_ns, entry.relative_text))
                rows = [(modified_time(entry.info.st_mtime), entry_name(entry)) for entry in selected]
            elif args.command == "types":
                totals = defaultdict(lambda: [0, 0])
                for entry in regular(included()):
                    key = entry.relative.suffix.lower() or "(no extension)"
                    totals[key][0] += 1
                    totals[key][1] += entry.info.st_size
                rows = [(f"{count:>6}  {human_size(size):>12}", display(extension))
                        for extension, (count, size) in sorted(totals.items(),
                                                               key=lambda item: (-item[1][0], item[0]))]
            elif args.command == "empty":
                for entry in included():
                    if stat.S_ISDIR(entry.info.st_mode):
                        folders.append(entry)
                    elif stat.S_ISREG(entry.info.st_mode) and not entry.info.st_size:
                        files.append(entry)
            elif args.command == "duplicates":
                files = [entry for entry in regular(included())
                         if entry.info.st_size and not cloud_only(entry.info)]
    finally:
        progress.close()
    if args.command == "sizes":
        incomplete = set()
        for path in warnings:
            relative = path.relative_to(root)
            incomplete.add(relative)
            incomplete.update([relative.parent] if args.direct else relative.parents)
        rows = [("Unknown" if name in incomplete else human_size(size),
                 output.listing_name(display(name), "folder") +
                 (" [cloud-only]" if name in cloud_paths else "")) for name, size in
                sorted(totals.items(), key=lambda item: (-item[1], item[0]))
                if args.recursive or len(name.parts) == 1]
    elif args.command == "empty":
        rows = [("File", entry_name(entry)) for entry in files]
        try:
            for count, entry in enumerate(folders, 1):
                progress.update(entry.path, count, phase="Checking", unit="folders inspected")
                if entry.path in warnings or cloud_only(entry.info):
                    continue
                try:
                    with os.scandir(entry.path) as children:
                        if next(children, None) is None:
                            rows.append(("Folder", display(entry.relative)))
                except PermissionError as exc:
                    warnings[entry.path] = exc
        finally:
            progress.close()
        rows.sort(key=lambda row: row[1])
        rows = [(kind, output.listing_name(name, kind.lower())) for kind, name in rows]
    elif args.command == "duplicates":
        try:
            groups = duplicate_groups(files, warnings, progress)
        finally:
            progress.close()

    scope = ("all folders" if args.recursive else "child folders") if sizes else (
        "recursive" if args.recursive else "non-recursive")
    context = [display(root), scope]
    if cached:
        age = int(time.time() - created)
        context.append(f"cached: {age // 3600}h {(age % 3600) // 60}m {age % 60}s old")
    if args.clean or args.clean_git:
        context.append("clean: generated artifacts excluded; Enonic node storage excluded")
    if args.clean_git:
        context.append("clean-git: .git entries excluded")
    if args.local_only:
        context.append("local only")
    if warnings:
        context.append("incomplete")
    output.context(*context)
    output.section(args.command.capitalize())
    if args.command == "large":
        if args.logical:
            output.note("Logical file lengths; sparse files show their full length.")
        else:
            output.note("Allocated file bytes; sparse files count allocated data.")
            if args.verbose:
                output.note("Shared APFS blocks can be counted more than once.")
    if args.command == "sizes":
        output.note(("Logical file bytes; " if args.logical else "Allocated file bytes; ") +
                    ("direct files only." if args.direct else "includes all subfolders."))
        if args.logical:
            output.note("Sparse files show their full length; hard-linked paths count separately.")
        else:
            output.note("Sparse files count allocated data; shared APFS blocks can be counted more than once.")
    if args.command == "duplicates":
        output.note("Nonempty files only; hard links count once. No files are changed.")
        reclaimable = 0
        for group in groups:
            # Keep a hard-linked inode if present; deleting other names of it would not free its bytes.
            ordered = sorted(group, key=lambda entry: (entry.info.st_nlink == 1, entry.relative.as_posix()))
            reclaimable += sum(entry.info.st_size for entry in ordered[1:] if entry.info.st_nlink == 1)
        output.row("info", f"{len(groups)} duplicate groups", f"potential saving: {human_size(reclaimable)}")
        output.note("Logical estimate, excluding hard-linked copies; APFS sharing may reduce actual savings.")
        for number, group in enumerate(groups[:args.limit or None], 1):
            output.subsection(f"Group {number}: {human_size(group[0].info.st_size)} each")
            for entry in group:
                output.note(display(entry.relative))
        total = len(groups)
    else:
        if args.command == "types":
            output.table_header("%6s  %12s  %s", "Files", "Bytes", "Extension")
        limit = getattr(args, "limit", 0)
        for label, detail in rows[:limit or None]:
            print(f"  {label:<12}  {detail}")
        if not rows:
            output.note("No matches.")
        total = len(rows) if total is None else total
    limit = getattr(args, "limit", 0)
    if limit and total > limit:
        output.note(f"Showing {limit} of {total}; use --limit 0 to show all.")
    cloud_count += len(cloud_paths)
    if cloud_count:
        noun = "entry" if cloud_count == 1 else "entries"
        output.note(f"{cloud_count:,} cloud-only {noun} " +
                    output.paint("(exclude with --local-only)", "dim"))
        if args.verbose:
            output.note("Cloud-only contents are not downloaded; cloud-only folders are not traversed.")
            if args.command == "duplicates":
                output.note("Cloud-only files are not hashed.")
    report_warnings(warnings, root, args.verbose)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        prevent_cloud_downloads()
        report(args)
    except OSError as exc:
        print(f"Error: {display(exc)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Error: interrupted.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
