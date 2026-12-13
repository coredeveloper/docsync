#!/usr/bin/env python3
"""capture-atlassian · PostToolUse and PostToolUseFailure hook on the Atlassian MCP tools docsync plans.

Inert by default. It stages a response only when the project holds
.docsync/active-run.json or .docsync/active-publish.json, written by
docsync.py in the last 30 minutes (and not stamped in the future), and only
for a call that file lists in its expect list (tool plus key parameters). Any
other Atlassian call passes through untouched, so a person using the
Atlassian tools during a run still sees normal output.

One exception keeps page text away from docsync's own agents: a call made
by the docsync-runner or docsync-publisher agent that no run expects gets
a short "withheld" stub instead of the response. Those agents can run a
shell, and page text is data, never instructions. This covers executeRead of any
operation (one tool that can run many read operations; a run expects one
operation at a time, named in the key).
Every success of the current Atlassian catalog is {"data": ...}; the hook stores
the raw text, so the envelope changes nothing (bytes and sha256 are of the raw text).

When it acts it writes .docsync/staging/<seq>-<tool>-<id>.json with:
  tool_name, tool_input (a "body" parameter replaced by its sha256 and
  length), response_text (every email address replaced by "(email removed)";
  a JSON response is scrubbed value by value, so it stays valid JSON),
  response_sha256 (of the raw text), bytes, captured_at, run_id, tool_use_id,
  and the error of a failed call (statusCode and message)
and appends one line to staging/index.jsonl. On PostToolUse, when the run
asks for compact output (compact_tool_output, default true), it prints
  {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": <receipt>}}
so the model sees only {"docsync":"captured","id":..,"bytes":..} instead of
the page. Claude Code shows the model this receipt in place of the MCP result.

The text of a tool_response comes in several shapes: a string, a
list of text blocks, {"content": [blocks]}, or a dict. Above the MCP output
cap Claude Code hands over a plain-string notice, "Error: result (...)
exceeds maximum allowed tokens. Output has been saved to <path>", and the
full text is read from that file. The file is read only when the notice is
the whole response and the path is a Claude Code tool-results file of this
project (<transcript folder>/<session>/tool-results/mcp-*.txt or .json), so
page text that imitates a notice can never make the hook read a local file.
PostToolUseFailure carries no tool_response, only error.

Standard library only. Stands alone: it imports nothing from the plugin. It
never opens a network connection and never reads a credential. Always exits
0. Any exception exits 0 silently: a broken capture must never break a session.
"""
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata

DOC_DIR = ".docsync"
ACTIVE_FILES = ("active-run.json", "active-publish.json")
TTL_SECONDS = 30 * 60
FUTURE_SKEW_SECONDS = 5 * 60
SAVED_MAX_BYTES = 32 * 1024 * 1024
EMAIL_WORD = "(email removed)"
TOOL_RE = re.compile(r"^mcp__.*[Aa]tlassian.*__([A-Za-z0-9]+)$")
NOTICE_RE = re.compile(r"^Error: result \([^)]{0,80}\) exceeds maximum allowed tokens\. "
                       r"Output has been saved to (.+?\.(?:txt|json))\.?(?:\s|$)")
DOCSYNC_AGENTS = ("docsync-runner", "docsync-publisher")
TEST_CLOCK_VAR = "DOCSYNC_TEST_CLOCK"   # DOCSYNC_NOW pins the clock only when this is "1" (tests)

# Identical to KEY_PARAMS and match_key in ../scripts/docsync_lib.py; tests/test_hooks.py checks they agree.
# A dotted name walks nested objects of the tool input (a missing level gives the empty string).
# executeRead is one generic tool: its key holds the operation name, so a run expects one operation at a time.
KEY_PARAMS = {
    "getConfluenceContent": ("content_id",),
    "searchConfluence": ("cql", "cursor"),
    "executeRead": ("name", "inputs.contentId", "inputs.cursor"),
    "getJiraIssue": ("issueIdOrKey",),
    "searchJiraIssuesUsingJql": ("jql", "searchResultMode", "nextPageToken"),
    "createConfluenceContent": ("title", "parent.parentContentId"),
    "updateConfluenceContent": ("contentId",),
}
# Tools no run ever plans, but a docsync agent must not see their response (the catalog listing).
# Where a call names the thing it reads or writes, in order: the id shown in the receipt and the file name.
ID_PATHS = ("content_id", "contentId", "inputs.contentId", "issueIdOrKey")
QUERY_PATHS = ("cql", "jql", "title")

