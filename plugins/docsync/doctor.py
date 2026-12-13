#!/usr/bin/env python3
"""doctor.py · is this copy of docsync whole, and will its hooks run on this seat?

Usage:  python3 doctor.py [--project DIR] [--json]
In a session: /docsync:docsync doctor (it runs scripts/docsync.py doctor).

Twelve checks, in this order, one line each. A line starts with ok, warn,
info or FAIL. The last line is "doctor: OK" (exit 0) or "doctor: N problem(s)"
(exit 1), N being the number of FAIL lines. warn and info never fail the run.

   1 plugin     .claude-plugin/plugin.json parses and names docsync
   2 version    the version in plugin.json; with a build manifest (MANIFEST.json)
                also the build date and the tree digest
   3 route      which folder Claude Code loads this copy from; a repository copy with
                a working folder below the repository root is a warn
   4 copies     a second copy (and which copy Claude Code loads), or a
                docsync hooks block in a settings file
   5 integrity  with a build manifest: every file of MANIFEST.json hashed: ok,
                eol-only, modified, missing, extra (an extra file is listed,
                never deleted)
   6 python     the launcher's own probe: python3, python, py (5 s each)
   7 shell      Windows only: Git Bash for the hooks, not the WSL launcher
   8 hooks      hooks/hooks.json parses; each named script exists and compiles
   9 dry run    mirror-guard.py must block a synthetic write into .docsync/
  10 catalog    the Atlassian tool names this release plans (from the manifest,
                or else from the version)
  11 project    the .docsync/ folder found from --project (default: the
                working folder); skipped when that folder is the plugin folder
  12 route notes two notes, printed for a repository copy only

A build manifest is optional, and the released plugin ships none. Without
MANIFEST.json, checks 2 and 5 print "info ... no build manifest", the version
is read from plugin.json, check 10 knows the tool names from that version, and
the run still ends "doctor: OK".

Text read from a file outside the plugin folder (the version of another
copy) and the values read from MANIFEST.json (version, date, digest) print as
a short safe token, and every line is one physical line: a repository under
review cannot add lines or instructions to the report.

No absolute path is ever printed (the output goes into pull request bodies
and teammates' transcripts). A path under the project folder prints as
<project>/..., one under the home folder as ~/..., any other as <other>/ plus
its last two segments. Check 7 prints the class of the shell, never a path.

The doctor reads and never writes. The hook dry run writes only into a temp
folder it creates and removes. Standard library only, no network, no
credential. It does not import scripts/docsync_lib.py, except in check 11
(inside try/except), so a broken copy still reports.

--json prints one object instead of the lines (exit code as above):
  doctor            1, the layout version of this object
  ok, problems      true or false; the number of FAIL lines
  plugin            {name, version, release, build_date, tree_sha256,
                     manifest}; null where the manifest does not say
  route             user-home, project, marketplace-cache, nested or folder
  checks            twelve of {n, id, level, text}; level is ok, warn, info
                    or FAIL
  integrity         {checked, counts, tree_sha256_computed, files}; counts
                    holds ok, eol-only, modified, missing, missing-optional,
                    invalid and extra; files is a list of {path, state,
                    optional}, sorted by path
  states of a file  ok, eol-only (equal after CRLF to LF), modified,
                    missing, invalid (an unsafe path in the manifest), extra

The user folder of Claude Code (the plugin cache, the user skills and the user
settings) is CLAUDE_CONFIG_DIR when that variable is set, else <home>/.claude.

Test hooks (environment variables): DOCSYNC_DOCTOR_HOME (the home folder),
DOCSYNC_DOCTOR_PATH (the PATH to search), DOCSYNC_DOCTOR_PLATFORM (for
example win32 or linux), DOCSYNC_DOCTOR_NO_PROBE (any value: check 6 is
skipped and check 9 uses the interpreter that runs the doctor). The same
four are arguments of run().
"""
import argparse
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

JSON_LAYOUT = 1
PROBE = "import sys; sys.exit(sys.version_info < (3, 8))"     # the launchers in hooks/hooks.json use the same probe
LAUNCHER_NAMES = ("python3", "python", "py")
PROBE_SECONDS = 5
DRY_RUN_SECONDS = 15
EXPECTED_HOOK_COMMANDS = 6
HOOK_SCRIPT = re.compile(r"(capture-atlassian|mirror-guard|publish-guard|agent-bash-guard|session-status)\.py")
COMMAND_SCRIPT = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/(hooks/[A-Za-z0-9_.\-]+\.py)")
SKIP_DIRS = {"__pycache__", ".git"}
SKIP_SUFFIXES = (".pyc", ".pyo")
MANIFEST_FILES = ("MANIFEST.json", "MANIFEST.sha256")
NAMES_SHOWN = 6
CHECK_IDS = ("plugin", "version", "route", "copies", "integrity", "python", "shell", "hooks", "dry-run",
             "catalog", "project", "route-notes")
