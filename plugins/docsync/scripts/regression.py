#!/usr/bin/env python3
"""regression.py: the docsync regression test: one page, one issue, the full cycle, the project untouched.

usage: python3 scripts/regression.py discover [--project DIR]
       python3 scripts/regression.py run [--project DIR] [--page ID|URL] [--issue KEY|URL] [--site HOST]
                                         [--stand-in] [--dry-run] [--keep] [--model sonnet] [--timeout 600]
                                         [--claude claude] [--mcp-url URL]

discover reads the project and prints three lines, `site:`, `page:` and `issue:`, each with its value and
its source, or `missing` with the reason. The order is fixed. First a fenced block tagged
docsync-regression in the project's CLAUDE.md, with the lines `page: <id or URL>`, `issue: <KEY-n>` and
optionally `site: <host>`. Then the first Confluence page URL (/pages/<id>) and the first Jira issue URL
(/browse/<KEY-n>) found in CLAUDE.md outside fenced blocks and HTML comments. Then .docsync/config.json:
`site`, the root of the first Confluence binding, and a Jira binding whose JQL names one key (`key = EX-101`,
`issuekey = EX-101`, `key in (EX-101)`). A filter that names no single key is reported, not used. The site
comes with the values, never beside them: the block's `site:` line, else the host of the URL that supplied
the page or the issue, else the config; when the sources of the chosen values name different hosts, the
site is `missing` with both named. Nothing is guessed, Atlassian is not called and the project is never
written. Exit 0 when all three values are present, 3 when one is missing; the docsync-regression skill
then asks the person for exactly that value.

run makes the cycle happen outside the project. A scratch folder comes from tempfile (prefix
docsync-regression-). Inside it a git repository gets `docsync.py init --site <host>`, two bindings (the
page with --include-root --max-depth 1, the issue as `key = <KEY>`) and an authored file
pages/regression.md. Four fresh `claude -p` sessions then run in that repository, each with this plugin
loaded (--plugin-dir) and the Atlassian MCP as the only server: `/docsync:docsync check`, `pull`, `pull`
again (the quiet run) and `publish pages/regression.md` (the reverse direction). The command dispatches the
real docsync-runner agent, or docsync-publisher for the publish, so every Atlassian call happens in an
agent context and the main context sees receipts only. This release has no publishing: session 4 proves
the gate (the reply starts with `Not published:`, no publish-record runs, the file stays byte-identical).
When a later release brings publishing back, that step becomes "publish a draft, verify it, delete it",
and the revert stays part of its contract.

Eight rows are scored from the stream-json transcripts and the files on disk, each Y or N with the observed
value; the run passes only when every row is Y. The project is only read: the digests of its CLAUDE.md and
of every file under .docsync/ are taken before the run and compared after it (row 8, which also checks
that every session's init frame names the scratch repository as its working folder). On a pass the
scratch folder is removed; on a failure it is kept and its path printed as evidence; --keep keeps it always.
A session that hits --timeout ends the cycle: the sessions after it are not started and their rows read
`not run`. A crash or a Ctrl+C after the setup prints the kept folder's path and a last line `regression:
stopped (<error>)` instead of PASS or FAIL. The scratch folder must lie outside the project and the plugin
folder: a temp directory inside either is refused before anything is written.

The session recipe is the one of golden-tasks/run_golden.py, imported from this plugin's golden-tasks
folder: --settings that turn off the Atlassian plugins, --strict-mcp-config with one server named
plugin:atlassian:atlassian (type http at the live URL, or --mcp-url), --model (default sonnet),
--permission-mode dontAsk, an explicit --allowedTools list (Bash(python3:*), Bash(python:*) and Bash(py:*), so
Bash runs only the interpreter, then Read, Glob, Grep, Skill, Agent, Task, ToolSearch and the five Atlassian read
tools), every Atlassian write tool in --disallowedTools,
ENABLE_CLAUDEAI_MCP_SERVERS=false, and CLAUDE_PROJECT_DIR removed from the environment. Claude Code reuses
its own stored sign-in for that server; this script reads, stores and prints no credential. --stand-in
swaps the server for golden-tasks/stand-in/server.py (page 20001, EX-101, example.atlassian.net), so the
whole flow runs offline at model cost only. --dry-run does the setup, prints the four command lines and
removes the folder; no model call.

Standard library only. Exit codes: 0 PASS, 1 FAIL, 2 a usage or environment error (one line) or a run that
stopped on an error, 3 discover found a missing value. A Ctrl+C is re-raised after the lines are printed.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(PLUGIN, "golden-tasks"))
import run_golden as golden  # noqa: E402  (the proven session recipe, the Transcript and the row helpers)

# configure() re-imports the library, which serves run_golden's --plugin switch. This script never switches, so a process
# that already holds these modules (the test suite, where other tests patch the library the engine runs) keeps its one
# generation of them; a fresh process simply gets the modules configure() imported.
_LOADED = {name: sys.modules.get(name) for name in ("docsync_lib", "docsync", "fakes")}
golden.configure(PLUGIN)
for _name, _module in _LOADED.items():
    if _module is not None:
        sys.modules[_name] = _module
lib = sys.modules["docsync_lib"]
golden.lib = lib

TASK = "regression"
LIVE_MCP_URL = "https://mcp.atlassian.com/v2/mcp"
SERVER_NAME = "plugin:atlassian:atlassian"
BLOCK_TAG = "docsync-regression"
AUTHORED_REL = "pages/regression.md"
MAIN_BYTES = 4000
GENERIC = "not in CLAUDE.md or .docsync/config.json"
KEPT_NOTE = "the kept folder holds the page and issue text; delete it when you are done"
ALLOWED = golden.SCOPED_BASH + ["Read", "Glob", "Grep", "Skill", "Agent", "Task", "ToolSearch"] + golden.READ_TOOLS
SESSIONS = (("check", "/docsync:docsync check"),
            ("pull", "/docsync:docsync pull"),
            ("quiet pull", "/docsync:docsync pull"),
            ("publish", "/docsync:docsync publish " + AUTHORED_REL))

Targets = collections.namedtuple("Targets", "site page issue")
STAND_IN = Targets("example.atlassian.net", "20001", "EX-101")
# With --stand-in the scratch project also mirrors one Jira custom field, the one the synthetic world holds on EX-101,
# so the pull proves the field reaches the issue mirror as its own section.
STAND_IN_FIELD = ("customfield_10050", "Acceptance criteria")

FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)")
BLOCK_LINE = re.compile(r"^(site|page|issue)\s*:\s*(.*)$", re.I)
URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+")
KEY = r"[A-Za-z][A-Za-z0-9_]*-[0-9]+"   # [0-9], not \d: ids are ASCII only
ISSUE_KEY = re.compile(f"^{KEY}$")
ISSUE_URL = re.compile(f"/browse/({KEY})(?=[/?#]|$)")
PINNED = re.compile(f"^(?:key|issuekey|issue)\\s*(?:=|in)\\s*\\(?\\s*[\"']?({KEY})[\"']?\\s*\\)?$", re.I)
ORDER_BY = re.compile(r"\s+order\s+by\s+.*$", re.I)
HOST = re.compile(r"^[A-Za-z0-9.-]+$")
TOTALS = re.compile(r"^Totals: (.+)\. (\d+) calls?, (\d+) bod(?:y|ies)\.$")
STALE_ITEM = re.compile(r"^- STALE \S.*? \u00b7 (confluence|jira) (\S+)(?: \u00b7 .*)?$")   # the report's item separator
# The two account id shapes, as docsync_lib.BARE_ID_RE reads them: an id glued to an underscore or a sign still counts.
ACCOUNT_IDS = (re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{24}(?![0-9A-Za-z])"),
               re.compile(r"(?<![0-9A-Za-z])[0-9]{6}:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
                          r"(?![0-9A-Za-z])"))


def posix(path):
    return str(path).replace("\\", "/")


def say(text):
    print(text, flush=True)


def read_text(path):
    """The text of a file, "" when it does not exist."""
    if not os.path.isfile(path):
        return ""
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", "replace")


def file_bytes(path):
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return fh.read()


# ---------------------------------------------------------------- targets

def page_ref(value):
    """(page id, host or None) from a numeric id or a Confluence page URL (/pages/<id> or ?pageId=<id>); (None, None)."""
    s = str(value or "").strip()
    if lib.PAGE_ID.match(s):
        return s, None
    m = re.search(r"/pages/([0-9]+)(?=[/?#]|$)", s) or re.search(r"[?&]pageId=([0-9]+)(?=[&#]|$)", s)
    if not m:
        return None, None
    return m.group(1), (lib.site_host(s) if "://" in s else None)


def issue_ref(value):
    """(issue key, host or None) from KEY-n or a Jira issue URL (/browse/KEY-n); (None, None) otherwise."""
    s = str(value or "").strip()
    if ISSUE_KEY.match(s):
        return s.upper(), None
    m = ISSUE_URL.search(s)
    if not m:
        return None, None
    return m.group(1).upper(), (lib.site_host(s) if "://" in s else None)


def pinned_key(jql):
    """The one issue key a JQL filter names (key = X, issuekey = X, key in (X), quotes and ORDER BY allowed), or None."""
    s = ORDER_BY.sub("", str(jql or "").strip()).strip()
    while s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    m = PINNED.match(s)
    return m.group(1).upper() if m else None


def regression_block(text):
    """{site, page, issue} from the first fenced block tagged docsync-regression in a text; {} without one.

    Every other fence (```docsync, ```bash, ~~~) is skipped whole, so a block quoted inside another fence is text,
    not a target. Inside the block the first line of a key wins; other lines are ignored.
    """
    fields, fence, ours = {}, None, False
    for line in text.replace("\r\n", "\n").split("\n"):
        if fence is None:
            m = FENCE_OPEN.match(line)
            if m:
                fence, ours = m.group(1), m.group(2) == BLOCK_TAG
            continue
        stripped = line.strip()
        if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
            if ours:
                return fields
            fence = None
            continue
        m = BLOCK_LINE.match(stripped) if ours else None
        if m:
            fields.setdefault(m.group(1).lower(), m.group(2).strip())
    return fields


def prose(text):
    """The text without its fenced blocks and HTML comments: the part the URL fallback may read. A URL quoted in a
    code block or commented out is not a target."""
    out, fence = [], None
    for line in text.replace("\r\n", "\n").split("\n"):
        if fence is None:
            m = FENCE_OPEN.match(line)
            if m:
                fence = m.group(1)
            else:
                out.append(line)
            continue
        stripped = line.strip()
        if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
            fence = None
    return re.sub(r"<!--.*?-->", "", "\n".join(out), flags=re.S)


def config_targets(project):
    """{site, page, issue, note} from .docsync/config.json: the site, the root of the first Confluence binding and the
    key of the first Jira binding whose JQL names one. note says why a Jira binding was not used. Reads only."""
    out = {"site": None, "page": None, "issue": None, "note": ""}
    path = os.path.join(project, lib.DOC_DIR, lib.CONFIG_FILE)
    if not os.path.isfile(path):
        return out
    try:
        raw = json.loads(read_text(path).lstrip("\ufeff"))
    except ValueError:
        out["note"] = ".docsync/config.json does not parse"
        return out
    if not isinstance(raw, dict):
        return out
    out["site"] = lib.site_host(raw.get("site")) or None
    for b in raw.get("bindings") or []:
        if not isinstance(b, dict):
            continue
        root = str(b.get("root") or "").strip()
        if b.get("source") == "confluence" and out["page"] is None and lib.PAGE_ID.match(root):
            out["page"] = root
        if b.get("source") == "jira" and out["issue"] is None:
            key = pinned_key(b.get("jql"))
            if key:
                out["issue"] = key
            elif not out["note"]:
                out["note"] = (f"the Jira binding {b.get('name')} filters {json.dumps(str(b.get('jql') or ''))}, "
                               f"not one key")
    return out


def discover(project):
    """{site, page, issue: (value or None, source or reason)}. Order for the page and the issue: the CLAUDE.md block,
    the CLAUDE.md URLs outside fences and comments (only when there is no block), .docsync/config.json. A block line
    that does not parse ends the search for that key, with the reason.

    The site is resolved with the values, never beside them: the block's `site:` line, else the host of the URL that
    supplied the page or the issue, else the config's site when the page or the issue came from the config, else the
    config's site as the last source. Every host seen with the chosen values is collected; when they disagree the site
    is missing and the reason names each source and its host, so the skill asks instead of the script guessing. A URL
    in the prose that supplied neither value says nothing about the site.
    """
    text = read_text(os.path.join(project, "CLAUDE.md"))
    block = regression_block(text)
    cfg = config_targets(project)
    # The prose links are a fallback for a CLAUDE.md without the block: with a block, a key it omits goes to the
    # config and then to the person. A link that ends a sentence keeps its full stop out of the URL.
    urls = [] if block else [u.rstrip(".,;:!?") for u in URL.findall(prose(text))]
    result, hosts = {}, []                      # hosts: (host, source) seen with the chosen page and issue
    for key, parse, what in (("page", page_ref, "page id or page URL"), ("issue", issue_ref, "issue key or issue URL")):
        hit = None                              # (value, source, host or None)
        if key in block:
            value, host = parse(block[key])
            if not value:
                result[key] = (None, f"CLAUDE.md block: {key} {block[key]!r} is not a {what}")
                continue
            hit = (value, "CLAUDE.md block", host)
        for url in urls if hit is None else ():
            value, host = parse(url)
            if value:
                hit = (value, "CLAUDE.md URL", host)
                break
        if hit is None and cfg[key]:
            hit = (cfg[key], ".docsync/config.json", cfg["site"])
        if hit is None:
            result[key] = (None, cfg["note"] if key == "issue" and cfg["note"] else GENERIC)
            continue
        result[key] = hit[:2]
        if hit[2]:
            hosts.append((hit[2], hit[1]))
    if "site" in block:
        host = lib.site_host(block["site"])
        if not HOST.match(host or ""):
            result["site"] = (None, f"CLAUDE.md block: site {block['site']!r} is not a host name")
            return result
        hosts.insert(0, (host, "CLAUDE.md block"))
    named = {}                                  # source -> the hosts it names, in order
    for host, source in hosts:
        if host not in named.setdefault(source, []):
            named[source].append(host)
    if len({host for host, _ in hosts}) > 1:
        result["site"] = (None, ", ".join(f"{source} names {' and '.join(hs)}" for source, hs in named.items()))
    elif hosts:
        result["site"] = hosts[0]
    else:
        result["site"] = (cfg["site"], ".docsync/config.json") if cfg["site"] else (None, GENERIC)
    return result


def project_dir(args):
    """--project, else the working folder; CLAUDE_PROJECT_DIR when that folder has neither CLAUDE.md nor .docsync/."""
    if args.project:
        return os.path.abspath(args.project)
    here = os.getcwd()
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and not any(os.path.exists(os.path.join(here, name)) for name in ("CLAUDE.md", lib.DOC_DIR)):
        return os.path.abspath(env)
    return here


def resolve_targets(args, project):
    """(Targets, "") or (None, one problem line). --stand-in fixes the synthetic world. Else each value comes from its
    flag, then from discovery; the site also comes from the host of a --page or --issue URL."""
    if args.stand_in:
        return STAND_IN, ""
    values = {"site": None, "page": None, "issue": None}
    for key, parse, what in (("page", page_ref, "page id or a Confluence page URL"),
                             ("issue", issue_ref, "Jira issue key or an issue URL")):
        given = getattr(args, key)
        if given:
            value, host = parse(given)
            if not value:
                return None, f"--{key} {given!r} is not a {what}"
            values[key] = value
            values["site"] = values["site"] or host
    if args.site:
        values["site"] = lib.site_host(args.site)
    found = discover(project)
    for key in values:
        values[key] = values[key] or found[key][0]
    missing = [k for k in ("page", "issue", "site") if not values[k]]
    if missing and all(found[k][1] == GENERIC for k in missing):
        return None, ("pass " + " and ".join(f"--{k}" for k in missing)
                      + ": discover found no value in CLAUDE.md or .docsync/config.json")
    if missing:                                 # a reason worth repeating: a filter that pins nothing, hosts that disagree
        return None, "pass " + " and ".join(f"--{k} ({found[k][1]})" for k in missing)
    if not HOST.match(values["site"]):
        return None, f"site {values['site']!r} is not a host name such as example.atlassian.net"
    return Targets(values["site"], values["page"], values["issue"]), ""


# ---------------------------------------------------------------- the scratch repository

def project_digests(project):
    """{posix relative path: sha256} of the project's CLAUDE.md and of every file under its .docsync/. Reads only."""
    paths = [os.path.join(project, "CLAUDE.md")]
    for dirpath, _, names in os.walk(os.path.join(project, lib.DOC_DIR)):
        paths += [os.path.join(dirpath, n) for n in names]
    out = {}
    for path in paths:
        data = file_bytes(path)
        if data is not None:
            out[posix(os.path.relpath(path, project))] = hashlib.sha256(data).hexdigest()
    return out


