#!/usr/bin/env python3
"""Keep Copilot's clean home in step on work Macs; run by setup and dotfiles-update, and by the audit with --check.

The clean home serves Copilot sessions in personal and unlisted folders (see scripts/lib/copilot_homes.py).
This script owns three things in it, and leaves everything else alone:

- settings.json `skillDirectories`: ~/.agents/skills and the personal collection, never the work collection;
  other entries the user added stay. Preferences stay the same in both homes; the latest change wins.
- mcp-config.json: the servers declared in agents/mcp/personal.json replace entries of the same name;
  other servers stay and are reported.
- hooks/agent-awake.json: a copy of the work home's, present only while agent-awake is installed there.
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
LIB = Path(__file__).resolve().parent / "lib"
sys.path.insert(0, str(LIB))
import command_help  # noqa: E402
import copilot_homes  # noqa: E402
import output  # noqa: E402
from run_cadence import state_dir  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DECLARATION = REPO / "agents/mcp/personal.json"
COLLECTIONS = Path.home() / ".local/share/dotfiles"
GLOBAL_SKILLS = Path.home() / ".agents/skills"
WORK_SKILLS = COLLECTIONS / "work-skills/.agents/skills"
PERSONAL_SKILLS = COLLECTIONS / "personal-skills/.agents/skills"
HOOK = Path("hooks/agent-awake.json")
# Preferences kept the same in both homes.
PREFERENCES = ("colorMode", "theme", "footer", "renderMarkdown", "includeCoAuthoredBy", "defaultPermissionMode")
MISSING = object()
NAV_INSTRUCTIONS = Path.home() / ".copilot/.github/instructions"


class SyncError(Exception):
    pass


def display(path):
    text = str(path)
    home = str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


def read_json(path):
    """The JSON object in path, or {} when it does not exist."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise SyncError(f"could not read {display(path)}: {error.strerror}") from None
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as error:
        raise SyncError(f"{display(path)} is not valid JSON ({error}); fix or remove it") from None
    if not isinstance(data, dict):
        raise SyncError(f"{display(path)} must hold a JSON object")
    return data