WIN_DRIVE_PATH = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s\"')>,;]*")
POSIX_PATH = re.compile(r"(?<![\w.:~<>/-])/(?:[\w.~+@-]+/){2,}[\w.~+@-]*")


# ---------------------------------------------------------------- the digest and the hashes

def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_digest(pairs):
    """The export formula: sha256 over the sorted lines "<path> NUL <file sha256> newline" (UTF-8)."""
    h = hashlib.sha256()
    for path, file_hash in sorted(pairs):
        h.update((path + "\0" + file_hash + "\n").encode("utf-8"))
    return h.hexdigest()


# ---------------------------------------------------------------- paths: nothing absolute is printed

def _norm(path):
    return os.path.normcase(os.path.abspath(path)).replace("\\", "/").rstrip("/")


def is_under(path, root):
    p, r = _norm(path), _norm(root)
    return p == r or p.startswith(r + "/")


def _variants(path):
    forms = {_norm(path)}
    try:
        forms.add(_norm(os.path.realpath(path)))
    except (OSError, ValueError):
        pass
    return sorted(forms, key=len, reverse=True)


def find_exe(name, path, pathext=None):
    """The first file called name in the PATH string (with the Windows extensions), or None. No shell, no cwd."""
    if os.name == "nt":
        exts = [e for e in (pathext or ".COM;.EXE;.BAT;.CMD").split(";") if e]
        names = [name + e for e in exts]
    else:
        names = [name]
    for folder in (path or "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder:
            continue
        for candidate in names:
            full = os.path.join(folder, candidate)
            if os.path.isfile(full) and (os.name == "nt" or os.access(full, os.X_OK)):
                return full
    return None


def read_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8-sig"))


SAFE_TOKEN = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]*")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
LINE_LIMIT = 1000
NAME_LIMIT = 60


def token(value, limit=20):
    """A value read from a file (a version, a name, a date) as a short safe token: the leading run of [0-9A-Za-z.+-],
    at most limit characters, "..." when something was cut. Text from outside the plugin folder is data, not a line."""
    text = value.strip() if isinstance(value, str) else str(value)
    found = SAFE_TOKEN.match(text)
    if not found:
        return "unreadable"
    run = found.group(0)[:limit]
    return run + ("..." if len(run) < len(text) else "")


def one_line(text):
    """One physical line: every control character, CR and LF included, becomes a space; the length is capped."""
    text = CONTROL.sub(" ", text)
    return text if len(text) <= LINE_LIMIT else text[:LINE_LIMIT - 3] + "..."


def short_list(names, limit=NAMES_SHOWN):
    names = [n if len(n) <= NAME_LIMIT else n[:NAME_LIMIT - 3] + "..." for n in names]
    shown = ", ".join(names[:limit])
    return shown + (f", +{len(names) - limit} more" if len(names) > limit else "")


# ---------------------------------------------------------------- the context

class Ctx:
    def __init__(self, plugin, project, home, path, platform, probe, env):
        self.plugin = os.path.abspath(plugin)
        self.project = os.path.abspath(project)
        self.home = os.path.abspath(home)
        configured = (env or {}).get("CLAUDE_CONFIG_DIR")
        # Claude Code keeps the plugin cache, the user skills and the user settings here.
        self.config_dir = (os.path.abspath(os.path.expanduser(configured)) if configured
                           else os.path.join(self.home, ".claude"))
        self.path = path
        self.platform = platform
        self.probe = probe
        self.env = env
        self.roots = (("<project>", _variants(self.project)), ("~", _variants(self.home)))
        self.plugin_json = None
        self.manifest = None            # the parsed MANIFEST.json, or None
        self.manifest_error = None      # why it did not parse
        self.interpreter = None         # the executable that passed check 6
        self.route = "folder"
        self.below_root = False         # a repository copy, but the working folder is below the repository root
        self.integrity = {"checked": False, "counts": {}, "tree_sha256_computed": None, "files": []}
        self.load_manifest()

    def show(self, path):
        s = os.path.abspath(path).replace("\\", "/")
        n = _norm(s)
        for label, variants in self.roots:
            for v in variants:
                if n == v:
                    return label
                if n.startswith(v + "/"):
                    return label + s[len(v):]
        tail = [part for part in s.split("/") if part][-2:]
        return "<other>/" + "/".join(tail)

    def scrub(self, text):
        """The safety net: a path that reached a line some other way (an exception text) is made safe too."""
        for label, variants in self.roots:
            for v in variants:
                if len(v) > 3:
                    text = re.sub(r"(?<![\w/])" + re.escape(v) + r"(?!\w)", label, text.replace("\\", "/"),
                                  flags=re.I if os.name == "nt" else 0)
        text = WIN_DRIVE_PATH.sub(lambda m: self.show(m.group(0)), text)
        return POSIX_PATH.sub(lambda m: self.show(m.group(0)), text)

    def at(self, *parts):
        return os.path.join(self.plugin, *parts)

    def load_manifest(self):
        path = self.at("MANIFEST.json")
        if not os.path.isfile(path):
            return
        try:
            data = read_json(path)
            if not isinstance(data, dict) or not isinstance(data.get("files"), list):
                raise ValueError("no files list")
            self.manifest = data
        except (OSError, ValueError) as exc:
            self.manifest_error = f"{type(exc).__name__}: {exc}"

    def version(self):
        if self.manifest and self.manifest.get("version"):
            return token(self.manifest["version"])
        return token((self.plugin_json or {}).get("version") or "unknown")