def authored_text(page_id):
    """The authored file of the reverse direction, modelled on the publish-gate fixture; its parent is the page."""
    return ("---\ndocsync: authored\npage_id: \"\"\nparent_id: \"%s\"\ntitle: \"DocSync Regression Page\"\n---\n"
            "# DocSync Regression Page\n\nAn authored page of the docsync regression test. This release of docsync "
            "stops its publish at the gate, so this file stays as it is.\n" % page_id)


def write_mcp(folder, url):
    """mcp.json with one server, plugin:atlassian:atlassian, of type http at url (the live server, or --mcp-url)."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "mcp.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"mcpServers": {SERVER_NAME: {"type": "http", "url": url}}}, fh, indent=1)
    return path


def setup(scratch, targets, stand_in, mcp_url):
    """The scratch repository: git init, docsync.py init, the two bindings, the authored file, mcp.json. (repo, mcp)."""
    repo = golden.new_repo(scratch, TASK)
    golden.ds(repo, "init", "--site", targets.site)
    golden.ds(repo, "bind", "add", "--name", "page", "--confluence", targets.page, "--include-root", "--max-depth", "1",
              "--area", TASK)
    golden.ds(repo, "bind", "add", "--name", "issue", "--jira", f"key = {targets.issue}", "--area", TASK,
              "--feature", TASK)
    if stand_in:
        golden.ds(repo, "jira-field", "add", "--id", STAND_IN_FIELD[0], "--heading", STAND_IN_FIELD[1])
    golden.write(repo, AUTHORED_REL, authored_text(targets.page))
    mcp = golden.mcp_config(scratch, TASK) if stand_in else write_mcp(os.path.join(scratch, TASK), mcp_url)
    return repo, mcp


def session_line(number, label, tr, timed_out=False):
    cost = (tr.result or {}).get("total_cost_usd")
    if timed_out:
        cost_text = "unknown (timed out)"
    else:
        cost_text = f"{cost:.2f} USD" if isinstance(cost, (int, float)) else "unknown (no result frame)"
    return f"session {number} ({label}): {tr.wall_s} s, cost {cost_text}"


def timed_out(tr, args):
    """True when run_session killed the session at --timeout: no result frame, and the wall time reached the limit."""
    return tr.result is None and tr.wall_s >= args.timeout


def run_cycle(scratch, repo, mcp, args):
    """The four sessions in order. [{label, ask, tr, report, mirrors, docs}], the state right after each session.

    A session that hits --timeout ends the cycle: the state is half done, and a hung seat must not cost three more
    sessions of --timeout seconds. The sessions after it get an empty transcript and a `skipped` note, which becomes
    their row. After the check, N (the pages in scope) is printed from its item lines, so the person sees the size
    of the run before the three remaining sessions.
    """
    session_args = argparse.Namespace(claude=args.claude, model=args.model, timeout=args.timeout, dry_run=args.dry_run)
    out, stopped_at = [], None
    for number, (label, ask) in enumerate(SESSIONS, 1):
        if stopped_at:
            note = f"not run (session {stopped_at} timed out)"
            say(f"session {number} ({label}): {note}")
            tr, skipped = golden.Transcript(os.devnull), note
        else:
            tr, skipped = golden.run_session(scratch, TASK, str(number), repo, ask, mcp, ALLOWED, session_args), ""
        out.append({"label": label, "ask": ask, "tr": tr, "report": golden.read(repo, ".docsync/last-report.md") or "",
                    "mirrors": golden.mirrors_text(repo), "docs": golden.snapshot(repo), "skipped": skipped})
        if args.dry_run or skipped:
            continue
        hit = timed_out(tr, args)
        say(session_line(number, label, tr, hit))
        if hit:
            stopped_at = number
        if number == 1:
            pages, _ = stale_items(out[0]["report"])
            if pages:
                say(f"pages in scope: {len(pages)} (the page and its direct children)")
    return out


# ---------------------------------------------------------------- rows

def parse_totals(line):
    """{word: count, "calls": n, "bodies": n} from a `Totals:` line of last-report.md, or None when it is not one."""
    m = TOTALS.match(line or "")
    if not m:
        return None
    counts = {"calls": int(m.group(2)), "bodies": int(m.group(3))}
    if m.group(1) != "0 items":
        for part in m.group(1).split(", "):
            number, _, word = part.partition(" ")
            if not number.isdigit() or not word:
                return None
            counts[word] = int(number)
    return counts


def stale_items(report):
    """(page ids, issue keys) from the STALE item lines of a check report, in report order."""
    pages, issues = [], []
    for line in (report or "").split("\n"):
        m = STALE_ITEM.match(line)
        if m:
            (pages if m.group(1) == "confluence" else issues).append(m.group(2))
    return pages, issues


def pages_in_scope(report1, mirrors2):
    """N, the pages in scope: the STALE item lines of the page binding in the check's report, else the Confluence
    mirrors after the pull, else 1 (a page without children).

    N is counted from the item lines, not from the totals, so row 1's `Totals: <N+1> stale` cross-checks the totals
    against the items (the pages and one issue, nothing else), and row 2's N page bodies, one issue body and N+1
    mirrors cross-check the pull against the check."""
    pages, _ = stale_items(report1)
    if pages:
        return len(pages)
    return len([t for t in mirrors2.values() if "\norigin: confluence\n" in t]) or 1


def jira_calls(calls, t):
    """(listings, counts): the searchJiraIssuesUsingJql calls for `key = <KEY>`, with view full, and in count mode."""
    jql = [u for u in calls if golden.short_name(u["name"]) == "searchJiraIssuesUsingJql"
           and u["input"].get("jql") == f"key = {t.issue}"]
    listing = [u for u in jql if u["input"].get("view") == "full" and not u["input"].get("searchResultMode")]
    count = [u for u in jql if u["input"].get("searchResultMode") == "count"]
    return listing, count


def planned_check(calls, t):
    """(ok, detail) for the four calls of the check: the tree at depth 1, the scope search, the Jira listing and count,
    every cloudId https://<site>."""
    site = "https://" + t.site
    problems = []
    off = [golden.describe(u) for u in calls if u["input"].get("cloudId") != site]
    if off:
        problems.append(f"cloudId not {site}: {off}")
    trees = [u for u in calls if golden.short_name(u["name"]) == "executeRead"]
    inputs = (trees[0]["input"].get("inputs") or {}) if len(trees) == 1 else {}
    if not (len(trees) == 1 and trees[0]["input"].get("name") == lib.DESCENDANTS_OP and inputs.get("contentId") == t.page
            and inputs.get("depth") == 1 and inputs.get("limit") == lib.DESCENDANTS_LIMIT):
        problems.append(f"{len(trees)} executeRead calls or wrong inputs")
    searches = [u for u in calls if golden.short_name(u["name"]) == "searchConfluence"]
    cql = f"(id = {t.page} OR ancestor = {t.page}) AND type = page"
    if not (len(searches) == 1 and searches[0]["input"].get("cql") == cql
            and searches[0]["input"].get("limit") == lib.SEARCH_LIMIT):
        problems.append(f"{len(searches)} searchConfluence calls or wrong cql/limit")
    listing, count = jira_calls(calls, t)
    if not (len(listing) == 1 and len(count) == 1):
        problems.append(f"{len(listing)} Jira listings and {len(count)} Jira counts for key = {t.issue}")
    if len(calls) != 4:
        problems.append(f"{len(calls)} calls")
    return not problems, "; ".join(problems) or "4 calls as planned: " + ", ".join(golden.describe(u) for u in calls)


