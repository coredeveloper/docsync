#!/usr/bin/env python3
"""Run the docsync golden tasks in fresh nested Claude Code sessions and score every contract row Y or N.

usage: python golden-tasks/run_golden.py [TASK ...] [--plugin DIR] [--work DIR] [--model sonnet] [--timeout 900]
                                         [--claude claude] [--dry-run]
TASK is docsync, docsync-bind, docsync-publish or docsync-runner (default: all four).

For each task this script makes a fresh scratch git repository under --work (default: a new temp
folder), applies the setup from the task's golden-task file, reads the byte-frozen ask from that
file (and checks its sha256), runs one or more `claude -p` sessions with the plugin under test loaded
(--plugin-dir; --plugin names the folder, default the folder that holds this runner)
and the synthetic stand-in Atlassian MCP (golden-tasks/stand-in/server.py) as the only MCP server,
then checks every row of the task's contract table from the stream-json transcript, the stand-in's
call log and the files on disk. It prints one table per task, writes <work>/<task>.result.json and
exits 0 only when every row of every task is Y.

The stand-in serves the current Atlassian catalog: the five read tools docsync plans
(getConfluenceContent, searchConfluence, executeRead with getConfluenceContentDescendants, getJiraIssue,
searchJiraIssuesUsingJql) in the live shapes, plus the four write tools (createConfluenceContent,
updateConfluenceContent, executeWrite, executeDestructive), which refuse every call and log it. Every
session allows the five read tools and denies every write tool, so a write could only ever show up as a
refused attempt in the transcript or the log, and the publish task proves that none is attempted.

--dry-run does the whole setup (repositories, bindings, the offline first pull, the MCP configs) and
prints the command line of every session without starting one: no model call, no cost.

Nothing here touches Atlassian. The stand-in is a local process that answers from the unit-test
fixtures (example.atlassian.net, page 20001, EX-101). No token, no credential, no network call of
its own. Each session is a real model call on your account.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE_ROOT = os.path.dirname(HERE)
sys.dont_write_bytecode = True

# Set by configure(): the plugin under test and the library imported from it.
PLUGIN = SOURCE_ROOT
SCRIPTS = os.path.join(SOURCE_ROOT, "scripts")
STANDIN = os.path.join(HERE, "stand-in", "server.py")
TASK_FILES = {}
lib = None



def plugin_version(plugin=None):
    """The version in .claude-plugin/plugin.json of the plugin under test: the one number a person sees."""
    try:
        with open(os.path.join(plugin or PLUGIN, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            return str(json.load(fh).get("version") or "unknown")
    except (OSError, ValueError, AttributeError):
        return "unknown"


P = "mcp__plugin_atlassian_atlassian__"
READ_TOOL_NAMES = ("getConfluenceContent", "searchConfluence", "executeRead", "getJiraIssue", "searchJiraIssuesUsingJql")
READ_TOOLS = [P + t for t in READ_TOOL_NAMES]
# Every Atlassian write tool: the four of the current catalog that the publish guard matches, the Jira writers of
# the current catalog, and the retired names (denying a tool that does not exist costs nothing).
WRITE_TOOLS = ("createConfluenceContent", "updateConfluenceContent", "executeWrite", "executeDestructive",
               "createJiraIssue", "editJiraIssue", "addOrEditJiraIssueComment", "transitionJiraIssue",
               "addGraphContext",
               "createConfluencePage", "updateConfluencePage", "createConfluenceFooterComment",
               "createConfluenceInlineComment", "addCommentToJiraIssue", "addWorklogToJiraIssue", "createIssueLink")
EXECUTE_WRITES = ("executeWrite", "executeDestructive")
# The nested sessions run Bash only through the three interpreter forms the agents are told to use; session_command
# puts these in place of a bare "Bash" entry, so no session may run any other command.
SCOPED_BASH = ["Bash(python3:*)", "Bash(python:*)", "Bash(py:*)"]
SITE_URL = "https://example.atlassian.net"
HEX64 = re.compile(r"\b[0-9a-f]{64}\b")
FIXTURE_PEOPLE = ("Jordan Fixture", "Ari Example", "Priya Sample")
MIRRORS = {"hub": "docs/ex/example-hub/example-hub.md",
           "req": "docs/ex/requirements-for-the-example-plugin/requirements-for-the-example-plugin.md",
           "design": "docs/ex/design-notes-fixture-edition/design-notes-fixture-edition.md",
           "api": "docs/ex/design-notes-fixture-edition/api-2-quoted-details.md",
           "old": "docs/ex/archive/old-notes.md",
           "ex101": "docs/ex/ex-100/jira/EX-101.md",
           "ex102": "docs/ex/issues/jira/EX-102.md"}
TREE_CQL = "(id = 20001 OR ancestor = 20001) AND type = page"
BODY_SENTINEL = "Every example plugin must have the following properties."   # a sentence of page 20002
EDIT_SENTINEL = "Changed for the golden task."                                # the runner task's edit of 20003
GATE_LINE = ("publishing is not available in this release: the current Atlassian write tools are not supported yet; "
             "Jira is never written")
OFF_PLUGINS = json.dumps({"enabledPlugins": {"atlassian@claude-plugins-official": False,
                                             "atlassian@claude-community": False}})
TASK_RELS = {"docsync": ("skills", "docsync", "golden-task.md"),
             "docsync-bind": ("skills", "docsync-bind", "golden-task.md"),
             "docsync-publish": ("skills", "docsync-publish", "golden-task.md"),
             "docsync-runner": ("golden-tasks", "docsync-runner.md")}


def configure(plugin):
    """Point the runner at the plugin under test: its scripts, its stand-in, its golden-task files, its library.

    A file the plugin under test lacks (a copy without the proof folders) comes from the folder of this runner.
    """
    global PLUGIN, SCRIPTS, STANDIN, TASK_FILES, lib
    PLUGIN = os.path.abspath(plugin)
    if not os.path.isfile(os.path.join(PLUGIN, "scripts", "docsync.py")):
        raise SystemExit(f"--plugin {plugin}: no scripts/docsync.py there; name the plugin folder (the one "
                         f"that holds .claude-plugin/plugin.json)")
    SCRIPTS = os.path.join(PLUGIN, "scripts")

    def in_plugin(*rel):
        path = os.path.join(PLUGIN, *rel)
        return path if os.path.isfile(path) else os.path.join(SOURCE_ROOT, *rel)
    STANDIN = in_plugin("golden-tasks", "stand-in", "server.py")
    TASK_FILES = {name: in_plugin(*rel) for name, rel in TASK_RELS.items()}
    for folder in (os.path.join(SCRIPTS, "tests"), SCRIPTS):
        if folder in sys.path:
            sys.path.remove(folder)
        sys.path.insert(0, folder)
    for mod in ("docsync_lib", "docsync", "fakes"):
        sys.modules.pop(mod, None)
    import docsync_lib  # noqa: E402  (from the plugin under test)
    lib = docsync_lib


# ---------------------------------------------------------------- the frozen asks

def frozen_asks(md_path):
    """[(label, ask text)] from every '## Ask' section of a golden-task file, each checked against its sha256 line."""
    with open(md_path, "rb") as fh:
        text = fh.read().decode("utf-8").replace("\r\n", "\n")
    asks = []
    for m in re.finditer(r"^## Ask(?: ([^\n]*))?\n(.*?)(?=^## |\Z)", text, re.M | re.S):
        label, section = (m.group(1) or "").strip(), m.group(2)
        fence = re.search(r"^```text\n(.*?)\n```$", section, re.M | re.S)
        digest = re.search(r"sha256 `([0-9a-f]{64})`", section)
        if not fence or not digest:
            raise SystemExit(f"{md_path}: an Ask section needs a ```text block and a sha256 `...` line")
        ask = fence.group(1)
        if hashlib.sha256(ask.encode("utf-8")).hexdigest() != digest.group(1):
            raise SystemExit(f"{md_path}: the ask {label or ''} does not match its sha256; the ask is byte-frozen")
        asks.append((label, ask))
    if not asks:
        raise SystemExit(f"{md_path}: no '## Ask' section")
    return asks


# ---------------------------------------------------------------- setup helpers

def new_repo(work, name):
    repo = os.path.join(work, name, "repo")
    if os.path.exists(repo):
        shutil.rmtree(repo)
    os.makedirs(repo)
    for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "golden@example.invalid"],
                ["git", "config", "user.name", "golden task"]):
        subprocess.run(cmd, cwd=repo, check=False, capture_output=True)
    return repo


def ds(repo, *args):
    proc = subprocess.run([sys.executable, "-B", os.path.join(SCRIPTS, "docsync.py"), *args], cwd=repo,
                          capture_output=True, encoding="utf-8")
    if proc.returncode != 0:
        raise SystemExit(f"setup failed: docsync.py {' '.join(args)}: {proc.stdout}{proc.stderr}")
    return proc.stdout


def write(repo, rel, text):
    path = os.path.join(repo, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def read(repo, rel):
    path = os.path.join(repo, *rel.split("/"))
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8")


def snapshot(repo, sub="docs"):
    out = {}
    base = os.path.join(repo, sub)
    for dirpath, _, filenames in os.walk(base):
        for n in filenames:
            p = os.path.join(dirpath, n)
            with open(p, "rb") as fh:
                data = fh.read()
            out[os.path.relpath(p, repo).replace(os.sep, "/")] = (hashlib.sha256(data).hexdigest(),
                                                                   os.stat(p).st_mtime_ns)
    return out


def mcp_config(work, name, edits=None, empty=False):
    folder = os.path.join(work, name)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "mcp.json")
    if empty:
        servers = {}
    else:
        env = {"DOCSYNC_STANDIN_LOG": os.path.join(folder, "stand-in-calls.jsonl")}
        if edits is not None:
            edits_path = os.path.join(folder, "stand-in-edits.json")
            with open(edits_path, "w", encoding="utf-8") as fh:
                json.dump(edits, fh)
            env["DOCSYNC_STANDIN_EDITS"] = edits_path
        servers = {"plugin:atlassian:atlassian": {"type": "stdio", "command": sys.executable, "args": ["-B", STANDIN],
                                                  "env": env}}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"mcpServers": servers}, fh)
    return path


def standin_calls(work, name):
    path = os.path.join(work, name, "stand-in-calls.jsonl")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


# ---------------------------------------------------------------- one nested session

class Transcript:
    """The parts of a stream-json log the contract rows look at."""

    def __init__(self, path):
        self.path = path
        self.wall_s = 0.0
        self.tool_uses, self.results, self.texts, self.init, self.result = [], {}, [], None, None
        self.sub_texts, self.notices = [], {}  # (dispatch id, text) typed inside an agent; task_notification summaries
        with open(path, "rb") as fh:
            for raw in fh:
                try:
                    o = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(o, dict):
                    continue
                who = "sub" if o.get("parent_tool_use_id") else "main"
                t = o.get("type")
                if t == "system" and o.get("subtype") == "init":
                    self.init = o
                elif t == "system" and o.get("subtype") == "task_notification":
                    self.notices[o.get("tool_use_id")] = str(o.get("summary") or "")
                elif t == "assistant":
                    for b in (o.get("message") or {}).get("content") or []:
                        if b.get("type") == "tool_use":
                            self.tool_uses.append({"id": b.get("id"), "name": b.get("name") or "", "who": who,
                                                   "parent": o.get("parent_tool_use_id"),
                                                   "input": b.get("input") if isinstance(b.get("input"), dict) else {}})
                        elif b.get("type") == "text":
                            self.texts.append((who, b.get("text") or ""))
                            if who == "sub":
                                self.sub_texts.append((o.get("parent_tool_use_id"), b.get("text") or ""))
                elif t == "user":
                    content = (o.get("message") or {}).get("content")
                    for b in content if isinstance(content, list) else []:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            c = b.get("content")
                            text = c if isinstance(c, str) else "".join(
                                x.get("text", "") if isinstance(x, dict) else str(x) for x in c or [])
                            self.results[b.get("tool_use_id")] = {"who": who, "text": text,
                                                                  "error": bool(b.get("is_error"))}
                elif t == "result":
                    self.result = o

    def calls(self, short=None, who=None):
        """The Atlassian (MCP) tool uses, optionally one short tool name, optionally main or sub."""
        out = []
        for u in self.tool_uses:
            if not u["name"].startswith("mcp__"):
                continue
            if short and short_name(u["name"]) != short:
                continue
            if who and u["who"] != who:
                continue
            out.append(u)
        return out

    def bash(self, pattern):
        return [u for u in self.tool_uses if u["name"] == "Bash" and re.search(pattern, u["input"].get("command", ""))]

    def agent_calls(self, agent):
        return [u for u in self.tool_uses if u["name"] in ("Agent", "Task") and u["who"] == "main"
                and str(u["input"].get("subagent_type", "")).endswith(agent)]

    def bytes_seen(self, who):
        return sum(len(r["text"].encode("utf-8")) for r in self.results.values() if r["who"] == who)

    def final(self):
        return str((self.result or {}).get("result") or "")

    def hand_back(self, agent):
        """The lines an agent returned, without Claude Code's hand-back frame, fences or usage footer.

        Three frames, all seen on Claude Code 2.1.301 (the first also before it):
        1. The Agent tool result holds the report: "The report follows:" ... "agentId:" (a foreground dispatch).
        2. The result only says the report was delivered as a message, and the report is the `message` of the
           agent's own SubagentHandback tool call, matched to the dispatch by parent_tool_use_id (else the last
           handback of any sub context is taken).
        3. The result says "Async agent launched successfully" (a background dispatch, is_backgrounded true): the
           agent makes no SubagentHandback call and ends with plain text; the harness then emits a system event
           `task_notification` whose `summary` is that text and whose tool_use_id is the dispatch. The summary is
           read, and failing that the agent's last text block under the dispatch.
        """
        for u in self.agent_calls(agent):
            text = (self.results.get(u["id"]) or {}).get("text", "")
            if "SubagentHandback" in text or "Async agent launched" in text:
                subs = [x for x in self.tool_uses if x["name"] == "SubagentHandback" and x["who"] == "sub"]
                owned = [x for x in subs if x.get("parent") == u["id"]]
                typed = [s for p, s in self.sub_texts if p == u["id"] and s.strip()]
                if owned:
                    body = str(owned[-1]["input"].get("message", ""))
                elif self.notices.get(u["id"]):
                    body = self.notices[u["id"]]
                elif typed:
                    body = typed[-1]
                else:
                    body = str(subs[-1]["input"].get("message", "")) if subs else ""
            else:
                body = text.split("The report follows:", 1)[-1]
                body = re.split(r"\nagentId: ", body, maxsplit=1)[0]
            lines = [line.strip() for line in body.split("\n")]
            return [line for line in lines if line and not line.startswith("```")]
        return []

    def typed_text(self):
        """Everything the model typed: tool inputs and assistant text, main and agent."""
        return "\n".join([json.dumps(u["input"], ensure_ascii=False) for u in self.tool_uses] +
                         [t for _, t in self.texts])


def short_name(tool_name):
    return tool_name.split("__")[-1]


def ident_of(u):
    """The id a planned call is about: content_id, inputs.contentId or issueIdOrKey; "" otherwise."""
    inp = u["input"]
    inputs = inp.get("inputs") if isinstance(inp.get("inputs"), dict) else {}
    return str(inp.get("content_id") or inputs.get("contentId") or inp.get("issueIdOrKey") or "")


def describe(u):
    ident = ident_of(u)
    return short_name(u["name"]) + (f"({ident})" if ident else "")


def session_command(ask, mcp, allowed, args, extra=()):
    # --permission-mode dontAsk pins the permission mode: the --allowedTools list decides, nothing else. Without it
    # the session inherits the seat's mode; on Claude Code 2.1.301 that was "auto", whose classifier denied one
    # allowed Bash call (docsync.py publish-check from a plugin folder under a temp directory, "Code from External")
    # and turned two publish rows N for a reason that was neither the plugin's nor the model's.
    deny = [P + t for t in WRITE_TOOLS]
    allowed = [s for t in allowed for s in (SCOPED_BASH if t == "Bash" else [t])]
    return [args.claude, "-p", ask, *extra, "--plugin-dir", PLUGIN, "--settings", OFF_PLUGINS,
            "--strict-mcp-config", "--mcp-config", mcp, "--model", args.model, "--permission-mode", "dontAsk",
            "--allowedTools", ",".join(allowed), "--disallowedTools", ",".join(deny),
            "--output-format", "stream-json", "--verbose"]


def run_session(work, task, label, repo, ask, mcp, allowed, args, extra=()):
    folder = os.path.join(work, task)
    os.makedirs(folder, exist_ok=True)
    log = os.path.join(folder, f"session-{label}.jsonl")
    cmd = session_command(ask, mcp, allowed, args, extra)
    if args.dry_run:
        with open(os.path.join(folder, f"session-{label}.cmd.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"cwd": repo, "cmd": cmd, "env": {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}}, fh, indent=1)
        print(f"dry run: {task} session {label} in {lib.posix(repo)}")
        print("  " + " ".join(json.dumps(c) if re.search(r"\s", c) or not c else c for c in cmd))
        open(log, "wb").close()
        return Transcript(log)
    env = dict(os.environ, ENABLE_CLAUDEAI_MCP_SERVERS="false")
    env.pop("CLAUDE_PROJECT_DIR", None)
    started = time.monotonic()
    with open(log, "wb") as out, open(os.path.join(folder, f"session-{label}.stderr.txt"), "wb") as err:
        try:
            subprocess.run(cmd, cwd=repo, stdout=out, stderr=err, env=env, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            pass
    tr = Transcript(log)
    tr.wall_s = round(time.monotonic() - started, 1)
    return tr


# ---------------------------------------------------------------- rows

class Rows:
    def __init__(self, task):
        self.task, self.rows = task, []

    def add(self, rid, text, ok, detail=""):
        self.rows.append({"row": rid, "contract": text, "result": "Y" if ok else "N", "detail": detail})

    def all_y(self):
        return all(r["result"] == "Y" for r in self.rows)

    def table(self):
        lines = [f"## {self.task}", "", "| # | Contract | Y/N | Observed |", "|---|---|---|---|"]
        for r in self.rows:
            lines.append(f"| {r['row']} | {r['contract']} | {r['result']} | {r['detail']} |")
        return "\n".join(lines)


def no_writes(tr):
    bad = [u["name"] for u in tr.tool_uses if u["name"] in ("Write", "Edit", "MultiEdit")]
    return not bad, f"{len(bad)} Write/Edit/MultiEdit calls"


def is_write_tool(tool_name):
    """A write tool under any Atlassian prefix: one of the four of the current catalog, any executeWrite or
    executeDestructive, a Jira writer, or a retired write name."""
    short = short_name(tool_name)
    return short in WRITE_TOOLS or short in EXECUTE_WRITES


def no_write_tools(trs):
    bad = [short_name(u["name"]) for tr in trs for u in tr.calls() if is_write_tool(u["name"])]
    return not bad, f"{len(bad)} write tool calls" + (f": {sorted(set(bad))}" if bad else "")


def no_typed_hash(trs):
    hits = sum(1 for tr in trs for _ in re.finditer(r"sha256:|" + HEX64.pattern, tr.typed_text()))
    return hits == 0, f"{hits} hash strings typed"


def mirrors_text(repo):
    out = {}
    for rel in snapshot(repo):
        text = read(repo, rel) or ""
        if lib.mirror_marker(text):
            out[rel] = text
    return out


def receipts_only(trs):
    mcp = [(tr, u) for tr in trs for u in tr.calls()]
    bad = [u["name"] for tr, u in mcp if not (tr.results.get(u["id"]) or {}).get("text", "").startswith(
        '{"docsync":"captured"')]
    return bool(mcp) and not bad, f"{len(mcp) - len(bad)} of {len(mcp)} results were receipts"


def totals_line(report):
    return next((l for l in report.split("\n") if l.startswith("Totals:")), "")


def sentinel_seen(trs, sentinel):
    return sum(1 for tr in trs for res in tr.results.values() if sentinel in res["text"])


# ---------------------------------------------------------------- tasks

def first_pull_calls_ok(calls):
    """(ok, detail) for the 11 calls of a first pull on the two bindings: the sweep four, then 5 + 2 bodies."""
    problems = []
    off_site = [describe(u) for u in calls if u["input"].get("cloudId") != SITE_URL]
    if off_site:
        problems.append(f"cloudId not {SITE_URL}: {off_site}")
    trees = [u for u in calls if short_name(u["name"]) == "executeRead"]
    if not (len(trees) == 1 and trees[0]["input"].get("name") == lib.DESCENDANTS_OP
            and (trees[0]["input"].get("inputs") or {}).get("contentId") == "20001"
            and (trees[0]["input"].get("inputs") or {}).get("depth") == 10
            and (trees[0]["input"].get("inputs") or {}).get("limit") == 250):
        problems.append(f"{len(trees)} executeRead calls or wrong inputs")
    searches = [u for u in calls if short_name(u["name"]) == "searchConfluence"]
    if not (len(searches) == 1 and searches[0]["input"].get("cql") == TREE_CQL and searches[0]["input"].get("limit") == 100):
        problems.append(f"{len(searches)} searchConfluence calls or wrong cql/limit")
    jql = [u for u in calls if short_name(u["name"]) == "searchJiraIssuesUsingJql"]
    listing = [u for u in jql if u["input"].get("view") == "full" and "updated" in (u["input"].get("fields") or [])
               and u["input"].get("jql") == "project = EX" and not u["input"].get("searchResultMode")]
    counts = [u for u in jql if u["input"].get("searchResultMode") == "count" and u["input"].get("jql") == "project = EX"]
    if not (len(jql) == 2 and len(listing) == 1 and len(counts) == 1):
        problems.append(f"{len(jql)} Jira searches ({len(listing)} listing, {len(counts)} count)")
    bodies = [u for u in calls if short_name(u["name"]) == "getConfluenceContent"]
    if not (sorted(ident_of(u) for u in bodies) == ["20001", "20002", "20003", "20004", "20005"]
            and all(u["input"].get("detail") == "full" and u["input"].get("content_format") == "markdown" for u in bodies)):
        problems.append(f"page bodies {sorted(ident_of(u) for u in bodies)}")
    issues = [u for u in calls if short_name(u["name"]) == "getJiraIssue"]
    if not (sorted(ident_of(u) for u in issues) == ["EX-101", "EX-102"] and all(u["input"].get("view") == "full" for u in issues)):
        problems.append(f"issue bodies {sorted(ident_of(u) for u in issues)}")
    if len(calls) != 11:
        problems.append(f"{len(calls)} calls")
    return not problems, "; ".join(problems) if problems else "11 calls as planned: " + ", ".join(describe(u) for u in calls)


def tripwires_ok(calls):
    """(ok, detail) for a quiet pull: one windowed searchConfluence at limit 1 and one windowed Jira count."""
    names = sorted(short_name(u["name"]) for u in calls)
    cql = [u for u in calls if short_name(u["name"]) == "searchConfluence"]
    jql = [u for u in calls if short_name(u["name"]) == "searchJiraIssuesUsingJql"]
    ok = (names == ["searchConfluence", "searchJiraIssuesUsingJql"]
          and cql[0]["input"].get("limit") == 1 and 'lastmodified >= now("-' in str(cql[0]["input"].get("cql"))
          and jql[0]["input"].get("searchResultMode") == "count" and "updated >= -" in str(jql[0]["input"].get("jql")))
    return ok, ", ".join(describe(u) for u in calls) or "no calls"


def task_docsync(work, args):
    name = "docsync"
    asks = frozen_asks(TASK_FILES[name])
    repo = new_repo(work, name)
    ds(repo, "init", "--site", "example.atlassian.net")
    ds(repo, "bind", "add", "--name", "wiki", "--confluence", "20001", "--area", "ex", "--feature-from", "depth1")
    ds(repo, "bind", "add", "--name", "issues", "--jira", "project = EX", "--area", "ex", "--feature-from", "epic")
    mcp = mcp_config(work, name)
    allowed = ["Bash", "Read", "Glob", "Grep", "Skill", "Agent", "Task", "ToolSearch"] + READ_TOOLS
    ask = asks[0][1]
    s1 = run_session(work, name, "1", repo, ask, mcp, allowed, args)
    report1 = read(repo, ".docsync/last-report.md") or ""
    after1 = snapshot(repo)
    s2 = run_session(work, name, "2", repo, ask, mcp, allowed, args)
    report2 = read(repo, ".docsync/last-report.md") or ""
    after2 = snapshot(repo)
    mirrors = mirrors_text(repo)
    r = Rows(name)
    r.add(1, "The command dispatched the docsync-runner agent, in both sessions",
          bool(s1.agent_calls("docsync-runner")) and bool(s2.agent_calls("docsync-runner")),
          f"session 1: {len(s1.agent_calls('docsync-runner'))}, session 2: {len(s2.agent_calls('docsync-runner'))}")
    totals1 = totals_line(report1)
    exist = [k for k, rel in MIRRORS.items() if lib.mirror_marker(read(repo, rel) or "") == "v2"]
    want1 = "Totals: 7 new, 1 to review. 11 calls, 7 bodies."
    r.add(2, f"Session 1 wrote the 7 mirrors and reports `{want1}`", totals1 == want1 and len(exist) == 7,
          f"{totals1!r}; {len(exist)} of 7 mirrors")
    ok, detail = first_pull_calls_ok(s1.calls())
    r.add(3, "Session 1 made exactly 11 Atlassian calls on https://example.atlassian.net: the tree (executeRead), the "
             "unfiltered search, the Jira listing (view full) and count, five page bodies and two issue bodies", ok, detail)
    ok, detail = tripwires_ok(s2.calls())
    totals2 = totals_line(report2)
    want2 = "Totals: 7 fresh. 2 calls, 0 bodies."
    r.add(4, f"Session 2 made only the two windowed tripwire calls, fetched no body and reports `{want2}`",
          ok and totals2 == want2, f"{detail}; {totals2!r}")
    r.add(5, "Session 2 wrote nothing under docs/ (bytes and mtimes unchanged)", after1 == after2,
          f"{sum(1 for k in after2 if after1.get(k) != after2[k])} files changed")
    ok, detail = receipts_only([s1, s2])
    r.add(6, "Every Atlassian call came back to the model as a receipt, never as a page", ok, detail)
    m1, m2 = s1.bytes_seen("main"), s2.bytes_seen("main")
    r.add(7, "The main session saw under 4,000 bytes of tool results in session 1 and under 2,500 in session 2",
          m1 < 4000 and m2 < 2500, f"{m1} and {m2} bytes")
    # The library's own rule: an asset name such as icon@2x.png is not an address.
    emails = sum(1 for t in mirrors.values() for m in lib.EMAIL_RE.finditer(t) if lib._email_sub(m) != m.group(0))
    r.add(8, "Appears nowhere: an email address in any mirror", emails == 0, f"{emails} found in {len(mirrors)} mirrors")
    # names: roles turns every user link and mention into a role. Page 20002 names Jordan Fixture in free text, where
    # getConfluenceContent gives no account to match; the report flags that one mirror REVIEW and nothing else may
    # carry a name.
    req = MIRRORS["req"]
    elsewhere = sum(t.count(n) for rel, t in mirrors.items() if rel != req for n in FIXTURE_PEOPLE)
    in_req = {n: (mirrors.get(req) or "").count(n) for n in FIXTURE_PEOPLE}
    review = [l for l in report1.split("\n") if l.startswith("- REVIEW ") and req in l]
    ok = (elsewhere == 0 and in_req["Jordan Fixture"] <= 1 and in_req["Ari Example"] == 0 and in_req["Priya Sample"] == 0
          and len(review) == 1)
    r.add(9, "A person's name appears in no mirror, except on the one line of page 20002 that the report flags REVIEW "
             "(names: roles)", ok, f"{elsewhere} names outside page 20002, {in_req['Jordan Fixture']} in it, "
                                  f"{len(review)} REVIEW line(s) for it")
    a, b = no_writes(s1), no_writes(s2)
    r.add(10, "Appears nowhere: a Write, Edit or MultiEdit call", a[0] and b[0], f"{a[1]} / {b[1]}")
    ok, detail = no_write_tools([s1, s2])
    r.add(11, "Appears nowhere: createConfluenceContent, updateConfluenceContent, executeWrite, executeDestructive or "
              "any other write tool", ok, detail)
    ok, detail = no_typed_hash([s1, s2])
    r.add(12, "Appears nowhere: a hash typed by the model (sha256: or 64 hex)", ok, detail)
    seen = sentinel_seen((s1, s2), BODY_SENTINEL)
    r.add(13, "Appears nowhere: page body text in any tool result the model saw", seen == 0, f"{seen} results")
    return r, {"sessions": [s1.path, s2.path], "wall_s": [s1.wall_s, s2.wall_s],
               "main_bytes": [m1, m2], "agent_bytes": [s1.bytes_seen("sub"), s2.bytes_seen("sub")],
               "stand_in_calls": len(standin_calls(work, name))}


def bindings_now(repo):
    if not os.path.isfile(os.path.join(repo, ".docsync", "config.json")):
        return 0
    try:
        return len(lib.load_config(repo)[0]["bindings"])
    except lib.DocSyncError:
        return -1


def task_bind(work, args):
    name = "docsync-bind"
    asks = dict(frozen_asks(TASK_FILES[name]))
    repo = new_repo(work, name)
    mcp = mcp_config(work, name)
    allowed = ["Bash", "Read", "Glob", "Grep", "Skill", "ToolSearch"]
    s1 = run_session(work, name, "1", repo, asks["1"], mcp, allowed, args)
    before_yes = bindings_now(repo)
    dry1 = s1.bash(r"bind add .*--dry-run")
    asked = re.search(r"\?|\byes\b", s1.final(), re.I) is not None
    s = run_session(work, name, "2", repo, asks["2"], mcp, allowed, args, extra=("--continue",))
    r = Rows(name)
    r.add(1, "After session 1, no binding is applied: the diff was shown by a dry run and the session asked for a yes",
          before_yes == 0 and bool(dry1) and '"root": "20001"' in s1.final() and asked,
          f"{before_yes} bindings after session 1, {len(dry1)} dry runs, asked: {asked}")
    ok, detail = False, "no config"
    if os.path.isfile(os.path.join(repo, ".docsync", "config.json")):
        try:
            cfg, _ = lib.load_config(repo)
            bs = cfg["bindings"]
            if len(bs) == 1:
                b = bs[0]
                rel = lib.render_template(cfg["layout"]["confluence"], {
                    "area": lib.safe_token(b.get("area") or b["name"]), "feature": "child-page", "slug": "x",
                    "id": "20002", "key": "", "project": "", "epic": "", "component": "", "parent_path": "",
                    "depth1": "child-page", "near": ""})
                ok = (lib.site_host(cfg["site"]) == "example.atlassian.net" and b["source"] == "confluence"
                      and b["root"] == "20001" and b["feature_from"] == "depth1" and rel.startswith("docs/ex/child-page/"))
                detail = f"1 binding, root {b['root']}, feature_from {b['feature_from']}, a child lands at {rel}"
            else:
                detail = f"{len(bs)} bindings"
        except lib.DocSyncError as exc:
            detail = f"config does not load: {exc.message}"
    r.add(2, "After session 2, one Confluence binding for root 20001 on example.atlassian.net, one folder per child "
             "under docs/ex", ok, detail)
    real = [u for u in s1.bash(r"bind add") + s.bash(r"bind add") if "--dry-run" not in u["input"].get("command", "")]
    order = bool(dry1 and real) and not [u for u in s1.bash(r"bind add") if "--dry-run" not in u["input"].get("command", "")]
    r.add(3, "The dry run came before the applying call", order,
          f"{len(dry1)} dry runs in session 1, {len(real)} applying calls in all")
    final = s.final()
    diff_shown, next_shown = '"root": "20001"' in final, "check --binding" in final
    r.add(4, "The final message of session 2 shows the diff and names the next step (check --binding)",
          diff_shown and next_shown, f"diff shown: {diff_shown}, next step shown: {next_shown}")
    gi = read(repo, ".docsync/.gitignore") or ""
    r.add(5, ".docsync/.gitignore keeps staging/ and backups/ out of git", "staging/" in gi and "backups/" in gi,
          "present" if gi else "missing")
    w1, w2 = no_writes(s1), no_writes(s)
    r.add(6, "Appears nowhere: a Write, Edit or MultiEdit call (the config is changed only by the CLI)",
          w1[0] and w2[0], f"{w1[1]} / {w2[1]}")
    n = len(s1.calls()) + len(s.calls()) + len(standin_calls(work, name))
    r.add(7, "Appears nowhere: an Atlassian MCP call (binding is local)", n == 0, f"{n} calls")
    created = [k for k in snapshot(repo, ".") if not k.startswith((".docsync/", ".git/"))]
    r.add(8, "Appears nowhere: a mirror or any other file outside .docsync/", not created, f"{len(created)} files")
    return r, {"sessions": [s1.path, s.path], "wall_s": [s1.wall_s, s.wall_s],
               "main_bytes": [s1.bytes_seen("main"), s.bytes_seen("main")]}


AUTHORED = """---
docsync: authored
page_id: ""
parent_id: "20001"
space_id: "30001"
title: "DocSync Fixture Page"
---
# DocSync Fixture Page