def write_json(path, data, expected=None):
    """Replace path atomically; with expected, only if it still holds what was read."""
    if path.is_symlink():
        raise SyncError(f"{display(path)} is a symbolic link; not rewriting it")
    if expected is not None and read_json(path) != expected:
        raise SyncError(f"{display(path)} changed while syncing; run the sync again")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w") as file:
            file.write(json.dumps(data, indent=2) + "\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def same_path(entry, path):
    """Whether entry names path, also through a symbolic link."""
    return isinstance(entry, str) and os.path.realpath(os.path.expanduser(entry)) == os.path.realpath(path)


def wanted_directories():
    return [GLOBAL_SKILLS] + ([PERSONAL_SKILLS] if PERSONAL_SKILLS.is_dir() else [])


def skill_directories(current):
    wanted = wanted_directories()
    kept = [entry for entry in current if not same_path(entry, WORK_SKILLS)
            and not any(same_path(entry, path) for path in wanted)]
    return [str(path) for path in wanted] + kept


def preferences_base():
    """The preferences both homes had after the last sync."""
    return state_dir() / "copilot-preferences.json"


def modified(path):
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def merged_preference(key, work, clean, base, work_newer):
    """The value that changed since the last sync wins; when both changed, the newer file's."""
    ours, theirs, before = work.get(key, MISSING), clean.get(key, MISSING), base.get(key, MISSING)
    if ours == theirs or theirs == before:
        return ours
    if ours == before:
        return theirs
    return ours if work_newer else theirs


def planned_settings(clean, work):
    """(current, planned) settings for the clean and work homes, and the new preferences base."""
    clean_current = read_json(clean / "settings.json")
    work_current = read_json(work / "settings.json")
    base = read_json(preferences_base())
    directories = clean_current.get("skillDirectories", [])
    if not isinstance(directories, list):
        raise SyncError(f"skillDirectories in {display(clean / 'settings.json')} must be a list")
    clean_settings, work_settings, merged = dict(clean_current), dict(work_current), {}
    clean_settings["skillDirectories"] = skill_directories(directories)
    work_newer = modified(work / "settings.json") >= modified(clean / "settings.json")
    for key in PREFERENCES:
        value = merged_preference(key, work_current, clean_current, base, work_newer)
        for settings in (clean_settings, work_settings):
            if value is MISSING:
                settings.pop(key, None)
            else:
                settings[key] = value
        if value is not MISSING:
            merged[key] = value
    return (clean_current, clean_settings), (work_current, work_settings), merged


def planned_mcp(clean):
    declared = read_json(DECLARATION).get("mcpServers")
    if not isinstance(declared, dict) or not declared:
        raise SyncError(f"{display(DECLARATION)} declares no mcpServers")
    current = read_json(clean / "mcp-config.json")
    servers = current.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise SyncError(f"mcpServers in {display(clean / 'mcp-config.json')} must be an object")
    config = dict(current)
    config["mcpServers"] = {**servers, **declared}
    return current, config, sorted(set(servers) - set(declared))


def hook_state(clean, work):
    """(wanted, present): the work home's hook text, or None, and the clean home's."""
    def text(path):
        try:
            return path.read_text()
        except FileNotFoundError:
            return None
    return text(work / HOOK), text(clean / HOOK)


def sync(dry_run, quiet):
    if not copilot_homes.switching():
        if not quiet:
            output.note("Not a work Mac; every Copilot session uses ~/.copilot.", indent=0)
        return 0
    work, clean = copilot_homes.work_home(), copilot_homes.clean_home()
    if not work.is_dir():
        if not quiet:
            output.note("Copilot has not been set up yet (~/.copilot is missing).", indent=0)
        return 0
    changes = []
    created = not clean.is_dir()
    if created:
        changes.append(f"created {display(clean)}")
        if not dry_run:
            clean.mkdir(mode=0o700, parents=True)
    (current, settings), (work_current, work_settings), merged = planned_settings(clean, work)
    if settings != current:
        changes.append("settings.json: skill folders and preferences")
        if not dry_run:
            write_json(clean / "settings.json", settings, current)
    if work_settings != work_current:
        changes.append(f"{display(work / 'settings.json')}: preferences changed in the clean home")
        if not dry_run:
            write_json(work / "settings.json", work_settings, work_current)
    if not dry_run and read_json(preferences_base()) != merged:
        write_json(preferences_base(), merged)
    current, config, undeclared = planned_mcp(clean)
    if config != current:
        changes.append(f"mcp-config.json: {len(config['mcpServers']) - len(undeclared)} declared server(s)")
        if not dry_run:
            write_json(clean / "mcp-config.json", config)
    wanted, present = hook_state(clean, work)
    if wanted != present:
        changes.append("hooks/agent-awake.json " + ("copied" if wanted is not None else "removed"))
        if not dry_run:
            if wanted is None:
                (clean / HOOK).unlink()
            else:
                (clean / HOOK).parent.mkdir(mode=0o700, exist_ok=True)
                shutil.copyfile(work / HOOK, clean / HOOK)
    verb = "would change" if dry_run else "changed"
    if quiet:
        print(f"Copilot clean home: {f'{len(changes)} change(s)' if changes else 'up to date'}")
    else:
        if dry_run:
            output.dry_run()
        output.section("Copilot clean home")
        output.context(display(clean))
        for change in changes:
            print(f"  {output.mark('ok')} {verb}: {change}")
        if not changes:
            print(f"  {output.mark('ok')} up to date")
    for name in undeclared:
        print(f"  {output.mark('info')} {name}: MCP server not in {display(DECLARATION)}; left in place")
    if created and not dry_run:
        print(f"  {output.mark('info')} The first Copilot session in a personal folder asks you to log in "
              "(/login). cplt sessions use $GITHUB_TOKEN.")
    return 0


def cplt_reads_collections():
    """None without cplt, else whether its allow.read covers the skill collections."""
    if not shutil.which("cplt"):
        return None
    result = subprocess.run(["cplt", "config", "get", "allow.read"], text=True, capture_output=True)
    if result.returncode != 0:
        return False
    entries = [entry.strip().strip("'\"") for entry in result.stdout.strip().strip("[]").split(",")]
    target = str(COLLECTIONS)
    return any(target == os.path.normpath(os.path.expanduser(entry))
               or target.startswith(os.path.normpath(os.path.expanduser(entry)) + "/")
               for entry in entries if entry)


def copilot_has_work_flag():
    if not shutil.which("copilot"):
        return False
    result = subprocess.run(["copilot", "--help"], text=True, capture_output=True, stdin=subprocess.DEVNULL)
    return re.search(r"^\s*(-\w, )?--work\b", result.stdout, re.MULTILINE) is not None


def check():
    """Print one `<ok|warn|info>\\t<message>` line per finding, for the audit."""
    def say(kind, message):
        print(f"{kind}\t{message}")

    directories = os.environ.get("COPILOT_CUSTOM_INSTRUCTIONS_DIRS", "")
    if any(same_path(entry, NAV_INSTRUCTIONS) for entry in directories.split(",") if entry):
        say("warn", f"COPILOT_CUSTOM_INSTRUCTIONS_DIRS includes {display(NAV_INSTRUCTIONS)}, so every "
                    "Copilot session loads Nav Pilot's instructions; remove it from your shell configuration")
    try:
        switching = copilot_homes.switching()
    except copilot_homes.HomeError:
        return 0  # The audit's machine profile section reports an invalid profile.
    if not switching:
        return 0
    if copilot_has_work_flag():
        say("warn", "copilot --help now lists --work, which the copilot and cplt wrappers consume; "
                    "rename the wrapper flag")
    work, clean = copilot_homes.work_home(), copilot_homes.clean_home()
    if not work.is_dir():
        return 0
    if not clean.is_dir():
        say("warn", f"{display(clean)} is missing (run dotfiles-update)")
        return 0
    directories = read_json(clean / "settings.json").get("skillDirectories", [])
    if any(same_path(entry, WORK_SKILLS) for entry in directories):
        say("warn", "the clean home registers the work collection, so personal folders load work skills "
                    "(run dotfiles-update)")
    for path in wanted_directories():
        if not any(same_path(entry, path) for entry in directories):
            say("warn", f"the clean home does not register {display(path)} (run dotfiles-update)")
    if any(same_path(entry, PERSONAL_SKILLS) for entry in read_json(work / "settings.json").get(
            "skillDirectories", [])):
        say("warn", "~/.copilot registers the personal collection, so work folders load personal skills")
    _, config, undeclared = planned_mcp(clean)
    if config != read_json(clean / "mcp-config.json"):
        say("warn", "the clean home's MCP servers differ from agents/mcp/personal.json (run dotfiles-update)")
    for name in undeclared:
        say("info", f"clean home MCP server {name} is not in agents/mcp/personal.json")
    wanted, present = hook_state(clean, work)
    if wanted != present:
        say("warn", "the clean home's agent-awake hooks differ from ~/.copilot's (run dotfiles-update)")
    if cplt_reads_collections() is False:
        say("warn", "cplt cannot read the skill collections: add ~/.local/share/dotfiles to allow.read "
                    "in ~/.config/cplt/config.toml")
    say("ok", f"clean home {display(clean)}")
    return 0


class Parser(command_help.ArgumentParser):
    def format_help(self):
        return super().format_help().replace("usage:", "Usage:", 1)


def main(arguments):
    parser = Parser(
        prog="sync-copilot-clean-home.py",
        description="On work Macs, set up Copilot's clean home for personal and unlisted folders: skill "
                    "folders, the MCP servers in agents/mcp/personal.json and the agent-awake hooks. "
                    "Elsewhere it does nothing.",
        allow_abbrev=False,
    )
    parser.add_argument("-n", "--dry-run", action="store_true", help="show what would change")
    parser.add_argument("-q", "--quiet", action="store_true", help="print only a summary line")
    parser.add_argument("--check", action="store_true", help="report drift for the audit without changing files")
    options = parser.parse_args(arguments)
    try:
        return check() if options.check else sync(options.dry_run, options.quiet)
    except (SyncError, copilot_homes.HomeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
