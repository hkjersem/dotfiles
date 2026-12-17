#!/usr/bin/env python3
"""Inspect Docker storage and prune selected disposable data after confirmation."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from files import age_arg, display, human_size, output  # noqa: E402
from lib import command_help, run_cadence  # noqa: E402


DEFAULT_CLEANERS = ("build-cache", "dangling-images")
CLEANERS = (*DEFAULT_CLEANERS, "unused-images", "stopped-containers")
STOPPED_STATES = ("created", "exited", "dead")
CONTAINER_FIELDS = (
    '{"ID":{{json .Id}},"Name":{{json .Name}},"Status":{{json .State.Status}},'
    '"Running":{{json .State.Running}},"Created":{{json .Created}},"SizeRw":{{json .SizeRw}}}'
)


def docker(context, *args):
    command = ["docker", *(["--context", context] if context else []), *args]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise OSError(f"{' '.join(command)} failed: "
                      f"{display(result.stderr.strip() or result.stdout.strip())}")
    return result.stdout.strip()


def json_rows(text):
    try:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError as exc:
        raise OSError("Docker returned invalid JSON") from exc


def candidate_count(count, noun="candidate", *, upper_bound=False):
    return f"{'up to ' if count and upper_bound else ''}{count} {noun}{'' if count == 1 else 's'}"


def creation_time(stamp, kind):
    try:
        # Go omits trailing zeros; Python 3.9 needs 3 or 6 fractional digits.
        normalized = re.sub(r"\.(\d+)", lambda match: "." + (match[1] + "000000")[:6], stamp)
        created = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        if created.tzinfo is None:
            raise ValueError("creation time has no timezone")
        return created.timestamp()
    except (ValueError, TypeError, AttributeError) as exc:
        raise OSError(f"Docker returned invalid {kind} timestamps") from exc


def context_identity(context):
    rows = json_rows(docker(None, "context", "inspect", context, "--format", "{{json .Endpoints}}"))
    if (len(rows) != 1 or not isinstance(rows[0], dict)
            or not isinstance(rows[0].get("docker"), dict) or not rows[0]["docker"].get("Host")):
        raise OSError("Docker returned no context endpoint")
    return rows[0]


def builder_identity(context, builder):
    rows = json_rows(docker(context, "buildx", "ls", "--format", "{{json .}}"))
    matches = [row for row in rows if isinstance(row, dict) and row.get("Name") == builder]
    if not matches:
        raise OSError(f"builder not found: {display(builder)}; select one with --builder")
    identity = None
    for row in matches:
        nodes = row.get("Nodes")
        if row.get("Err") or not row.get("Driver") or not isinstance(nodes, list) or not nodes:
            raise OSError(f"builder unavailable: {display(builder)}")
        endpoints = []
        for node in nodes:
            if not isinstance(node, dict) or not node.get("Endpoint") or node.get("Status") != "running":
                raise OSError(f"builder node is not running: {display(builder)}")
            endpoint = node["Endpoint"]
            # A node can name another context; pin and recheck its endpoint too.
            target = context_identity(endpoint) if "://" not in endpoint else endpoint
            endpoints.append((node.get("Name"), endpoint, target))
        current = (row["Driver"], endpoints)
        if identity is not None and current != identity:
            raise OSError(f"ambiguous builder: {display(builder)}")
        identity = current
    return identity


def confirm_cleanup(prompt="Clean selected Docker data?"):
    library = Path(__file__).resolve().parent / "package-manager/_update-lib.sh"
    result = subprocess.run(
        ["/bin/bash", "-c", 'source "$1" || exit; confirm_apply "$2" false false',
         "clean-docker-confirm", str(library), prompt],
    )
    if result.returncode not in (0, 1):
        raise OSError(f"confirmation failed with status {result.returncode}")
    return result.returncode == 0


def build_cache_candidates(context, builder):
    records = json_rows(docker(context, "buildx", "--builder", builder, "du", "--format", "json"))
    if any(not isinstance(row, dict) or not isinstance(row.get("Reclaimable"), bool)
           or not isinstance(row.get("Shared"), bool) or not isinstance(row.get("Type"), str)
           for row in records):
        raise OSError("Docker returned an invalid build-cache report")
    return sum(row["Reclaimable"] and not row["Shared"]
               and row["Type"] not in ("internal", "frontend") for row in records)


def image_candidates(context, *, unused=False, cutoff=None):
    selection = ["--all"] if unused else ["--filter", "dangling=true"]
    ids = list(dict.fromkeys(docker(
        context, "image", "ls", *selection, "--quiet", "--no-trunc").splitlines()))
    if any(not re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in ids):
        raise OSError("Docker returned invalid image IDs")
    if unused and ids:
        containers = docker(context, "container", "ls", "--all", "--quiet", "--no-trunc").splitlines()
        if any(not re.fullmatch(r"[0-9a-f]{64}", container) for container in containers):
            raise OSError("Docker returned invalid container IDs")
        if containers:
            used = json_rows(docker(context, "container", "inspect", "--format",
                                    "{{json .Image}}", *containers))
            if len(used) != len(containers) or any(
                    not isinstance(image, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image)
                    for image in used):
                raise OSError("Docker returned incomplete or invalid container image references")
            used = set(used)
            ids = [image for image in ids if image not in used]
    if ids and cutoff is not None:
        stamps = json_rows(docker(context, "image", "inspect", "--format", "{{json .Created}}", *ids))
        if len(stamps) != len(ids):
            raise OSError("Docker returned incomplete image timestamps")
        ids = [image for image, stamp in zip(ids, stamps) if creation_time(stamp, "image") < cutoff]
    return ids


def show_image_candidates(context, ids):
    if not ids:
        return
    tags = json_rows(docker(context, "image", "inspect", "--format", "{{json .RepoTags}}", *ids))
    if len(tags) != len(ids) or any(
            names is not None and (not isinstance(names, list)
                                   or any(not isinstance(name, str) for name in names))
            for names in tags):
        raise OSError("Docker returned incomplete or invalid image tags")
    for image, names in zip(ids, tags):
        output.note(display(", ".join(names or [image])))


def stopped_container_candidates(context, *, cutoff=None, ids=None):
    if ids is None:
        filters = []
        for state in STOPPED_STATES:
            filters.extend(("--filter", f"status={state}"))
        ids = list(dict.fromkeys(docker(
            context, "container", "ls", "--all", "--quiet", "--no-trunc", *filters).splitlines()))
    if any(not re.fullmatch(r"[0-9a-f]{64}", container) for container in ids):
        raise OSError("Docker returned invalid container IDs")
    if not ids:
        return []
    rows = json_rows(docker(context, "container", "inspect", "--size", "--format", CONTAINER_FIELDS, *ids))
    if len(rows) != len(ids) or any(
            not isinstance(row, dict) or not isinstance(row.get("ID"), str)
            or not isinstance(row.get("Name"), str) or not row["Name"].lstrip("/")
            or row.get("Status") not in (*STOPPED_STATES, "running", "paused", "restarting", "removing")
            or type(row.get("Running")) is not bool
            or "SizeRw" not in row
            or (row["SizeRw"] is not None and (type(row["SizeRw"]) is not int or row["SizeRw"] < -1))
            for row in rows):
        raise OSError("Docker returned incomplete or invalid container metadata")
    if {row["ID"] for row in rows} != set(ids):
        raise OSError("Docker returned mismatched container IDs")
    selected = []
    for row in rows:
        created = creation_time(row.get("Created"), "container")
        if not row["Running"] and row["Status"] in STOPPED_STATES and (cutoff is None or created < cutoff):
            row["created_timestamp"] = created
            selected.append(row)
    return selected


def show_stopped_containers(rows):
    for row in rows:
        days, remainder = divmod(max(0, int(time.time() - row["created_timestamp"])), 86400)
        size = human_size(row["SizeRw"]) if row["SizeRw"] is not None and row["SizeRw"] >= 0 else "Unknown"
        output.note(f"{display(row['Name'].lstrip('/'))} │ {size} writable │ "
                    f"created {days}d {remainder // 3600}h ago")


def parser():
    cli = argparse.ArgumentParser(
        prog="clean-docker", description=command_help.description("clean-docker"),
        epilog=command_help.help_epilog(
            "clean-docker",
            "Volumes are report-only. No system prune or VM disk compaction.\n"
            "unused-images includes tagged images; later runs may need pulling or rebuilding.\n"
            "stopped-containers deletes writable container data; volumes are retained.\n"
            "The default builder is the context's own builder, not Buildx's selected builder."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cli.add_argument("--only", metavar="NAMES",
                     help="comma-separated " + ",".join(CLEANERS) + "; required for cleanup")
    cli.add_argument("--older-than", metavar="AGE",
                     help="retain recent data (30m, 24h, 7d, 2w, 1d12h); cache last use, image/container creation")
    cli.add_argument("--context", help="Docker context; defaults to the current context")
    cli.add_argument("--builder", help="Buildx builder for build-cache; defaults to the context name")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--inspect", action="store_true",
                      help="show storage and inspection guidance without cleaning")
    mode.add_argument("-n", "--dry-run", action="store_true", help="show the cleanup plan without prompting or cleaning")
    return cli


def inspect_storage(context, builder, builder_target):
    output.section("Docker storage")
    storage = json_rows(docker(context, "system", "df", "--format", "{{json .}}"))
    if not storage:
        raise OSError("Docker returned an empty storage report")
    for row in storage:
        if not isinstance(row, dict) or not all(isinstance(row.get(key), str)
                                                for key in ("Type", "Size", "Reclaimable")):
            raise OSError("Docker returned an invalid storage report")
    dangling = image_candidates(context)
    unused = image_candidates(context, unused=True)
    stopped = stopped_container_candidates(context) if any(
        row["Type"] == "Containers" and row.get("TotalCount", "0") != "0" for row in storage) else []
    cache_count = build_cache_candidates(context, builder) if builder_target is not None else None
    prefix = f"docker --context {shlex.quote(context)}"
    cleaner = f"clean-docker --context {shlex.quote(context)}"
    for row in storage:
        output.subsection(display(row["Type"]))
        output.note(f"{display(row['Size'])} total | potentially reclaimable by Docker: "
                    f"{display(row['Reclaimable'])}")
        if row["Type"] == "Images":
            output.note(f"dangling-images: {candidate_count(len(dangling))}")
            output.note(f"unused-images: {candidate_count(len(unused))} (includes dangling)")
            if unused:
                output.note(f"Preview: {cleaner} --only unused-images --dry-run")
        elif row["Type"] == "Containers":
            output.note(f"stopped-containers: {candidate_count(len(stopped))}")
            if stopped:
                output.note(f"Preview: {cleaner} --only stopped-containers --dry-run")
        elif row["Type"] == "Local Volumes":
            output.note("Manual removal only; see Inspect further"
                        if row.get("TotalCount", "0") != "0" else "Volumes are retained")
        elif row["Type"] == "Build Cache" and cache_count is not None:
            output.note(f"build-cache (builder {display(builder)}): "
                        f"{candidate_count(cache_count, 'unused private record')}")
            if cache_count:
                output.note(f"Preview: {cleaner} --builder {shlex.quote(builder)} --only build-cache --dry-run")
        else:
            output.note("This command: report only")
    output.section("Inspect further")
    output.subsection("Overview")
    output.note(f"{prefix} system df --verbose")
    output.note(f"{prefix} image ls")
    if builder_target is not None:
        output.subsection("Build cache")
        output.note(f"{prefix} buildx --builder {shlex.quote(builder)} du")
    if any(row["Type"] == "Containers" and row.get("TotalCount", "0") != "0" for row in storage):
        output.subsection("Containers")
        output.note(f"{prefix} container ls --all --size")
        output.note(output.paint("Inspect first; stopped containers can hold unsaved changes.", "dim"))
        output.note(output.paint("Remove one (no prompt, no --force):", "dim"))
        output.note(f"{prefix} container rm CONTAINER")
    if any(row["Type"] == "Local Volumes" and row.get("TotalCount", "0") != "0" for row in storage):
        output.subsection("Volumes")
        output.note(f"{prefix} volume ls")
        output.note(f"{prefix} volume inspect NAME")
        output.note(f"{prefix} ps --all --filter volume=NAME")
        output.note(output.paint("Back up needed data, even if no container references the volume.", "dim"))
        output.note(output.paint("Remove one (no prompt):", "dim"))
        output.note(f"{prefix} volume rm NAME")


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    try:
        seconds = age_arg(args.older_than) if args.older_than is not None else None
    except argparse.ArgumentTypeError as exc:
        cli.error(str(exc))
    if args.inspect and (args.only is not None or args.older_than is not None):
        cli.error("--inspect cannot be combined with --only or --older-than")
    names = list(dict.fromkeys(args.only.split(","))) if args.only is not None else list(DEFAULT_CLEANERS)
    if any(name not in CLEANERS for name in names):
        cli.error("--only must contain " + ", ".join(CLEANERS))
    if "dangling-images" in names and "unused-images" in names:
        cli.error("unused-images includes dangling-images; select only one image cleaner")
    if not args.inspect and not args.dry_run and args.only is None:
        cli.error("explicit --only selection is required for cleanup; use --inspect or --dry-run to report")
    if args.builder is not None and "build-cache" not in names:
        cli.error("--builder requires build-cache selection")
    if args.dry_run:
        output.dry_run()
    try:
        if not args.context and os.environ.get("DOCKER_HOST"):
            raise OSError("DOCKER_HOST is set; select a named --context explicitly")
        context = args.context or docker(None, "context", "show")
        if not context or context.startswith("-"):
            raise OSError("invalid Docker context name")
        builder = args.builder or context
        if not builder or builder.startswith("-"):
            raise OSError("invalid Buildx builder name")
        endpoint = context_identity(context)
        builder_target = builder_identity(context, builder) if "build-cache" in names else None
        output.context(f"Docker context: {display(context)}",
                       *([f"Builder: {display(builder)}"] if builder_target else []))
        if args.inspect:
            inspect_storage(context, builder, builder_target)
            return 0
        if args.dry_run:
            output.section("Cleanup plan")
        cutoff = int(time.time()) - seconds if seconds is not None else None
        age_filter = ["--filter", f"until={seconds}s"] if seconds is not None else []
        if args.dry_run and seconds is not None:
            output.note(output.paint(f"Older than {args.older_than}; Docker rechecks eligibility.", "dim"))
        commands = []
        if "build-cache" in names:
            count = build_cache_candidates(context, builder)
            if args.dry_run:
                estimate = candidate_count(count, "unused private record", upper_bound=seconds is not None)
                if seconds is not None:
                    estimate += " before age filtering"
                output.subsection("Build cache")
                output.note(estimate)
                output.note(output.paint("Builder endpoints: " + ", ".join(
                    display(node[1]) for node in builder_target[1]), "dim"))
                if seconds is not None:
                    output.note(output.paint("Exact last-use timestamps are unavailable; pruning applies the age filter.", "dim"))
                output.note(output.paint("Age: last use. Later builds may be slower.", "dim"))
            if count:
                commands.append(("build-cache", ["buildx", "--builder", builder, "prune",
                                                  "--force", *age_filter]))
        image_cleaner = next((name for name in names if name in ("dangling-images", "unused-images")), None)
        if image_cleaner:
            unused = image_cleaner == "unused-images"
            ids = image_candidates(context, unused=unused, cutoff=cutoff)
            count = len(ids)
            if args.dry_run:
                output.subsection("Unused images" if unused else "Dangling images")
                output.note(candidate_count(count, upper_bound=seconds is not None))
                if unused:
                    show_image_candidates(context, ids)
                    output.note("Tagged images may be removed; later runs may need pulling or rebuilding.")
                    output.note("Images referenced by running or stopped containers are retained.")
                else:
                    output.note(output.paint("Tagged images and images needed by containers are retained.", "dim"))
                output.note(output.paint("Age: creation, not last use.", "dim"))
                if seconds is not None:
                    output.note(output.paint("Containerd uses local image-record creation.", "dim"))
                    output.note(output.paint("Recently pulled old images may be retained.", "dim"))
            if count:
                commands.append((image_cleaner, ["image", "prune", "--force", *(["--all"] if unused else []),
                                                *(["--filter", f"until={cutoff}"] if cutoff is not None else [])]))
        if "stopped-containers" in names:
            stopped = stopped_container_candidates(context, cutoff=cutoff)
            if args.dry_run:
                output.subsection("Stopped containers")
                output.note(candidate_count(len(stopped)))
                show_stopped_containers(stopped)
                output.note("Stopped containers' writable data will be lost; volumes are retained.")
                output.note("Age: creation, not when the container stopped.")
            if stopped:
                commands.append(("stopped-containers", ["container", "rm", *(row["ID"] for row in stopped)]))
        if args.dry_run:
            return 0
        age = f" older than {args.older_than}" if seconds is not None else ""
        warnings = []
        if any(name == "unused-images" for name, _ in commands):
            warnings.append("including tagged images; may require pulling or rebuilding")
        if any(name == "stopped-containers" for name, _ in commands):
            warnings.append("stopped containers' writable data will be lost")
        warning = f" ({'; '.join(warnings)})" if warnings else ""
        if commands and not confirm_cleanup(f"Clean {', '.join(names)}{age}{warning}?"):
            output.row("info", "Docker cleanup", "Cancelled; nothing cleaned.")
            return 0
        output.section("Cleanup results")
        # Only full runs on the current context, and for build cache its own builder, count as this Mac's.
        full = args.context is None and seconds is None
        counted = {"build-cache": full and args.builder is None, "dangling-images": full}
        for name in names:
            if not any(selected == name for selected, _ in commands):
                output.row("info", name, "Nothing eligible to clean.")
                if counted.get(name):
                    run_cadence.record(f"clean-docker {name}", "empty")
        for name, command in commands:
            if context_identity(context) != endpoint:
                raise OSError("Docker context endpoint changed after checks; nothing further cleaned")
            if builder_target is not None and builder_identity(context, builder) != builder_target:
                raise OSError("Buildx builder changed after checks; nothing further cleaned")
            if name == "stopped-containers":
                current = stopped_container_candidates(context, cutoff=cutoff, ids=command[2:])
                kept = len(command[2:]) - len(current)
                if kept:
                    output.row("info", name, f"Kept {candidate_count(kept, 'container')} no longer eligible.")
                if not current:
                    continue
                command = ["container", "rm", *(row["ID"] for row in current)]
            detail = docker(context, *command)
            output.row("ok", name, "Cleaned")
            if counted.get(name):
                run_cadence.record(f"clean-docker {name}", "completed")
            for line in detail.splitlines():
                output.note(display(line))
        return 0
    except OSError as exc:
        output.row("fail", "Docker cleanup", display(exc))
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Error: interrupted.", file=sys.stderr)
        sys.exit(130)