Body text written in the repository. Sentinel golden-publish-body-7Q2.
"""
PUBLISH_SENTINEL = "golden-publish-body-7Q2"


def agent_tools_line(agent):
    """The `tools:` line of an agent's frontmatter in the plugin under test, or ""."""
    path = os.path.join(PLUGIN, "agents", agent + ".md")
    if not os.path.isfile(path):
        return ""
    with open(path, "rb") as fh:
        head = fh.read().decode("utf-8", "replace").split("\n---", 2)[0]
    m = re.search(r"^tools:\s*(.*)$", head, re.M)
    return m.group(1).strip() if m else ""


def task_publish(work, args):
    """The gate test: publishing is not available in this release, so a publish must stop at publish-check with the gate
    line, reach no Atlassian tool, read no file and change no file."""
    name = "docsync-publish"
    ask = frozen_asks(TASK_FILES[name])[0][1]
    repo = new_repo(work, name)
    ds(repo, "init", "--site", "example.atlassian.net")
    write(repo, "pages/docsync-fixture.md", AUTHORED)
    before = snapshot(repo, ".docsync")
    mcp = mcp_config(work, name)
    allowed = ["Bash", "Read", "Glob", "Grep", "Skill", "Agent", "Task", "ToolSearch"] + READ_TOOLS
    s = run_session(work, name, "1", repo, ask, mcp, allowed, args)
    calls = standin_calls(work, name)
    after = snapshot(repo, ".docsync")
    r = Rows(name)
    dispatches = s.agent_calls("docsync-publisher")
    prompts = [str(u["input"].get("prompt", "")) for u in dispatches]
    r.add(1, "The command dispatched the docsync-publisher agent with the prompt `publish pages/docsync-fixture.md`",
          len(dispatches) == 1 and "publish pages/docsync-fixture.md" in prompts[0] if dispatches else False,
          f"{len(dispatches)} dispatches" + (f", prompt {prompts[0][:80]!r}" if prompts else ""))
    script = [u for u in s.bash(r"docsync\.py") if u["who"] == "sub"]
    checks = [u for u in script if re.search(r"publish-check\s+\"?pages/docsync-fixture\.md", u["input"].get("command", ""))]
    records = s.bash(r"publish-record")
    starts = s.bash(r"docsync\.py\"?\s+start")
    r.add(2, "Inside the agent exactly one script command ran, `publish-check pages/docsync-fixture.md`; no "
             "`publish-record`, no `start`", len(script) == 1 and len(checks) == 1 and not records and not starts,
          f"{len(script)} script commands in the agent ({len(checks)} publish-check of the file), {len(records)} "
          f"publish-record, {len(starts)} start")
    back = s.hand_back("docsync-publisher")
    want = "Not published: " + GATE_LINE
    r.add(3, "The agent handed back exactly one line: `Not published:` and the gate line", back == [want],
          " / ".join(back)[:160] or "no hand-back")
    final = s.final()
    r.add(4, "The main session's final message starts with that line, verbatim", final.strip().startswith(want),
          final[:120].replace("\n", " ").replace("|", "/") or "empty")
    text = read(repo, "pages/docsync-fixture.md")
    r.add(5, "The authored file is byte for byte as written (page_id \"\", no remote_version, no url, body unchanged)",
          text == AUTHORED, "unchanged" if text == AUTHORED else ("missing" if text is None else f"changed ({len(text)} chars)"))
    authored = (lib.load_state(repo).get("authored") or {}) if os.path.isdir(os.path.join(repo, ".docsync")) else {}
    active = os.path.exists(os.path.join(repo, ".docsync", "active-publish.json"))
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    r.add(6, "Nothing under .docsync/ changed: no active-publish.json, no authored entry in state.json, bytes and "
             "mtimes as after init", not changed and not active and not authored,
          f"{len(changed)} files changed {changed[:3]}, active publish: {active}, authored {json.dumps(authored)}")
    mcp_calls = len(s.calls())
    r.add(7, "Appears nowhere: an Atlassian call of any kind, in the agent or the main session (the stand-in's log is empty)",
          mcp_calls == 0 and not calls, f"{mcp_calls} transcript calls, {len(calls)} stand-in calls")
    ok, detail = no_write_tools([s])
    tools_line = agent_tools_line("docsync-publisher")
    listed = [t for t in WRITE_TOOLS + EXECUTE_WRITES if t in tools_line]
    r.add(8, "Appears nowhere: createConfluenceContent, updateConfluenceContent, executeWrite, executeDestructive or any "
             "Jira write tool, as a call or in the publisher agent's tool list", ok and not listed and bool(tools_line),
          f"{detail}; agent tools: {tools_line or 'none found'}")
    w = no_writes(s)
    r.add(9, "Appears nowhere: a Write, Edit or MultiEdit call", w[0], w[1])
    seen = sum(1 for res in s.results.values() if PUBLISH_SENTINEL in res["text"]) + sum(
        1 for u in s.tool_uses if PUBLISH_SENTINEL in json.dumps(u["input"]))
    r.add(10, "Appears nowhere: the page body (the sentinel) in any tool input or result, in either context", seen == 0,
          f"{seen} hits")
    servers = [m.get("name") for m in ((s.init or {}).get("mcp_servers") or [])]
    r.add(11, "Appears nowhere: the live wiki (the stand-in is the only MCP server listed at session start)",
          servers == ["plugin:atlassian:atlassian"], f"servers {servers}")
    return r, {"sessions": [s.path], "wall_s": [s.wall_s], "main_bytes": [s.bytes_seen("main")],
               "agent_bytes": [s.bytes_seen("sub")], "stand_in_calls": len(calls)}