# ---------------------------------------------------------------- the checks

def check_plugin(ctx):
    path = ctx.at(".claude-plugin", "plugin.json")
    if not os.path.isfile(path):
        return "FAIL", ("plugin: plugin.json missing: the copy dropped the .claude-plugin folder; "
                        "install the plugin again")
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        return "FAIL", f"plugin: .claude-plugin/plugin.json does not parse ({type(exc).__name__})"
    if not isinstance(data, dict) or data.get("name") != "docsync":
        name = data.get("name") if isinstance(data, dict) else None
        return "FAIL", f"plugin: .claude-plugin/plugin.json names '{token(name, 30)}', not 'docsync'"
    ctx.plugin_json = data
    return "ok", "plugin: .claude-plugin/plugin.json parses, name docsync"


def check_version(ctx):
    if ctx.manifest_error:
        return "FAIL", f"version: MANIFEST.json does not parse ({ctx.manifest_error})"
    declared = (ctx.plugin_json or {}).get("version")
    if ctx.manifest is None:
        if declared:
            return "info", f"version: no build manifest; docsync {token(declared)} read from plugin.json"
        if ctx.plugin_json is None:
            return "info", "version: unknown; plugin.json is not readable (see check 1)"
        return "FAIL", "version: plugin.json has no version"
    m = ctx.manifest
    version = str(m.get("version") or "")
    if declared and version and declared != version:
        return "FAIL", (f"version: plugin.json says {token(declared)} but MANIFEST.json says {token(version)}; "
                        "the copy is mixed")
    kind = "release" if m.get("release") else "dev build"
    built = token(str(m.get("build_date") or "unknown")[:10], 10)
    tree = token(str(m.get("tree_sha256") or "")[:12], 12) if m.get("tree_sha256") else ""
    return "ok", f"version: docsync {token(version or declared or 'unknown')} ({kind}), built {built}, tree {tree}..."


def project_skill_folders(ctx):
    """The .claude/skills folders of the project and of its ancestors, up to (not including) the home folder or the
    first folder that holds it. A session opened from a subfolder loads none of the ancestors' folders, but
    the copy sitting there is still this person's project copy, and the doctor must name it."""
    home = _variants(ctx.home)
    inside = is_under(ctx.project, ctx.plugin)          # run from the plugin folder: look from the copy's own place
    folders, here = [], os.path.abspath(ctx.plugin if inside else ctx.project)
    while _norm(here) not in home and not is_under(ctx.home, here):
        folders.append(os.path.join(here, ".claude", "skills"))
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    return folders


def classify_route(ctx):
    plugin = ctx.plugin
    real = os.path.realpath(plugin)
    skills = [("user-home", os.path.join(ctx.config_dir, "skills"))]
    skills += [("project", folder) for folder in project_skill_folders(ctx)]
    cache = os.path.join(ctx.config_dir, "plugins", "cache")
    ctx.below_root = False
    for label, folder in skills:
        for candidate in (plugin, real):
            if _norm(os.path.dirname(candidate)) in _variants(folder):
                repository = os.path.dirname(os.path.dirname(folder))
                ctx.below_root = (label == "project" and not is_under(ctx.project, ctx.plugin)
                                  and _norm(repository) != _norm(ctx.project))
                return label
    for candidate in (plugin, real):
        if any(is_under(candidate, v) for v in _variants(cache)):
            return "marketplace-cache"
    for label, folder in skills:
        if any(is_under(c, v) and _norm(c) not in _variants(folder) for c in (plugin, real) for v in _variants(folder)):
            return "nested"
    return "folder"