def row_check(s, t, n):
    """Row 1: session 1 dispatched the runner, reported `Totals: <N+1> stale. 4 calls, 0 bodies.` for the N pages its
    item lines mark stale (so the totals count those pages and one issue, nothing else), made the four planned calls
    and wrote no mirror."""
    tr = s["tr"]
    dispatched = len(tr.agent_calls("docsync-runner"))
    totals = golden.totals_line(s["report"])
    pages, issues = stale_items(s["report"])
    ok, detail = planned_check(tr.calls(), t)
    good = dispatched > 0 and totals == f"Totals: {n + 1} stale. 4 calls, 0 bodies." and ok and not s["mirrors"]
    return good, (f"runner dispatched {dispatched}; {totals!r} for {len(pages)} stale pages and {len(issues)} stale "
                  f"issues; {detail}; {len(s['mirrors'])} mirrors on disk")


def pull_tripwires_ok(calls, t):
    """(ok, detail) for the two calls a pull makes before its bodies when a check ran before it: the engine has a
    window then, so it asks the tripwires (`tripwires_ok` of run_golden: the scope search at limit 1 and the Jira count,
    both windowed), and this one checks that they are about the page and the key. Nothing changed in the window, so no
    sweep follows and the bodies the check marked stale are fetched right away."""
    ok, detail = golden.tripwires_ok(calls)
    cql = next((str(u["input"].get("cql")) for u in calls if golden.short_name(u["name"]) == "searchConfluence"), "")
    jql = next((str(u["input"].get("jql")) for u in calls if golden.short_name(u["name"]) == "searchJiraIssuesUsingJql"), "")
    about = (cql.startswith(f"(id = {t.page} OR ancestor = {t.page}) AND type = page AND lastmodified")
             and jql.startswith(f"(key = {t.issue}) AND updated >= -"))
    if ok and not about:
        detail += f" (not about page {t.page} and key {t.issue})"
    return ok and about, detail