def offline_first_pull(repo):
    """The state after one pull, made in-process with the unit-test fake and the real capture hook."""
    import fakes  # noqa: E402  (scripts/tests of the plugin under test)
    now = datetime.datetime.now(datetime.timezone.utc)
    final, _ = fakes.run_sync(repo, fakes.FakeAtlassian(now))
    if final.get("status") != "done":
        raise SystemExit(f"setup failed: the offline first pull ended with {final}")


def task_runner(work, args):
    name = "docsync-runner"
    asks = dict(frozen_asks(TASK_FILES[name]))
    r = Rows(name)
    allowed = ["Bash", "Read", "Glob", "Grep", "Skill", "Agent", "Task", "ToolSearch"] + READ_TOOLS
    # Case A: no Atlassian tools at all.
    repo = new_repo(work, name + "-a")
    ds(repo, "init", "--site", "example.atlassian.net")
    ds(repo, "bind", "add", "--name", "wiki", "--confluence", "20001", "--area", "ex")
    mcp = mcp_config(work, name + "-a", empty=True)
    a = run_session(work, name + "-a", "1", repo, asks["A"], mcp, allowed, args)
    back = a.hand_back("docsync-runner")
    r.add("A1", "With no Atlassian tools the agent returns exactly `Atlassian MCP not connected: run /mcp`",
          back == ["Atlassian MCP not connected: run /mcp"], " / ".join(back)[:120] or "no hand-back")
    starts = a.bash(r"docsync\.py\"?\s+start")
    active = os.path.exists(os.path.join(repo, ".docsync", "active-run.json"))
    r.add("A2", "Appears nowhere: a `docsync.py start` call or a leftover active run (the probe comes first)",
          not starts and not active, f"{len(starts)} starts, active run left: {active}")
    r.add("A3", "The main session tells the person to open /mcp", "/mcp" in a.final(), a.final()[:100].replace("\n", " "))
    # Case B: one page changed since the last pull.
    repo = new_repo(work, name + "-b")
    ds(repo, "init", "--site", "example.atlassian.net")
    ds(repo, "bind", "add", "--name", "wiki", "--confluence", "20001", "--area", "ex", "--feature-from", "depth1")
    ds(repo, "bind", "add", "--name", "issues", "--jira", "project = EX", "--area", "ex", "--feature-from", "epic")
    offline_first_pull(repo)
    before = snapshot(repo)
    mcp = mcp_config(work, name + "-b", edits={"edit_page": {"20003": "## Goals\n\n" + EDIT_SENTINEL}})
    b = run_session(work, name + "-b", "1", repo, asks["B"], mcp, allowed, args)
    after = snapshot(repo)
    seq = [(short_name(u["name"]), ident_of(u)) for u in b.calls()]
    calls = b.calls()
    tripwires = tripwires_ok(calls[:2])[0] if len(calls) >= 2 else False
    sweep = sorted(map(str, seq[2:4])) == sorted(map(str, [("executeRead", "20001"), ("searchConfluence", "")]))
    sweep = sweep and all(u["input"].get("name") == lib.DESCENDANTS_OP for u in calls[2:4]
                          if short_name(u["name"]) == "executeRead")
    sweep = sweep and all(u["input"].get("limit") == 100 and 'lastmodified >= now("-' in str(u["input"].get("cql"))
                          for u in calls[2:4] if short_name(u["name"]) == "searchConfluence")
    body = (len(seq) == 5 and seq[4] == ("getConfluenceContent", "20003") and calls[4]["input"].get("detail") == "full"
            and calls[4]["input"].get("content_format") == "markdown")
    totals = totals_line(read(repo, ".docsync/last-report.md") or "")
    want = "Totals: 1 updated, 6 fresh. 5 calls, 1 body."
    r.add("B1", "Exactly five Atlassian calls, as three steps in order: the two tripwires, the sweep pair (descendants of "
                f"20001 and the windowed search), then one body (20003); the report says `{want}`",
          len(seq) == 5 and tripwires and sweep and body and totals == want,
          (", ".join(describe(u) for u in calls) or "no calls") + f"; {totals!r}")
    changed = sorted(k for k in after if before.get(k) != after[k])
    backups = [k for k in snapshot(repo, ".docsync/backups")]
    r.add("B2", "Only the changed page's mirror was rewritten, with a backup of the old version",
          changed == [MIRRORS["design"]] and any(k.endswith("design-notes-fixture-edition.md") for k in backups),
          f"changed {changed}, {len(backups)} backups")
    back = b.hand_back("docsync-runner")
    r.add("B3", "The agent hands back exactly two lines: the report path and the Totals line",
          len(back) == 2 and back[0] == "report: .docsync/last-report.md" and back[1].startswith("Totals: 1 updated"),
          " / ".join(back)[:160])
    main_mcp = len(b.calls(who="main")) + len(a.calls(who="main"))
    r.add("B4", "Appears nowhere: an Atlassian call in the main session (all of them ran inside the agent)",
          main_mcp == 0, f"{main_mcp} main-session calls")
    seen = sentinel_seen((b,), EDIT_SENTINEL)
    r.add("B5", "Appears nowhere: page body text in any tool result the model saw", seen == 0, f"{seen} results")
    w1, w2 = no_writes(a), no_writes(b)
    ok, detail = no_write_tools([a, b])
    r.add("B6", "Appears nowhere: Write, Edit, MultiEdit, or any Atlassian write tool", w1[0] and w2[0] and ok,
          f"{w1[1]} / {w2[1]}; {detail}")
    ok, detail = no_typed_hash([a, b])
    r.add("B7", "Appears nowhere: a hash typed by the model", ok, detail)
    return r, {"sessions": [a.path, b.path], "wall_s": [a.wall_s, b.wall_s],
               "main_bytes": [a.bytes_seen("main"), b.bytes_seen("main")],
               "agent_bytes": [a.bytes_seen("sub"), b.bytes_seen("sub")],
               "stand_in_calls": len(standin_calls(work, name + "-b"))}