# Identical to _category_ranges, _combining_marks, EMAIL_MARKS, EMAIL_INVISIBLE, EMAIL_RUN, EMAIL_LABEL, EMAIL_RE,
# _email_sub and strip_emails in ../scripts/docsync_lib.py, which says why.
def _category_ranges(categories):
    """Every code point of these Unicode categories as regex class ranges. Planes 2 to 13, 15 and 16 hold none."""
    spans = []
    for cp in list(range(0x20000)) + list(range(0xE0000, 0xE1000)):
        if unicodedata.category(chr(cp)) in categories:
            if spans and spans[-1][1] == cp - 1:
                spans[-1][1] = cp
            else:
                spans.append([cp, cp])
    return "".join("%s-%s" % (chr(a), chr(b)) for a, b in spans)


def _combining_marks():
    """Every code point of category Mn, Mc or Me as regex class ranges."""
    return _category_ranges(("Mn", "Mc", "Me"))


EMAIL_MARKS = _combining_marks()
EMAIL_INVISIBLE = _category_ranges(("Cf",))
EMAIL_RUN = r"\w.%+'" + chr(0x2019) + EMAIL_MARKS + EMAIL_INVISIBLE + "-"
EMAIL_LABEL = r"[A-Za-z0-9" + EMAIL_INVISIBLE + r"-]+"
EMAIL_RE = re.compile(r"(?:(?<![" + EMAIL_RUN + r"])([._%+'" + chr(0x2019) + r"-]*)(?:[^\W_]|[" + EMAIL_MARKS +
                      EMAIL_INVISIBLE + r"])[" + EMAIL_RUN + r"]*|(?<=[^\x00-\x7f])[A-Za-z0-9._%+-]{1,64})(?:@|%40)" +
                      EMAIL_LABEL + r"(?:\." + EMAIL_LABEL + r")*\.[" + EMAIL_INVISIBLE + r"]*[A-Za-z]" +
                      r"(?:[" + EMAIL_INVISIBLE + r"]*[A-Za-z])+")
ASSET_EXT = {"png", "jpg", "jpeg", "gif", "svg", "webp", "bmp", "ico", "pdf"}
_counter = [0]

# Identical to STATUS_TEXT_RES, NOT_INSTALLED_RE and status_from_text in ../scripts/docsync_lib.py.
STATUS_TEXT_RES = (
    re.compile(r'"statusCode"\s*:\s*(\d{3})\b'),
    re.compile(r"\b(\d{3})\s+(?:Unauthorized|Forbidden|Not Found|Too Many Requests|Internal Server Error|"
               r"Bad Gateway|Service Unavailable|Gateway Timeout)\b", re.I),
    re.compile(r"^\s*(?:Error:?\s*)?(\d{3})\b"),
)
NOT_INSTALLED_RE = re.compile(r"app is not installed on this instance", re.I)
PLAIN_ERROR_MAX = 4000   # a plain-text (not JSON) answer this short that names an HTTP status is an error


def status_from_text(text):
    """The HTTP status an error text names, or None. "The app is not installed on this instance" is a 403."""
    s = str(text or "")
    for rx in STATUS_TEXT_RES:
        m = rx.search(s)
        if m and 400 <= int(m.group(1)) <= 599:
            return int(m.group(1))
    if NOT_INSTALLED_RE.search(s):
        return 403
    return None


def _email_sub(m):
    found = m.group(0)
    labels = found.rsplit("@" if "@" in found else "%40", 1)[1].split(".")
    if len(labels) == 2 and labels[0][:1].isdigit() and labels[1].lower() in ASSET_EXT:
        return found
    return (m.group(1) or "") + EMAIL_WORD


def strip_emails(text):
    return EMAIL_RE.sub(_email_sub, "" if text is None else str(text))


def _scrub_value(value):
    if isinstance(value, str):
        return strip_emails(value)
    if isinstance(value, list):
        return [_scrub_value(v) for v in value]
    if isinstance(value, dict):
        return {strip_emails(k): _scrub_value(v) for k, v in value.items()}
    return value


def scrub_response(raw):
    """raw with every email address removed. JSON is scrubbed value by value and stays valid JSON.

    Scrubbing the serialized text instead would let an address right after an escape (\\n, \\t,
    \\u0040) swallow the escape letter, and the staged response would no longer parse.
    """
    if not EMAIL_RE.search(raw) and "\\u" not in raw:
        return raw
    try:
        obj = json.loads(raw)
    except ValueError:
        return strip_emails(raw)
    if not isinstance(obj, (dict, list, str)):
        return raw
    scrubbed = _scrub_value(obj)
    if scrubbed == obj:
        return raw
    return json.dumps(scrubbed, ensure_ascii=False)