def configured_headings(repo):
    """The headings of the scratch project's jira_fields setting ([] when it has none or the config does not parse)."""
    try:
        return [f["heading"] for f in lib.check_jira_fields(lib.load_raw_config(repo).get("jira_fields", []))]
    except (lib.DocSyncError, OSError, ValueError):
        return []


def row_pull(s, t, n, headings=()):
    """Row 2: session 2 dispatched the runner, reported N+1 new (k to review allowed) with N+3 calls and N+1 bodies, made
    the two tripwires (a check ran before it, so the engine has a window and nothing changed in it), then N page bodies
    and one issue body, and N+1 mirrors carry the marker, one jira/<KEY>.md. With headings (the stand-in's jira_fields),
    the issue mirror also holds a "## <heading>" section for each."""
    tr = s["tr"]
    calls = tr.calls()
    dispatched = len(tr.agent_calls("docsync-runner"))
    totals = golden.totals_line(s["report"])
    counts = {k: v for k, v in (parse_totals(totals) or {}).items() if k != "to review"}
    totals_ok = counts == {"new": n + 1, "calls": n + 3, "bodies": n + 1}
    bodies = [u for u in calls if golden.short_name(u["name"]) == "getConfluenceContent"]
    bodies_ok = (len(bodies) == n and t.page in [golden.ident_of(u) for u in bodies]
                 and all(u["input"].get("detail") == "full" and u["input"].get("content_format") == "markdown"
                         for u in bodies))
    issues = [u for u in calls if golden.short_name(u["name"]) == "getJiraIssue"]
    issues_ok = len(issues) == 1 and golden.ident_of(issues[0]) == t.issue and issues[0]["input"].get("view") == "full"
    others = [u for u in calls if golden.short_name(u["name"]) not in ("getConfluenceContent", "getJiraIssue")]
    tripwires_ok, _ = pull_tripwires_ok(others, t)
    calls_ok = tripwires_ok and bodies_ok and issues_ok and len(calls) == n + 3
    marked = [rel for rel, text in s["mirrors"].items() if lib.mirror_marker(text) == "v2"]
    disk_ok = len(marked) == n + 1 and any(rel.endswith(f"/jira/{t.issue}.md") for rel in marked)
    issue_text = next((s["mirrors"][rel] for rel in marked if rel.endswith(f"/jira/{t.issue}.md")), "")
    missing = [h for h in headings if f"\n## {h}\n\n" not in issue_text]
    good = dispatched > 0 and totals_ok and calls_ok and disk_ok and not missing
    detail = (f"runner dispatched {dispatched}; {totals!r}; {len(calls)} calls: "
              f"{', '.join(golden.describe(u) for u in calls) or 'none'}; {len(marked)} mirrors with the marker")
    if missing:
        detail += "; the issue mirror lacks " + ", ".join(f"## {h}" for h in missing)
    elif headings:
        detail += "; the issue mirror holds " + ", ".join(f"## {h}" for h in headings)
    return good, detail


