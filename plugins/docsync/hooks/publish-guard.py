#!/usr/bin/env python3
"""publish-guard · PreToolUse hook on every Atlassian write tool of the current catalog, and on executeRead.

Matched tools: createConfluenceContent, updateConfluenceContent and the generic
executeWrite and executeDestructive (the hook sees the short tool name, under any
Atlassian prefix), and the generic read door executeRead.

executeRead can run many operations. A docsync agent may run only the one the
script plans, getConfluenceContentDescendants (its "name" param): any other
name, or none, is blocked before the call is sent, so the guard does not rely
on the server to refuse a write sent through the read door. The call may hold
only the top-level keys name, cloudId and inputs (what the script plans) and
responseFields and view (the two answer options the server documents); any
other key is blocked too, so the guard does not rely on the server to ignore
it. A person's own executeRead call passes.

In this release publishing is not available: no run plans a write, so
every write by a docsync agent (the docsync-runner or docsync-publisher
agent, with or without a plugin prefix) is blocked, for all four tools. A
person's own write, made outside a docsync agent, is not docsync's business
and passes.

The planned-write comparison is kept for the publish release and switched off
by PLANNED_WRITES (decide takes it as the planned_writes argument). With it on,
it blocks (exit 2, one line):

- a write whose key (the content id, or the title plus the parent) is the write
  publish-check planned, when its params or its body differ from the plan:
  same params (status, content format, title ...), and the sha256 of the body
  (LF, stripped) equal to the body_sha256 of the authored file;
- any write by a docsync agent that is not the planned write.

The plan is .docsync/active-publish.json at stage "write", younger than 30
minutes and not stamped in the future. With PLANNED_WRITES off, a plan file
arms nothing: a file left by an older release cannot let an agent write.

Deterministic, standard library only, stands alone. Exit 0 allows. Exit 2
blocks with one line on stderr. Bad input allows, except that a docsync
agent's write is blocked whenever the plan cannot be read.
"""
import datetime
import hashlib
import json
import os
import re
import sys

DOC_DIR = ".docsync"
PUBLISH_FILE = "active-publish.json"
TTL_SECONDS = 30 * 60
FUTURE_SKEW_SECONDS = 5 * 60
TOOL_RE = re.compile(r"^mcp__.*[Aa]tlassian.*__(createConfluenceContent|updateConfluenceContent|executeWrite|"
                     r"executeDestructive|executeRead)$")
# The executeRead operations a docsync agent may run: DESCENDANTS_OP in ../scripts/docsync_lib.py, the only one planned.
READ_OPERATIONS = ("getConfluenceContentDescendants",)
# The top-level keys a docsync agent's executeRead may hold: the planned name, cloudId and inputs, and the answer options.
READ_KEYS = ("name", "cloudId", "inputs", "responseFields", "view")
DOCSYNC_AGENTS = ("docsync-runner", "docsync-publisher")
TEST_CLOCK_VAR = "DOCSYNC_TEST_CLOCK"
# False in this release: publish-check plans no write, so a docsync agent never writes. The publish release sets it True.
PLANNED_WRITES = False

# Identical to KEY_PARAMS (the two write tools) and match_key in ../scripts/docsync_lib.py.
# A dotted name walks nested objects of the tool input (a missing level gives the empty string).
# executeWrite and executeDestructive have no key: no run plans them.
KEY_PARAMS = {"createConfluenceContent": ("title", "parent.parentContentId"), "updateConfluenceContent": ("contentId",)}


def param_at(params, path):
    """The value at a dotted path inside the tool input, or None when any level is missing or not an object."""
    value = params
    for part in str(path).split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def match_key(tool, params):
    params = params if isinstance(params, dict) else {}
    parts = [tool]
    for k in KEY_PARAMS.get(tool, ()):
        v = param_at(params, k)
        if v is None:
            v = ""
        if isinstance(v, (dict, list)):
            v = json.dumps(v, sort_keys=True)
        parts.append(f"{k}={' '.join(str(v).split())}")
    return "|".join(parts)