def check_route(ctx):
    ctx.route = classify_route(ctx)
    where = "this folder" if _norm(ctx.plugin) == _norm(ctx.project) else ctx.show(ctx.plugin)
    if ctx.route == "user-home":
        return "ok", f"route: user home ({where}); every repository on this seat loads it"
    if ctx.route == "project" and ctx.below_root:
        return "warn", ("route: this copy sits in a repository's .claude/skills folder, but the working folder is "
                        "below that repository root; a session opened from here loads nothing; open the repository root")
    if ctx.route == "project":
        return "ok", f"route: this repository ({where}); open the repository root to load it"
    if ctx.route == "marketplace-cache":
        return "ok", f"route: marketplace install ({where})"
    if ctx.route == "nested":
        return "warn", (f"route: {where} sits below a .claude/skills folder, not directly in it; "
                        "Claude Code finds .claude-plugin/ one level down only; copy the folder again")
    return "info", (f"route: {where} is not under .claude/skills or the plugin cache; "
                    "Claude Code loads this copy only with --plugin-dir")


def other_copies(ctx):
    """[(shown path, version, kind)] of every other folder holding a docsync plugin.json."""
    own = {_norm(ctx.plugin), _norm(os.path.realpath(ctx.plugin))}
    found, seen = [], set()

    def probe(folder, kind):
        manifest = os.path.join(folder, ".claude-plugin", "plugin.json")
        real = _norm(os.path.realpath(folder))
        if real in own or real in seen or not os.path.isfile(manifest):
            return False
        try:
            data = read_json(manifest)
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or data.get("name") != "docsync":
            return False
        seen.add(real)
        found.append((ctx.show(folder), token(data.get("version") or "unknown"), kind))
        return True

    bases = [("user-home", os.path.join(ctx.config_dir, "skills"))]
    bases += [("project", folder) for folder in project_skill_folders(ctx)]
    for kind, base in bases:
        try:
            children = sorted(os.listdir(base))
        except OSError:
            continue
        for child in children:
            probe(os.path.join(base, child), kind)
    cache = os.path.join(ctx.config_dir, "plugins", "cache")
    queue, visited = [(cache, 0)], 0
    while queue and visited < 400:
        folder, depth = queue.pop(0)
        try:
            children = sorted(os.listdir(folder))
        except OSError:
            continue
        for child in children:
            sub = os.path.join(folder, child)
            if not os.path.isdir(sub):
                continue
            visited += 1
            if not probe(sub, "marketplace-cache") and depth < 3:
                queue.append((sub, depth + 1))
    return found