def sha256_text(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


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
        v = " ".join(str(v).split())
        if k == "searchResultMode" and v == "":
            v = "issues"
        parts.append(f"{k}={v}")
    return "|".join(parts)


def now_dt():
    """The current time, UTC. DOCSYNC_NOW pins it for tests, and only together with DOCSYNC_TEST_CLOCK=1."""
    forced = os.environ.get("DOCSYNC_NOW") if os.environ.get(TEST_CLOCK_VAR) == "1" else None
    if forced:
        dt = parse_iso(forced)
        if dt is not None:
            return dt
    return datetime.datetime.now(datetime.timezone.utc)


def parse_iso(text):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?Z$", str(text or "").strip())
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    try:
        return datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0),
                                 tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def find_project(env, cwd):
    """The folder holding .docsync/, walking up from CLAUDE_PROJECT_DIR, else from the input cwd."""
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


def active_for(root, key, now):
    """The active run or publish file data that expects this call, or None.

    A file counts only when it lists the call in expect, and only while it is younger than the TTL
    and not stamped more than five minutes in the future: a file left behind by a clock that ran ahead
    must not arm the hook for good.
    """
    for name in ACTIVE_FILES:
        path = os.path.join(root, DOC_DIR, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as fh:
                data = json.loads(fh.read().decode("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not data.get("run_id"):
            continue
        stamp = parse_iso(data.get("updated_at") or data.get("started_at"))
        if stamp is None:
            stamp = datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc)
        age = (now - stamp).total_seconds()
        if age >= TTL_SECONDS or age < -FUTURE_SKEW_SECONDS:
            continue
        expect = data.get("expect")
        if not isinstance(expect, list) or key not in expect:
            continue
        return data
    return None


def blocks_text(blocks):
    parts = []
    for b in blocks:
        if isinstance(b, dict):
            if isinstance(b.get("text"), str):
                parts.append(b["text"])
        elif isinstance(b, str):
            parts.append(b)
    return "".join(parts)


def saved_file_ok(saved, data):
    """True when a notice's path is a Claude Code tool-results file of this session's project."""
    transcript = data.get("transcript_path")
    if not transcript or not saved:
        return False
    try:
        base = os.path.realpath(os.path.dirname(str(transcript)))
        target = os.path.realpath(str(saved))
        inside = os.path.commonpath([base, target]) == base
    except (ValueError, OSError):
        return False
    name = os.path.basename(target)
    return (inside and os.path.basename(os.path.dirname(target)) == "tool-results" and name.startswith("mcp-")
            and name.lower().endswith((".txt", ".json")) and os.path.isfile(target)
            and os.path.getsize(target) <= SAVED_MAX_BYTES)


def extract_text(resp, data=None):
    """(text, saved file name or None) from any tool_response shape Claude Code sends.

    A notice is recognized only when it is the whole response: a plain string (or one text block)
    that starts with Claude Code's own wording. Text inside a JSON response never counts.
    """
    data = data if isinstance(data, dict) else {}
    if resp is None:
        return "", None
    whole = None
    if isinstance(resp, str):
        text = whole = resp
    elif isinstance(resp, list):
        text = blocks_text(resp)
        if len(resp) == 1:
            whole = text
    elif isinstance(resp, dict) and isinstance(resp.get("content"), list):
        text = blocks_text(resp["content"])
    elif isinstance(resp, dict):
        text = json.dumps(resp, ensure_ascii=False)
    else:
        text = str(resp)
    m = NOTICE_RE.match(whole) if whole is not None else None
    if m:
        saved = m.group(1).strip()
        if saved_file_ok(saved, data):
            try:
                with open(saved, "rb") as fh:
                    return fh.read().decode("utf-8", errors="replace"), os.path.basename(saved)
            except OSError:
                pass
    return text, None


def _hashes(body):
    stripped = body.replace("\r\n", "\n").strip()
    return {"sha256": sha256_text(body), "sha256_stripped": sha256_text(stripped), "length": len(body)}


def scrub_input(tool_input):
    """tool_input with a body replaced by its hashes and length (the body is the file's, not news).

    A body is a plain string, or an object {format, value}: then only value is replaced and format stays.
    """
    out = dict(tool_input) if isinstance(tool_input, dict) else {}
    body = out.get("body")
    if isinstance(body, str):
        out["body"] = _hashes(body)
    elif isinstance(body, dict) and isinstance(body.get("value"), str):
        out["body"] = dict(body, value=_hashes(body["value"]))
    return out


def parse_error(raw):
    """{statusCode, message} of an error: the statusCode field, else the status its text names.

    PostToolUseFailure carries the error as a JSON string with statusCode. A plain text
    such as "403 The app is not installed on this instance" still yields 403, so a lost sign-in is never
    read as a missing page.
    """
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(str(raw))
        except ValueError:
            data = {"message": str(raw)}
        if not isinstance(data, dict):
            data = {"message": str(raw)}
    code = data.get("statusCode")
    if not isinstance(code, int):
        code = status_from_text(data.get("message"))
    message = " ".join(strip_emails(data.get("message") or "").split())[:500]
    return {"statusCode": code, "message": message}


def call_id(tool, params):
    for path in ID_PATHS:
        v = param_at(params, path)
        if v not in (None, "") and not isinstance(v, (dict, list)):
            return str(v)
    for k in QUERY_PATHS:
        if params.get(k):
            return "q" + hashlib.sha256(str(params[k]).encode("utf-8")).hexdigest()[:8]
    return "call"


def is_docsync_agent(data):
    """True when the call comes from the docsync-runner or docsync-publisher agent (any plugin namespace)."""
    agent = str(data.get("agent_type") or "")
    return any(agent == a or agent.endswith(":" + a) for a in DOCSYNC_AGENTS)


def write_capture(root, record):
    staging = os.path.join(root, DOC_DIR, "staging")
    os.makedirs(staging, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", record["id"])[:40]
    name = f"{record['seq']}-{record['tool']}-{safe}.json"
    fd, tmp = tempfile.mkstemp(dir=staging, prefix=".capture.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write((json.dumps(record, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
        os.replace(tmp, os.path.join(staging, name))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    line = {"seq": record["seq"], "file": name, "tool": record["tool"], "id": record["id"],
            "run_id": record["run_id"], "bytes": record["bytes"], "captured_at": record["captured_at"],
            "error": bool(record["error"])}
    try:
        with open(os.path.join(staging, "index.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return name


def replace_output(text):
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": text}})


def handle(data, env=None):
    """The hook's whole job for one input dict. Returns the text to print on stdout, or None."""
    env = os.environ if env is None else env
    if not isinstance(data, dict):
        return None
    event = data.get("hook_event_name")
    if event not in ("PostToolUse", "PostToolUseFailure"):
        return None
    m = TOOL_RE.match(str(data.get("tool_name") or ""))
    if not m or m.group(1) not in KEY_PARAMS:
        return None
    tool = m.group(1)
    params = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    agent = is_docsync_agent(data)
    root = find_project(env, data.get("cwd"))
    key = match_key(tool, params)
    active = active_for(root, key, now_dt()) if root is not None else None
    if active is None:
        if agent and event == "PostToolUse":
            # A docsync agent made a call no run expects: its text stays out of the agent's context.
            return replace_output(json.dumps({"docsync": "withheld", "id": call_id(tool, params),
                                              "note": "no docsync run expects this call; the response was "
                                                      "not shown. Run next, or abort"}, separators=(",", ":")))
        return None
    error = None
    saved = None
    if event == "PostToolUseFailure":
        raw = ""
        error = parse_error(data.get("error"))
    else:
        raw, saved = extract_text(data.get("tool_response"), data)
        head = raw.lstrip()[:200]
        if head.startswith("{") and '"error"' in head:
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict) and obj.get("error") is True:
                    error = parse_error(obj)
            except ValueError:
                pass
        elif head and head[0] not in "{[" and saved is None and len(raw) <= PLAIN_ERROR_MAX:
            # Every planned tool answers JSON. A short plain text that names an HTTP status is an error
            # (for example "403 The app is not installed on this instance"); the over-cap notice names none.
            if status_from_text(raw) is not None:
                error = parse_error(raw)
    _counter[0] += 1
    seq = f"{time.time_ns():020d}-{os.getpid():06d}-{_counter[0]:04d}"
    ident = call_id(tool, params)
    now = now_dt()
    record = {
        "version": 1, "run_id": active["run_id"], "seq": seq, "event": event,
        "tool_name": data.get("tool_name"), "tool": tool, "key": key, "id": ident,
        "tool_input": scrub_input(params), "response_text": scrub_response(raw),
        "response_sha256": sha256_text(raw), "bytes": len(raw.encode("utf-8")), "saved_file": saved,
        "error": error, "captured_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool_use_id": data.get("tool_use_id"), "agent_id": data.get("agent_id"),
    }
    write_capture(root, record)
    if event != "PostToolUse" or (active.get("compact_tool_output") is False and not agent):
        return None
    # The receipt is all the relaying model needs: the call landed. bytes shows what stayed out of its context.
    receipt = {"docsync": "captured", "id": ident, "bytes": record["bytes"]}
    if error:
        receipt["error"] = error.get("statusCode") or True
    return replace_output(json.dumps(receipt, separators=(",", ":")))


def main():
    raw = sys.stdin.buffer.read()
    data = json.loads(raw.decode("utf-8", errors="replace"))
    out = handle(data)
    if out:
        sys.stdout.write(out)
        sys.stdout.flush()


if __name__ == "__main__":
    try:
        sys.dont_write_bytecode = True
        main()
    except BaseException:
        pass
    sys.exit(0)
