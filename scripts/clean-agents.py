#!/usr/bin/env python3
"""Inspect agent storage and clean older Copilot packages while Copilot is closed."""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import output  # noqa: E402
from processes import process_snapshot  # noqa: E402
from lib.agent_chats import filter_projects, project_context, report_chats  # noqa: E402
from lib import chat_cleanup  # noqa: E402
from lib import command_help, orphan_caches  # noqa: E402
from lib.agent_storage import report_agents, storage_info  # noqa: E402
from lib.filesystem import age_arg, display, human_size, prevent_cloud_downloads  # noqa: E402
import run_cadence  # noqa: E402


VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def version_arg(value):
    if not VERSION.fullmatch(value):
        raise argparse.ArgumentTypeError("expected a stable version such as 1.0.105")
    return value


def package_roots():
    """Mirror the inspected macOS loader's search roots without resolving symlinks."""
    home = Path.home()
    paths = []
    for name in ("COPILOT_PKG_CACHE_HOME", "COPILOT_CACHE_HOME"):
        if os.environ.get(name):
            paths.append(Path(os.environ[name]) / "pkg")
    paths.extend((home / "Library/Caches/copilot/pkg",
                  Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache") / "copilot/pkg"))
    if os.environ.get("COPILOT_HOME"):
        paths.append(Path(os.environ["COPILOT_HOME"]) / "pkg")
    paths.append(home / ".copilot/pkg")
    if any(not path.is_absolute() for path in paths):
        raise OSError("Copilot package home overrides must be absolute paths")
    return list(dict.fromkeys(paths))


def tree_metadata(path):
    """Metadata only; refuse links, cloud placeholders and special files."""
    result = {}

    def visit(current):
        info = storage_info(current)
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise OSError(f"Unsupported package entry: {display(current)}")
        result[current.relative_to(path)] = info
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(current.iterdir()):
                visit(child)

    visit(path)
    return result


def read_manifest(path):
    info = storage_info(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
        raise OSError(f"Unsupported package manifest: {display(path)}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise OSError(f"Invalid package manifest: {display(path)}") from exc
    if not isinstance(value, dict):
        raise OSError(f"Invalid package manifest: {display(path)}")
    return value


def fingerprint(items):
    return {
        key: (value.st_dev, value.st_ino, value.st_mode, value.st_size,
              value.st_mtime_ns, value.st_ctime_ns)
        for key, value in items.items()
    }


def package_inventory():
    packages, warnings = [], []
    for root in package_roots():
        try:
            info = storage_info(root)
        except FileNotFoundError:
            continue
        except OSError as exc:
            warnings.append(display(exc))
            continue
        if not stat.S_ISDIR(info.st_mode):
            warnings.append(f"Not a package directory: {display(root)}")
            continue
        try:
            families = sorted(root.iterdir())
        except OSError as exc:
            warnings.append(display(exc))
            continue
        for family in families:
            # The loader's extraction workspace is not an installed version.
            if family.name == "tmp":
                continue
            try:
                info = storage_info(family)
                if family.name not in ("universal", "darwin-arm64") or not stat.S_ISDIR(info.st_mode):
                    raise OSError(f"Unknown package layout: {display(family)}")
                versions = sorted(family.iterdir())
            except OSError as exc:
                warnings.append(display(exc))
                continue
            for path in versions:
                try:
                    if path.name == ".session-operation-locks":
                        metadata = tree_metadata(path)
                        if not stat.S_ISDIR(metadata[Path(".")].st_mode):
                            raise OSError(f"Not a session lock directory: {display(path)}")
                        for relative, info in metadata.items():
                            if relative == Path("."):
                                continue
                            if (len(relative.parts) != 1 or not relative.name.endswith(".lock")
                                    or not VERSION.fullmatch(relative.name[:-5])
                                    or not stat.S_ISREG(info.st_mode) or info.st_size):
                                raise OSError(f"Unknown session lock entry: {display(path / relative)}")
                        # Lock files persist when unlocked; require_offline checks their open users.
                        continue
                    if not VERSION.fullmatch(path.name):
                        raise OSError(f"Unknown version or update staging entry: {display(path)}")
                    metadata = tree_metadata(path)
                    if not stat.S_ISDIR(metadata[Path(".")].st_mode):
                        raise OSError(f"Not a package directory: {display(path)}")
                    manifest = read_manifest(path / "package.json")
                    if manifest.get("name") != "@github/copilot" or manifest.get("version") != path.name:
                        raise OSError(f"Unrecognised package identity: {display(path)}")
                    entry = metadata.get(Path("index.js"))
                    if entry is None or not stat.S_ISREG(entry.st_mode):
                        raise OSError(f"Missing package entry point: {display(path)}")
                    # A changing manifest/tree makes even the allocated-size report incomplete.
                    after = tree_metadata(path)
                    if fingerprint(after) != fingerprint(metadata):
                        raise OSError(f"Package changed during inspection: {display(path)}")
                    allocated = sum(value.st_blocks * 512 for value in metadata.values()
                                    if stat.S_ISREG(value.st_mode))
                    markers = any(part.name == ".hold" or part.name.startswith("inuse.")
                                  for part in metadata)
                    packages.append((path, allocated, markers))
                except OSError as exc:
                    warnings.append(display(exc))
    return packages, warnings


def copilot_blocker(command, roots):
    """Whether a process may use the package roots: the CLI, or a copilot-* program inside them.

    Runtimes other apps ship elsewhere (the Copilot app's copilot-sdk cache,
    VS Code's bundle) are left to the open-file check.
    """
    path = Path(command)
    name = path.name.lower()
    if name == "copilot":
        return True
    if not name.startswith(("copilot-", "copilot.")):
        return False
    if not path.is_absolute():
        return True
    real = Path(os.path.realpath(path))
    return any(root in candidate.parents for root in roots for candidate in (path, real))


def require_offline():
    roots = set()
    for root in package_roots():
        roots.update((root, Path(os.path.realpath(root))))
    blockers = [f"{process.pid} {display(process.command)}"
                for process in sorted(process_snapshot().values(), key=lambda item: item.pid)
                if copilot_blocker(process.command, roots)]
    if blockers:
        raise OSError("Close all Copilot sessions and updates before cleaning packages; running: "
                      + ", ".join(blockers))
    for root in package_roots():
        try:
            storage_info(root)
        except FileNotFoundError:
            continue
        result = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-F", "p", "+D", str(root)],
            capture_output=True, text=True)
        if result.stderr.strip() or result.returncode not in (0, 1):
            raise OSError(f"Could not verify open package files: {display(root)}")
        if result.stdout.strip() or result.returncode == 0:
            raise OSError("Copilot package files are open; close their users before cleaning")


def confirm_cleanup(prompt="Remove these older Copilot packages?"):
    return output.confirm(prompt)


def removal_plan(path):
    metadata = tree_metadata(path)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        before = orphan_caches.identity(os.fstat(fd))
        if before != orphan_caches.identity(metadata[Path(".")]):
            raise OSError("Package changed during inspection")
        entries, size = {}, 0
        for name in sorted(os.listdir(fd)):
            size += orphan_caches.snapshot(fd, name, entries, Path(name))
        if orphan_caches.identity(os.fstat(fd)) != before:
            raise OSError("Package changed during inspection")
    finally:
        os.close(fd)
    return orphan_caches.OrphanPlan("copilot-packages", path, before, entries, size, ())


def remove_package(plan):
    parent = os.open(plan.root.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        orphan_caches.remove(plan)
        current = os.stat(plan.root.name, dir_fd=parent, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != plan.identity[:2]:
            raise OSError("Package directory changed during cleanup")
        os.rmdir(plan.root.name, dir_fd=parent)
    finally:
        os.close(parent)


def package_plan(keep_versions, dry_run=True):
    packages, warnings = package_inventory()
    pinned = set(keep_versions)
    override = os.environ.get("COPILOT_CLI_VERSION")
    if override:
        if VERSION.fullmatch(override):
            pinned.add(override)
        else:
            warnings.append("Unknown COPILOT_CLI_VERSION; package selection is unresolved")
    distributions = [Path(os.environ[name]) for name in
                     ("COPILOT_CLI_RESOLVED_DIST_DIR", "COPILOT_CLI_DIST_DIR")
                     if os.environ.get(name)]
    if any(not dist.is_absolute() for dist in distributions):
        warnings.append("Relative Copilot distribution override; package selection is unresolved")
    newest = {}
    for path, _, _ in packages:
        newest.setdefault(path.parent, []).append(path.name)
    for family, versions in newest.items():
        newest[family] = set(sorted(versions, key=lambda version: tuple(
            int(part) for part in version.split(".")), reverse=True)[:2])
    output.context("Copilot extracted packages")
    output.section("Retention")
    output.note("Keep the newest two stable versions in each root/architecture, plus explicit pins.", indent=2)
    output.note("Close all Copilot sessions and updates; do not launch them during cleanup.", indent=2)
    output.note("Protect versions used by custom --prefer-version launchers with --keep-version.", indent=2)
    output.section("Installed packages")
    total = selected_bytes = 0
    targets = []
    for path, allocated, markers in packages:
        reasons = []
        if path.name in newest[path.parent]:
            reasons.append("newest / rollback")
        if path.name in pinned:
            reasons.append("explicit version protection")
        if any(path == dist or path in dist.parents for dist in distributions):
            reasons.append("distribution override")
        if markers:
            reasons.append("in-use marker (ownership unverified)")
        label = "Retain" if reasons else "Remove"
        folder = "~/" + str(path.relative_to(Path.home())) if path.is_relative_to(Path.home()) else str(path)
        output.row("info" if reasons else "warn", label,
                   f"{human_size(allocated):>10}  {display(folder)}")
        output.note("; ".join(reasons) if reasons else "Older recognised package.")
        if not reasons:
            targets.append(path)
            selected_bytes += allocated
        total += allocated
    if not packages:
        output.note("No recognised packages found.", indent=2)
    output.note(f"{human_size(total)} recognised allocated file bytes; not a reclaim estimate.", indent=2)
    if targets:
        output.note(f"Selected: {len(targets)}; allocated size: {human_size(selected_bytes)}.", indent=2)
    for version in sorted(pinned):
        if not any(path.name == version for path, _, _ in packages):
            output.row("warn", "Protection unmatched", version)
    if warnings:
        output.section("Incomplete inspection")
        for warning in warnings:
            output.row("warn", "Unknown", warning)
    if warnings:
        output.note("Nothing cleaned: resolve incomplete inspection first.")
        return 1
    if dry_run:
        return 0
    if not targets:
        run_cadence.record("clean-agents copilot-packages", "empty")
        return 0
    require_offline()
    plans = [removal_plan(path) for path in targets]
    if not confirm_cleanup():
        return 0
    require_offline()
    if package_inventory() != (packages, warnings):
        raise OSError("Package inventory changed after preview; nothing cleaned")
    if [removal_plan(path) for path in targets] != plans:
        raise OSError("Package contents changed after preview; nothing cleaned")
    output.section("Cleaning")
    for plan in plans:
        require_offline()
        remove_package(plan)
        output.row("ok", plan.root.name, "Older package removed")
    run_cadence.record("clean-agents copilot-packages", "completed")
    return 0


def newest_runtime():
    """Newest extracted Copilot package that ships the session SDK."""
    found = []
    for root in package_roots():
        for family in ("darwin-arm64", "universal"):
            for path in (root / family).glob("*"):
                if VERSION.fullmatch(path.name) and (path / "copilot-sdk/index.js").is_file():
                    found.append((tuple(int(part) for part in path.name.split(".")), path))
    if not found:
        raise OSError("No installed Copilot runtime with a session SDK was found")
    return max(found)[1]


def chat_cleanup_plan(args):
    cutoff = time.time() - args.older_than
    provider = "copilot" if args.only == "copilot-chats" else "codex"

    def plan(warnings, recent=None):
        found = [] if recent is not None else None
        if provider == "copilot":
            selected, kept = chat_cleanup.copilot_plan(cutoff, set(args.include_session), warnings, found)
        else:
            selected, kept = chat_cleanup.codex_plan(cutoff, warnings, found)
        # One pass, so --context classifies each start folder once.
        matching = {id(chat) for chat in filter_projects(selected + kept + (found or []), args)}
        if recent is not None:
            recent.extend(chat for chat in found if id(chat) in matching)
        return ([chat for chat in selected if id(chat) in matching],
                [chat for chat in kept if id(chat) in matching])

    warnings, recent = [], []
    selected, kept = plan(warnings, recent)
    output.context(f"older {provider} chats", *project_context(args),
                   "native delete with a copy in the Trash" if provider == "copilot" else "archive, reversible")
    homes = chat_cleanup.chat_homes() if provider == "copilot" else []
    chat_cleanup.show_plan(provider, selected, kept, args.verbose, homes, len(recent))
    for session in args.include_session:
        if not any(chat.session == session for chat in selected + kept):
            output.row("warn", "Not matched", session)
    if warnings:
        output.section("Incomplete inspection")
        for warning in warnings:
            output.row("warn", "Unknown", display(warning))
        output.note("Nothing changed: resolve incomplete inspection first.")
        return 1
    output.section("Summary")
    output.note(f"Selected: {len(selected)}; kept: {len(kept)}"
                + (f"; newer than the cutoff: {len(recent)}." if recent else "."), indent=2)
    if len(homes) > 1:
        output.note("By home: " + ", ".join(
            f"{chat_cleanup.copilot_homes.label(home)} {sum(c.home == home for c in selected)} selected, "
            f"{sum(c.home == home for c in kept)} kept" for home in homes) + ".", indent=2)
    item = f"clean-agents {args.only}"
    if args.dry_run:
        return 0
    if not selected:
        run_cadence.record(item, "empty")
        return 0

    def revalidate():
        again = []
        result = plan(again)[0]
        if again:
            raise OSError("Inspection became incomplete after preview; nothing changed")
        return result

    confirmed = []

    def confirm(prompt):
        confirmed.append(confirm_cleanup(prompt))
        return confirmed[-1]

    if provider == "copilot":
        status = chat_cleanup.apply_copilot(newest_runtime(), selected, revalidate, confirm)
    else:
        status = chat_cleanup.apply_codex(selected, revalidate, confirm)
    if status == 0 and confirmed and confirmed[-1]:
        run_cadence.record(item, "completed")
    return status


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="clean-agents", allow_abbrev=False,
        description=command_help.description("clean-agents"),
        epilog=command_help.help_epilog(
            "clean-agents", "Package cleanup requires all Copilot sessions and updates to be closed.\n"
            "Do not launch Copilot until cleanup finishes.\n"
            "Chat cleanup deletes Copilot CLI chats through Copilot (copies go to the Trash) and\n"
            "archives Codex threads. In-use, app-registered, tracked-terminal, named and scheduled\n"
            "chats are kept; deleting a chat cancels any scheduled work it holds."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--inspect", action="store_true", help="show known storage without changing anything")
    mode.add_argument("--chats", action="store_true", help="summarise saved chat metadata; --verbose lists individual chats; never changes conversations")
    mode.add_argument("-n", "--dry-run", action="store_true", help="preview the selected cleanup (packages by default) without prompting or changing anything")
    cli.add_argument("--only", choices=("copilot-packages", "copilot-chats", "codex-chats"),
                     help="select older Copilot packages, older Copilot CLI chats (deleted, copy in the Trash) "
                          "or older Codex threads (archived) for confirmed cleanup")
    cli.add_argument("--keep-version", action="append", default=[], type=version_arg, metavar="VERSION",
                     help="protect a stable Copilot version in the proposal; repeat for additional pins")
    cli.add_argument("--older-than", type=age_arg, metavar="AGE",
                     help="chats with metadata activity older than this age, e.g. 30d; required for chat cleanup")
    cli.add_argument("--include-session", action="append", default=[], metavar="ID",
                     help="also select this named or scheduled Copilot chat; repeat for more")
    cli.add_argument("--project", action="append", default=[], metavar="PATH",
                     help="only chats started in this folder or below it; repeat for more")
    cli.add_argument("--exact", action="store_true",
                     help="match only the --project folders themselves, not folders below them")
    cli.add_argument("--exclude-project", action="append", default=[], metavar="PATH",
                     help="leave out chats started in this folder or below it; repeat for more")
    cli.add_argument("--context", choices=("work", "personal"),
                     help="only chats started in a work or personal folder, as the folder list and Git markers "
                          "decide; chats without a known start folder match neither")
    cli.add_argument("--missing-folder", action="store_true",
                     help="only chats whose start folder no longer exists or was never recorded")
    cli.add_argument("--folders", action="store_true",
                     help="with --chats, list each start folder once with its chat count, newest activity, "
                          "agents and context instead of individual chats")
    cli.add_argument("--agent", choices=("all", "copilot", "claude", "codex"), default="all",
                     help="provider to inspect (default: all)")
    cli.add_argument("--protection", action="store_true",
                     help="preview terminal-record protections with --chats; no deletion eligibility is inferred")
    cli.add_argument("-v", "--verbose", action="store_true", help="list individual chats in --chats mode; show warning paths and database filenames in --inspect mode")
    args = cli.parse_args(argv)
    if args.chats and args.only in ("copilot-chats", "codex-chats"):
        cli.error(f"--only selects a cleanup; to list only {args.only.split('-')[0]} chats, "
                  f"use --chats --agent {args.only.split('-')[0]}")
    if (args.inspect or args.chats) and (args.only or args.keep_version):
        cli.error("--only and --keep-version cannot be combined with --inspect or --chats")
    chat_only = args.only in ("copilot-chats", "codex-chats")
    if args.older_than is not None and not (args.chats or chat_only):
        cli.error("--older-than requires --chats or --only copilot-chats/codex-chats")
    if chat_only and args.older_than is None:
        cli.error(f"--only {args.only} requires --older-than")
    if chat_only and args.keep_version:
        cli.error("--keep-version applies to --only copilot-packages")
    if args.include_session and args.only != "copilot-chats":
        cli.error("--include-session requires --only copilot-chats")
    for flag in ("project", "exclude_project", "context", "missing_folder"):
        if getattr(args, flag) and not (args.chats or chat_only):
            cli.error(f"--{flag.replace('_', '-')} requires --chats or --only copilot-chats/codex-chats")
    if args.exact and not args.project:
        cli.error("--exact requires --project")
    if args.protection and not args.chats:
        cli.error("--protection requires --chats")
    if args.folders and not args.chats:
        cli.error("--folders requires --chats")
    if args.folders and args.verbose:
        cli.error("--folders and --verbose are alternative views; choose one")
    if not args.inspect and not args.chats and not args.dry_run and not args.only:
        cli.error("select --only copilot-packages, or use --inspect, --chats or --dry-run")
    if not args.inspect and not args.chats and not chat_only and args.agent not in ("all", "copilot"):
        cli.error("package review supports Copilot only")
    try:
        if args.dry_run:
            output.dry_run()
        prevent_cloud_downloads()
        if args.chats:
            return report_chats(args)
        elif chat_only:
            return chat_cleanup_plan(args)
        elif args.inspect:
            report_agents(args)
        else:
            return package_plan(args.keep_version, args.dry_run)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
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