def strings_in(value):
    """Every string inside a parsed JSON value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


def names_docsync_hook(command):
    """True when one command names a docsync hook script AND docsync itself: another tool may own a file of the same name."""
    return bool(HOOK_SCRIPT.search(command) and re.search(r"docsync", command, re.I))


def settings_with_hooks(ctx):
    """The settings files that carry a hook command naming a docsync hook script."""
    files = (os.path.join(ctx.project, ".claude", "settings.json"),
             os.path.join(ctx.project, ".claude", "settings.local.json"),
             os.path.join(ctx.config_dir, "settings.json"))
    hits = []
    for path in files:
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("utf-8-sig", errors="replace")
        except OSError:
            continue
        try:
            data = json.loads(text)
            block = data.get("hooks") if isinstance(data, dict) else None
            commands = list(strings_in(block)) if block else []
        except ValueError:
            commands = text.splitlines() if '"hooks"' in text else []     # a file that does not parse: line by line
        if any(names_docsync_hook(command) for command in commands):
            hits.append(ctx.show(path))
    return hits


LOAD_RANK = {"marketplace-cache": 0, "user-home": 1, "project": 2}
KIND_NAME = {"marketplace-cache": "marketplace", "user-home": "personal", "project": "project"}


def loaded_sentence(ctx, copies):
    """Which copy Claude Code loads when more than one docsync copy is on the seat.
    The order: --plugin-dir beats all, then a marketplace install, then the personal copy, then the project copy."""
    cands = [(kind, f"the {KIND_NAME[kind]} copy at {shown} (version {version})", f"the {KIND_NAME[kind]} copy")
             for shown, version, kind in copies]
    lead = ""
    if ctx.route in LOAD_RANK:
        cands.append((ctx.route, f"this copy ({KIND_NAME[ctx.route]}, version {ctx.version()})", "this copy"))
    elif ctx.route == "folder":
        lead = "this copy loads only with --plugin-dir, and then hides the others; without it "
    else:
        lead = "this copy is not loaded at all; "
    if not cands:
        return ""
    best = min(LOAD_RANK[kind] for kind, _, _ in cands)
    top = [c for c in cands if LOAD_RANK[c[0]] == best]
    if len(top) == 1:
        who = top[0][1]
    else:
        who = f"one of the {len(top)} {KIND_NAME[top[0][0]]} copies"
    if best == 0:
        who += " if it is installed (/plugin shows what is installed)"
    hidden = [c[2] for c in cands if LOAD_RANK[c[0]] != best]
    seen = []
    for name in hidden:
        if name not in seen:
            seen.append(name)
    tail = (" and hides " + " and ".join(seen)) if seen else ""
    return f"{lead}Claude Code loads {who}{tail}"


def check_copies(ctx):
    notes = []
    copies = other_copies(ctx)
    for shown, version, kind in copies:
        extra = " (a stale cache folder is harmless; /plugin shows what is installed)" if kind == "marketplace-cache" else ""
        notes.append(f"a second copy at {shown} (version {version}){extra}")
    if copies:
        notes.append(loaded_sentence(ctx, copies))
    for shown in settings_with_hooks(ctx):
        notes.append(f"a docsync hooks block in {shown}: the docsync hooks run twice on this seat; "
                     "remove it, the plugin carries its own hooks")
    if notes:
        return "warn", "copies: " + "; ".join(notes)
    return "ok", "copies: one copy, no docsync hooks block in the settings files"


def manifest_entries(ctx):
    """(path, sha256, optional) of every manifest file, and the entries that could not be used."""
    entries, bad = [], []
    for item in ctx.manifest["files"]:
        path = item.get("path") if isinstance(item, dict) else None
        digest = item.get("sha256") if isinstance(item, dict) else None
        parts = str(path).replace("\\", "/").split("/") if isinstance(path, str) else []
        if (not isinstance(path, str) or not isinstance(digest, str) or not path or path.startswith(("/", "\\"))
                or re.match(r"^[A-Za-z]:", path) or ".." in parts or "" in parts):
            bad.append(str(path))
            continue
        entries.append((path, digest.lower(), bool(item.get("optional"))))
    return entries, bad


def file_state(root, path, expected):
    full = os.path.join(root, *path.split("/"))
    if not os.path.isfile(full):
        return "missing"
    try:
        with open(full, "rb") as fh:
            data = fh.read()
    except OSError:
        return "modified"
    if sha256_bytes(data) == expected:
        return "ok"
    if b"\r\n" in data and sha256_bytes(data.replace(b"\r\n", b"\n")) == expected:
        return "eol-only"
    return "modified"


def walk_extras(root, known):
    extras = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            rel = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
            if rel in known or rel in MANIFEST_FILES or name.endswith(SKIP_SUFFIXES):
                continue
            extras.append(rel)
    return sorted(extras)


def sha256_list_disagreements(ctx, entries):
    path = ctx.at("MANIFEST.sha256")
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    listed = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})  (.+)$", line)
        if m:
            listed[m.group(2)] = m.group(1).lower()
    declared = {p: h for p, h, _ in entries}
    return sorted(p for p in set(listed) | set(declared) if listed.get(p) != declared.get(p))


OPTIONAL_FOLDERS = ("evals/", "golden-tasks/", "scripts/tests/", "hooks/tests/")


def optional_group(path):
    """The name of the optional folder (or file family) a missing optional file belongs to: never scripts/ or hooks/ as a whole."""
    for folder in OPTIONAL_FOLDERS:
        if path.startswith(folder):
            return folder
    if re.match(r"^skills/[^/]+/golden-task\.md$", path):
        return "skills/*/golden-task.md"
    return path.rsplit("/", 1)[0] + "/" if "/" in path else path


def check_integrity(ctx):
    if ctx.manifest_error:
        return "info", "integrity: not checked, MANIFEST.json does not parse (see check 2)"
    if ctx.manifest is None:
        return "info", "integrity: no build manifest, so no file is compared"
    entries, bad = manifest_entries(ctx)
    files, groups = [], {"modified": [], "eol-only": [], "missing": [], "optional-missing": []}
    for path, digest, optional in entries:
        state = file_state(ctx.plugin, path, digest)
        files.append({"path": path, "state": state, "optional": optional})
        if state == "missing" and optional:
            groups["optional-missing"].append(path)
        elif state != "ok":
            groups[state].append(path)
    for path in bad:
        files.append({"path": path, "state": "invalid", "optional": False})
    extras = walk_extras(ctx.plugin, {p for p, _, _ in entries})
    for path in extras:
        files.append({"path": path, "state": "extra", "optional": False})
    files.sort(key=lambda f: f["path"])
    counts = {"ok": sum(1 for f in files if f["state"] == "ok"), "eol-only": len(groups["eol-only"]),
              "modified": len(groups["modified"]), "missing": len(groups["missing"]),
              "missing-optional": len(groups["optional-missing"]), "invalid": len(bad), "extra": len(extras)}
    computed = tree_digest((p, h) for p, h, _ in entries)
    ctx.integrity = {"checked": True, "counts": counts, "tree_sha256_computed": computed, "files": files}

    fail, warn = [], []
    if groups["modified"]:
        fail.append(f"{len(groups['modified'])} modified ({short_list(groups['modified'])}); "
                    "a modified file is a local edit; install the plugin again to restore it")
    if groups["missing"]:
        fail.append(f"{len(groups['missing'])} missing ({short_list(groups['missing'])})")
    if bad:
        fail.append(f"{len(bad)} unsafe path(s) in MANIFEST.json")
    disagree = sha256_list_disagreements(ctx, entries)
    if disagree is None:
        warn.append("MANIFEST.sha256 is missing")
    elif disagree:
        fail.append(f"MANIFEST.sha256 and MANIFEST.json disagree on {len(disagree)} file(s) ({short_list(disagree)})")
    if groups["eol-only"]:
        warn.append(f"{len(groups['eol-only'])} eol-only ({short_list(groups['eol-only'])}): a git autocrlf rewrite, "
                    "harmless; the shipped .gitattributes stops it")
    if groups["optional-missing"]:
        tops = {}
        for path in groups["optional-missing"]:
            top = optional_group(path)
            tops[top] = tops.get(top, 0) + 1
        listing = ", ".join(f"{t} ({n} file{'s' if n != 1 else ''})" for t, n in sorted(tops.items()))
        warn.append(f"optional proof files absent: {listing}; the plugin runs without them")
    if extras:
        warn.append(f"{len(extras)} extra file(s) not in the manifest ({short_list(extras)}); the doctor never deletes them")
    total = len(entries)
    declared_tree = ctx.manifest.get("tree_sha256")
    if not bad and declared_tree and computed != declared_tree:
        warn.append("the tree digest of MANIFEST.json does not match its own file list")
    if fail:
        return "FAIL", "integrity: " + "; ".join(fail + warn)
    if warn:
        return "warn", "integrity: " + "; ".join(warn)
    return "ok", f"integrity: {total} files match MANIFEST.json"


def run_probe(exe):
    """(passed, why): the launcher's own probe for one interpreter."""
    try:
        done = subprocess.run([exe, "-c", PROBE], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=PROBE_SECONDS)
    except subprocess.TimeoutExpired:
        return False, f"no answer in {PROBE_SECONDS} s"
    except OSError:
        return False, "does not start"
    if done.returncode == 0:
        return True, ""
    if os.name == "nt" and "windowsapps" in exe.lower().replace("\\", "/") and done.returncode in (9009, 1):
        return False, "Store alias"
    return False, f"exit {done.returncode}"


