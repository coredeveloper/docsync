"""fakes.py · a synthetic Atlassian and a relay model for the docsync tests.

FakeAtlassian holds a small world (pages under root 20001 on
example.atlassian.net, issues EX-101 and EX-102) and answers each planned
call in the shape of the current Atlassian catalog (see the fixtures):
every success is {"data": ...};
getConfluenceContent returns the page with metadata.version and a
snapshotToken; searchConfluence honors the CQL forms the planner sends and
pages by a percent-encoded cursor; executeRead serves
getConfluenceContentDescendants without any stamp; the Jira tools drop
fields unless view is "full". EX-102 blocks EX-101 (fields.issuelinks), and EX-101
holds one custom field, served under fields.customFields by its display
name only when its id is in the fields list. The old tool names are not
served at all.
Failures arrive the way PostToolUseFailure carries them (a JSON error
string, or plain text for an unknown site and an over-limit input);
text_errors answers a call with a plain-text 200 instead.

relay() plays the model: it makes every call of a step verbatim and feeds
each answer to the real capture hook (../../hooks/capture-atlassian.py),
loaded by path, exactly as Claude Code would. No network anywhere.
"""
import base64
import contextlib
import copy
import datetime
import importlib.util
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
PLUGIN = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
sys.dont_write_bytecode = True

import docsync  # noqa: E402
import docsync_lib as lib  # noqa: E402

_spec = importlib.util.spec_from_file_location("capture_atlassian", os.path.join(PLUGIN, "hooks", "capture-atlassian.py"))
capture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(capture)

SITE = "example.atlassian.net"
BASE = "https://example.atlassian.net/wiki"
PREFIX = "mcp__plugin_atlassian_atlassian__"
API = "https://api.atlassian.com/ex/jira/00000000-0000-4000-8000-000000000000/rest/api/3"
PEOPLE = {
    "fixture-account-1": ("Jordan Fixture", "jordan.fixture@example.com"),
    "fixture-account-2": ("Ari Example", "ari.example@example.com"),
    "fixture-account-3": ("Priya Sample", "priya.sample@example.com"),
}
# The custom field of the synthetic world: a criteria list, as markdown (the format the server applies when nothing in
# the issue forces HTML). The id and the display name are invented.
CRITERIA_ID = "customfield_10050"
CRITERIA_LABEL = "Acceptance Criteria"
CRITERIA_HEADING = "Acceptance criteria"
CRITERIA_MARKDOWN = ("* The fixture issue has a mirror with every field.\n"
                     "* The mirror links [the fixture guide](https://example.test/guide).\n\n")


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as fh:
        return json.load(fh)


def iso_ms(dt):
    return lib.iso_ms(dt)


def site_host_of(cloud_id):
    """The host of a cloudId given as a bare host or as https://<host>; "" for anything else (a UUID)."""
    host = lib.site_host(cloud_id)
    return host if "." in host else ""


class FakeError(Exception):
    """An answer the server gives as a failure: the status code and the text the model sees."""

    def __init__(self, code, text, json_form=True):
        super().__init__(text)
        self.code, self.text, self.json_form = code, text, json_form


def _quote(text):
    """Percent-encode everything but letters, digits and -._~ (the form of the live _links.next)."""
    return "".join(c if re.match(r"[A-Za-z0-9._~-]", c) else "".join("%%%02X" % b for b in c.encode("utf-8"))
                   for c in text)


def _b64(obj):
    """Standard base64 with padding: the cursor then carries + / and = like the live ones, and tests prove decoding."""
    return base64.b64encode(json.dumps(obj, sort_keys=True).encode()).decode()


def _unb64(text):
    return json.loads(base64.b64decode(text + "=" * (-len(text) % 4)).decode())


