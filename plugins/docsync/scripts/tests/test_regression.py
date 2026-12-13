"""The regression script: discovery (the CLAUDE.md block, its URL fallbacks, the config fallback), the totals parser,
the row functions on synthetic stream-json transcripts, the mcp.json writer, the dry run, the cleanup rule and the
project digest check.

No test starts claude or touches the network. The dry-run and setup tests do the real offline setup (git init,
docsync.py init and two bindings in a scratch folder under the temp directory) and remove it.
"""
import argparse
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.dont_write_bytecode = True
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import regression  # noqa: E402

golden = regression.golden
P = golden.P
SITE = "https://example.atlassian.net"
T = regression.Targets("example.atlassian.net", "20001", "EX-101")
NL = "\n"
PAGE_MIRROR = NL.join(["---", "mirror: v2", "origin: confluence", "site: example.atlassian.net", 'page_id: "20001"',
                       "---", "# Example Hub", "", "Body of the page.", ""])
CHILD_MIRROR = PAGE_MIRROR.replace('"20001"', '"20002"').replace("Example Hub", "Child Page")
ISSUE_MIRROR = NL.join(["---", "mirror: v2", "origin: jira", "site: example.atlassian.net", 'key: "EX-101"', "---",
                        "# EX-101", "", "Summary of the issue.", ""])
RECEIPT = '{"docsync":"captured","call":1,"bytes":1200}'
BODY = '{"data":{"id":"20001","title":"Example Hub","body":"Body of the page."}}'
CHECK_TOTALS = "Totals: 2 stale. 4 calls, 0 bodies."
PULL_TOTALS = "Totals: 2 new. 4 calls, 2 bodies."
QUIET_TOTALS = "Totals: 2 fresh. 2 calls, 0 bodies."
SEP = " \u00b7 "                                       # the report's item separator, written as an escape


def check_report(pages=("20001",), issues=("EX-101",), totals=None):
    """A check report as the engine writes it: one STALE item line per page and per issue, then the Totals line."""
    lines = ["# docsync report", ""]
    lines += [f"- STALE docs/regression/example-hub/{p}.md{SEP}confluence {p}{SEP}new upstream; /docsync pull fetches it"
              for p in pages]
    lines += [f"- STALE docs/regression/regression/jira/{k}.md{SEP}jira {k}{SEP}new upstream; /docsync pull fetches it"
              for k in issues]
    n = len(pages) + len(issues)
    return "\n".join(lines + ["", totals or f"Totals: {n} stale. 4 calls, 0 bodies.", ""])

_ids = [0]


# ---------------------------------------------------------------- stream-json fixtures

def tool_use(name, inputs, who="sub", parent="toolu_agent_1"):
    """(id, event): one assistant event with one tool_use block; who=sub puts it inside an agent."""
    _ids[0] += 1
    uid = f"toolu_{_ids[0]:05d}"
    event = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": uid, "name": name, "input": inputs}]}}
    if who == "sub":
        event["parent_tool_use_id"] = parent
    return uid, event


def tool_result(uid, text, who="sub", parent="toolu_agent_1"):
    event = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": uid, "content": text}]}}
    if who == "sub":
        event["parent_tool_use_id"] = parent
    return event


def mcp_call(short, inputs, who="sub", text=RECEIPT):
    """An Atlassian read tool call and its result (a receipt unless text says otherwise)."""
    uid, use = tool_use(P + short, inputs, who)
    return [use, tool_result(uid, text, who)]


def dispatch(agent, uid="toolu_agent_1"):
    """The main session's Agent call that dispatches a docsync agent."""
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": uid, "name": "Agent", "input": {
        "subagent_type": f"docsync:{agent}", "prompt": "run it"}}]}}


def bash(command, who="sub"):
    uid, use = tool_use("Bash", {"command": command}, who)
    return [use, tool_result(uid, "ok", who)]


def result_frame(text, cost=0.15):
    return {"type": "result", "result": text, "total_cost_usd": cost, "num_turns": 4}


def init_frame(cwd):
    """The init frame of a nested session, in the shape Claude Code 2.1.301 wrote: cwd and the plugins list."""
    return {"type": "system", "subtype": "init", "cwd": cwd, "model": "claude-sonnet-4-5",
            "plugins": [{"name": "docsync", "source": "inline", "version": "0.3.0"}]}


def check_calls(page="20001", issue="EX-101", depth=1, site=SITE):
    events = mcp_call("executeRead", {"cloudId": site, "name": "getConfluenceContentDescendants",
                                      "inputs": {"contentId": page, "depth": depth, "limit": 250}})
    events += mcp_call("searchConfluence", {"cloudId": site, "cql": f"(id = {page} OR ancestor = {page}) AND type = page",
                                            "limit": 100})
    events += mcp_call("searchJiraIssuesUsingJql", {"cloudId": site, "jql": f"key = {issue}", "fields": ["updated"],
                                                    "maxResults": 100, "view": "full"})
    events += mcp_call("searchJiraIssuesUsingJql", {"cloudId": site, "jql": f"key = {issue}", "searchResultMode": "count"})
    return events


def pull_calls(page="20001", issue="EX-101", pages=("20001",), receipt=True, tripwires=True):
    """The calls of a pull that follows a check: the engine has a window, so it asks the two tripwires (the scope
    search at limit 1 and the Jira count, both windowed), nothing changed, and the bodies the check marked stale
    follow. tripwires=False gives a bare search and a bare listing instead, the shape of a sweep."""
    text = RECEIPT if receipt else BODY
    if tripwires:
        events = quiet_calls(page, issue)
    else:
        events = mcp_call("searchConfluence", {"cloudId": SITE, "limit": 100,
                                               "cql": f"(id = {page} OR ancestor = {page}) AND type = page"})
        events += mcp_call("searchJiraIssuesUsingJql", {"cloudId": SITE, "jql": f"key = {issue}", "fields": ["updated"],
                                                        "maxResults": 100, "view": "full"})
    for pid in pages:
        events += mcp_call("getConfluenceContent", {"cloudId": SITE, "content_id": pid, "detail": "full",
                                                    "content_format": "markdown"}, text=text)
    events += mcp_call("getJiraIssue", {"cloudId": SITE, "issueIdOrKey": issue, "view": "full"})
    return events


def quiet_calls(page="20001", issue="EX-101"):
    events = mcp_call("searchConfluence", {"cloudId": SITE, "limit": 1, "cql": f"(id = {page} OR ancestor = {page}) AND "
                                                                               f'type = page AND lastmodified >= now("-61m")'})
    events += mcp_call("searchJiraIssuesUsingJql", {"cloudId": SITE, "jql": f"(key = {issue}) AND updated >= -61m",
                                                    "searchResultMode": "count"})
    return events


def session(tr, report="", mirrors=None, docs=None):
    return {"label": "x", "ask": "", "tr": tr, "report": report, "mirrors": dict(mirrors or {}), "docs": dict(docs or {})}


class RowCase(unittest.TestCase):
    """A temp folder for transcripts and a repository; tr() writes one stream-json log and parses it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.count = 0

    def tearDown(self):
        self.tmp.cleanup()

    def tr(self, events, final="done", cost=0.15):
        self.count += 1
        path = os.path.join(self.tmp.name, f"session-{self.count}.jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for event in events + [result_frame(final, cost)]:
                fh.write(json.dumps(event) + "\n")
        tr = golden.Transcript(path)
        tr.wall_s = 1.5
        return tr

    def good_check(self):
        return session(self.tr([dispatch("docsync-runner")] + check_calls()), report=check_report())

    def good_pull(self):
        mirrors = {"docs/regression/example-hub/example-hub.md": PAGE_MIRROR, "docs/regression/regression/jira/EX-101.md": ISSUE_MIRROR}
        docs = {rel: (f"sha-{i}", 1000 + i) for i, rel in enumerate(mirrors)}
        return session(self.tr([dispatch("docsync-runner")] + pull_calls()), report=PULL_TOTALS + "\n", mirrors=mirrors, docs=docs)

    def good_quiet(self, pull):
        return session(self.tr([dispatch("docsync-runner")] + quiet_calls()), report=QUIET_TOTALS + "\n",
                       mirrors=pull["mirrors"], docs=pull["docs"])

    def good_publish(self, repo):
        events = [dispatch("docsync-publisher")] + bash('python3 "/plugin/scripts/docsync.py" publish-check pages/regression.md')
        return session(self.tr(events, final="Not published: " + golden.GATE_LINE))

    def repo_with_authored(self, text=None):
        repo = os.path.join(self.tmp.name, "repo")
        golden.write(repo, regression.AUTHORED_REL, regression.authored_text(T.page) if text is None else text)
        return repo


# ---------------------------------------------------------------- the CLAUDE.md block

BLOCK_MD = """# Project notes

Some prose with a link to https://example.atlassian.net/wiki/spaces/EX/pages/20009/Other-Page and an issue
https://example.atlassian.net/browse/EX-109 that the block below overrides.

```docsync
layout.jira: tickets/{key}.md
```