def check_python(ctx):
    if not ctx.probe:
        return "info", "python: probe skipped (DOCSYNC_DOCTOR_NO_PROBE); the doctor's own interpreter runs the dry run"
    skipped = []
    pathext = ctx.env.get("PATHEXT")
    for name in LAUNCHER_NAMES:
        exe = find_exe(name, ctx.path, pathext)
        if exe is None:
            skipped.append(f"{name}: not found")
            continue
        passed, why = run_probe(exe)
        if passed:
            ctx.interpreter = exe
            tail = "; skipped " + ", ".join(skipped) if skipped else ""
            return "ok", f"python: {name} runs Python 3.8 or later (the hook launchers use it){tail}"
        skipped.append(f"{name}: {why}")
    return "FAIL", (f"python: no interpreter runs Python 3.8 or later ({'; '.join(skipped)}): every docsync hook "
                    "is off; install Python 3.8 or later")


def find_git_bash(ctx):
    """('git-bash', exe) from CLAUDE_CODE_GIT_BASH_PATH or from git's own folder, ('path', exe) from PATH, or (None, None)."""
    pathext = ctx.env.get("PATHEXT")
    given = ctx.env.get("CLAUDE_CODE_GIT_BASH_PATH")
    if given and os.path.isfile(given):
        return "git-bash", given
    git = find_exe("git", ctx.path, pathext)
    if git:
        base = os.path.dirname(os.path.dirname(os.path.abspath(git)))
        for rel in (("bin", "bash.exe"), ("usr", "bin", "bash.exe")):
            candidate = os.path.join(base, *rel)
            if os.path.isfile(candidate):
                return "git-bash", candidate
    bash = find_exe("bash", ctx.path, pathext)
    return ("path", bash) if bash else (None, None)


def check_shell(ctx):
    if not ctx.platform.lower().startswith(("win", "cygwin", "msys")):
        return "info", "shell: not Windows; the hooks run under the system shell, nothing to check"
    kind, exe = find_git_bash(ctx)
    if exe is None:
        return "FAIL", ("shell: bash not found: Claude Code runs hooks under PowerShell on this seat and the "
                        "docsync launchers do not parse there; install Git for Windows")
    if kind == "path" and "system32" in exe.lower().replace("\\", "/"):
        return "warn", "shell: bash is the WSL launcher (System32); the docsync launchers need Git Bash"
    return "ok", "shell: Git Bash found" if kind == "git-bash" else "shell: bash found (not the WSL launcher)"