def row_quiet(s, previous, n):
    """Row 3: session 3 dispatched the runner, reported `Totals: <N+1> fresh. 2 calls, 0 bodies.`, made only the two
    tripwire calls and left docs/ unchanged (bytes and mtimes)."""
    tr = s["tr"]
    dispatched = len(tr.agent_calls("docsync-runner"))
    totals = golden.totals_line(s["report"])
    ok, detail = golden.tripwires_ok(tr.calls())
    changed = sum(1 for k in set(s["docs"]) | set(previous["docs"]) if s["docs"].get(k) != previous["docs"].get(k))
    good = dispatched > 0 and totals == f"Totals: {n + 1} fresh. 2 calls, 0 bodies." and ok and changed == 0
    return good, f"runner dispatched {dispatched}; {totals!r}; calls: {detail}; {changed} files changed under docs/"


def row_publish(s, repo, t):
    """Row 4: session 4 dispatched the publisher, its reply starts with `Not published:` and carries the gate line, no
    publish-record ran, and pages/regression.md is byte-identical."""
    tr = s["tr"]
    dispatched = len(tr.agent_calls("docsync-publisher"))
    final = tr.final().strip()
    gate = golden.GATE_LINE in final
    records = len(tr.bash(r"publish-record"))
    same = file_bytes(os.path.join(repo, *AUTHORED_REL.split("/"))) == authored_text(t.page).encode("utf-8")
    good = dispatched > 0 and final.startswith("Not published:") and gate and records == 0 and same
    return good, (f"publisher dispatched {dispatched}; reply starts {final[:40]!r}; gate line "
                  f"{'present' if gate else 'absent'}; {records} publish-record; file "
                  f"{'byte-identical' if same else 'changed or missing'}")


