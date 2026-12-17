"""Copilot CLI homes: the work home ~/.copilot and, on work Macs, a clean home for everything else.

A folder's context decides its home. Inside a Git repository the effective `dotfiles.context`
marker decides, and a repository without one is clean; outside a repository the folder-contexts
file decides, and an unlisted folder is clean. Personal and clean folders share the clean home.
Only work-profile Macs switch: elsewhere every session uses ~/.copilot. An exported COPILOT_HOME
always wins.
"""

import os
import stat
from pathlib import Path

WORK_RELATIVE = ".copilot"
CLEAN_RELATIVE = ".local/share/dotfiles/copilot-clean"


def work_home():
    return Path.home() / WORK_RELATIVE


def clean_home():
    return Path.home() / CLEAN_RELATIVE


class HomeError(Exception):
    pass


def machine_profile():
    """The machine profile, or None without one. An unreadable or invalid profile is an error."""
    path = Path.home() / ".config/dotfiles/profile"
    if not path.exists() and not path.is_symlink():
        return None
    try:
        value = path.read_text().rstrip("\n")
    except OSError as error:
        raise HomeError(f"could not read {path}: {error}") from None
    if value not in ("personal", "work"):
        raise HomeError("invalid machine profile. Run dotfiles-profile personal or dotfiles-profile work.")
    return value


def switching():
    return machine_profile() == "work"


def folder_context(path):
    """(context, reason) for a folder: work or personal, and what decided it."""
    import folder_contexts as fc

    try:
        repository = fc.repository_context(path)
        if repository:
            return repository
        rule = fc.match(fc.build_plan(check_identities=False).entries, path)
    except fc.ContextError as error:
        raise HomeError(str(error)) from None
    if rule:
        return rule.kind, f"folder rule {fc.display(rule.path)}"
    return "personal", "not listed"


def folder_exists(path):
    """True for an existing folder, False when it is gone. Any other status failure, such as
    denied access, raises, so an unreadable folder is never taken for a deleted one."""
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as error:
        raise HomeError(f"folder status unavailable: {error}") from None


def recorded_contexts(paths, progress=None):
    """Context of each chat's recorded start folder, or None when it is unknown.

    A folder that still exists is classified like folder_context. A deleted one has lost its Git
    marker, so only a folder rule decides; without one it matches neither context. The folder list
    is read once, however many folders are classified. progress, when given, is called with the
    number of folders done and the total before each one.
    """
    import folder_contexts as fc

    contexts, entries, paths = {}, None, set(paths)
    try:
        for done, path in enumerate(paths):
            if progress:
                progress(done, len(paths))
            if not path or not os.path.isabs(path):
                contexts[path] = None
                continue
            exists = folder_exists(path)
            repository = fc.repository_context(path) if exists else None
            if repository:
                contexts[path] = repository[0]
                continue
            if entries is None:
                entries = fc.build_plan(check_identities=False).entries
            rule = fc.match(entries, path)
            contexts[path] = rule.kind if rule else "personal" if exists else None
    except fc.ContextError as error:
        raise HomeError(str(error)) from None
    return contexts


def home_for(path, work=False):
    """The Copilot home a session started in this folder uses."""
    exported = os.environ.get("COPILOT_HOME")
    if exported:
        return Path(exported)
    if work or not switching():
        return work_home()
    return context_home(folder_context(path)[0])


def context_home(context):
    """The home for a work or personal folder on a Mac that switches homes."""
    return work_home() if context == "work" else clean_home()


def homes():
    """Copilot homes that exist, for reports: an exported COPILOT_HOME, then the work and clean homes."""
    found = []
    for home in (os.environ.get("COPILOT_HOME"), work_home(), clean_home()):
        if home and Path(home).is_dir() and Path(home) not in found:
            found.append(Path(home))
    return found


def chat_homes():
    """Homes whose chats clean-agents lists and cleans: one, unless this Mac switches homes."""
    exported = os.environ.get("COPILOT_HOME")
    if exported:
        return [Path(exported)]
    if not switching():
        return [work_home()]
    return [work_home()] + ([clean_home()] if clean_home().is_dir() else [])


def label(home):
    """Short name for a home in reports: work, clean, or its path."""
    return {work_home(): "work", clean_home(): "clean"}.get(Path(home), str(home))
