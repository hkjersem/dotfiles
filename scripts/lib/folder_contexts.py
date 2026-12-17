#!/usr/bin/env python3
"""Folder contexts: the machine-local work/personal folder list and the Git rules made from it.

`~/.config/dotfiles/folder-contexts` holds one `work <path>` or `personal <path>` per line.
The most specific folder wins. The Git rules live in the managed block of `~/.gitconfig_local`
as `includeIf.gitdir` entries pointing at `~/.gitconfig_local_work` or `_personal`, which
also carry the `dotfiles.context` marker.

The command line is internal, for setup-git-local.sh:
  folder_contexts.py check               validate the file and ~/.gitconfig_local
  folder_contexts.py work-entries        print work folders, one per line
  folder_contexts.py add [--check] KIND PATH ...
                                         add or replace entries in one write (--check validates only)
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

KINDS = ("work", "personal")
BEGIN = "# --- BEGIN setup-git-local.sh ---"
END = "# --- END setup-git-local.sh ---"
GENERATED = "# Generated from ~/.config/dotfiles/folder-contexts; change it with work-context."
HEADER = (
    "# Folder contexts for Git identity and agent homes: one \"work <path>\" or\n"
    "# \"personal <path>\" per line; the most specific folder wins. Edit with work-context.\n"
)
INCLUDE_PREFIX = "includeif.gitdir:"


class ContextError(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    kind: str
    path: str
    line: int = 0


def home():
    return os.environ["HOME"]


def config_path():
    return Path(home()) / ".config/dotfiles/folder-contexts"


def git_local():
    return Path(home()) / ".gitconfig_local"


def identity_file(kind):
    return Path(home()) / f".gitconfig_local_{kind}"


def display(path):
    path = str(path)
    root = home().rstrip("/")
    if path == root:
        return "~"
    if path.startswith(root + "/"):
        return "~/" + path[len(root) + 1:]
    return path


def normalize(text):
    if text == "~":
        path = home()
    elif text.startswith("~/"):
        path = home().rstrip("/") + "/" + text[2:]
    elif text.startswith("/"):
        path = text
    else:
        raise ContextError(f"use an absolute folder or one starting with ~/: {text}")
    path = os.path.normpath(path)
    if path.startswith("//"):
        path = "/" + path.lstrip("/")
    if set("*?[\\") & set(path):
        raise ContextError(f"folder must not contain *, ?, [ or \\: {text}")
    return path


def parse(text, source=None):
    source = source or display(config_path())
    entries, seen = [], {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or parts[0] not in KINDS:
            raise ContextError(f"{source} line {number}: expected \"work <path>\" or \"personal <path>\"")
        try:
            path = normalize(parts[1].strip())
        except ContextError as error:
            raise ContextError(f"{source} line {number}: {error}") from None
        if path in seen:
            raise ContextError(f"{source} line {number}: {display(path)} is already listed on line {seen[path]}")
        seen[path] = number
        entries.append(Entry(parts[0], path, number))
    return entries


def read_text(path):
    if not path.exists() and not path.is_symlink():
        return None
    if not path.is_file():
        raise ContextError(f"{display(path)} is not a regular file")
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise ContextError(f"could not read {display(path)}: {error}") from None


def load():
    text = read_text(config_path())
    return (None, []) if text is None else (text, parse(text))


def match(entries, path):
    candidates = {os.path.abspath(path), os.path.realpath(path)}
    best = None
    for entry in entries:
        for root in {entry.path, os.path.realpath(entry.path)}:
            prefix = root if root.endswith("/") else root + "/"
            if any(candidate == root or candidate.startswith(prefix) for candidate in candidates):
                if best is None or len(root) > best[0]:
                    best = (len(root), entry)
    return best[1] if best else None


def repository_context(path):
    """Return (context, source) from Git's marker, or None outside a repository."""
    inside = subprocess.run(["git", "-C", path, "rev-parse", "--git-dir"], text=True, capture_output=True)
    if inside.returncode != 0:
        if "not a git repository" in inside.stderr:
            return None
        message = (inside.stderr.strip() or "git failed").splitlines()[0]
        raise ContextError(f"could not read the Git configuration: {message}")
    result = subprocess.run(["git", "-C", path, "config", "--show-scope", "--show-origin", "--get",
                             "dotfiles.context"], text=True, capture_output=True)
    if result.returncode == 1:
        return "personal", "no marker"
    if result.returncode != 0:
        message = (result.stderr.strip() or "git failed").splitlines()[0]
        raise ContextError(f"could not read dotfiles.context: {message}")
    scope, _, rest = result.stdout.rstrip("\n").partition("\t")
    origin, _, value = rest.partition("\t")
    if value not in KINDS:
        raise ContextError(f"dotfiles.context must be work or personal, not {value!r} ({origin})")
    full = None
    if origin.startswith("file:"):
        location = origin[len("file:"):]
        full = os.path.realpath(location if location.startswith("/") else os.path.join(path, location))
    identities = {os.path.realpath(identity_file(kind)) for kind in KINDS}
    if full in identities:
        source = display(full)
    elif scope in ("local", "worktree"):
        source = "repository setting"
    elif scope == "command":
        source = "git -c"
    else:
        source = display(full) if full else origin
    return value, source