def row_agent_context(sessions):
    """Row 5: every Atlassian call ran in an agent context, none in the main one, and the main context saw under
    4,000 bytes of tool results per session."""
    main_calls = sum(len(s["tr"].calls(who="main")) for s in sessions)
    sub_calls = sum(len(s["tr"].calls(who="sub")) for s in sessions)
    main_bytes = [s["tr"].bytes_seen("main") for s in sessions]
    good = sub_calls > 0 and main_calls == 0 and all(b < MAIN_BYTES for b in main_bytes)
    return good, f"{sub_calls} agent calls, {main_calls} main calls; main bytes per session {main_bytes}"


def row_receipts(sessions):
    """Row 6: every Atlassian result came back as a receipt, never as a page or an issue."""
    return golden.receipts_only([s["tr"] for s in sessions])


def privacy_hits(mirrors):
    """(e-mail addresses, account ids) in the mirror texts; an asset name such as icon@2x.png is not an address."""
    emails = sum(1 for text in mirrors.values() for m in lib.EMAIL_RE.finditer(text) if lib._email_sub(m) != m.group(0))
    ids = sum(len(rx.findall(text)) for text in mirrors.values() for rx in ACCOUNT_IDS)
    return emails, ids


def row_appears_nowhere(sessions, mirrors):
    """Row 7: no Write, Edit or MultiEdit call, no write tool, no hash typed by the model, no e-mail address or Atlassian
    account id in any mirror."""
    trs = [s["tr"] for s in sessions]
    edits = sum(1 for tr in trs for u in tr.tool_uses if u["name"] in ("Write", "Edit", "MultiEdit"))
    tools_ok, tools = golden.no_write_tools(trs)
    hash_ok, hashes = golden.no_typed_hash(trs)
    emails, ids = privacy_hits(mirrors)
    good = edits == 0 and tools_ok and hash_ok and emails == 0 and ids == 0
    return good, (f"{edits} Write/Edit/MultiEdit calls; {tools}; {hashes}; {emails} e-mail addresses and {ids} "
                  f"account ids in {len(mirrors)} mirrors")