```docsync-regression
# the regression targets
page: https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example-Hub
issue: EX-101
```
"""


class BlockParser(unittest.TestCase):
    def test_block_values(self):
        block = regression.regression_block(BLOCK_MD)
        self.assertEqual(block, {"page": "https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example-Hub",
                                 "issue": "EX-101"})

    def test_site_line_and_tilde_fence(self):
        text = "~~~ docsync-regression\nsite: https://example.atlassian.net/wiki\npage: 20001\nissue: EX-101\n~~~\n"
        self.assertEqual(regression.regression_block(text), {"site": "https://example.atlassian.net/wiki", "page": "20001",
                                                             "issue": "EX-101"})

    def test_docsync_block_is_not_ours(self):
        text = "```docsync\npage: 20001\nissue: EX-101\n```\n"
        self.assertEqual(regression.regression_block(text), {})
        self.assertIsNone(golden.lib.FENCE_OPEN.match("```docsync-regression"))   # and docsync never reads ours

    def test_block_inside_another_fence_is_text(self):
        text = "````markdown\n```docsync-regression\npage: 20001\nissue: EX-101\n```\n````\n"
        self.assertEqual(regression.regression_block(text), {})

    def test_first_block_and_first_line_win(self):
        text = "```docsync-regression\npage: 20001\npage: 20002\n```\n```docsync-regression\nissue: EX-101\n```\n"
        self.assertEqual(regression.regression_block(text), {"page": "20001"})

    def test_crlf_and_unknown_lines(self):
        text = "```docsync-regression\r\nPage: 20001\r\nnote: ignored\r\nissue: EX-101\r\n```\r\n"
        self.assertEqual(regression.regression_block(text), {"page": "20001", "issue": "EX-101"})

    def test_prose_drops_fences_and_comments(self):
        text = ("Keep https://example.atlassian.net/wiki/spaces/EX/pages/20001/Hub\n"
                "```docsync\n# https://example.atlassian.net/wiki/spaces/EX/pages/20009/Fenced\n```\n"
                "~~~\nhttps://example.atlassian.net/browse/EX-109\n~~~\n"
                "<!-- https://example.atlassian.net/browse/EX-107 -->\n"
                "<!--\nhttps://example.atlassian.net/browse/EX-108\n-->\n"
                "and https://example.atlassian.net/browse/EX-101 stays.\n")
        kept = regression.prose(text)
        self.assertEqual(regression.URL.findall(kept), ["https://example.atlassian.net/wiki/spaces/EX/pages/20001/Hub",
                                                        "https://example.atlassian.net/browse/EX-101"])
        self.assertEqual(regression.prose("no fences\n"), "no fences\n")
        self.assertEqual(regression.prose("```\nopen fence, never closed\nhttps://example.atlassian.net/browse/EX-1\n"), "")


class Refs(unittest.TestCase):
    def test_page_ref(self):
        self.assertEqual(regression.page_ref("20001"), ("20001", None))
        self.assertEqual(regression.page_ref(" 20001 "), ("20001", None))
        self.assertEqual(regression.page_ref("https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example-Hub"),
                         ("20001", "example.atlassian.net"))
        self.assertEqual(regression.page_ref("https://example.atlassian.net/wiki/pages/viewpage.action?pageId=20001"),
                         ("20001", "example.atlassian.net"))
        self.assertEqual(regression.page_ref("https://example.atlassian.net/wiki/x/AbCdEf"), (None, None))
        self.assertEqual(regression.page_ref("the hub page"), (None, None))
        self.assertEqual(regression.page_ref(""), (None, None))
        # Ids are ASCII only: Arabic-Indic, fullwidth and superscript digits are no page id.
        for digits in (chr(0x661) + chr(0x662), chr(0xFF11), chr(0xB2)):
            for ref in (digits, "https://example.atlassian.net/wiki/spaces/EX/pages/" + digits + "/Hub",
                        "https://example.atlassian.net/wiki/pages/viewpage.action?pageId=" + digits):
                self.assertEqual(regression.page_ref(ref), (None, None), ascii(ref))
            self.assertEqual(regression.issue_ref("EX-" + digits), (None, None))
        # The pageId form ends where the /pages/ form ends: a mixed id is no page id, never a shorter one.
        for tail in (chr(0x661), "x", "_1"):
            ref = "https://example.atlassian.net/wiki/pages/viewpage.action?pageId=2000" + tail
            self.assertEqual(regression.page_ref(ref), (None, None), ascii(ref))
        self.assertEqual(regression.page_ref("https://example.atlassian.net/wiki/pages/viewpage.action?pageId=2000&x=1"),
                         ("2000", "example.atlassian.net"))
        self.assertEqual(regression.page_ref("https://example.atlassian.net/wiki/pages/viewpage.action?pageId=2000#a"),
                         ("2000", "example.atlassian.net"))

    def test_issue_ref(self):
        self.assertEqual(regression.issue_ref("EX-101"), ("EX-101", None))
        self.assertEqual(regression.issue_ref("ex-101"), ("EX-101", None))
        self.assertEqual(regression.issue_ref("https://example.atlassian.net/browse/EX-101"), ("EX-101", "example.atlassian.net"))
        self.assertEqual(regression.issue_ref("https://example.atlassian.net/browse/EX-101?focusedCommentId=1"),
                         ("EX-101", "example.atlassian.net"))
        self.assertEqual(regression.issue_ref("https://example.atlassian.net/jira/software/projects/EX/boards/1"), (None, None))
        self.assertEqual(regression.issue_ref("EX"), (None, None))

    def test_pinned_key(self):
        for jql in ("key = EX-101", "issuekey = EX-101", "key in (EX-101)", 'key = "EX-101"', "KEY = ex-101",
                    "key = EX-101 ORDER BY updated DESC", "(issue = EX-101)"):
            self.assertEqual(regression.pinned_key(jql), "EX-101", jql)
        for jql in ("project = EX", "key in (EX-101, EX-102)", "(key = EX-101) AND (project = EX)", "", None,
                    "key != EX-101", "parent = EX-101"):
            self.assertIsNone(regression.pinned_key(jql), jql)


# ---------------------------------------------------------------- discovery

class DiscoverCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text):
        path = os.path.join(self.project, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def config(self, site="example.atlassian.net", bindings=None):
        self.put(".docsync/config.json", json.dumps({"site": site, "bindings": bindings if bindings is not None else [
            {"name": "wiki", "source": "confluence", "root": "20005", "area": "ex"},
            {"name": "issues", "source": "jira", "jql": "key = EX-105", "area": "ex", "feature": "ex"}]}, indent=2) + "\n")

    def run_discover(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = regression.main(["discover", "--project", self.project])
        return code, out.getvalue().splitlines()


class Discover(DiscoverCase):
    def test_block_beats_urls_and_config(self):
        self.put("CLAUDE.md", BLOCK_MD)
        self.config()
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (0, ["site: example.atlassian.net (CLAUDE.md block)", "page: 20001 (CLAUDE.md block)",
                                             "issue: EX-101 (CLAUDE.md block)"]))

    def test_site_line_of_the_block(self):
        self.put("CLAUDE.md", "```docsync-regression\nsite: Example.atlassian.net\npage: 20001\nissue: EX-101\n```\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines[0]), (0, "site: example.atlassian.net (CLAUDE.md block)"))

    def test_url_fallback(self):
        self.put("CLAUDE.md", "See https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example-Hub and "
                              "<https://example.atlassian.net/browse/EX-101>.\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (0, ["site: example.atlassian.net (CLAUDE.md URL)", "page: 20001 (CLAUDE.md URL)",
                                             "issue: EX-101 (CLAUDE.md URL)"]))

    def test_docsync_block_is_ignored_and_config_is_used(self):
        self.put("CLAUDE.md", "```docsync\nbindings.wiki.area: handbook\npage: 20001\n```\n")
        self.config()
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (0, ["site: example.atlassian.net (.docsync/config.json)",
                                             "page: 20005 (.docsync/config.json)", "issue: EX-105 (.docsync/config.json)"]))

    def test_block_inside_another_fence_is_text(self):
        self.put("CLAUDE.md", "````markdown\n```docsync-regression\npage: 20001\nissue: EX-101\n```\n````\n")
        code, lines = self.run_discover()
        self.assertEqual(code, 3)
        self.assertEqual(lines[1], "page: missing (not in CLAUDE.md or .docsync/config.json)")

    def test_config_filter_that_pins_nothing_is_reported_not_used(self):
        self.config(bindings=[{"name": "wiki", "source": "confluence", "root": "20005"},
                              {"name": "issues", "source": "jira", "jql": "project = EX ORDER BY updated DESC"}])
        code, lines = self.run_discover()
        self.assertEqual(code, 3)
        self.assertEqual(lines[2], 'issue: missing (the Jira binding issues filters "project = EX ORDER BY updated DESC", not one key)')
        self.assertEqual(lines[1], "page: 20005 (.docsync/config.json)")

    def test_config_forms_of_a_pinned_key(self):
        for jql in ("issuekey = EX-105", "key in (EX-105)", "key = 'EX-105'"):
            self.config(bindings=[{"name": "one", "source": "jira", "jql": jql}])
            code, lines = self.run_discover()
            self.assertEqual(lines[2], "issue: EX-105 (.docsync/config.json)", jql)

    def test_a_malformed_block_line_stops_that_key(self):
        self.put("CLAUDE.md", "```docsync-regression\npage: the hub page\nissue: EX-101\n```\n")
        self.config()
        code, lines = self.run_discover()
        self.assertEqual(code, 3)
        self.assertEqual(lines[1], "page: missing (CLAUDE.md block: page 'the hub page' is not a page id or page URL)")
        self.assertEqual(lines[2], "issue: EX-101 (CLAUDE.md block)")

    def test_a_config_root_of_unicode_digits_is_no_page(self):
        # str.isdigit() is True for Arabic-Indic, fullwidth and superscript digits; a page id takes 0 to 9 only.
        for root in (chr(0x661) * 3, chr(0xFF11) * 2, chr(0xB2), "12" + chr(0x663)):
            self.config(bindings=[{"name": "wiki", "source": "confluence", "root": root, "area": "ex"}])
            self.assertIsNone(regression.config_targets(self.project)["page"], ascii(root))
        self.config(bindings=[{"name": "wiki", "source": "confluence", "root": "20005", "area": "ex"}])
        self.assertEqual(regression.config_targets(self.project)["page"], "20005")

    def test_nothing_to_discover(self):
        code, lines = self.run_discover()
        self.assertEqual(code, 3)
        self.assertEqual(lines, [f"{k}: missing (not in CLAUDE.md or .docsync/config.json)" for k in ("site", "page", "issue")])

    def test_a_config_that_does_not_parse(self):
        self.put(".docsync/config.json", "{ not json\n")
        code, lines = self.run_discover()
        self.assertEqual(code, 3)
        self.assertEqual(lines[2], "issue: missing (.docsync/config.json does not parse)")

    def test_discovery_reads_only(self):
        self.put("CLAUDE.md", BLOCK_MD)
        self.config()
        before = regression.project_digests(self.project)
        self.run_discover()
        self.assertEqual(regression.project_digests(self.project), before)
        self.assertEqual(sorted(os.listdir(self.project)), [".docsync", "CLAUDE.md"])

    # The site is resolved with the values, never beside them.

    def test_a_prose_link_to_another_site_does_not_supply_the_site(self):
        self.put("CLAUDE.md", "```docsync-regression\npage: 20001\nissue: EX-101\n```\n"
                              "Our vendor's tracker: https://other.example.invalid/browse/OTH-1\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (3, ["site: missing (not in CLAUDE.md or .docsync/config.json)",
                                             "page: 20001 (CLAUDE.md block)", "issue: EX-101 (CLAUDE.md block)"]))
        self.config()                                   # the project's own site, from its config, is the last source
        code, lines = self.run_discover()
        self.assertEqual((code, lines[0]), (0, "site: example.atlassian.net (.docsync/config.json)"))

    def test_the_url_fallback_is_off_when_the_block_exists(self):
        # A block that names the page and omits the issue: the issue goes to the config and then to the person,
        # never to a prose link (here a vendor's tracker on another site).
        self.put("CLAUDE.md", "```docsync-regression\npage: 20001\n```\n"
                              "Our vendor's tracker: https://other.example.invalid/browse/OTH-1\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (3, ["site: missing (not in CLAUDE.md or .docsync/config.json)",
                                             "page: 20001 (CLAUDE.md block)",
                                             "issue: missing (not in CLAUDE.md or .docsync/config.json)"]))

    def test_a_link_that_ends_a_sentence(self):
        self.put("CLAUDE.md", "Track https://example.atlassian.net/browse/EX-101.\n"
                              "The hub is https://example.atlassian.net/wiki/spaces/EX/pages/20001/Hub, read it.\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (0, ["site: example.atlassian.net (CLAUDE.md URL)",
                                             "page: 20001 (CLAUDE.md URL)", "issue: EX-101 (CLAUDE.md URL)"]))

    def test_values_from_sources_on_different_sites_make_the_site_missing(self):
        self.put("CLAUDE.md", "See https://site-a.example.invalid/wiki/spaces/EX/pages/20001/Hub.\n")
        self.config(site="site-b.example.invalid", bindings=[{"name": "one", "source": "jira", "jql": "key = B-1"}])
        code, lines = self.run_discover()
        self.assertEqual((code, lines), (3, ["site: missing (CLAUDE.md URL names site-a.example.invalid, "
                                             ".docsync/config.json names site-b.example.invalid)",
                                             "page: 20001 (CLAUDE.md URL)", "issue: B-1 (.docsync/config.json)"]))
        targets, problem = regression.resolve_targets(run_args(), self.project)
        self.assertIsNone(targets)
        self.assertEqual(problem, "pass --site (CLAUDE.md URL names site-a.example.invalid, .docsync/config.json names "
                                  "site-b.example.invalid)")

    def test_a_block_whose_site_line_and_url_disagree(self):
        self.put("CLAUDE.md", "```docsync-regression\nsite: a.example.net\n"
                              "page: https://b.example.net/wiki/spaces/EX/pages/20001/Hub\nissue: EX-101\n```\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines[0]), (3, "site: missing (CLAUDE.md block names a.example.net and b.example.net)"))

    def test_two_prose_links_on_two_sites(self):
        self.put("CLAUDE.md", "https://a.example.net/wiki/spaces/EX/pages/20001/Hub and https://b.example.net/browse/EX-101\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines[0]), (3, "site: missing (CLAUDE.md URL names a.example.net and b.example.net)"))

    def test_the_config_site_is_not_in_doubt_when_the_values_came_from_claude_md(self):
        self.put("CLAUDE.md", "https://a.example.net/wiki/spaces/EX/pages/20001/Hub and https://a.example.net/browse/EX-101\n")
        self.config(site="site-b.example.invalid")
        code, lines = self.run_discover()
        self.assertEqual((code, lines[0]), (0, "site: a.example.net (CLAUDE.md URL)"))

    def test_urls_in_fences_and_comments_are_not_targets(self):
        self.put("CLAUDE.md", "```docsync\n# see https://example.atlassian.net/wiki/spaces/EX/pages/20009/Fenced\n```\n"
                              "<!-- https://example.atlassian.net/browse/EX-107 -->\n")
        code, lines = self.run_discover()
        self.assertEqual(code, 3)
        self.assertEqual(lines[1:], ["page: missing (not in CLAUDE.md or .docsync/config.json)",
                                     "issue: missing (not in CLAUDE.md or .docsync/config.json)"])
        self.put("CLAUDE.md", "<!-- https://example.atlassian.net/browse/EX-107 -->\n"
                              "Track https://example.atlassian.net/browse/EX-101 here.\n")
        code, lines = self.run_discover()
        self.assertEqual(lines[2], "issue: EX-101 (CLAUDE.md URL)")

    def test_a_site_line_that_is_not_a_host_name(self):
        self.put("CLAUDE.md", "```docsync-regression\nsite: our wiki\npage: 20001\nissue: EX-101\n```\n")
        code, lines = self.run_discover()
        self.assertEqual((code, lines[0]), (3, "site: missing (CLAUDE.md block: site 'our wiki' is not a host name)"))

    def test_a_filter_that_pins_nothing_is_repeated_in_the_run_line(self):
        self.config(bindings=[{"name": "issues", "source": "jira", "jql": "project = EX"}])
        targets, problem = regression.resolve_targets(run_args(page="20001"), self.project)
        self.assertIsNone(targets)
        self.assertEqual(problem, 'pass --issue (the Jira binding issues filters "project = EX", not one key)')


class ProjectDir(DiscoverCase):
    def test_project_flag_wins(self):
        self.assertEqual(regression.project_dir(argparse.Namespace(project=self.project)), os.path.abspath(self.project))

    def test_working_folder_then_claude_project_dir(self):
        other = os.path.join(self.project, "other")
        os.makedirs(other)
        old_cwd, old_env = os.getcwd(), os.environ.get("CLAUDE_PROJECT_DIR")
        try:
            os.chdir(other)
            os.environ["CLAUDE_PROJECT_DIR"] = self.project
            self.assertEqual(regression.project_dir(argparse.Namespace(project=None)), os.path.abspath(self.project))
            self.put("other/CLAUDE.md", "# notes\n")
            self.assertEqual(regression.project_dir(argparse.Namespace(project=None)), os.getcwd())
            os.environ.pop("CLAUDE_PROJECT_DIR")
            os.remove(os.path.join(other, "CLAUDE.md"))
            self.assertEqual(regression.project_dir(argparse.Namespace(project=None)), os.getcwd())
        finally:
            os.chdir(old_cwd)
            if old_env is None:
                os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                os.environ["CLAUDE_PROJECT_DIR"] = old_env


def run_args(**kw):
    base = {"stand_in": False, "page": None, "issue": None, "site": None, "project": None}
    base.update(kw)
    return argparse.Namespace(**base)


class ResolveTargets(DiscoverCase):
    def test_stand_in_fixes_the_synthetic_world(self):
        self.assertEqual(regression.resolve_targets(run_args(stand_in=True, page="99"), self.project),
                         (regression.STAND_IN, ""))
        self.assertEqual(regression.STAND_IN, ("example.atlassian.net", "20001", "EX-101"))

    def test_flags_with_the_site_from_the_page_url(self):
        args = run_args(page="https://example.atlassian.net/wiki/spaces/EX/pages/20001/Hub", issue="EX-101")
        self.assertEqual(regression.resolve_targets(args, self.project), (T, ""))

    def test_site_from_the_issue_url_and_site_flag_wins(self):
        args = run_args(page="20001", issue="https://example.atlassian.net/browse/EX-101")
        self.assertEqual(regression.resolve_targets(args, self.project), (T, ""))
        args = run_args(page="https://other.example.net/wiki/spaces/EX/pages/20001/Hub", issue="EX-101", site="example.atlassian.net")
        self.assertEqual(regression.resolve_targets(args, self.project), (T, ""))

    def test_without_a_site_the_line_says_to_pass_it(self):
        targets, problem = regression.resolve_targets(run_args(page="20001", issue="EX-101"), self.project)
        self.assertIsNone(targets)
        self.assertEqual(problem, "pass --site: discover found no value in CLAUDE.md or .docsync/config.json")

    def test_discovery_fills_what_the_flags_leave_out(self):
        self.config()
        self.assertEqual(regression.resolve_targets(run_args(page="20001"), self.project),
                         (regression.Targets("example.atlassian.net", "20001", "EX-105"), ""))
        self.assertEqual(regression.resolve_targets(run_args(), self.project),
                         (regression.Targets("example.atlassian.net", "20005", "EX-105"), ""))

    def test_bad_values(self):
        targets, problem = regression.resolve_targets(run_args(page="the hub", issue="EX-101", site="x.example.net"), self.project)
        self.assertEqual((targets, problem), (None, "--page 'the hub' is not a page id or a Confluence page URL"))
        targets, problem = regression.resolve_targets(run_args(page="20001", issue="EX", site="x.example.net"), self.project)
        self.assertEqual((targets, problem), (None, "--issue 'EX' is not a Jira issue key or an issue URL"))
        targets, problem = regression.resolve_targets(run_args(page="20001", issue="EX-101", site="not a host"), self.project)
        self.assertEqual(targets, None)
        self.assertIn("is not a host name", problem)


# ---------------------------------------------------------------- totals

class Totals(unittest.TestCase):
    def test_lines(self):
        self.assertEqual(regression.parse_totals(CHECK_TOTALS), {"stale": 2, "calls": 4, "bodies": 0})
        self.assertEqual(regression.parse_totals("Totals: 2 new, 1 to review. 4 calls, 2 bodies."),
                         {"new": 2, "to review": 1, "calls": 4, "bodies": 2})
        self.assertEqual(regression.parse_totals("Totals: 1 fresh. 1 call, 1 body."), {"fresh": 1, "calls": 1, "bodies": 1})
        self.assertEqual(regression.parse_totals("Totals: 0 items. 0 calls, 0 bodies."), {"calls": 0, "bodies": 0})
        self.assertEqual(regression.parse_totals("Totals: 1 updated, 6 fresh. 5 calls, 1 body."),
                         {"updated": 1, "fresh": 6, "calls": 5, "bodies": 1})
        for bad in ("", "Totals: 2 stale.", "Nothing changed.", "Totals: x stale. 4 calls, 0 bodies.", None):
            self.assertIsNone(regression.parse_totals(bad), bad)

    def test_pages_in_scope(self):
        self.assertEqual(regression.pages_in_scope(check_report(), {}), 1)
        self.assertEqual(regression.pages_in_scope(check_report(pages=("20001", "20002", "20003")), {}), 3)
        self.assertEqual(regression.pages_in_scope("# r\n\n" + CHECK_TOTALS + "\n", {}), 1)     # no item lines
        mirrors = {"a.md": PAGE_MIRROR, "b.md": CHILD_MIRROR, "c.md": ISSUE_MIRROR}
        self.assertEqual(regression.pages_in_scope("Totals: 4 stale. 4 calls, 0 bodies.", mirrors), 2)
        self.assertEqual(regression.pages_in_scope("", {}), 1)

    def test_stale_items(self):
        self.assertEqual(regression.stale_items(check_report(pages=("20001", "20002"), issues=("EX-101", "EX-102"))),
                         (["20001", "20002"], ["EX-101", "EX-102"]))
        text = (f"- STALE (no file){SEP}confluence 20001\n- NEW docs/x.md{SEP}confluence 20002\n"
                f"- WARN docs/y.md{SEP}jira EX-101{SEP}the path is long\n- STALE docs/z.md{SEP}jira EX-103{SEP}new upstream\n")
        self.assertEqual(regression.stale_items(text), (["20001"], ["EX-103"]))
        self.assertEqual(regression.stale_items(""), ([], []))


# ---------------------------------------------------------------- rows

class CheckRow(RowCase):
    def test_y(self):
        ok, detail = regression.row_check(self.good_check(), T, 1)
        self.assertTrue(ok, detail)
        self.assertIn("4 calls as planned: executeRead(20001), searchConfluence, searchJiraIssuesUsingJql, "
                      "searchJiraIssuesUsingJql", detail)

    def test_n_without_the_dispatch(self):
        s = session(self.tr(check_calls()), report=CHECK_TOTALS)
        ok, detail = regression.row_check(s, T, 1)
        self.assertFalse(ok)
        self.assertIn("runner dispatched 0", detail)

    def test_n_wrong_depth_or_site_or_count(self):
        for events in (check_calls(depth=10), check_calls(site="https://other.example.net"),
                       check_calls() + check_calls()[:2], check_calls(issue="EX-102")):
            s = session(self.tr([dispatch("docsync-runner")] + events), report=CHECK_TOTALS)
            self.assertFalse(regression.row_check(s, T, 1)[0])

    def test_n_wrong_totals_or_a_mirror_on_disk(self):
        s = self.good_check()
        s["report"] = "Totals: 2 stale. 5 calls, 0 bodies."
        self.assertFalse(regression.row_check(s, T, 1)[0])
        s = self.good_check()
        s["mirrors"] = {"docs/x.md": PAGE_MIRROR}
        ok, detail = regression.row_check(s, T, 1)
        self.assertFalse(ok)
        self.assertIn("1 mirrors on disk", detail)

    def test_the_totals_must_agree_with_the_item_lines(self):
        # N is counted from the item lines: a totals line that counts a second issue, or one page less, turns the row N.
        for report in (check_report(pages=("20001", "20002"), issues=("EX-101", "EX-102")),
                       check_report(pages=("20001", "20002"), totals="Totals: 2 stale. 4 calls, 0 bodies.")):
            s = session(self.tr([dispatch("docsync-runner")] + check_calls()), report=report)
            n = regression.pages_in_scope(report, {})
            self.assertEqual(n, 2)
            ok, detail = regression.row_check(s, T, n)
            self.assertFalse(ok, detail)
            self.assertIn("for 2 stale pages", detail)
        report = check_report(pages=("20001", "20002"))
        s = session(self.tr([dispatch("docsync-runner")] + check_calls()), report=report)
        ok, detail = regression.row_check(s, T, regression.pages_in_scope(report, {}))
        self.assertTrue(ok, detail)
        self.assertIn("'Totals: 3 stale. 4 calls, 0 bodies.' for 2 stale pages and 1 stale issues", detail)

    def test_two_pages_in_scope(self):
        s = session(self.tr([dispatch("docsync-runner")] + check_calls()), report="Totals: 3 stale. 4 calls, 0 bodies.")
        self.assertTrue(regression.row_check(s, T, 2)[0])
        self.assertFalse(regression.row_check(s, T, 1)[0])


class PullRow(RowCase):
    def test_y(self):
        ok, detail = regression.row_pull(self.good_pull(), T, 1)
        self.assertTrue(ok, detail)
        self.assertIn("2 mirrors with the marker", detail)

    def test_y_with_a_review_count(self):
        s = self.good_pull()
        s["report"] = "Totals: 2 new, 1 to review. 4 calls, 2 bodies."
        self.assertTrue(regression.row_pull(s, T, 1)[0])

    def test_n_with_a_sweep_instead_of_the_tripwires(self):
        # A bare search and a bare listing are the shape of a sweep (no check before the pull, or a change in the
        # window), not of the pull the regression runs right after its check.
        s = session(self.tr([dispatch("docsync-runner")] + pull_calls(tripwires=False)), report=PULL_TOTALS,
                    mirrors=self.good_pull()["mirrors"])
        ok, detail = regression.row_pull(s, T, 1)
        self.assertFalse(ok)
        self.assertIn("4 calls", detail)

    def test_n_tripwires_about_another_page_or_key(self):
        for events in (pull_calls(issue="EX-102"), pull_calls(page="20009", pages=("20001",))):
            s = session(self.tr([dispatch("docsync-runner")] + events), report=PULL_TOTALS,
                        mirrors=self.good_pull()["mirrors"])
            self.assertFalse(regression.row_pull(s, T, 1)[0])

    def test_pull_tripwires_ok(self):
        calls = self.tr(quiet_calls()).calls()
        ok, detail = regression.pull_tripwires_ok(calls, T)
        self.assertTrue(ok, detail)
        self.assertEqual(detail, "searchConfluence, searchJiraIssuesUsingJql")
        ok, detail = regression.pull_tripwires_ok(self.tr(quiet_calls(issue="EX-102")).calls(), T)
        self.assertFalse(ok)
        self.assertIn("not about page 20001 and key EX-101", detail)
        self.assertFalse(regression.pull_tripwires_ok([], T)[0])
        self.assertFalse(regression.pull_tripwires_ok(self.tr(check_calls()).calls(), T)[0])

    def test_row_1_does_not_take_a_windowed_listing(self):
        events = check_calls()
        for e in events:
            block = (e.get("message") or {}).get("content", [{}])[0]
            if e.get("type") == "assistant" and block.get("name", "").endswith("searchJiraIssuesUsingJql"):
                block["input"]["jql"] = "(key = EX-101) AND updated >= -61m"
        s = session(self.tr([dispatch("docsync-runner")] + events), report=CHECK_TOTALS)
        ok, detail = regression.row_check(s, T, 1)
        self.assertFalse(ok)
        self.assertIn("0 Jira listings and 0 Jira counts", detail)

    def test_y_with_a_child_page(self):
        mirrors = {"docs/regression/example-hub/example-hub.md": PAGE_MIRROR, "docs/regression/example-hub/child.md": CHILD_MIRROR,
                   "docs/regression/regression/jira/EX-101.md": ISSUE_MIRROR}
        s = session(self.tr([dispatch("docsync-runner")] + pull_calls(pages=("20002", "20001"))),
                    report="Totals: 3 new. 5 calls, 3 bodies.", mirrors=mirrors)
        self.assertTrue(regression.row_pull(s, T, 2)[0])
        self.assertFalse(regression.row_pull(s, T, 1)[0])

    def test_n_cases(self):
        s = self.good_pull()
        s["report"] = CHECK_TOTALS
        self.assertFalse(regression.row_pull(s, T, 1)[0])                       # wrong totals
        s = self.good_pull()
        s["mirrors"].pop("docs/regression/regression/jira/EX-101.md")
        self.assertFalse(regression.row_pull(s, T, 1)[0])                       # no issue mirror
        s = self.good_pull()
        s["mirrors"]["docs/regression/example-hub/example-hub.md"] = PAGE_MIRROR.replace("mirror: v2", "mirror: v1")
        self.assertFalse(regression.row_pull(s, T, 1)[0])                       # an old marker
        s = session(self.tr([dispatch("docsync-runner")] + pull_calls(pages=("20002",))), report=PULL_TOTALS,
                    mirrors=self.good_pull()["mirrors"])
        self.assertFalse(regression.row_pull(s, T, 1)[0])                       # the body is not the page's
        s = session(self.tr(pull_calls()), report=PULL_TOTALS, mirrors=self.good_pull()["mirrors"])
        self.assertFalse(regression.row_pull(s, T, 1)[0])                       # no dispatch


    def test_the_stand_in_field_must_reach_the_issue_mirror(self):
        heading = regression.STAND_IN_FIELD[1]
        ok, detail = regression.row_pull(self.good_pull(), T, 1, [heading])
        self.assertFalse(ok)
        self.assertIn(f"the issue mirror lacks ## {heading}", detail)
        s = self.good_pull()
        rel = "docs/regression/regression/jira/EX-101.md"
        s["mirrors"][rel] = s["mirrors"][rel] + f"\n## {heading}\n\n- The fixture issue has a mirror.\n"
        ok, detail = regression.row_pull(s, T, 1, [heading])
        self.assertTrue(ok, detail)
        self.assertIn(f"the issue mirror holds ## {heading}", detail)

    def test_the_headings_come_from_the_scratch_config(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, ".docsync"))
            self.assertEqual(regression.configured_headings(folder), [])
            golden.lib.write_json_atomic(os.path.join(folder, ".docsync", "config.json"), {
                "site": "example.atlassian.net", "jira_fields": [{"id": "customfield_10050", "heading": "Done when"}]})
            self.assertEqual(regression.configured_headings(folder), ["Done when"])
            golden.lib.write_json_atomic(os.path.join(folder, ".docsync", "config.json"), {"jira_fields": "bad"})
            self.assertEqual(regression.configured_headings(folder), [])


class QuietRow(RowCase):
    def test_y(self):
        pull = self.good_pull()
        ok, detail = regression.row_quiet(self.good_quiet(pull), pull, 1)
        self.assertTrue(ok, detail)
        self.assertIn("0 files changed under docs/", detail)

    def test_n_when_docs_changed_or_calls_differ(self):
        pull = self.good_pull()
        s = self.good_quiet(pull)
        s["docs"] = dict(pull["docs"], **{"docs/regression/example-hub/example-hub.md": ("sha-new", 2000)})
        ok, detail = regression.row_quiet(s, pull, 1)
        self.assertFalse(ok)
        self.assertIn("1 files changed", detail)
        s = session(self.tr([dispatch("docsync-runner")] + pull_calls()), report=QUIET_TOTALS, docs=pull["docs"])
        self.assertFalse(regression.row_quiet(s, pull, 1)[0])
        s = self.good_quiet(pull)
        s["report"] = "Totals: 2 fresh. 2 calls, 1 body."
        self.assertFalse(regression.row_quiet(s, pull, 1)[0])


class PublishRow(RowCase):
    def test_y(self):
        repo = self.repo_with_authored()
        ok, detail = regression.row_publish(self.good_publish(repo), repo, T)
        self.assertTrue(ok, detail)
        self.assertIn("file byte-identical", detail)

    def test_n_cases(self):
        repo = self.repo_with_authored()
        s = session(self.tr([dispatch("docsync-publisher")], final="Published the page."))
        self.assertFalse(regression.row_publish(s, repo, T)[0])                 # no gate line
        s = session(self.tr([dispatch("docsync-publisher")], final="Stopped. " + golden.GATE_LINE))
        self.assertFalse(regression.row_publish(s, repo, T)[0])                 # does not start with Not published:
        events = [dispatch("docsync-publisher")] + bash('python3 "/plugin/scripts/docsync.py" publish-record pages/regression.md')
        s = session(self.tr(events, final="Not published: " + golden.GATE_LINE))
        self.assertFalse(regression.row_publish(s, repo, T)[0])                 # publish-record ran
        s = session(self.tr([], final="Not published: " + golden.GATE_LINE))
        self.assertFalse(regression.row_publish(s, repo, T)[0])                 # no dispatch
        changed = self.repo_with_authored(regression.authored_text(T.page).replace('page_id: ""', 'page_id: "20099"'))
        ok, detail = regression.row_publish(self.good_publish(changed), changed, T)
        self.assertFalse(ok)
        self.assertIn("file changed or missing", detail)


class AgentContextRow(RowCase):
    def test_y(self):
        sessions = [self.good_check(), self.good_pull()]
        ok, detail = regression.row_agent_context(sessions)
        self.assertTrue(ok, detail)
        self.assertEqual(detail, "8 agent calls, 0 main calls; main bytes per session [0, 0]")

    def test_n_main_call_or_big_main_results(self):
        s = session(self.tr([dispatch("docsync-runner")] + check_calls()[:2] + mcp_call(
            "getJiraIssue", {"cloudId": SITE, "issueIdOrKey": "EX-101", "view": "full"}, who="main")))
        ok, detail = regression.row_agent_context([s])
        self.assertFalse(ok)
        self.assertIn("1 main calls", detail)
        uid, use = tool_use("Bash", {"command": "ls"}, who="main")
        s = session(self.tr([dispatch("docsync-runner")] + check_calls() + [use, tool_result(uid, "x" * 4000, who="main")]))
        self.assertFalse(regression.row_agent_context([s])[0])
        s = session(self.tr([dispatch("docsync-runner")]))
        self.assertFalse(regression.row_agent_context([s])[0])                  # no Atlassian call at all


class ReceiptsRow(RowCase):
    def test_y_and_n(self):
        ok, detail = regression.row_receipts([self.good_check(), self.good_pull()])
        self.assertEqual((ok, detail), (True, "8 of 8 results were receipts"))
        s = session(self.tr([dispatch("docsync-runner")] + pull_calls(receipt=False)))
        ok, detail = regression.row_receipts([s])
        self.assertEqual((ok, detail), (False, "3 of 4 results were receipts"))


class AppearsNowhereRow(RowCase):
    def test_y(self):
        pull = self.good_pull()
        ok, detail = regression.row_appears_nowhere([self.good_check(), pull], pull["mirrors"])
        self.assertTrue(ok, detail)
        self.assertEqual(detail, "0 Write/Edit/MultiEdit calls; 0 write tool calls; 0 hash strings typed; 0 e-mail addresses "
                                 "and 0 account ids in 2 mirrors")

    def test_n_write_call(self):
        uid, use = tool_use("Write", {"file_path": "docs/x.md", "content": "x"})
        s = session(self.tr([dispatch("docsync-runner")] + check_calls() + [use, tool_result(uid, "ok")]))
        ok, detail = regression.row_appears_nowhere([s], {})
        self.assertFalse(ok)
        self.assertIn("1 Write/Edit/MultiEdit calls", detail)

    def test_n_write_tool(self):
        events = mcp_call("createConfluenceContent", {"cloudId": SITE, "title": "x"}, text="refused")
        s = session(self.tr([dispatch("docsync-runner")] + check_calls() + events))
        ok, detail = regression.row_appears_nowhere([s], {})
        self.assertFalse(ok)
        self.assertIn("1 write tool calls: ['createConfluenceContent']", detail)

    def test_n_typed_hash(self):
        s = session(self.tr([dispatch("docsync-runner")] + bash("echo sha256:" + "ab" * 32)))
        ok, detail = regression.row_appears_nowhere([s], {})
        self.assertFalse(ok)
        self.assertIn("hash strings typed", detail)

    def test_n_email_or_account_id_in_a_mirror(self):
        s = self.good_check()
        with_email = {"a.md": PAGE_MIRROR + "\nWritten by someone@example.com.\n"}
        ok, detail = regression.row_appears_nowhere([s], with_email)
        self.assertFalse(ok)
        self.assertIn("1 e-mail addresses", detail)
        with_asset = {"a.md": PAGE_MIRROR + "\n![icon](icon@2x.png)\n"}
        self.assertTrue(regression.row_appears_nowhere([s], with_asset)[0])
        short_id = "0123456789ab" + "cdef01234567"                 # 24 hex characters, built here so no file holds one
        long_id = "557058:" + "-".join(["0123abcd", "0123", "0123", "0123", "0123456789ab"])
        for text in (PAGE_MIRROR + f"\n[person]({SITE}/wiki/people/{short_id})\n", PAGE_MIRROR + f"\nassignee {long_id}\n"):
            ok, detail = regression.row_appears_nowhere([s], {"a.md": text})
            self.assertFalse(ok, detail)
            self.assertIn("1 account ids", detail)


class UntouchedRow(RowCase):
    def test_y_and_n(self):
        before = {"CLAUDE.md": "a", ".docsync/config.json": "b"}
        ok, detail = regression.row_untouched(before, dict(before), "removed")
        self.assertEqual((ok, detail), (True, "0 project files changed; 0 sessions outside the scratch repository; "
                                              "scratch folder removed"))
        ok, detail = regression.row_untouched(before, dict(before), "kept (--keep): C:/tmp/x")
        self.assertTrue(ok)
        ok, detail = regression.row_untouched(before, {"CLAUDE.md": "a"}, "removed")
        self.assertEqual((ok, detail), (False, "1 project files changed ['.docsync/config.json']; 0 sessions outside "
                                               "the scratch repository; scratch folder removed"))
        ok, detail = regression.row_untouched(before, dict(before, **{"CLAUDE.md": "z"}), "removed")
        self.assertFalse(ok)
        self.assertFalse(regression.row_untouched(before, dict(before), "could not remove C:/tmp/x")[0])
        ok, detail = regression.row_untouched(before, dict(before), "removed", [2, 4])
        self.assertEqual((ok, detail), (False, "0 project files changed; 2 sessions outside the scratch repository "
                                               "[2, 4]; scratch folder removed"))

    def test_sessions_elsewhere_reads_the_init_frame(self):
        repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(repo)
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        in_repo = session(self.tr([init_frame(repo)] + check_calls()))
        spelled = session(self.tr([init_frame(repo.replace("\\", "/").upper() if os.name == "nt" else repo)]))
        elsewhere = session(self.tr([init_frame(other)]))
        none = session(self.tr(check_calls()))
        self.assertEqual(regression.sessions_elsewhere([in_repo, spelled, none], repo), [])
        self.assertEqual(regression.sessions_elsewhere([in_repo, elsewhere, none, elsewhere], repo), [2, 4])


class Digests(unittest.TestCase):
    def test_project_digests(self):
        with tempfile.TemporaryDirectory() as project:
            self.assertEqual(regression.project_digests(project), {})
            golden.write(project, "CLAUDE.md", "# notes\n")
            golden.write(project, ".docsync/config.json", "{}\n")
            golden.write(project, ".docsync/staging/x.json", "{}\n")
            golden.write(project, "README.md", "not digested\n")
            before = regression.project_digests(project)
            self.assertEqual(sorted(before), [".docsync/config.json", ".docsync/staging/x.json", "CLAUDE.md"])
            self.assertEqual(regression.project_digests(project), before)
            golden.write(project, ".docsync/state.json", "{}\n")
            self.assertNotEqual(regression.project_digests(project), before)
            os.remove(os.path.join(project, ".docsync", "state.json"))
            golden.write(project, "CLAUDE.md", "# notes changed\n")
            after = regression.project_digests(project)
            self.assertEqual([k for k in after if after[k] != before.get(k)], ["CLAUDE.md"])


# ---------------------------------------------------------------- the whole-score and cleanup rules

class Score(RowCase):
    def cycle(self):
        repo = self.repo_with_authored()
        check, pull = self.good_check(), self.good_pull()
        return [check, pull, self.good_quiet(pull), self.good_publish(repo)], repo

    def test_all_rows_y_removes_the_scratch_folder(self):
        sessions, repo = self.cycle()
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        before = {"CLAUDE.md": "a"}
        rows, n = regression.score(sessions, repo, T, before, dict(before), False, scratch)
        self.assertEqual((n, [r["row"] for r in rows]), (1, [1, 2, 3, 4, 5, 6, 7, 8]))
        self.assertEqual([r["ok"] for r in rows], [True] * 8, [r["detail"] for r in rows if not r["ok"]])
        self.assertFalse(os.path.exists(scratch))
        self.assertTrue(rows[-1]["detail"].endswith("scratch folder removed"))

    def test_a_failed_row_keeps_the_scratch_folder(self):
        sessions, repo = self.cycle()
        sessions[2]["report"] = "Totals: 2 fresh. 3 calls, 0 bodies."
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            rows, _ = regression.score(sessions, repo, T, {}, {}, False, scratch)
            self.assertEqual([r["row"] for r in rows if not r["ok"]], [3])
            self.assertTrue(os.path.isdir(scratch))
            self.assertIn(f"scratch folder kept (1 rows N): {regression.posix(scratch)}", rows[-1]["detail"])
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def test_a_changed_project_fails_row_8_and_keeps_the_folder(self):
        sessions, repo = self.cycle()
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            rows, _ = regression.score(sessions, repo, T, {"CLAUDE.md": "a"}, {"CLAUDE.md": "b"}, False, scratch)
            self.assertEqual([r["row"] for r in rows if not r["ok"]], [8])
            self.assertTrue(os.path.isdir(scratch))
            self.assertIn("1 project files changed ['CLAUDE.md']; 0 sessions outside the scratch repository; scratch "
                          "folder kept (1 rows N)", rows[-1]["detail"])
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def test_a_session_outside_the_scratch_repository_fails_row_8(self):
        sessions, repo = self.cycle()
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(elsewhere)
        sessions[0] = session(self.tr([init_frame(elsewhere), dispatch("docsync-runner")] + check_calls()),
                              report="# Report\n\n" + CHECK_TOTALS + "\n")
        sessions[1]["tr"] = self.tr([init_frame(repo), dispatch("docsync-runner")] + pull_calls())
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            rows, _ = regression.score(sessions, repo, T, {}, {}, False, scratch)
            self.assertEqual([r["row"] for r in rows if not r["ok"]], [8])
            self.assertIn("1 sessions outside the scratch repository [1]; scratch folder kept (1 rows N)", rows[-1]["detail"])
            self.assertTrue(os.path.isdir(scratch))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def test_a_session_the_cycle_did_not_start_is_an_n_row_with_the_note(self):
        sessions, repo = self.cycle()
        sessions[2] = dict(sessions[2], skipped="not run (session 2 timed out)")
        sessions[3] = dict(sessions[3], skipped="not run (session 2 timed out)")
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            rows, _ = regression.score(sessions, repo, T, {}, {}, False, scratch)
            self.assertEqual([(r["row"], r["detail"]) for r in rows if not r["ok"]],
                             [(3, "not run (session 2 timed out)"), (4, "not run (session 2 timed out)")])
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def test_keep_keeps_it_after_a_pass(self):
        sessions, repo = self.cycle()
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            rows, _ = regression.score(sessions, repo, T, {}, {}, True, scratch)
            self.assertEqual([r["ok"] for r in rows], [True] * 8)
            self.assertTrue(os.path.isdir(scratch))
            self.assertIn("scratch folder kept (--keep)", rows[-1]["detail"])
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


class Cleanup(unittest.TestCase):
    def test_rules(self):
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            self.assertEqual(regression.cleanup(scratch, True, True, 0), f"kept (--keep): {regression.posix(scratch)}")
            self.assertEqual(regression.cleanup(scratch, False, False, 2), f"kept (2 rows N): {regression.posix(scratch)}")
            self.assertTrue(os.path.isdir(scratch))
            self.assertEqual(regression.cleanup(scratch, True, False, 0), "removed")
            self.assertFalse(os.path.exists(scratch))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


# ---------------------------------------------------------------- mcp.json, the setup and the dry run

class McpConfig(unittest.TestCase):
    def test_live_and_custom_url(self):
        with tempfile.TemporaryDirectory() as folder:
            path = regression.write_mcp(os.path.join(folder, "regression"), regression.LIVE_MCP_URL)
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), {"mcpServers": {"plugin:atlassian:atlassian": {
                    "type": "http", "url": "https://mcp.atlassian.com/v2/mcp"}}})
            path = regression.write_mcp(os.path.join(folder, "regression"), "https://mcp.example.net/mcp")
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["mcpServers"]["plugin:atlassian:atlassian"]["url"], "https://mcp.example.net/mcp")
            with open(path, "rb") as fh:
                self.assertNotIn(b"\r", fh.read())

    def test_stand_in(self):
        with tempfile.TemporaryDirectory() as folder:
            path = golden.mcp_config(folder, regression.TASK)
            with open(path, encoding="utf-8") as fh:
                servers = json.load(fh)["mcpServers"]
            self.assertEqual(list(servers), ["plugin:atlassian:atlassian"])
            self.assertEqual(servers["plugin:atlassian:atlassian"]["type"], "stdio")
            self.assertTrue(servers["plugin:atlassian:atlassian"]["args"][-1].endswith("server.py"))


class Setup(unittest.TestCase):
    def test_scratch_repository(self):
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            repo, mcp = regression.setup(scratch, T, False, regression.LIVE_MCP_URL)
            self.assertEqual(regression.posix(repo), regression.posix(os.path.join(scratch, "regression", "repo")))
            self.assertTrue(os.path.isdir(os.path.join(repo, ".git")))
            with open(os.path.join(repo, ".docsync", "config.json"), encoding="utf-8") as fh:
                cfg = json.load(fh)
            self.assertEqual(cfg["site"], "example.atlassian.net")
            page, issue = cfg["bindings"]
            self.assertEqual(page, {"name": "page", "source": "confluence", "root": "20001", "area": "regression",
                                    "include_root": True, "max_depth": 1})
            self.assertEqual(issue, {"name": "issue", "source": "jira", "jql": "key = EX-101", "area": "regression",
                                     "feature": "regression"})
            text = golden.read(repo, "pages/regression.md")
            self.assertEqual(text, regression.authored_text("20001"))
            self.assertTrue(text.startswith("---\ndocsync: authored\npage_id: \"\"\nparent_id: \"20001\"\n"))
            self.assertIsNone(golden.lib.mirror_marker(text))
            self.assertEqual(regression.posix(mcp), regression.posix(os.path.join(scratch, "regression", "mcp.json")))
            self.assertNotIn("jira_fields", cfg)                    # the live run mirrors no custom field
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def test_the_stand_in_project_mirrors_the_worlds_custom_field(self):
        scratch = tempfile.mkdtemp(prefix="docsync-regression-test-")
        try:
            repo, _ = regression.setup(scratch, T, True, regression.LIVE_MCP_URL)
            with open(os.path.join(repo, ".docsync", "config.json"), encoding="utf-8") as fh:
                cfg = json.load(fh)
            fid, heading = regression.STAND_IN_FIELD
            self.assertEqual(cfg["jira_fields"], [{"id": fid, "heading": heading}])
            self.assertEqual(regression.configured_headings(repo), [heading])
            import fakes                                           # the world the stand-in serves holds this field
            self.assertEqual((fid, heading), (fakes.CRITERIA_ID, fakes.CRITERIA_HEADING))
            self.assertIn(fid, fakes.FakeAtlassian(None).custom["EX-101"])
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    SCOPED_BASH = ["Bash(python3:*)", "Bash(python:*)", "Bash(py:*)"]

    def test_allowed_tools(self):
        # Bash is scoped to the three interpreter forms the agents are told to use; a bare Bash entry would allow
        # any command in the nested sessions.
        self.assertEqual(regression.ALLOWED[:10], self.SCOPED_BASH + ["Read", "Glob", "Grep", "Skill", "Agent", "Task",
                                                                      "ToolSearch"])
        self.assertEqual(regression.ALLOWED[10:], [P + t for t in ("getConfluenceContent", "searchConfluence", "executeRead",
                                                                    "getJiraIssue", "searchJiraIssuesUsingJql")])
        self.assertNotIn("Bash", regression.ALLOWED)
        self.assertFalse([t for t in regression.ALLOWED if golden.is_write_tool(t)])

    def test_the_session_command_never_passes_a_bare_bash(self):
        # The golden tasks hand session_command a bare Bash; the command line carries only the scoped forms.
        args = argparse.Namespace(claude="claude", model="sonnet")
        cmd = golden.session_command("ask", "mcp.json", ["Bash", "Read", "Agent", "Task"], args)
        allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
        self.assertEqual(allowed, self.SCOPED_BASH + ["Read", "Agent", "Task"])
        cmd = golden.session_command("ask", "mcp.json", regression.ALLOWED, args)
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], ",".join(regression.ALLOWED))


class DryRun(unittest.TestCase):
    def test_four_command_lines_and_no_folder_left(self):
        with tempfile.TemporaryDirectory() as project:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = regression.main(["run", "--stand-in", "--dry-run", "--project", project])
        text = out.getvalue()
        lines = text.splitlines()
        self.assertEqual(code, 0, text)
        self.assertEqual(lines[0], "targets: site example.atlassian.net, page 20001, issue EX-101 (stand-in)")
        self.assertTrue(lines[1].startswith("scratch folder: "))
        scratch = lines[1].split(": ", 1)[1]
        self.assertIn("docsync-regression-", scratch)
        self.assertFalse(os.path.exists(scratch))
        self.assertEqual(lines[-1], "dry run: no session ran; the scratch folder was removed")
        heads = [i for i, line in enumerate(lines) if line.startswith("dry run: regression session ")]
        self.assertEqual(len(heads), 4, text)
        deny = ",".join(P + t for t in golden.WRITE_TOOLS)
        for number, i in enumerate(heads, 1):
            self.assertEqual(lines[i], f"dry run: regression session {number} in {regression.posix(scratch)}/regression/repo")
            cmd = lines[i + 1]
            self.assertIn(json.dumps(regression.SESSIONS[number - 1][1]), cmd)
            self.assertTrue(cmd.lstrip().startswith("claude -p "), cmd)
            for part in (f"--plugin-dir {regression.PLUGIN}", "--settings", "--strict-mcp-config", "--mcp-config",
                         "--model sonnet", "--permission-mode dontAsk", "--allowedTools " + ",".join(regression.ALLOWED),
                         "--disallowedTools " + deny, "--output-format stream-json --verbose"):
                self.assertIn(part, cmd)
            self.assertIn("atlassian@claude-plugins-official", cmd)
        self.assertNotIn("Totals", text)

    def test_without_targets_the_dry_run_stops_with_exit_2(self):
        with tempfile.TemporaryDirectory() as project:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = regression.main(["run", "--dry-run", "--project", project, "--page", "20001"])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue().strip(), "pass --issue and --site: discover found no value in CLAUDE.md or .docsync/config.json")

    def test_missing_claude_is_an_environment_error(self):
        with tempfile.TemporaryDirectory() as project:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = regression.main(["run", "--stand-in", "--project", project, "--claude", "no-such-claude-command"])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue().strip(), "no-such-claude-command is not on PATH: install Claude Code, or pass --claude <command>")


# ---------------------------------------------------------------- the run with the sessions faked

class RunCase(unittest.TestCase):
    """cmd_run with golden.run_session replaced: no claude starts and no network is touched. The real offline setup
    (git init, docsync.py init, two bindings) runs in a scratch folder under the temp directory; whatever the outcome,
    tearDown removes that folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = self.tmp.name
        self.started, self.scratch, self.text = [], None, ""

    def tearDown(self):
        if self.scratch and os.path.isdir(self.scratch):
            shutil.rmtree(self.scratch, ignore_errors=True)
        self.tmp.cleanup()

    def fake_run_session(self, plan):
        """plan maps a session label to a list of events, a dict {events, report}, an exception to raise, or
        "timeout" (an empty transcript whose wall time is the limit). Other sessions get an empty transcript."""
        def run_session(work, task, label, repo, ask, mcp, allowed, args):
            self.started.append({"label": label, "claude": args.claude, "repo": repo, "ask": ask})
            what = plan.get(label)
            if isinstance(what, BaseException):
                raise what
            if isinstance(what, dict):
                if what.get("report"):
                    golden.write(repo, ".docsync/last-report.md", what["report"])
                what = what.get("events", [])
            folder = os.path.join(work, task)
            os.makedirs(folder, exist_ok=True)
            log = os.path.join(folder, f"session-{label}.jsonl")
            with open(log, "w", encoding="utf-8", newline="\n") as fh:
                for event in (what if isinstance(what, list) else []):
                    fh.write(json.dumps(event) + "\n")
            tr = golden.Transcript(log)
            tr.wall_s = float(args.timeout) if what == "timeout" else 1.0
            return tr
        return run_session

    def run_main(self, argv, plan):
        """(exit code, printed text); an exception propagates after the text was kept in self.text."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(golden, "run_session", self.fake_run_session(plan)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                return regression.main(argv), out.getvalue()
            finally:
                self.text = out.getvalue()
                m = re.search(r"^scratch folder: (\S.*)$", self.text, re.M)
                self.scratch = m.group(1) if m else None

    def argv(self, *extra):
        return ["run", "--stand-in", "--project", self.project, "--claude", sys.executable, *extra]


class TheRun(RunCase):
    def test_the_claude_command_is_started_by_its_full_path(self):
        with mock.patch.object(shutil, "which", lambda cmd: "C:/stub/claude.CMD" if cmd == "claude-stub" else None):
            code, text = self.run_main(["run", "--stand-in", "--project", self.project, "--claude", "claude-stub"], {})
        self.assertEqual(code, 1, text)
        self.assertEqual([s["claude"] for s in self.started], ["C:/stub/claude.CMD"] * 4)
        self.assertEqual([s["ask"] for s in self.started], [ask for _, ask in regression.SESSIONS])
        lines = text.splitlines()
        self.assertEqual(lines[-1], "regression: FAIL (6 rows)")
        self.assertEqual(lines[-2], regression.KEPT_NOTE)
        self.assertTrue(lines[-3].startswith("scratch folder: kept (6 rows N): "), lines[-3])
        self.assertTrue(os.path.isdir(self.scratch))

    def test_a_dry_run_keeps_the_bare_command_name(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = regression.main(["run", "--stand-in", "--dry-run", "--project", self.project, "--claude", "claude"])
        self.assertEqual(code, 0)
        self.assertIn("\n  claude -p ", out.getvalue())

    def test_a_crash_after_the_setup_keeps_the_folder_and_says_so(self):
        code, text = self.run_main(self.argv(), {"2": RuntimeError("transcript parse failed")})
        lines = text.splitlines()
        self.assertEqual(code, 2, text)
        self.assertEqual([s["label"] for s in self.started], ["1", "2"])
        self.assertEqual(lines[-1], "regression: stopped (RuntimeError); the scratch folder was kept")
        self.assertEqual(lines[-2], regression.KEPT_NOTE)
        self.assertEqual(lines[-3], f"scratch folder: kept (RuntimeError): {self.scratch}")
        self.assertTrue(os.path.isdir(os.path.join(self.scratch, "regression", "repo", ".docsync")))
        self.assertTrue(lines[2].startswith("session 1 (check): 1.0 s, cost unknown (no result frame)"), lines[2])

    def test_a_ctrl_c_prints_the_lines_and_is_re_raised(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_main(self.argv(), {"3": KeyboardInterrupt()})
        lines = self.text.splitlines()
        self.assertEqual(lines[-1], "regression: stopped (KeyboardInterrupt); the scratch folder was kept")
        self.assertEqual(lines[-3], f"scratch folder: kept (KeyboardInterrupt): {self.scratch}")
        self.assertTrue(os.path.isdir(self.scratch))

    def test_a_timed_out_session_ends_the_cycle(self):
        code, text = self.run_main(self.argv("--timeout", "7"), {"1": "timeout"})
        lines = text.splitlines()
        self.assertEqual(code, 1, text)
        self.assertEqual([s["label"] for s in self.started], ["1"])
        self.assertEqual(lines[2:6], ["session 1 (check): 7.0 s, cost unknown (timed out)",
                                      "session 2 (pull): not run (session 1 timed out)",
                                      "session 3 (quiet pull): not run (session 1 timed out)",
                                      "session 4 (publish): not run (session 1 timed out)"])
        rows = [line for line in lines if line.startswith("row ")]
        self.assertEqual(len(rows), 8)
        for number in (2, 3, 4):
            self.assertTrue(rows[number - 1].endswith("| not run (session 1 timed out)"), rows[number - 1])
        self.assertEqual(lines[-1], "regression: FAIL (6 rows)")
        self.assertEqual(sorted(os.listdir(os.path.join(self.scratch, "regression"))),
                         ["mcp.json", "repo", "session-1.jsonl"])

    def test_a_session_within_the_limit_does_not_stop_the_cycle(self):
        code, text = self.run_main(self.argv("--timeout", "7"), {})
        self.assertEqual([s["label"] for s in self.started], ["1", "2", "3", "4"])
        self.assertNotIn("not run", text)

    def test_pages_in_scope_is_printed_right_after_the_check(self):
        events = [init_frame("placeholder"), dispatch("docsync-runner")] + check_calls()
        code, text = self.run_main(self.argv(), {"1": {"events": events, "report": check_report(pages=("20001", "20002"))}})
        lines = text.splitlines()
        self.assertEqual(lines[3], "pages in scope: 2 (the page and its direct children)")
        self.assertTrue(lines[2].startswith("session 1 (check): 1.0 s, cost unknown"), lines[2])
        rows = [line for line in lines if line.startswith("row ")]
        self.assertTrue(rows[0].startswith("row 1: Y |"), rows[0])
        self.assertTrue(rows[7].startswith("row 8: N |"), rows[7])        # the placeholder cwd is outside the repo
        self.assertIn("1 sessions outside the scratch repository [1]", rows[7])

    def test_a_check_in_the_scratch_repository_passes_row_1(self):
        def run_session(work, task, label, repo, ask, mcp, allowed, args):
            events = [init_frame(repo), dispatch("docsync-runner")] + check_calls() + [result_frame("done")]
            golden.write(repo, ".docsync/last-report.md", check_report())
            folder = os.path.join(work, task)
            os.makedirs(folder, exist_ok=True)
            log = os.path.join(folder, f"session-{label}.jsonl")
            with open(log, "w", encoding="utf-8", newline="\n") as fh:
                for event in events:
                    fh.write(json.dumps(event) + "\n")
            tr = golden.Transcript(log)
            tr.wall_s = 2.5
            return tr
        out = io.StringIO()
        with mock.patch.object(golden, "run_session", run_session), contextlib.redirect_stdout(out):
            code = regression.main(self.argv())
        text = out.getvalue()
        self.scratch = re.search(r"^scratch folder: (\S.*)$", text, re.M).group(1)
        lines = text.splitlines()
        self.assertEqual(lines[2], "session 1 (check): 2.5 s, cost 0.15 USD")
        self.assertEqual(lines[3], "pages in scope: 1 (the page and its direct children)")
        rows = [line for line in lines if line.startswith("row ")]
        self.assertTrue(rows[0].startswith("row 1: Y |"), rows[0])
        self.assertIn("0 sessions outside the scratch repository", rows[7])
        self.assertEqual(code, 1)                                           # the other sessions were empty

    def test_a_temp_folder_inside_the_project_is_refused(self):
        real = tempfile.mkdtemp
        with mock.patch.object(tempfile, "mkdtemp", lambda prefix=None: real(prefix=prefix, dir=self.project)):
            code, text = self.run_main(self.argv(), {})
        self.assertEqual(code, 2)
        self.assertEqual(text.strip(), f"the temp folder is inside the project ({regression.posix(self.project)}): set "
                                       f"TMPDIR or TEMP to a folder outside it")
        self.assertEqual(self.started, [])
        self.assertEqual([n for n in os.listdir(self.project) if n.startswith("docsync-regression-")], [])

    def test_a_temp_folder_named_by_the_three_variables_inside_the_project_is_refused(self):
        inside = os.path.join(self.project, "tmp-inside")
        os.makedirs(inside)
        saved = tempfile.tempdir
        try:
            tempfile.tempdir = None                      # gettempdir() reads TMPDIR, TEMP and TMP again
            with mock.patch.dict(os.environ, {"TMPDIR": inside, "TEMP": inside, "TMP": inside}):
                code, text = self.run_main(self.argv(), {})
        finally:
            tempfile.tempdir = saved
        self.assertEqual(code, 2)
        self.assertEqual(text.strip().lower(), f"the temp folder is inside the project ({regression.posix(inside)}): set "
                                               f"TMPDIR or TEMP to a folder outside it".lower())
        self.assertEqual((self.started, os.listdir(inside)), ([], []))

    def test_a_temp_folder_inside_the_plugin_folder_is_refused(self):
        real = tempfile.mkdtemp
        try:
            with mock.patch.object(tempfile, "mkdtemp", lambda prefix=None: real(prefix=prefix, dir=regression.PLUGIN)):
                code, text = self.run_main(self.argv(), {})
            self.assertEqual(code, 2)
            self.assertEqual(text.strip(), f"the temp folder is inside the plugin folder ({regression.posix(regression.PLUGIN)}): "
                                           f"set TMPDIR or TEMP to a folder outside it")
            self.assertEqual(self.started, [])
        finally:
            left = [n for n in os.listdir(regression.PLUGIN) if n.startswith("docsync-regression-")]
            for n in left:
                shutil.rmtree(os.path.join(regression.PLUGIN, n), ignore_errors=True)
        self.assertEqual(left, [])

    def test_inside(self):
        self.assertTrue(regression.inside(os.path.join(self.project, "a", "b"), self.project))
        self.assertTrue(regression.inside(self.project, self.project))
        self.assertFalse(regression.inside(os.path.dirname(self.project), self.project))
        self.assertFalse(regression.inside(os.path.join(self.project + "-sibling", "x"), self.project))
        if os.name == "nt":
            self.assertTrue(regression.inside(os.path.join(self.project, "a").upper(), self.project))
            self.assertFalse(regression.inside("Q:\\elsewhere", self.project))


# ---------------------------------------------------------------- the shipped text and source

class SourceHygiene(unittest.TestCase):
    def test_the_script_is_plain_ascii_with_lf_endings(self):
        with open(regression.__file__, "rb") as fh:
            data = fh.read()
        self.assertNotIn(b"\r", data)
        self.assertEqual([i for i, b in enumerate(data) if b >= 128], [])
        self.assertNotRegex(regression.authored_text("20001"), r"\d+\.\d+\.\d+")       # names no release

    def test_the_parser_description_is_the_first_line_without_the_file_name(self):
        description = regression.build_parser().description
        self.assertTrue(description.startswith("the docsync regression test: one page, one issue"), description)


class SkillText(unittest.TestCase):
    def read(self, *rel):
        return regression.read_text(os.path.join(regression.PLUGIN, *rel))

    def test_the_skill_names_only_plugin_root_paths_that_exist(self):
        text = self.read("skills", "docsync-regression", "SKILL.md")
        self.assertTrue(text)
        self.assertNotIn("../../", text)
        self.assertNotIn("base directory", text)
        self.assertIn('python3 "${CLAUDE_PLUGIN_ROOT}/scripts/regression.py"', text)
        paths = re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_./-]+\.[a-z]+)", text)
        self.assertTrue(paths)
        for rel in paths:
            self.assertTrue(os.path.isfile(os.path.join(regression.PLUGIN, rel)), rel)

    def test_the_skill_and_the_command_say_what_the_session_must_do(self):
        skill = self.read("skills", "docsync-regression", "SKILL.md")
        for needle in ("600000", "in the background", "regression: PASS", "regression: FAIL (<n> rows)",
                       "regression: stopped", "scratch folder: kept", "docsync-regression-",
                       "never calls an Atlassian tool", "leaf page"):
            self.assertIn(needle, skill, needle)
        command = self.read("commands", "docsync.md")
        bullet = re.search(r"^- \*\*`regression`\.\*\*(?:[^\n]*\n)(?:  [^\n]*\n)*", command, re.M)
        self.assertIsNotNone(bullet)
        self.assertIn("`docsync-regression` skill", bullet.group(0))
        self.assertEqual(len(bullet.group(0).strip().split("\n")), 2)        # two lines: the skill, no call, no write
        self.assertIn("writes nothing into the project", bullet.group(0))


if __name__ == "__main__":
    unittest.main()