def git(*args, check=True):
    result = subprocess.run(["git", *map(str, args)], text=True, capture_output=True)
    if check and result.returncode != 0:
        message = (result.stderr.strip() or f"git exited with status {result.returncode}").splitlines()[0]
        raise ContextError(message)
    return result


def depth(path):
    return path.rstrip("/").count("/")


def rules(entries):
    return sorted(entries, key=lambda entry: (depth(os.path.realpath(entry.path)), entry.path))


def spellings(path):
    """The configured folder and, when it differs, its physical path; Git may match either."""
    real = os.path.realpath(path)
    return [path] if real == path else [path, real]


def inside(path, root):
    """Whether `path` lies strictly inside `root`, under either's listed or physical spelling."""
    return any(candidate != base and candidate.startswith(base.rstrip("/") + "/")
               for candidate in spellings(path) for base in spellings(root))


def rule_entries(entries):
    """Entries that need a Git include: work folders and personal exceptions beneath one.

    A top-level personal entry only lists a folder; the global identity already applies there.
    """
    works = [entry.path for entry in entries if entry.kind == "work"]
    return [entry for entry in entries
            if entry.kind == "work" or any(inside(entry.path, work) for work in works)]


def render_block(entries):
    kinds = {}
    for entry in rule_entries(entries):
        for spelling in spellings(entry.path):
            if kinds.setdefault(spelling, entry).kind != entry.kind:
                raise ContextError(f"{display(kinds[spelling].path)} and {display(entry.path)} are the same "
                                   "folder but listed as different contexts")
    with tempfile.TemporaryDirectory(prefix="folder-contexts.") as directory:
        block = Path(directory) / "block"
        block.write_text("")
        for entry in rules(rule_entries(entries)):
            for spelling in spellings(entry.path):
                root = spelling if spelling.endswith("/") else spelling + "/"
                git("config", "--file", block, "--add", f"includeIf.gitdir:{root}.path",
                    f"~/.gitconfig_local_{entry.kind}")
        body = block.read_text()
    return f"{BEGIN}\n{GENERATED}\n{body}{END}\n"


def split_block(text):
    lines = text.splitlines(keepends=True)
    begins = [index for index, line in enumerate(lines) if line.rstrip("\n") == BEGIN]
    ends = [index for index, line in enumerate(lines) if line.rstrip("\n") == END]
    if not begins and not ends:
        return lines, None
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        raise ContextError(f"could not replace the managed block in {display(git_local())}; "
                           "check for missing or duplicate markers")
    return lines, (begins[0], ends[0])


def current_block(text):
    if text is None:
        return None
    lines, bounds = split_block(text)
    return None if bounds is None else "".join(lines[bounds[0]:bounds[1] + 1])


def replace_block(text, block):
    if text is None:
        return block
    lines, bounds = split_block(text)
    if bounds is None:
        separator = "" if not text or text.endswith("\n") else "\n"
        return text + separator + ("\n" if text else "") + block
    return "".join(lines[:bounds[0]]) + block + "".join(lines[bounds[1] + 1:])


def block_entries(block):
    """Return the folder entries a managed block (generated or from older setups) expresses."""
    if block is None:
        return []
    with tempfile.TemporaryDirectory(prefix="folder-contexts.") as directory:
        path = Path(directory) / "block"
        path.write_text(block)
        result = git("config", "--file", path, "--null", "--list", check=False)
    if result.returncode != 0:
        raise ContextError(f"the managed block in {display(git_local())} is not valid Git configuration")
    targets = {}
    for kind in KINDS:
        targets[f"~/.gitconfig_local_{kind}"] = kind
        targets[str(identity_file(kind))] = kind
    entries = []
    for item in filter(None, result.stdout.split("\0")):
        key, _, value = item.partition("\n")
        if not (key.startswith(INCLUDE_PREFIX) and key.endswith(".path") and value in targets):
            raise ContextError(f"unrecognised setting in the managed block of {display(git_local())}: {key}; "
                               "move it outside the block or add the folder with work-context --set")
        pattern = key[len(INCLUDE_PREFIX):-len(".path")]
        try:
            path = normalize(pattern.rstrip("/") or "/")
        except ContextError as error:
            raise ContextError(f"unrecognised rule in {display(git_local())}: {error}") from None
        entries.append(Entry(targets[value], path))
    kinds = {}
    for entry in entries:
        if kinds.setdefault(entry.path, entry.kind) != entry.kind:
            raise ContextError(f"the managed block in {display(git_local())} lists {display(entry.path)} "
                               "as both work and personal; remove one rule first")
    unique = [Entry(kind, path) for path, kind in kinds.items()]
    # Drop the physical spelling generated for another entry of the same kind.
    return [entry for entry in unique
            if not any(other.path != entry.path and other.kind == entry.kind
                       and os.path.realpath(other.path) == entry.path for other in unique)]