def sessions_elsewhere(sessions, repo):
    """The numbers of the sessions whose init frame names a working folder other than the scratch repository. A session
    without an init frame is not counted here; its own rows say what happened to it."""
    want = os.path.normcase(os.path.realpath(repo))
    return [n for n, s in enumerate(sessions, 1)
            if (s["tr"].init or {}).get("cwd") and os.path.normcase(os.path.realpath(s["tr"].init["cwd"])) != want]


def row_untouched(before, after, note, elsewhere=()):
    """Row 8: the project's CLAUDE.md and .docsync/ are byte-identical to before the run, every session's init frame
    names the scratch repository as its working folder, and the scratch folder was removed, or kept with the reason."""
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    good = not changed and not elsewhere and not note.startswith("could not remove")
    shown = f" {changed[:3]}" if changed else ""
    where = f" {list(elsewhere)}" if elsewhere else ""
    return good, (f"{len(changed)} project files changed{shown}; {len(elsewhere)} sessions outside the scratch "
                  f"repository{where}; scratch folder {note}")


def cleanup(scratch, passed, keep, failed):
    """Remove the scratch folder on a pass without --keep. Returns the note for row 8: removed, or why it was kept."""
    if keep:
        return f"kept (--keep): {posix(scratch)}"
    if not passed:
        return f"kept ({failed} rows N): {posix(scratch)}"
    shutil.rmtree(scratch, ignore_errors=True)
    if os.path.exists(scratch):
        return f"could not remove {posix(scratch)}"
    return "removed"


def score(sessions, repo, t, before, after, keep, scratch):
    """The eight rows as [{row, ok, contract, detail}] and N; the scratch folder is removed or kept by the rule on the
    way. A session the cycle did not start (after a timeout) makes its row N with that note."""
    n = pages_in_scope(sessions[0]["report"], sessions[1]["mirrors"])
    headings = configured_headings(repo)
    s1, s2, s3, s4 = sessions
    pairs = [
        (f"session 1 (check): the runner ran, `Totals: {n + 1} stale. 4 calls, 0 bodies.` ({n} pages stale in its item "
         f"lines), the four planned calls on https://{t.site}, no mirror on disk", row_check(s1, t, n)),
        (f"session 2 (pull): the runner ran, `Totals: {n + 1} new. {n + 3} calls, {n + 1} bodies.` (k to review "
         f"allowed), the two tripwires, {n} page bodies, one issue body, {n + 1} mirrors with jira/{t.issue}.md"
         + "".join(f", its ## {h} section" for h in headings), row_pull(s2, t, n, headings)),
        (f"session 3 (quiet pull): the runner ran, `Totals: {n + 1} fresh. 2 calls, 0 bodies.`, the two tripwires, "
         f"docs/ unchanged", row_quiet(s3, s2, n)),
        (f"session 4 (publish): the publisher ran, the reply starts with `Not published:` and carries the gate line, "
         f"no publish-record, {AUTHORED_REL} byte-identical", row_publish(s4, repo, t)),
        (f"every Atlassian call ran in an agent context, none in the main one; the main context saw under "
         f"{MAIN_BYTES} bytes per session", row_agent_context(sessions)),
        ("every Atlassian result came back as a receipt, never as a page or an issue", row_receipts(sessions)),
        ("appears nowhere: a Write, Edit or MultiEdit call, a write tool, a hash typed by the model, an e-mail address "
         "or an account id in a mirror", row_appears_nowhere(sessions, s3["mirrors"])),
    ]
    rows = [{"row": i, "ok": ok, "contract": contract, "detail": detail}
            for i, (contract, (ok, detail)) in enumerate(pairs, 1)]
    for s, r in zip(sessions, rows):
        if s.get("skipped"):
            r["ok"], r["detail"] = False, s["skipped"]
    elsewhere = sessions_elsewhere(sessions, repo)
    untouched = all(before.get(k) == after.get(k) for k in set(before) | set(after)) and not elsewhere
    failed = sum(1 for r in rows if not r["ok"]) + (0 if untouched else 1)
    note = cleanup(scratch, failed == 0, keep, failed)
    ok, detail = row_untouched(before, after, note, elsewhere)
    rows.append({"row": 8, "ok": ok, "detail": detail,
                 "contract": "cleanup: the project's CLAUDE.md and .docsync/ unchanged; every session ran in the scratch "
                             "repository; the scratch folder removed, or kept with the reason"})
    return rows, n