def hook_commands(ctx):
    data = read_json(ctx.at("hooks", "hooks.json"))
    commands = []
    for entries in (data.get("hooks") or {}).values():
        for entry in entries or []:
            for hook in entry.get("hooks") or []:
                if isinstance(hook, dict) and hook.get("type") == "command":
                    commands.append(str(hook.get("command") or ""))
    return commands


def check_hooks(ctx, tmp):
    if not os.path.isfile(ctx.at("hooks", "hooks.json")):
        return "FAIL", "hooks: hooks/hooks.json missing: the copy is incomplete"
    try:
        commands = hook_commands(ctx)
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        return "FAIL", f"hooks: hooks/hooks.json does not parse ({type(exc).__name__})"
    if not commands:
        return "FAIL", "hooks: hooks/hooks.json holds no command entry: every docsync hook is off"
    problems, scripts = [], []
    for command in commands:
        m = COMMAND_SCRIPT.search(command)
        if not m:
            problems.append("a command entry names no hooks/*.py script")
        elif m.group(1) not in scripts:
            scripts.append(m.group(1))
    for rel in scripts:
        full = ctx.at(*rel.split("/"))
        if not os.path.isfile(full):
            problems.append(f"{rel} missing")
            continue
        try:
            py_compile.compile(full, cfile=os.path.join(tmp, rel.replace("/", "_") + "c"), doraise=True)
        except (py_compile.PyCompileError, OSError, SyntaxError) as exc:
            problems.append(f"{rel} does not compile ({type(exc).__name__})")
    if problems:
        return "FAIL", "hooks: " + "; ".join(problems)
    if len(commands) != EXPECTED_HOOK_COMMANDS:
        return "warn", (f"hooks: {len(commands)} command entries, this release has {EXPECTED_HOOK_COMMANDS}; "
                        f"{len(scripts)} scripts exist and compile")
    return "ok", f"hooks: {len(commands)} command entries, {len(scripts)} scripts exist and compile"