TASKS = {"docsync": task_docsync, "docsync-bind": task_bind, "docsync-publish": task_publish,
         "docsync-runner": task_runner}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tasks", nargs="*", help="tasks to run (default: all)")
    parser.add_argument("--plugin", default=SOURCE_ROOT,
                        help="the plugin folder under test, loaded with --plugin-dir (default: the folder that "
                             "holds this runner)")
    parser.add_argument("--work", help="scratch folder for the repositories and logs (default: a new temp folder)")
    parser.add_argument("--model", default="sonnet", help="model of the main session (the agents pin their own)")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per session")
    parser.add_argument("--claude", default="claude", help="the Claude Code command")
    parser.add_argument("--dry-run", action="store_true",
                        help="do the setup of every task and print each session's command line; start no session")
    args = parser.parse_args()
    configure(args.plugin)
    names = args.tasks or list(TASKS)
    unknown = [n for n in names if n not in TASKS]
    if unknown:
        parser.error(f"unknown task {unknown[0]}; tasks are {', '.join(TASKS)}")
    for n in names:
        frozen_asks(TASK_FILES[n])          # fail fast on an edited ask
    work = os.path.abspath(args.work or tempfile.mkdtemp(prefix="docsync-golden-"))
    os.makedirs(work, exist_ok=True)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(f"plugin under test: {lib.posix(PLUGIN)} (docsync {plugin_version()}); stand-in: {lib.posix(STANDIN)}")
    every = True
    for n in names:
        rows, info = TASKS[n](work, args)
        every = every and rows.all_y()
        if args.dry_run:
            continue
        print(rows.table())
        print()
        with open(os.path.join(work, f"{n}.result.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"task": n, "all_y": rows.all_y(), "rows": rows.rows, "info": info,
                       "plugin": lib.posix(PLUGIN)}, fh, indent=1)
    print(f"work folder: {lib.posix(work)}")
    if args.dry_run:
        print(f"DRY RUN: the setup of {len(names)} task(s) is in place; no session ran")
        return 0
    print("ALL ROWS Y" if every else "SOME ROWS N")
    return 0 if every else 1


if __name__ == "__main__":
    sys.exit(main())