class FakeAtlassian:
    """The synthetic world behind the current catalog: every success is {"data": ...}, every failure the error text.

    Tools served: getConfluenceContent, searchConfluence, executeRead (getConfluenceContentDescendants only),
    getJiraIssue and searchJiraIssuesUsingJql. Shapes follow the fixtures: search hits
    in id DESCENDING order with an ISO lastModified cut to the second and a percent-encoded cursor in
    _links.next; descendants in depth-first pre-order with no stamp, the cursor in _links.next in either
    parameter order; reads that carry metadata.version.number and a snapshotToken (v:<number>); Jira views
    that drop fields unless view is "full". The old tool names are not served.
    """

    def __init__(self, now):
        self.now = now
        self.root = "20001"
        self.pages = {
            "20001": {"title": "Example Hub", "parent": None, "type": "page", "status": "current", "version": 3,
                      "modified": "2026-08-20T10:00:00.000Z", "body": "# Example Hub\n\nThe hub page of the fixture tree."},
            "20002": {"title": "Requirements for the Example Plugin", "parent": "20001", "type": "page",
                      "status": "current", "version": 7, "modified": "2026-09-24T05:52:51.612Z",
                      "body": fixture("confluence-page-20002.json")["content"]["nodes"][0]["body"]},
            "20003": {"title": "Design Notes: Fixture Edition", "parent": "20001", "type": "page", "status": "current",
                      "version": 4, "modified": "2026-08-27T12:45:45.606Z",
                      "body": "## Goals\n\nKeep the fixture small.\n\n### Non-goals\n\nNone yet."},
            "20004": {"title": "API #2 \"Quoted\" Details", "parent": "20003", "type": "page", "status": "current",
                      "version": 2, "modified": "2026-08-13T03:07:48.946Z", "body": "Details of the second API."},
            "20010": {"title": "Archive", "parent": "20001", "type": "folder", "status": "current", "version": 1,
                      "modified": "2026-08-13T03:07:17.386Z", "body": ""},
            "20005": {"title": "Old Notes", "parent": "20010", "type": "page", "status": "current", "version": 1,
                      "modified": "2026-08-13T03:07:17.386Z", "body": "Old notes, kept for the record."},
            "20006": {"title": "Draft Page", "parent": "20001", "type": "page", "status": "draft", "version": 1,
                      "modified": "2026-10-01T09:59:51.366Z", "body": "A draft."},
        }
        self.issues = {
            "EX-101": copy.deepcopy(fixture("jira-issue-EX-101.json")),
            "EX-102": copy.deepcopy(fixture("jira-search-page2.json")["issues"][0]),
        }
        self.issues["EX-102"]["fields"].update({"description": "Second issue, no comments.", "labels": [],
                                                "priority": {"name": "Low", "id": "4"}, "reporter": None,
                                                "assignee": None, "created": "2026-09-01T08:00:00.000-0500",
                                                "comment": {"comments": [], "total": 0}})
        # One custom field, served the way the live catalog serves it: only when its id is in the
        # fields list, under fields.customFields by display name, and with no "value" when the field is empty.
        self.custom_fields = {CRITERIA_ID: CRITERIA_LABEL}
        self.custom = {"EX-101": {CRITERIA_ID: CRITERIA_MARKDOWN}, "EX-102": {CRITERIA_ID: None}}
        self._link("EX-102", "EX-101")

    def _link(self, blocker, blocked):
        """blocker blocks blocked: each issue lists the other, with the other's summary and status, as Jira does."""
        kind = {"id": "10000", "name": "Blocks", "inward": "is blocked by", "outward": "blocks"}

        def ref(key):
            f = self.issues[key]["fields"]
            return {"id": self.issues[key]["id"], "key": key,
                    "fields": {"summary": f.get("summary"), "status": f.get("status")}}
        self.issues[blocked]["fields"].setdefault("issuelinks", []).append(
            {"id": "70001", "type": kind, "inwardIssue": ref(blocker)})
        self.issues[blocker]["fields"].setdefault("issuelinks", []).append(
            {"id": "70001", "type": kind, "outwardIssue": ref(blocked)})
        self.page_size = 250         # descendants: the largest page the server gives (limit above 250 is refused)
        self.search_cap = 100        # searchConfluence: the largest page; tests lower it to force paging
        self.jira_page_size = 100
        self.known_hosts = None      # None: any cloudId is accepted; else a set of hosts, others answer "No cloud ID found"
        self.errors = {}        # (tool, id) -> statusCode, delivered as PostToolUseFailure
        self.text_errors = {}   # (tool, id) -> a plain-text answer such as "403 The app is not installed ..."
        self.truncate = set()   # ids whose body response is cut
        self.calls = []         # (tool, params) in order, for calls the "model" made
        self.dropped = []       # (tool, params) for calls it did not make

    def should_drop(self, tool, params):
        """Tests replace this to make the model "forget" a call."""
        return False

    # ---- world changes

    def edit_page(self, pid, body=None, title=None, minutes_ago=5):
        p = self.pages[pid]
        if body is not None:
            p["body"] = body
        if title is not None:
            p["title"] = title
        p["modified"] = iso_ms(self.now - datetime.timedelta(minutes=minutes_ago))
        p["version"] += 1

    def touch_page(self, pid, minutes_ago=5):
        """A new version with the same content: the stamp and the version number move, the hash does not."""
        self.pages[pid]["modified"] = iso_ms(self.now - datetime.timedelta(minutes=minutes_ago))
        self.pages[pid]["version"] += 1

    def edit_issue(self, key, minutes_ago=5, **fields):
        f = self.issues[key]["fields"]
        f.update(fields)
        dt = self.now - datetime.timedelta(minutes=minutes_ago)
        f["updated"] = dt.astimezone(datetime.timezone(datetime.timedelta(hours=-5))).strftime(
            "%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}-0500"

    # ---- answers

    @staticmethod
    def ident_of(params):
        inputs = params.get("inputs") if isinstance(params.get("inputs"), dict) else {}
        return str(params.get("content_id") or inputs.get("contentId") or params.get("issueIdOrKey") or "")

    def respond(self, tool, params):
        """(event, payload): PostToolUse with a tool_response, or PostToolUseFailure with an error string."""
        self.calls.append((tool, copy.deepcopy(params)))
        ident = self.ident_of(params)
        code = self.errors.get((tool, ident))
        if code:
            msg = {"error": True, "message": f"Failed: {code} fixture error for {ident}", "statusCode": code}
            return "PostToolUseFailure", json.dumps(msg)
        if (tool, ident) in self.text_errors:
            return "PostToolUse", self.text_errors[(tool, ident)]
        host = site_host_of(params.get("cloudId"))
        if self.known_hosts is not None and host and host not in self.known_hosts:
            return "PostToolUseFailure", f"No cloud ID found for hostname: {host}"
        handler = getattr(self, "do_" + tool)
        try:
            return "PostToolUse", handler(params)
        except FakeError as exc:
            if exc.json_form:
                text = json.dumps({"error": True, "message": exc.text, "statusCode": exc.code})
            else:
                text = exc.text
            return "PostToolUseFailure", text

    def _children(self, pid):
        return sorted((cid for cid, p in self.pages.items() if p["parent"] == pid), key=int)

    def _subtree(self, root=None, max_depth=10):
        """[(id, depth)] below root in depth-first pre-order (a node, its children, then the next sibling)."""
        out = []

        def walk(pid, depth):
            if depth > max_depth:
                return
            for cid in self._children(pid):
                out.append((cid, depth))
                walk(cid, depth + 1)
        walk(root or self.root, 1)
        return out

    def _is_below(self, cid, ancestor):
        seen = set()
        cur = self.pages[cid]["parent"]
        while cur and cur not in seen:
            if cur == ancestor:
                return True
            seen.add(cur)
            cur = self.pages.get(cur, {}).get("parent")
        return False

    def _human(self, iso):
        dt = lib.parse_iso(iso)
        if dt.date() == self.now.date():
            return "today at " + dt.strftime("%I:%M %p").lstrip("0")
        if dt.date() == (self.now - datetime.timedelta(days=1)).date():
            return "yesterday at " + dt.strftime("%I:%M %p").lstrip("0")
        return dt.strftime("%b ") + str(dt.day) + dt.strftime(", %Y")

    # ---- getConfluenceContent

    def do_getConfluenceContent(self, params):
        pid = str(params.get("content_id") or "")
        if not pid:
            raise FakeError(400, "getConfluenceContent failed: 400. Parameter [content_url] is required")
        if not pid.isdigit():
            raise FakeError(400, f"getConfluenceContent failed: 400. INVALID_REQUEST_PARAMETER: {pid} Expected type is long")
        if pid not in self.pages:
            raise FakeError(404, "getConfluenceContent failed: 404. Details: {\"errors\":[{\"status\":404,\"code\":"
                                 f"\"NOT_FOUND\",\"title\":\"No content found with id : {pid}\",\"detail\":null}}]}}")
        p = self.pages[pid]
        draft = bool(params.get("draft")) or p["status"] == "draft"
        detail = params.get("detail") or "summary"
        data = {"id": pid, "type": p["type"], "title": p["title"], "status": "draft" if draft else p["status"],
                "spaceId": "30001", "snapshotToken": ("d1:%d" if draft else "v:%d") % p["version"]}
        meta = {"hasSpaceInstructions": False, "authorId": "fixture-account-1",
                "version": {"number": 1 if draft else p["version"], "createdAt": p["modified"], "message": ""}}
        if p["type"] == "page":
            meta = {"hasSpaceInstructions": False, "totalViews": 12, "authorId": "fixture-account-1",
                    "version": meta["version"]}
            data["detail"] = detail
            if detail == "full":
                data["body"] = {"format": params.get("content_format") or "markdown", "value": p["body"],
                                "lossyConversion": False, "lostFeatures": []}
            elif detail == "outline":
                data["outline"] = [{"level": len(m.group(1)), "text": m.group(2).strip()}
                                   for m in re.finditer(r"^(#{1,6})\s+(.*)$", p["body"], re.M)]
            else:
                text = " ".join(p["body"].split())
                data["summary"] = {"excerpt": text[:200], "wordCount": len(text.split()), "sectionCount": 1}
            if draft:
                meta["version"]["ncsStepVersion"] = str(p["version"])
            if pid == self.root:
                meta["contentState"] = "Rough draft"
        data["metadata"] = meta
        text = json.dumps({"data": data})
        if pid in self.truncate:
            text = text[: len(text) // 2]
        return text

    # ---- searchConfluence

    def _cql(self, cql):
        """A predicate on a page id for the CQL forms docsync sends: id, ancestor, type, lastmodified; AND, OR, ( )."""
        tokens = [m.group(1) for m in re.finditer(r'\s*(\(|\)|>=|<=|=|"[^"]*"|[^\s()=<>"]+)', cql)]
        pos = [0]

        def peek():
            return tokens[pos[0]] if pos[0] < len(tokens) else None

        def take():
            tok = peek()
            pos[0] += 1
            return tok

        def bad():
            raise FakeError(400, "Could not parse cql : " + cql)

        def value():
            tok = take()
            if tok is None:
                bad()
            if tok.lower() == "now":
                if take() != "(":
                    bad()
                arg = (take() or "").strip('"')
                if take() != ")":
                    bad()
                m = re.match(r"^-(\d+)m$", arg)
                if not m:
                    bad()
                return ("now", int(m.group(1)))
            return ("text", tok.strip('"'))

        def atom():
            tok = take()
            if tok == "(":
                node = or_expr()
                if take() != ")":
                    bad()
                return node
            field, op = (tok or "").lower(), take()
            if field not in ("id", "ancestor", "type", "lastmodified") or tok is None:
                raise FakeError(400, f"No field exists with the name: '{tok}'")
            val = value()
            if field == "id" and op == "=":
                return lambda i: i == val[1]
            if field == "ancestor" and op == "=":
                return lambda i: self._is_below(i, val[1])
            if field == "type" and op == "=":
                return lambda i: self.pages[i]["type"] == val[1]
            if field == "lastmodified" and op == ">=" and val[0] == "now":
                cutoff = self.now - datetime.timedelta(minutes=val[1])
                return lambda i: lib.parse_iso(self.pages[i]["modified"]) >= cutoff
            bad()

        def and_expr():
            nodes = [atom()]
            while (peek() or "").upper() == "AND":
                take()
                nodes.append(atom())
            return lambda i: all(n(i) for n in nodes)

        def or_expr():
            nodes = [and_expr()]
            while (peek() or "").upper() == "OR":
                take()
                nodes.append(and_expr())
            return lambda i: any(n(i) for n in nodes)

        pred = or_expr()
        if peek() is not None:
            bad()
        return pred

    def _hit(self, cid):
        p = self.pages[cid]
        slug = p["title"].replace(" ", "+")
        if p["type"] == "page":
            webui, links = f"/spaces/EX/pages/{cid}/{slug}", {"tinyui": f"/x/{_b64(cid)[:4]}"}
        else:
            webui, links = f"/spaces/EX/{p['type']}/{cid}", {}
        escaped = p["title"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&#39;")
        return {"content": {"id": cid, "type": p["type"], "status": p["status"], "title": p["title"],
                            "childTypes": {}, "macroRenderedOutput": {}, "restrictions": {},
                            "_links": dict({"webui": webui}, **links)},
                "title": escaped, "excerpt": " ".join(p["body"].split())[:80], "url": webui,
                "resultGlobalContainer": {"title": "Example Space", "displayUrl": "/spaces/EX"},
                "breadcrumbs": [], "entityType": "content", "iconCssClass": f"aui-icon content-type-{p['type']}",
                "lastModified": p["modified"][:19] + ".000Z", "friendlyLastModified": self._human(p["modified"]),
                "score": 0}

    def do_searchConfluence(self, params):
        cql = params.get("cql")
        if not isinstance(cql, str) or not cql.strip():
            raise FakeError(400, "searchConfluence failed: 400. Parameter [cql] is required")
        limit = int(params.get("limit") or 25)
        if limit > 100:
            raise FakeError(0, "MCP error -32602: Input validation error: Invalid arguments for tool searchConfluence: "
                               "Number must be less than or equal to 100 at limit", json_form=False)
        pred = self._cql(cql)
        # The server answers in id DESCENDING order, never by lastModified; drafts are not search content.
        ids = sorted((i for i in self.pages if self.pages[i]["status"] != "draft" and pred(i)), key=int, reverse=True)
        size = max(1, min(limit, self.search_cap))
        start = 0
        cursor = params.get("cursor")
        if cursor:
            if "%" in str(cursor):
                raise FakeError(400, "XP-Search Aggregator: the cursor is percent-encoded; pass the decoded value")
            m = re.match(r"^_t_(.+)_h_W10=$", str(cursor))
            try:
                start = int(_unb64(m.group(1))["start"])
            except (AttributeError, ValueError, KeyError, TypeError):
                raise FakeError(400, "XP-Search Aggregator: the cursor is not valid")
        chunk = ids[start:start + size]
        links = {"base": BASE, "context": "/wiki"}
        if start + size < len(ids):
            nxt = "_t_" + _b64({"start": start + size, "after": chunk[-1] if chunk else ""}) + "_h_W10="
            links["next"] = (f"/rest/api/search?next=true&cursor={_quote(nxt)}&limit={size}&start={start + size}"
                             f"&cql={_quote(cql)}")
        if cursor:
            prev = "_t_" + _b64({"start": max(0, start - size)}) + "_h_W10="
            links["prev"] = f"/rest/api/search?cursor={_quote(prev)}&prev=true&limit={size}&start=0&cql={_quote(cql)}"
        echoed = re.sub(r'now\("([^"]*)"\)', r'now ( "\1" )', cql)
        return json.dumps({"data": {"results": [self._hit(i) for i in chunk], "start": 0, "limit": size,
                                    "size": len(chunk), "totalSize": len(ids), "cqlQuery": echoed,
                                    "searchDuration": 120, "archivedResultCount": 0, "_links": links}})

    # ---- executeRead

    def do_executeRead(self, params):
        name = params.get("name")
        inputs = params.get("inputs") if isinstance(params.get("inputs"), dict) else {}
        if name != "getConfluenceContentDescendants":
            raise FakeError(400, f"Unknown operation \"{name}\". Use discover to find valid operation names.")
        if not inputs.get("contentId"):
            raise FakeError(400, "Invalid input for getConfluenceContentDescendants: contentId: Required")
        limit = int(inputs.get("limit") or 250)
        if limit > 250:
            raise FakeError(400, "Invalid input for getConfluenceContentDescendants: limit: "
                                 "Number must be less than or equal to 250")
        root = str(inputs["contentId"])
        if root not in self.pages:
            raise FakeError(404, "getConfluenceContentDescendants failed: 404. Details: {\"errors\":[{\"status\":404,"
                                 f"\"code\":\"NOT_FOUND\",\"title\":\"No content found with id : {root}\",\"detail\":null}}]}}")
        depth = int(inputs.get("depth") or 10)
        items = self._subtree(root, depth)
        start = 0
        if inputs.get("cursor"):
            try:
                start = int(_unb64(inputs["cursor"])["start"])
            except (ValueError, KeyError, TypeError):
                raise FakeError(400, "INVALID_REQUEST_PARAMETER: Expected type is Cursor. The provided cursor was not valid.")
        size = max(1, min(limit, self.page_size))
        chunk = items[start:start + size]
        results = [{"id": cid, "type": self.pages[cid]["type"], "title": self.pages[cid]["title"],
                    "status": self.pages[cid]["status"], "parentId": self.pages[cid]["parent"],
                    "childPosition": 1000 + n, "depth": d} for n, (cid, d) in enumerate(chunk, start)]
        links = {}
        if start + size < len(items):
            cur = _b64({"id": chunk[-1][0], "start": start + size})
            base = f"/wiki/api/v2/agentic/content/{root}/descendants"
            links["next"] = (f"{base}?depth={depth}&limit={size}&cursor={cur}" if start == 0
                             else f"{base}?cursor={cur}&depth={depth}&limit={size}")
        return json.dumps({"data": {"results": results, "_links": links}})

    # ---- Jira

    def _jql_keys(self, jql):
        """The keys a JQL names, in key order. A key clause narrows the world first (`key = EX-101`,
        `issuekey = EX-101`, `key in (EX-101, EX-102)`, bare or in parentheses, any case), then an
        `updated >= -<n>m` window; a filter with neither (`project = EX`) is every issue."""
        keys = sorted(self.issues, key=lambda k: int(k.split("-")[1]))
        m = re.search(r"\b(?:issue)?key\s*(?:=\s*[\"']?([A-Za-z][A-Za-z0-9_]*-\d+)|in\s*\(([^)]*)\))", jql, re.I)
        if m:
            named = [m.group(1)] if m.group(1) is not None else m.group(2).split(",")
            named = {k.strip(" \"'").upper() for k in named}
            keys = [k for k in keys if k in named]
        m = re.search(r"updated >= -(\d+)m", jql)
        if m:
            cutoff = self.now - datetime.timedelta(minutes=int(m.group(1)))
            keys = [k for k in keys if lib.parse_iso(self.issues[k]["fields"]["updated"]) >= cutoff]
        return keys

    THIN_FIELDS = ("summary", "description", "status", "assignee", "updated")

    def _issue_node(self, key, params, listing=False):
        """{id, key, fields}: the fields asked for, and only with view "full" (the default view drops most of them;
        a search in the default view drops all of them)."""
        src = self.issues[key]
        wanted = params.get("fields") or []
        if params.get("view") != "full":
            wanted = [] if listing else [f for f in wanted if f in self.THIN_FIELDS]
        fields = {f: src["fields"].get(f) for f in wanted if f in src["fields"]}
        custom = {}
        for fid in wanted:
            if fid in self.custom_fields:
                entry = {"id": fid}
                value = self.custom.get(key, {}).get(fid)
                if value is not None:
                    entry["value"] = value
                custom[self.custom_fields[fid]] = entry
        if custom:
            fields["customFields"] = custom
        return {"id": src["id"], "key": key, "fields": fields}

    def do_searchJiraIssuesUsingJql(self, params):
        keys = self._jql_keys(params["jql"])
        mode = params.get("searchResultMode")
        if mode == "count":
            return json.dumps({"data": {"totalCount": len(keys), "issues": []}})
        start = int(_unb64(params["nextPageToken"])["start"]) if params.get("nextPageToken") else 0
        size = min(int(params.get("maxResults") or 50), self.jira_page_size)
        chunk = keys[start:start + size]
        out = {"issues": [self._issue_node(k, params, listing=True) for k in chunk]}
        if mode == "all":
            out = {"totalCount": len(keys), "issues": out["issues"]}
        if start + size < len(keys):
            out.update({"nextPageToken": _b64({"start": start + size}), "isLast": False})
        else:
            out["isLast"] = True
        out["appliedContentFormat"] = "markdown"
        return json.dumps({"data": out})

    def do_getJiraIssue(self, params):
        key = params["issueIdOrKey"]
        if key not in self.issues:
            raise FakeError(404, f"Issue \"{key}\" not found")
        node = self._issue_node(key, params)
        node["appliedContentFormat"] = "markdown"
        text = json.dumps({"data": node})
        if key in self.truncate:
            text = text[: len(text) // 2]
        return text


_tool_use = [0]


def next_tool_use_id():
    """A fresh tool_use_id per call, the way Claude Code gives one to every tool call."""
    _tool_use[0] += 1
    return f"toolu_fixture_{_tool_use[0]:06d}"


def hook_input(project, tool, params, event, payload, prefix=PREFIX, agent_type=None):
    data = {"session_id": "fixture-session", "transcript_path": os.path.join(project, "t.jsonl"),
            "cwd": project.replace("/", "\\"), "permission_mode": "default", "hook_event_name": event,
            "tool_name": prefix + tool, "tool_input": params, "tool_use_id": next_tool_use_id()}
    if agent_type:
        data["agent_type"] = agent_type
        data["agent_id"] = "afixture0000000001"
    if event == "PostToolUse":
        data["tool_response"] = payload
    else:
        data["error"] = payload
        data["is_interrupt"] = False
    return data


def relay(project, fake, result, prefix=PREFIX):
    """Make every call of one step, the way the model does, through the real capture hook."""
    replies = []
    for call in result.get("calls", []):
        tool, params = call["tool"], call["params"]
        if fake.should_drop(tool, params):
            fake.dropped.append((tool, copy.deepcopy(params)))
            continue
        event, payload = fake.respond(tool, params)
        replies.append(capture.handle(hook_input(project, tool, params, event, payload, prefix),
                                      env={"CLAUDE_PROJECT_DIR": project}))
    return replies


def cli(project, *args):
    """Run docsync.py in-process with --root; returns (exit code, stdout text)."""
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = docsync.main(["--root", project] + list(args))
    return code, buf.getvalue() + err.getvalue()


def cli_json(project, *args):
    code, text = cli(project, *args)
    return code, json.loads(text.strip().splitlines()[-1])


def run_sync(project, fake, *start_args, max_steps=60, prefix=PREFIX):
    """start, then relay and next until the run is done. Returns (final result, every step result)."""
    steps = []
    code, result = cli_json(project, "start", *start_args)
    steps.append(result)
    n = 0
    while result.get("status") == "calls" and n < max_steps:
        relay(project, fake, result, prefix)
        code, result = cli_json(project, "next")
        steps.append(result)
        n += 1
    return result, steps


def make_project(tmp, site=SITE, bindings=None, extra=None):
    project = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(project, lib.DOC_DIR), exist_ok=True)
    raw = {"site": site, "bindings": bindings if bindings is not None else [
        {"name": "wiki", "source": "confluence", "root": "20001", "area": "ex", "feature_from": "depth1"},
        {"name": "issues", "source": "jira", "jql": "project = EX ORDER BY updated DESC", "area": "ex",
         "feature_from": "epic"},
    ]}
    raw.update(extra or {})
    lib.write_json_atomic(os.path.join(project, lib.DOC_DIR, lib.CONFIG_FILE), raw)
    return project


class Clock:
    """Pins DOCSYNC_NOW for the CLI, the library and the hook, and moves it forward.

    DOCSYNC_NOW counts only with DOCSYNC_TEST_CLOCK=1, so a stray DOCSYNC_NOW in a
    real session can never stop the clock of the hook or the script.
    """

    def __init__(self, start="2026-10-01T12:00:00Z"):
        self.dt = lib.parse_iso(start)
        self.old = os.environ.get("DOCSYNC_NOW")
        self.old_flag = os.environ.get(lib.TEST_CLOCK_VAR)
        os.environ[lib.TEST_CLOCK_VAR] = "1"
        self.set(self.dt)

    def set(self, dt):
        self.dt = dt
        os.environ["DOCSYNC_NOW"] = lib.iso_z(dt)

    def advance(self, **delta):
        self.set(self.dt + datetime.timedelta(**delta))
        return self.dt

    def close(self):
        for name, old in (("DOCSYNC_NOW", self.old), (lib.TEST_CLOCK_VAR, self.old_flag)):
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old


def read(project, rel):
    with open(os.path.join(project, *rel.split("/")), "rb") as fh:
        return fh.read().decode("utf-8")


def state(project):
    return lib.load_state(project)
