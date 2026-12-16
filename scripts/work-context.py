#!/usr/bin/env python3
"""Show or change which folders use the work context, and keep the Git rules in step."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import command_help
import folder_contexts as fc
import output


class Parser(command_help.ArgumentParser):
    def format_help(self):
        return super().format_help().replace("usage:", "Usage:", 1)


def confirm(prompt):
    library = Path(__file__).resolve().parent / "package-manager/_update-lib.sh"
    result = subprocess.run(
        ["/bin/bash", "-c", 'source "$1" || exit; confirm_apply "$2" false false',
         "work-context-confirm", str(library), prompt],
    )
    if result.returncode not in (0, 1):
        raise fc.ContextError(f"confirmation failed with status {result.returncode}")
    return result.returncode == 0


def interactive():
    return sys.stdin.isatty() and sys.stdout.isatty()


def repository_context(path):
    """Return (context, source) from Git's marker, or None outside a repository."""
    inside = subprocess.run(["git", "-C", path, "rev-parse", "--git-dir"], text=True, capture_output=True)
    if inside.returncode != 0:
        if "not a git repository" in inside.stderr:
            return None
        message = (inside.stderr.strip() or "git failed").splitlines()[0]
        raise fc.ContextError(f"could not read the Git configuration: {message}")
    result = subprocess.run(["git", "-C", path, "config", "--show-scope", "--show-origin", "--get",
                             "dotfiles.context"], text=True, capture_output=True)
    if result.returncode == 1:
        return "personal", "no marker"
    if result.returncode != 0:
        message = (result.stderr.strip() or "git failed").splitlines()[0]
        raise fc.ContextError(f"could not read dotfiles.context: {message}")
    scope, _, rest = result.stdout.rstrip("\n").partition("\t")
    origin, _, value = rest.partition("\t")
    if value not in fc.KINDS:
        raise fc.ContextError(f"dotfiles.context must be work or personal, not {value!r} ({origin})")
    full = None
    if origin.startswith("file:"):
        location = origin[len("file:"):]
        full = os.path.realpath(location if location.startswith("/") else os.path.join(path, location))
    identities = {os.path.realpath(fc.identity_file(kind)) for kind in fc.KINDS}
    if full in identities:
        source = fc.display(full)
    elif scope in ("local", "worktree"):
        source = "repository setting"
    elif scope == "command":
        source = "git -c"
    else:
        source = fc.display(full) if full else origin
    return value, source


def existing_folder(text):
    path = os.path.abspath(os.path.expanduser(text or "."))
    if not os.path.isdir(path):
        raise fc.ContextError(f"not a folder: {text}")
    return os.path.normpath(path)


def print_rule_plan(plan):
    changes = fc.rule_changes(plan)
    if plan.migrated:
        output.note(f"{fc.display(fc.config_path())} will be created from the existing Git rules", indent=2)
    for sign, kind, path in changes:
        print(f"  {sign} {kind:<9} {fc.display(path)}")
    for kind in plan.markers:
        output.note(f"dotfiles.context = {kind} will be set in {fc.display(fc.identity_file(kind))}", indent=2)
    if plan.create_personal:
        output.note(f"{fc.display(fc.identity_file('personal'))} will be created from your global identity",
                    indent=2)
    for path in plan.loose:
        output.note(f"{fc.display(path)} will be made readable only by you", indent=2)
    if plan.block_changed:
        output.note(f"The Git rules in {fc.display(fc.git_local())} will be regenerated", indent=2)


def report(done):
    for line in done:
        print(f"  {output.mark('ok')} {line}")


def status(args):
    path = existing_folder(args.path)
    plan = fc.build_plan()
    entries = plan.entries
    rule = fc.match(entries, path)
    output.section("Work context")
    output.context(fc.display(path))
    repository = repository_context(path)
    if repository:
        kind, source = repository
        output.row("info", "Context", f"{kind}  ({source})")
    else:
        kind = rule.kind if rule else "personal"
        output.row("info", "Context", f"{kind}  ({'folder rule' if rule else 'not listed'}; not a Git repository)")
    if rule:
        output.row("info", "Folder rule", f"{rule.kind} {fc.display(rule.path)}")
    else:
        output.row("info", "Folder rule", "none; unlisted folders are personal")
    expected = rule.kind if rule else "personal"
    if repository and repository[0] != expected and repository[1] not in ("repository setting", "git -c"):
        output.row("warn", "Mismatch", f"Git says {repository[0]}, the folder list says {expected}")
    if plan.loose:
        output.row("warn", "Permissions", "readable by others; run work-context --apply")
    if plan.rules_pending:
        output.row("warn", "Git rules", "out of date; run work-context --apply")
    elif entries:
        output.row("ok", "Git rules", "up to date")
    return 0