def rule_set(entries):
    return {(entry.kind, entry.path) for entry in entries}


def serialize(entries):
    return HEADER + "".join(entry_line(entry.kind, entry.path) + "\n" for entry in rules(entries))


@dataclass
class Plan:
    text: str | None = None
    entries: list = field(default_factory=list)
    migrated: bool = False
    old_entries: list = field(default_factory=list)
    old_local: str | None = None
    new_local: str | None = None
    first: bool = False
    markers: list = field(default_factory=list)
    create_personal: bool = False
    loose: list = field(default_factory=list)

    @property
    def block_changed(self):
        return self.new_local is not None and self.new_local != self.old_local

    @property
    def rules_changed(self):
        return rule_set(rule_entries(self.entries)) != rule_set(self.old_entries)

    @property
    def rules_pending(self):
        return self.migrated or self.block_changed or bool(self.markers) or self.create_personal

    @property
    def changed(self):
        return self.rules_pending or bool(self.loose)

    @property
    def needs_confirmation(self):
        return self.first and (self.migrated or self.rules_changed or bool(self.markers)
                               or self.create_personal)


def global_identity():
    values = []
    for key in ("user.name", "user.email"):
        result = git("config", "--global", "--get", key, check=False)
        if result.returncode != 0 or not result.stdout.strip():
            raise ContextError("personal folders need your global Git identity: "
                               f"set it with git config --global {key}")
        values.append(result.stdout.rstrip("\n"))
    return values


def identity_plan(plan):
    for kind in sorted({entry.kind for entry in rule_entries(plan.entries)}):
        path = identity_file(kind)
        if not path.exists() and not path.is_symlink():
            if kind == "work":
                raise ContextError("work folders need a work identity; run "
                                   "bash ~/.dotfiles/scripts/setup-git-local.sh first")
            global_identity()
            plan.create_personal = True
            continue
        if not path.is_file():
            raise ContextError(f"{display(path)} is not a regular file")
        if git("config", "--file", path, "--get", "user.email", check=False).returncode != 0:
            raise ContextError(f"{display(path)} has no user.email")
        marker = git("config", "--file", path, "--get-all", "dotfiles.context", check=False)
        if marker.returncode not in (0, 1):
            raise ContextError(f"could not read {display(path)}")
        if marker.stdout != f"{kind}\n":
            plan.markers.append(kind)


def private(path):
    return not path.exists() or path.stat().st_mode & 0o077 == 0


def loose_files(plan):
    candidates = [config_path(), git_local()] + [identity_file(kind) for kind in KINDS]
    return [path for path in candidates if path.is_file() and not private(path)]


def check_local(text):
    if text is None:
        return
    with tempfile.TemporaryDirectory(prefix="folder-contexts.") as directory:
        path = Path(directory) / "local"
        path.write_text(text)
        if git("config", "--file", path, "--list", check=False).returncode != 0:
            raise ContextError(f"{display(git_local())} is not valid Git configuration")


def build_plan(text=None, use_text=False, check_identities=True):
    """Plan the Git rule changes for the folder-contexts file, or `text` when `use_text` is set."""
    if not use_text:
        text, entries = load()
    else:
        entries = parse(text) if text is not None else []
    old_local = read_text(git_local())
    check_local(old_local)
    old_block = current_block(old_local)
    plan = Plan(text=text, entries=entries, old_local=old_local)
    plan.old_entries = block_entries(old_block)
    if text is None and not use_text and plan.old_entries:
        plan.text = serialize(plan.old_entries)
        plan.entries = parse(plan.text)
        plan.migrated = True
    plan.loose = loose_files(plan)
    if not rule_entries(plan.entries) and not plan.old_entries:
        return plan
    plan.first = old_block is None or GENERATED not in old_block
    plan.new_local = replace_block(old_local, render_block(plan.entries))
    check_local(plan.new_local)
    if check_identities:
        identity_plan(plan)
    return plan