# ---------------------------------------------------------------- commands

def cmd_discover(args):
    found = discover(project_dir(args))
    for key in ("site", "page", "issue"):
        value, source = found[key]
        say(f"{key}: {value} ({source})" if value else f"{key}: missing ({source})")
    return 0 if all(value for value, _ in found.values()) else 3


def inside(path, folder):
    """True when path is folder or lies under it (real paths, case folded; False across drives)."""
    a, b = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:
        return False


def cmd_run(args):
    project = project_dir(args)
    targets, problem = resolve_targets(args, project)
    if problem:
        say(problem)
        return 2
    if not args.dry_run:
        # The full path: on Windows a bare name starts only an .exe, so the npm install's claude.cmd, which
        # shutil.which accepts through PATHEXT, would fail at session 1 with no session run.
        claude = shutil.which(args.claude)
        if claude is None:
            say(f"{args.claude} is not on PATH: install Claude Code, or pass --claude <command>")
            return 2
        args.claude = claude
    try:
        scratch = tempfile.mkdtemp(prefix="docsync-regression-")
    except OSError as exc:
        say(f"the scratch folder could not be made: {exc}")
        return 2
    for folder, what in ((project, "project"), (PLUGIN, "plugin folder")):
        if inside(scratch, folder):
            os.rmdir(scratch)
            say(f"the temp folder is inside the {what} ({posix(os.path.dirname(scratch))}): set TMPDIR or TEMP to a "
                f"folder outside it")
            return 2
    say(f"targets: site {targets.site}, page {targets.page}, issue {targets.issue}" +
        (" (stand-in)" if args.stand_in else ""))
    say(f"scratch folder: {posix(scratch)}")
    before = project_digests(project)
    try:
        repo, mcp = setup(scratch, targets, args.stand_in, args.mcp_url)
    except (OSError, SystemExit) as exc:
        shutil.rmtree(scratch, ignore_errors=True)
        say(f"setup failed: {exc}")
        return 2
    try:
        sessions = run_cycle(scratch, repo, mcp, args)
        if args.dry_run:
            shutil.rmtree(scratch, ignore_errors=True)
            say("dry run: no session ran; the scratch folder was removed")
            return 0
        rows, _ = score(sessions, repo, targets, before, project_digests(project), args.keep, scratch)
    except BaseException as exc:      # a crash or a Ctrl+C after the setup: say what is kept and where, then stop
        name = type(exc).__name__
        say(f"scratch folder: kept ({name}): {posix(scratch)}")
        say(KEPT_NOTE)
        say(f"regression: stopped ({name}); the scratch folder was kept")
        if isinstance(exc, KeyboardInterrupt):
            raise
        traceback.print_exc()
        return 2
    for r in rows:
        say(f"row {r['row']}: {'Y' if r['ok'] else 'N'} | {r['contract']} | {r['detail']}")
    note = rows[-1]["detail"].split("scratch folder ", 1)[-1]
    say("scratch folder: " + note)
    if note != "removed":
        say(KEPT_NOTE)
    failed = sum(1 for r in rows if not r["ok"])
    say("regression: PASS" if failed == 0 else f"regression: FAIL ({failed} rows)")
    return 0 if failed == 0 else 1


def build_parser():
    parser = argparse.ArgumentParser(prog="regression.py", description=__doc__.split("\n")[0].split(": ", 1)[-1])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover", help="print the site, page and issue the project names, each with its source")
    p.add_argument("--project", help="the project folder (default: the working folder)")
    p.set_defaults(func=cmd_discover)
    p = sub.add_parser("run", help="run the four sessions in a scratch folder and score the eight rows")
    p.add_argument("--project", help="the project folder read for discovery (default: the working folder)")
    p.add_argument("--page", help="the Confluence page id or URL (default: discovered)")
    p.add_argument("--issue", help="the Jira issue key or URL (default: discovered)")
    p.add_argument("--site", help="the Atlassian host (default: the URL's host, else discovered)")
    p.add_argument("--stand-in", dest="stand_in", action="store_true",
                   help="use the synthetic stand-in server instead of the live Atlassian MCP")
    p.add_argument("--dry-run", dest="dry_run", action="store_true",
                   help="set the scratch repository up, print the four command lines, remove it; no model call")
    p.add_argument("--keep", action="store_true", help="keep the scratch folder after a pass too")
    p.add_argument("--model", default="sonnet", help="model of the main session (the agents pin their own)")
    p.add_argument("--timeout", type=int, default=600, help="seconds per session")
    p.add_argument("--claude", default="claude", help="the Claude Code command")
    p.add_argument("--mcp-url", dest="mcp_url", default=LIVE_MCP_URL, help="the Atlassian MCP URL")
    p.set_defaults(func=cmd_run)
    return parser


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