def list_entries(args):
    plan = fc.build_plan()
    output.section("Folder contexts")
    output.context(fc.display(fc.config_path()))
    if not plan.entries:
        output.note("No folders listed; every folder is personal.", indent=2)
        return 0
    if plan.migrated:
        output.note("No file yet; these come from the existing Git rules, and work-context --apply saves them.",
                    indent=2)
    for entry in fc.rules(plan.entries):
        print(f"  {entry.kind:<9} {fc.display(entry.path)}")
    return 0


def change(args, new_text, title):
    plan = fc.build_plan(new_text, use_text=True)
    output.section(title)
    print_rule_plan(plan)
    if not fc.rule_changes(plan):
        output.note("No Git rule needed; your global identity already applies there", indent=2)
    if not args.yes:
        if not interactive():
            raise fc.ContextError("confirmation needs a terminal; pass --yes to apply")
        if not confirm("Apply these changes?"):
            print("Cancelled; nothing changed.")
            return 1
    report(fc.apply(plan, contexts_text=new_text))
    return 0


def set_context(args):
    kind = args.set
    path = fc.normalize(existing_folder(args.path))
    text = fc.base_text()
    current = next((entry for entry in (fc.parse(text) if text else []) if entry.path == path), None)
    if current and current.kind == kind:
        print(f"{fc.display(path)} is already listed as {kind}.")
        return 0
    return change(args, fc.set_entry(text, kind, path), "Set folder context")


def unset_context(args):
    path = fc.normalize(os.path.abspath(os.path.expanduser(args.path or ".")))
    text = fc.base_text()
    new_text = fc.unset_entry(text, path) if text is not None else None
    if new_text is None:
        print(f"{fc.display(path)} is not listed; nothing changed. Only exact entries can be removed.")
        return 0
    return change(args, new_text, "Remove folder context")


def apply_rules(args):
    plan = fc.build_plan()
    if not plan.changed:
        if not args.quiet:
            print(f"  {output.mark('ok')} Git rules are up to date")
        return 0
    if plan.needs_confirmation and not args.yes:
        if not interactive():
            print(f"  {output.mark('warn')} Git rules need a first confirmation; "
                  "run work-context --apply in a terminal")
            return 0
        output.section("Apply folder contexts")
        print_rule_plan(plan)
        if not confirm("Apply these changes?"):
            print("Cancelled; nothing changed.")
            return 1
    report(fc.apply(plan))
    return 0


def main():
    parser = Parser(
        prog="work-context",
        usage="work-context [PATH] | --list | --set work|personal [PATH] | --unset [PATH] | --apply",
        description=command_help.description("work-context"),
        epilog=command_help.help_epilog("work-context"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("path", nargs="?", help="Folder to show or change (default: current folder)")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("-l", "--list", action="store_true", help="List the folder contexts")
    actions.add_argument("-s", "--set", choices=fc.KINDS, metavar="KIND",
                         help="List the folder as work or personal")
    actions.add_argument("-u", "--unset", action="store_true", help="Remove the folder's own entry")
    actions.add_argument("-a", "--apply", action="store_true",
                         help="Regenerate the Git rules from the folder contexts")
    parser.add_argument("-y", "--yes", action="store_true", help="Apply without asking")
    parser.add_argument("-q", "--quiet", action="store_true", help="With --apply, print only changes")
    args = parser.parse_args()
    if args.list and args.path:
        parser.error("--list takes no folder")
    if args.apply and args.path:
        parser.error("--apply takes no folder")
    if args.quiet and not args.apply:
        parser.error("--quiet works only with --apply")
    if args.yes and not (args.set or args.unset or args.apply):
        parser.error("--yes works only with --set, --unset or --apply")
    try:
        if args.list:
            return list_entries(args)
        if args.set:
            return set_context(args)
        if args.unset:
            return unset_context(args)
        if args.apply:
            return apply_rules(args)
        return status(args)
    except fc.ContextError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