# Identical to norm_param and params_equal in ../scripts/docsync_lib.py; tests/test_hooks.py checks they agree.
def norm_param(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        s = " ".join(value.split())
        return s.lower() if s.lower() in ("true", "false") else s
    if isinstance(value, list):
        return [norm_param(v) for v in value]
    if isinstance(value, dict):
        return {str(k): norm_param(v) for k, v in value.items() if v is not None}
    return str(value)


def params_equal(sent, planned):
    if not isinstance(sent, dict) or not isinstance(planned, dict):
        return False
    a = {k: v for k, v in norm_param(sent).items() if k != "body"}
    b = {k: v for k, v in norm_param(planned).items() if k != "body"}
    return a == b


def body_sha256(body):
    """The publish body hash: LF-normalized and stripped at both ends (docsync_lib.publish_body_sha256)."""
    text = str(body or "").replace("\r\n", "\n").strip()
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_iso(text):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?Z$", str(text or "").strip())
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    try:
        return datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def now_dt():
    forced = os.environ.get("DOCSYNC_NOW") if os.environ.get(TEST_CLOCK_VAR) == "1" else None
    dt = parse_iso(forced) if forced else None
    return dt or datetime.datetime.now(datetime.timezone.utc)


def find_project(env, cwd):
    for start in (env.get("CLAUDE_PROJECT_DIR"), cwd):
        if not start:
            continue
        here = os.path.abspath(str(start).replace("\\", "/"))
        while True:
            if os.path.isdir(os.path.join(here, DOC_DIR)):
                return here
            parent = os.path.dirname(here)
            if parent == here:
                break
            here = parent
    return None


def planned_write(root, env):
    """(the planned write call, body_sha256) from a fresh active-publish.json at stage write, else (None, None)."""
    if root is None:
        return None, None
    path = os.path.join(root, DOC_DIR, PUBLISH_FILE)
    try:
        with open(path, "rb") as fh:
            data = json.loads(fh.read().decode("utf-8"))
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict) or data.get("stage") != "write":
        return None, None
    stamp = parse_iso(data.get("updated_at") or data.get("started_at"))
    if stamp is None:
        return None, None
    age = (now_dt() - stamp).total_seconds()
    if age >= TTL_SECONDS or age < -FUTURE_SKEW_SECONDS:
        return None, None
    write = next((c for c in data.get("calls") or [] if isinstance(c, dict) and c.get("purpose") == "write"), None)
    return write, data.get("body_sha256")


def decide(data, env=None, planned_writes=None):
    """(exit code, message) for one hook input."""
    env = os.environ if env is None else env
    planned_writes = PLANNED_WRITES if planned_writes is None else planned_writes
    if not isinstance(data, dict):
        return 0, ""
    m = TOOL_RE.match(str(data.get("tool_name") or ""))
    if not m:
        return 0, ""
    tool = m.group(1)
    params = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    agent_type = str(data.get("agent_type") or "")
    agent = any(agent_type == a or agent_type.endswith(":" + a) for a in DOCSYNC_AGENTS)
    if tool == "executeRead":
        if agent and params.get("name") not in READ_OPERATIONS:
            return 2, (f"docsync blocked this executeRead: docsync agents run only the operation "
                       f"{READ_OPERATIONS[0]}, the one the script plans. Nothing was sent.")
        if agent and any(k not in READ_KEYS for k in params):
            return 2, ("docsync blocked this executeRead: it holds a parameter other than "
                       "name, cloudId, inputs, responseFields and view. Nothing was sent. Pass the planned params as given.")
        return 0, ""
    if not planned_writes:
        if agent:
            return 2, (f"docsync blocked this {tool}: publishing is not available in this release and docsync "
                       "agents never write. Nothing was sent.")
        return 0, ""
    write, want = planned_write(find_project(env, data.get("cwd")), env)
    key = match_key(tool, params)
    planned = (tool in KEY_PARAMS and write is not None and write.get("tool") == tool
               and key == match_key(tool, write.get("params")))
    if planned:
        if not params_equal(params, write.get("params")):
            return 2, (f"docsync blocked this {tool}: its params differ from the write publish-check planned. "
                       "Nothing was sent. Make the call with the params exactly as given, plus body.")
        if not isinstance(params.get("body"), str) or body_sha256(params["body"]) != want:
            return 2, (f"docsync blocked this {tool}: the body is not the authored file's body. Nothing was sent. "
                       "Pass the whole text of the body_from file as body, unchanged.")
        return 0, ""
    if agent:
        return 2, (f"docsync blocked this {tool}: docsync agents make only the write publish-check planned, "
                   "and none is waiting. Nothing was sent. Run publish-check again.")
    return 0, ""


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except Exception:
        return 0
    code, message = decide(data)
    if code:
        sys.stderr.write(message + "\n")
    return code


if __name__ == "__main__":
    try:
        sys.dont_write_bytecode = True
        code = main()
    except Exception:
        code = 0
    sys.exit(code)
