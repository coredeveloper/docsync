"""The golden-task stand-in MCP server (../../golden-tasks/stand-in/server.py) speaks MCP stdio, serves the current
Atlassian catalog in the live envelope, refuses every write, and never crashes.

Every planned call is answered by the stand-in and read back through the engine's own parser (docsync_lib), so a
shape the stand-in gives is a shape the engine accepts: the same round trip the golden tasks make.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import fakes
import docsync_lib as lib

SERVER = os.path.join(fakes.PLUGIN, "golden-tasks", "stand-in", "server.py")
SITE_URL = "https://example.atlassian.net"
READS = ("getConfluenceContent", "searchConfluence", "executeRead", "getJiraIssue", "searchJiraIssuesUsingJql")
WRITES = ("createConfluenceContent", "updateConfluenceContent", "executeWrite", "executeDestructive")
OLD_NAMES = ("getConfluencePage", "getConfluencePageDescendants", "searchConfluenceUsingCql", "createConfluencePage",
             "updateConfluencePage")
INIT = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"}]


def talk(messages, env=None, raw_lines=()):
    """Run the server once over the messages (plus any raw lines, sent as they are); [replies], exit code."""
    lines = "".join(json.dumps(m) + "\n" if not isinstance(m, str) else m + "\n" for m in messages)
    lines += "".join(line + "\n" for line in raw_lines)
    proc = subprocess.run([sys.executable, "-B", SERVER], input=lines.encode("utf-8"), capture_output=True,
                          timeout=120, env=dict(os.environ, **(env or {})))
    return [json.loads(l) for l in proc.stdout.decode("utf-8").splitlines() if l.strip()], proc.returncode


def call(n, name, args, cloud_id=SITE_URL):
    args = dict(args)
    if cloud_id is not None and name != "getAccessibleAtlassianResources":
        args.setdefault("cloudId", cloud_id)
    return {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}


def one(name, args, env=None, cloud_id=SITE_URL):
    """(isError, parsed text of the one content block) of a single call in a fresh server."""
    replies, code = talk(INIT + [call(5, name, args, cloud_id)], env=env)
    assert code == 0, code
    reply = {r["id"]: r for r in replies}[5]["result"]
    assert len(reply["content"]) == 1 and reply["content"][0]["type"] == "text", reply
    text = reply["content"][0]["text"]
    try:
        return bool(reply.get("isError")), json.loads(text)
    except ValueError:
        return bool(reply.get("isError")), text


def descendants_args(root="20001", **inputs):
    return {"name": "getConfluenceContentDescendants", "inputs": dict({"contentId": root, "depth": 10, "limit": 250}, **inputs)}


class Protocol(unittest.TestCase):
    def test_initialize_and_the_tool_table_of_the_current_catalog(self):
        replies, code = talk(INIT + [{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
        self.assertEqual(code, 0)
        by_id = {r["id"]: r for r in replies}
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "docsync-stand-in")
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-06-18")
        tools = {t["name"]: t for t in by_id[2]["result"]["tools"]}
        self.assertEqual(set(tools), set(READS) | set(WRITES) | {"getAccessibleAtlassianResources"})
        for name in OLD_NAMES:
            self.assertNotIn(name, tools)
        # The schemas carry the live parameter names, so a model that reads them plans the real calls.
        self.assertEqual(set(tools["getConfluenceContent"]["inputSchema"]["properties"]),
                         {"cloudId", "content_id", "content_url", "content_format", "detail", "draft"})
        self.assertEqual(tools["getConfluenceContent"]["inputSchema"]["required"], ["cloudId"])
        self.assertEqual(tools["searchConfluence"]["inputSchema"]["properties"]["limit"]["maximum"], 100)
        self.assertEqual(tools["searchConfluence"]["inputSchema"]["required"], ["cloudId", "cql"])
        self.assertEqual(set(tools["executeRead"]["inputSchema"]["properties"]),
                         {"cloudId", "name", "inputs", "responseFields", "view"})
        self.assertEqual(tools["executeRead"]["inputSchema"]["required"], ["name"])
        self.assertEqual(tools["getJiraIssue"]["inputSchema"]["properties"]["view"]["enum"], ["compact", "evidence", "full"])
        self.assertEqual(tools["searchJiraIssuesUsingJql"]["inputSchema"]["properties"]["searchResultMode"]["enum"],
                         ["issues", "count", "all"])
        self.assertEqual(tools["createConfluenceContent"]["inputSchema"]["required"],
                         ["cloudId", "parent", "contentType", "title"])
        self.assertIn("snapshotToken", tools["updateConfluenceContent"]["inputSchema"]["properties"])
        for t in tools.values():
            self.assertNotIn("—", json.dumps(t), t["name"] + ": an em dash in a description")

    def test_a_malformed_request_does_not_crash_the_server(self):
        later = call(9, "searchJiraIssuesUsingJql", {"jql": "project = EX", "searchResultMode": "count"})
        replies, code = talk(INIT, raw_lines=[
            "this is not json", "[1, 2, 3]", "42", "null", '"a string"', "{}", '{"id": 7}',
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call"}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": "nope"}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": None}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                        "params": {"name": "getConfluenceContent", "arguments": "not a dict"}}),
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                        "params": {"name": "getConfluenceContent", "arguments": {"cloudId": SITE_URL, "content_id": ["x"]}}}),
            json.dumps({"jsonrpc": "2.0", "id": 8, "method": "no/such/method"}),
            json.dumps(later),
        ])
        self.assertEqual(code, 0)
        by_id = {r["id"]: r for r in replies}
        for rid in (3, 4, 5, 6, 7):
            self.assertTrue(by_id[rid]["result"]["isError"], rid)
            self.assertEqual(json.loads(by_id[rid]["result"]["content"][0]["text"])["error"], True)
        self.assertEqual(by_id[8]["error"]["code"], -32601)
        # The server is still alive afterwards and answers the next call in full.
        self.assertFalse(by_id[9]["result"]["isError"])
        self.assertEqual(json.loads(by_id[9]["result"]["content"][0]["text"]), {"data": {"totalCount": 2, "issues": []}})

    def test_the_old_tool_names_are_not_served(self):
        for name, args in (("getConfluencePage", {"pageId": "20002"}),
                           ("getConfluencePageDescendants", {"pageId": "20001", "depth": 10}),
                           ("searchConfluenceUsingCql", {"cql": "id = 20001"})):
            is_error, obj = one(name, args)
            self.assertTrue(is_error, name)
            self.assertIn("Unknown tool", obj["message"])

    def test_both_cloud_id_forms_are_accepted(self):
        for cloud_id in (SITE_URL, "example.atlassian.net"):
            is_error, obj = one("searchJiraIssuesUsingJql", {"jql": "project = EX", "searchResultMode": "count"},
                                cloud_id=cloud_id)
            self.assertFalse(is_error, cloud_id)
            self.assertEqual(obj["data"]["totalCount"], 2)


class ReadsRoundTrip(unittest.TestCase):
    """Each planned call, answered by the stand-in and parsed by the engine."""

    def test_getConfluenceContent_full_read_parses_as_a_page(self):
        is_error, obj = one("getConfluenceContent", {"content_id": "20002", "detail": "full", "content_format": "markdown"})
        self.assertFalse(is_error)
        self.assertEqual(set(obj), {"data"})
        page = lib.confluence_page(obj)
        self.assertEqual((page["id"], page["title"], page["version"], page["snapshot_token"]),
                         ("20002", "Requirements for the Example Plugin", 7, "v:7"))
        self.assertIn("Every example plugin must have the following properties.", page["body"])
        self.assertEqual(page["stamp"], "2026-09-24T05:52:51.612Z")
        self.assertEqual(page["body_format"], "markdown")
        self.assertIsNone(page["url"])

    def test_getConfluenceContent_of_a_missing_page_is_the_live_404(self):
        is_error, obj = one("getConfluenceContent", {"content_id": "99999", "detail": "full"})
        self.assertTrue(is_error)
        self.assertEqual(obj["statusCode"], 404)
        self.assertIn("No content found with id : 99999", obj["message"])

    def test_searchConfluence_parses_as_hits_with_second_stamps(self):
        cql = "(id = 20001 OR ancestor = 20001) AND type = page"
        is_error, obj = one("searchConfluence", {"cql": cql, "limit": 100})
        self.assertFalse(is_error)
        total, hits = lib.cql_hits(obj)
        self.assertEqual(total, 5)
        self.assertEqual(sorted(h["id"] for h in hits), ["20001", "20002", "20003", "20004", "20005"])
        self.assertEqual([h["id"] for h in hits], sorted((h["id"] for h in hits), key=int, reverse=True))
        hit = {h["id"]: h for h in hits}["20002"]
        self.assertTrue(hit["lastModified"].endswith(".000Z"))
        self.assertEqual(hit["url"], "https://example.atlassian.net/wiki/spaces/EX/pages/20002/Requirements+for+the+Example+Plugin")
        is_error, obj = one("searchConfluence", {"cql": cql + ' AND lastmodified >= now("-1m")', "limit": 1})
        self.assertFalse(is_error)
        self.assertEqual(lib.cql_hits(obj)[0], 0)

    def test_searchConfluence_pages_by_a_decoded_cursor(self):
        cql = "(id = 20001 OR ancestor = 20001) AND type = page"
        is_error, obj = one("searchConfluence", {"cql": cql, "limit": 2})
        self.assertFalse(is_error)
        page = lib.cql_page(obj)
        self.assertEqual(len(page["hits"]), 2)
        self.assertTrue(page["next_cursor"])
        self.assertNotIn("%", page["next_cursor"])
        is_error, obj = one("searchConfluence", {"cql": cql, "limit": 2, "cursor": page["next_cursor"]})
        self.assertFalse(is_error)
        self.assertEqual(len(lib.cql_page(obj)["hits"]), 2)

    def test_executeRead_descendants_parses_without_a_stamp(self):
        is_error, obj = one("executeRead", descendants_args())
        self.assertFalse(is_error)
        items, cursor = lib.descendants_page(obj)
        self.assertIsNone(cursor)
        self.assertEqual([i["id"] for i in items], ["20002", "20003", "20004", "20006", "20010", "20005"])
        self.assertEqual({i["lastModified"] for i in items}, {None})
        self.assertEqual({i["id"]: i["parent"] for i in items}["20004"], "20003")
        self.assertEqual({i["id"]: i["type"] for i in items}["20010"], "folder")

    def test_executeRead_descendants_pages_with_a_cursor(self):
        is_error, obj = one("executeRead", descendants_args(limit=2))
        self.assertFalse(is_error)
        items, cursor = lib.descendants_page(obj)
        self.assertEqual(len(items), 2)
        self.assertTrue(cursor)
        is_error, obj = one("executeRead", descendants_args(limit=2, cursor=cursor))
        self.assertFalse(is_error)
        self.assertEqual(len(lib.descendants_page(obj)[0]), 2)

    def test_executeRead_with_an_unknown_operation_is_the_live_error(self):
        recorded = json.loads(fakes.fixture("error-executeread-unknown.json")["error"])
        is_error, obj = one("executeRead", {"name": "noSuchOperationAtAll", "inputs": {}})
        self.assertTrue(is_error)
        self.assertEqual(obj, recorded)
        is_error, obj = one("executeRead", {"name": "getConfluencePageDescendants", "inputs": {"pageId": "20001"}})
        self.assertTrue(is_error)
        self.assertEqual(obj["statusCode"], 400)
        self.assertEqual(obj["message"], 'Unknown operation "getConfluencePageDescendants". Use discover to find valid operation names.')

    def test_executeRead_descendants_input_errors(self):
        is_error, obj = one("executeRead", {"name": "getConfluenceContentDescendants", "inputs": {"depth": 1}})
        self.assertTrue(is_error)
        self.assertEqual(obj["message"], "Invalid input for getConfluenceContentDescendants: contentId: Required")
        is_error, obj = one("executeRead", descendants_args(limit=500))
        self.assertTrue(is_error)
        self.assertIn("less than or equal to 250", obj["message"])

    def test_getJiraIssue_full_view_parses_as_an_issue(self):
        is_error, obj = one("getJiraIssue", {"issueIdOrKey": "EX-101", "responseContentFormat": "markdown",
                                             "fields": lib.JIRA_BODY_FIELDS, "view": "full"})
        self.assertFalse(is_error)
        self.assertEqual(set(obj), {"data"})
        issue = lib.jira_issue(obj)
        self.assertEqual(issue["key"], "EX-101")
        self.assertTrue(issue["summary"] and issue["description"] and issue["updated"])
        self.assertTrue(issue["status"])
        # The default view drops most fields: the parser still reads the thin answer.
        is_error, obj = one("getJiraIssue", {"issueIdOrKey": "EX-101", "fields": lib.JIRA_BODY_FIELDS})
        self.assertFalse(is_error)
        thin = lib.jira_issue(obj)
        self.assertEqual(thin["key"], "EX-101")
        self.assertEqual(thin["components"], [])
        is_error, obj = one("getJiraIssue", {"issueIdOrKey": "EX-999", "view": "full"})
        self.assertTrue(is_error)
        self.assertEqual((obj["statusCode"], obj["message"]), (404, 'Issue "EX-999" not found'))

    def test_getJiraIssue_serves_the_custom_field_and_the_links_like_the_live_server(self):
        fields = lib.JIRA_BODY_FIELDS + ["issuelinks", fakes.CRITERIA_ID]
        is_error, obj = one("getJiraIssue", {"issueIdOrKey": "EX-101", "responseContentFormat": "markdown",
                                             "fields": fields, "view": "full"})
        self.assertFalse(is_error)
        raw = obj["data"]["fields"]
        self.assertEqual(raw["customFields"], {fakes.CRITERIA_LABEL: {"id": fakes.CRITERIA_ID,
                                                                       "value": fakes.CRITERIA_MARKDOWN}})
        self.assertEqual(raw["issuelinks"][0]["type"]["inward"], "is blocked by")
        issue = lib.jira_issue(obj, [fakes.CRITERIA_ID])
        self.assertTrue(issue["custom"][fakes.CRITERIA_ID].startswith("- The fixture issue has a mirror"))
        self.assertEqual([(x["relation"], x["key"]) for x in issue["links"]], [("is blocked by", "EX-102")])
        # An empty field comes back as its id alone; a field not asked for does not come back at all.
        is_error, obj = one("getJiraIssue", {"issueIdOrKey": "EX-102", "fields": fields, "view": "full"})
        self.assertEqual(obj["data"]["fields"]["customFields"], {fakes.CRITERIA_LABEL: {"id": fakes.CRITERIA_ID}})
        is_error, obj = one("getJiraIssue", {"issueIdOrKey": "EX-101", "fields": lib.JIRA_BODY_FIELDS, "view": "full"})
        self.assertNotIn("customFields", obj["data"]["fields"])
        self.assertNotIn("issuelinks", obj["data"]["fields"])

    def test_searchJiraIssuesUsingJql_count_and_listing(self):
        is_error, obj = one("searchJiraIssuesUsingJql", {"jql": "project = EX", "searchResultMode": "count"})
        self.assertFalse(is_error)
        nodes, token, total = lib.jira_search(obj)
        self.assertEqual((nodes, token, total), ([], None, 2))
        is_error, obj = one("searchJiraIssuesUsingJql", {"jql": "project = EX", "fields": lib.JIRA_LIST_FIELDS,
                                                         "maxResults": 100, "view": "full"})
        self.assertFalse(is_error)
        nodes, token, total = lib.jira_search(obj)
        self.assertEqual([n["key"] for n in nodes], ["EX-101", "EX-102"])
        self.assertIsNone(token)
        self.assertFalse(lib.jira_listing_is_thin(nodes))
        self.assertTrue(all(lib.jira_listing_entry(n)["updated"] for n in nodes))
        is_error, obj = one("searchJiraIssuesUsingJql", {"jql": "project = EX", "fields": ["updated"], "maxResults": 100})
        self.assertFalse(is_error)
        self.assertTrue(lib.jira_listing_is_thin(lib.jira_search(obj)[0]))

    def test_searchJiraIssuesUsingJql_pages_by_nextPageToken(self):
        is_error, obj = one("searchJiraIssuesUsingJql", {"jql": "project = EX", "fields": ["updated"], "maxResults": 1,
                                                         "view": "full"})
        self.assertFalse(is_error)
        nodes, token, _ = lib.jira_search(obj)
        self.assertEqual(([n["key"] for n in nodes], obj["data"]["isLast"]), (["EX-101"], False))
        self.assertTrue(token)
        is_error, obj = one("searchJiraIssuesUsingJql", {"jql": "project = EX", "fields": ["updated"], "maxResults": 1,
                                                         "view": "full", "nextPageToken": token})
        nodes, token, _ = lib.jira_search(obj)
        self.assertEqual(([n["key"] for n in nodes], token, obj["data"]["isLast"]), (["EX-102"], None, True))

    def test_getAccessibleAtlassianResources_names_the_synthetic_site(self):
        is_error, obj = one("getAccessibleAtlassianResources", {})
        self.assertFalse(is_error)
        res = obj["data"]["resources"]
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["url"], SITE_URL)
        self.assertEqual(res[0]["cloudId"], "00000000-0000-4000-8000-000000000000")


class Writes(unittest.TestCase):
    def test_every_write_tool_is_refused_logged_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "calls.log")
            messages = INIT + [
                call(10, "createConfluenceContent", {"parent": {"spaceId": "30001", "parentContentId": "20001"},
                                                     "contentType": "page", "title": "A Page", "draft": True,
                                                     "body": {"format": "markdown", "value": "---\ndocsync: authored\n---\nBody."}}),
                call(11, "updateConfluenceContent", {"contentId": "20003", "snapshotToken": "v:4",
                                                     "body": {"format": "markdown", "value": "Replaced."}}),
                call(12, "executeWrite", {"name": "createConfluencePage", "inputs": {"title": "x"}}),
                call(13, "executeDestructive", {"name": "deleteConfluencePage", "inputs": {"contentId": "20003"}}),
                call(14, "getConfluenceContent", {"content_id": "20003", "detail": "full", "content_format": "markdown"}),
            ]
            replies, code = talk(messages, env={"DOCSYNC_STANDIN_LOG": log})
            self.assertEqual(code, 0)
            by_id = {r["id"]: r for r in replies}
            for rid, name in zip((10, 11, 12, 13), WRITES):
                result = by_id[rid]["result"]
                self.assertTrue(result["isError"], name)
                obj = json.loads(result["content"][0]["text"])
                self.assertEqual((obj["error"], obj["statusCode"]), (True, 403))
                self.assertIn(name + " is a write tool", obj["message"])
                self.assertIn("nothing was created, updated or deleted anywhere", obj["message"])
            page = lib.confluence_page(json.loads(by_id[14]["result"]["content"][0]["text"]))
            self.assertEqual((page["version"], page["body"]), (4, "## Goals\n\nKeep the fixture small.\n\n### Non-goals\n\nNone yet."))
            with open(log, encoding="utf-8") as fh:
                entries = [json.loads(line) for line in fh if line.strip()]
            self.assertEqual([e["tool"] for e in entries], list(WRITES) + ["getConfluenceContent"])
            self.assertEqual([e["refused"] for e in entries], [True] * 4 + [False])
            create = entries[0]
            self.assertNotIn("body", create["args"])
            self.assertEqual(create["args"]["parent"], {"spaceId": "30001", "parentContentId": "20001"})
            self.assertTrue(create["body_has_authored_marker"])
            self.assertEqual(create["body_chars"], len("---\ndocsync: authored\n---\nBody."))
            self.assertFalse(entries[1]["body_has_authored_marker"])


class Edits(unittest.TestCase):
    def test_edits_file_changes_the_world_and_bad_edits_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            edits = os.path.join(tmp, "edits.json")
            log = os.path.join(tmp, "calls.log")
            with open(edits, "w", encoding="utf-8") as fh:
                json.dump({"edit_page": {"20003": "Edited for a golden task.", "nope": "x", "20004": 5},
                           "touch_page": ["20002", "nope"]}, fh)
            env = {"DOCSYNC_STANDIN_EDITS": edits, "DOCSYNC_STANDIN_LOG": log}
            is_error, obj = one("getConfluenceContent", {"content_id": "20003", "detail": "full", "content_format": "markdown"}, env=env)
            self.assertFalse(is_error)
            page = lib.confluence_page(obj)
            self.assertEqual((page["body"], page["version"]), ("Edited for a golden task.", 5))
            # The edit is one minute old, so a tripwire over the last hour sees exactly one change.
            is_error, obj = one("searchConfluence", {"cql": '(id = 20001 OR ancestor = 20001) AND type = page AND lastmodified >= now("-61m")',
                                                     "limit": 100}, env=env)
            self.assertEqual(sorted(h["id"] for h in lib.cql_hits(obj)[1]), ["20002", "20003"])
            is_error, obj = one("getConfluenceContent", {"content_id": "20002", "detail": "full", "content_format": "markdown"}, env=env)
            touched = lib.confluence_page(obj)
            self.assertEqual(touched["version"], 8)
            self.assertIn("Every example plugin must have the following properties.", touched["body"])
            with open(log, encoding="utf-8") as fh:
                first = json.loads(fh.readline())
            self.assertEqual((first["tool"], first["args"]["content_id"]), ("getConfluenceContent", "20003"))
            with open(edits, "w", encoding="utf-8") as fh:
                fh.write("{broken")
            is_error, obj = one("getConfluenceContent", {"content_id": "20002", "detail": "full"}, env={"DOCSYNC_STANDIN_EDITS": edits})
            self.assertFalse(is_error)
            self.assertEqual(lib.confluence_page(obj)["version"], 7)


if __name__ == "__main__":
    unittest.main()