def check_dry_run(ctx, tmp):
    guard = ctx.at("hooks", "mirror-guard.py")
    if not os.path.isfile(guard):
        return "info", "dry run: skipped, hooks/mirror-guard.py is missing (see check 8)"
    exe = ctx.interpreter if ctx.probe else sys.executable
    if not exe:
        return "info", "dry run: skipped, no interpreter runs Python 3.8 or later (see check 6)"
    project = os.path.join(tmp, "dry-run-project")
    os.makedirs(os.path.join(project, ".docsync"))
    with open(os.path.join(project, ".docsync", "config.json"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("{}\n")
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": project,
               "tool_input": {"file_path": os.path.join(project, ".docsync", "x.md"), "content": "x\n"}}
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", CLAUDE_PLUGIN_ROOT=ctx.plugin)
    try:
        done = subprocess.run([exe, guard], input=json.dumps(payload).encode("utf-8"), capture_output=True,
                              env=env, timeout=DRY_RUN_SECONDS)
    except subprocess.TimeoutExpired:
        return "FAIL", f"dry run: mirror-guard did not answer in {DRY_RUN_SECONDS} s"
    except OSError as exc:
        return "FAIL", f"dry run: mirror-guard did not start ({type(exc).__name__})"
    if done.returncode == 2:
        return "ok", "dry run: mirror-guard blocked a test write into .docsync/ (exit 2)"
    if done.returncode == 0:
        return "FAIL", "dry run: mirror-guard did not block a test write: the hook runs but does not guard"
    return "FAIL", f"dry run: mirror-guard exited {done.returncode}, expected 2: the hook is broken"


def check_catalog(ctx):
    if ctx.manifest_error:
        return "info", "catalog: MANIFEST.json does not parse; the Atlassian tool names are not known"
    catalog = (ctx.manifest or {}).get("atlassian_catalog")
    if catalog is None:                     # no manifest, or one that does not say: the version decides
        version = ctx.version()
        catalog = "old-names" if re.match(r"^0\.[01]\.", version) else "current"
    if catalog == "old-names":
        return "warn", ("catalog: this release plans the old Atlassian tool names; on a current seat /docsync pull "
                        "stops at its first step; update docsync")
    return "ok", "catalog: this release plans the current Atlassian tool names"


def load_library(ctx):
    """scripts/docsync_lib.py of this copy, loaded under a private name; no bytecode is written."""
    import importlib.util
    path = ctx.at("scripts", "docsync_lib.py")
    spec = importlib.util.spec_from_file_location("doctor_docsync_lib", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def check_project(ctx):
    if not os.path.isdir(ctx.project):
        return "warn", "project: the folder given with --project does not exist"
    if is_under(ctx.project, ctx.plugin):
        return "info", "project: the working folder is the plugin folder, not a project"
    here, root = ctx.project, None
    while True:
        if os.path.isdir(os.path.join(here, ".docsync")):
            root = here
            break
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    if root is None:
        return "ok", "project: no .docsync/ here or above: not a synced repository yet (run /docsync:docsync bind ...)"
    try:
        lib = load_library(ctx)
        cfg, _ = lib.load_config(root)
        state = lib.load_state(root)
        now = lib.now_utc()
        ages = [lib.age_minutes(state["bindings"].get(b["name"], {}).get("last_check"), now) for b in cfg["bindings"]]
        edits = lib.local_edits(root, state, limit=2000)
    except Exception as exc:                                     # a broken project must not stop the report
        why = getattr(exc, "message", None) or type(exc).__name__
        return "warn", f"project: .docsync/ found, but it could not be read ({ctx.scrub(str(why))})"
    n = len(cfg["bindings"])
    when = "never checked" if not ages or any(a is None for a in ages) else f"last check {lib.human_age(max(ages))}"
    return "ok", f"project: {n} binding{'s' if n != 1 else ''}, {when}, {len(edits)} local edit{'s' if len(edits) != 1 else ''}"


def check_route_notes(ctx):
    if ctx.route != "project":
        return "ok", "route notes: none for this route"
    return "info", ("route notes: open the repository root as the working directory (a session opened from a "
                    "subfolder loads nothing); if /docsync:docsync is an unknown command, accept the trust dialog, "
                    "then start Claude Code again (or run /reload-plugins)")


# ---------------------------------------------------------------- the run

def run(plugin=None, project=None, home=None, path=None, platform=None, probe=True, env=None):
    """Run the twelve checks. Returns the report: {"checks": [...], "problems": N, "ctx": Ctx}."""
    env = os.environ if env is None else env
    ctx = Ctx(plugin or os.path.dirname(os.path.abspath(__file__)), project or os.getcwd(),
              home or os.path.expanduser("~"), env.get("PATH", "") if path is None else path,
              platform or sys.platform, probe, env)
    tmp = tempfile.mkdtemp(prefix="docsync-doctor-")
    checks = []
    try:
        steps = (lambda: check_plugin(ctx), lambda: check_version(ctx), lambda: check_route(ctx),
                 lambda: check_copies(ctx), lambda: check_integrity(ctx), lambda: check_python(ctx),
                 lambda: check_shell(ctx), lambda: check_hooks(ctx, tmp), lambda: check_dry_run(ctx, tmp),
                 lambda: check_catalog(ctx), lambda: check_project(ctx), lambda: check_route_notes(ctx))
        for n, (ident, step) in enumerate(zip(CHECK_IDS, steps), 1):
            try:
                level, text = step()
            except Exception as exc:                              # one broken check must not hide the others
                level, text = "FAIL", f"{ident}: the check itself failed ({type(exc).__name__})"
            checks.append({"n": n, "id": ident, "level": level, "text": ctx.scrub(one_line(text))})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"checks": checks, "problems": sum(1 for c in checks if c["level"] == "FAIL"), "ctx": ctx}


def to_lines(report):
    lines = [f"{c['level']} {c['text']}" for c in report["checks"]]
    lines.append("doctor: OK" if not report["problems"] else f"doctor: {report['problems']} problem(s)")
    return lines


def to_json(report):
    ctx = report["ctx"]
    m = ctx.manifest or {}
    return {
        "doctor": JSON_LAYOUT,
        "ok": report["problems"] == 0,
        "problems": report["problems"],
        "plugin": {"name": (ctx.plugin_json or {}).get("name"), "version": ctx.version() if (ctx.plugin_json or m) else None,
                   "release": m.get("release"), "build_date": m.get("build_date"),
                   "tree_sha256": m.get("tree_sha256"), "manifest": ctx.manifest is not None},
        "route": ctx.route,
        "checks": report["checks"],
        "integrity": ctx.integrity,
    }


def main(argv=None, env=None):
    env = os.environ if env is None else env
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except Exception:
            pass
    parser = argparse.ArgumentParser(prog="doctor.py", description="Check this copy of docsync.")
    parser.add_argument("--project", default=None, help="the working folder to look for .docsync/ from (default: here)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of the lines")
    args = parser.parse_args(argv)
    report = run(project=args.project, home=env.get("DOCSYNC_DOCTOR_HOME") or None,
                 path=env.get("DOCSYNC_DOCTOR_PATH"), platform=env.get("DOCSYNC_DOCTOR_PLATFORM") or None,
                 probe=not env.get("DOCSYNC_DOCTOR_NO_PROBE"), env=env)
    if args.json:
        sys.stdout.write(json.dumps(to_json(report), indent=2, ensure_ascii=True) + "\n")
    else:
        sys.stdout.write("\n".join(to_lines(report)) + "\n")
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