def entry_line(kind, path):
    return f"{kind} {display(path)}"


def set_entry(text, kind, path):
    """Return the file text with `path` set to `kind`, replacing an existing entry for it."""
    entries = parse(text) if text is not None else []
    existing = next((entry for entry in entries if entry.path == path), None)
    if text is None:
        return HEADER + entry_line(kind, path) + "\n"
    lines = text.splitlines(keepends=True)
    if existing:
        ending = "\n" if lines[existing.line - 1].endswith("\n") else ""
        lines[existing.line - 1] = entry_line(kind, path) + ending
        return "".join(lines)
    return text + ("" if not text or text.endswith("\n") else "\n") + entry_line(kind, path) + "\n"


def unset_entry(text, path):
    entries = parse(text) if text is not None else []
    existing = next((entry for entry in entries if entry.path == path), None)
    if existing is None:
        return None
    lines = text.splitlines(keepends=True)
    del lines[existing.line - 1]
    return "".join(lines)


def write_atomic(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def apply(plan, contexts_text=None):
    """Write the planned changes, and `contexts_text` as the new folder list.

    Identity files come first and the Git rules last, so a failure part-way leaves rules that
    `work-context --apply` can regenerate. Returns lines describing what changed.
    """
    done = []
    try:
        if plan.create_personal:
            name, email = global_identity()
            path = identity_file("personal")
            with tempfile.TemporaryDirectory(prefix="folder-contexts.", dir=home()) as directory:
                staged = Path(directory) / "personal"
                git("config", "--file", staged, "user.name", name)
                git("config", "--file", staged, "user.email", email)
                git("config", "--file", staged, "dotfiles.context", "personal")
                os.chmod(staged, 0o600)
                os.replace(staged, path)
            done.append(f"Created {display(path)} from your global identity")
        for kind in plan.markers:
            path = identity_file(kind)
            git("config", "--file", path, "--replace-all", "dotfiles.context", kind)
            done.append(f"Set dotfiles.context = {kind} in {display(path)}")
        for path in plan.loose:
            os.chmod(path, 0o600)
            done.append(f"Made {display(path)} readable only by you")
        if contexts_text is not None:
            write_atomic(config_path(), contexts_text, 0o600)
            done.append(f"Updated {display(config_path())}")
        elif plan.migrated:
            write_atomic(config_path(), plan.text, 0o600)
            done.append(f"Created {display(config_path())} from the existing Git rules")
        if plan.block_changed:
            write_atomic(git_local(), plan.new_local, 0o600)
            done.append(f"Updated the Git rules in {display(git_local())}")
    except OSError as error:
        raise ContextError(f"could not save: {error}") from None
    return done


def rule_changes(plan):
    old, new = rule_set(plan.old_entries), rule_set(rule_entries(plan.entries))
    lines = [("+", kind, path) for kind, path in sorted(new - old, key=lambda item: item[1])]
    lines += [("-", kind, path) for kind, path in sorted(old - new, key=lambda item: item[1])]
    return lines


def add_entries(pairs, dry):
    """Add entries in one write; personal entries given with work ones must lie strictly inside one."""
    entries = [Entry(kind, normalize(path)) for kind, path in pairs]
    works = [entry.path for entry in entries if entry.kind == "work"]
    for entry in entries:
        if works and entry.kind == "personal" and not any(inside(entry.path, work) for work in works):
            raise ContextError(f"{display(entry.path)} is not inside the work folder")
    text = base_text()
    for entry in entries:
        text = set_entry(text, entry.kind, entry.path)
    parse(text)
    if not dry:
        write_atomic(config_path(), text, 0o600)


def base_text():
    """The folder list, or the one the older managed block expresses when there is no file yet."""
    text, _ = load()
    if text is None:
        entries = block_entries(current_block(read_text(git_local())))
        if entries:
            return serialize(entries)
    return text


def main(argv):
    try:
        if argv == ["check"]:
            build_plan(check_identities=False)
            return 0
        if argv == ["work-entries"]:
            text, entries = load()
            if text is None:
                entries = block_entries(current_block(read_text(git_local())))
            for entry in rules(entries):
                if entry.kind == "work":
                    print(display(entry.path))
            return 0
        if argv[:1] == ["add"]:
            dry = argv[1:2] == ["--check"]
            pairs = argv[2:] if dry else argv[1:]
            if pairs and len(pairs) % 2 == 0 and all(kind in KINDS for kind in pairs[::2]):
                add_entries(list(zip(pairs[::2], pairs[1::2])), dry)
                return 0
    except ContextError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print("Usage: folder_contexts.py check | work-entries | add [--check] KIND PATH [KIND PATH ...]",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
