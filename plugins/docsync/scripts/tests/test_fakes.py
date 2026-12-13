"""The fake Atlassian world serves the current catalog: shapes, paging, CQL forms, views and errors.

The engine tests run against this world, so it has to answer the way the fixtures say the live server
answers. Each answer is read back through the parsers in docsync_lib.
"""
import copy
import datetime
import json
import unittest

import fakes
import docsync_lib as lib

NOW = lib.parse_iso("2026-10-01T12:00:00Z")
SITE_URL = "https://example.atlassian.net"


def world():
    return fakes.FakeAtlassian(NOW)


def ask(fake, tool, **params):
    """(event, parsed JSON or the raw text) of one call, cloudId filled in."""
    params.setdefault("cloudId", SITE_URL)
    event, payload = fake.respond(tool, params)
    try:
        return event, json.loads(payload)
    except (TypeError, ValueError):
        return event, payload


def search(fake, cql, limit=100, **extra):
    event, obj = ask(fake, "searchConfluence", cql=cql, limit=limit, **extra)
    assert event == "PostToolUse", obj
    return lib.cql_page(obj)


def search_all(fake, cql, limit=100):
    ids, cursor, pages = [], None, 0
    while True:
        page = search(fake, cql, limit, **({"cursor": cursor} if cursor else {}))
        ids += [h["id"] for h in page["hits"]]
        pages += 1
        cursor = page["next_cursor"]
        if not cursor:
            return ids, pages


def descendants(fake, root="20001", depth=10, limit=250, cursor=None):
    inputs = {"contentId": root, "depth": depth, "limit": limit}
    if cursor:
        inputs["cursor"] = cursor
    return ask(fake, "executeRead", name="getConfluenceContentDescendants", inputs=inputs)


class Envelope(unittest.TestCase):
    def test_every_success_is_wrapped_in_data(self):
        f = world()
        for tool, params in (
                ("getConfluenceContent", {"content_id": "20003", "detail": "full"}),
                ("searchConfluence", {"cql": "id = 20001", "limit": 1}),
                ("executeRead", {"name": "getConfluenceContentDescendants", "inputs": {"contentId": "20001"}}),
                ("getJiraIssue", {"issueIdOrKey": "EX-101", "fields": ["summary"]}),
                ("searchJiraIssuesUsingJql", {"jql": "project = EX", "searchResultMode": "count"})):
            event, obj = ask(f, tool, **params)
            self.assertEqual((event, list(obj)), ("PostToolUse", ["data"]), tool)

    def test_the_old_tool_names_are_not_served(self):
        f = world()
        for tool in ("getConfluencePage", "getConfluencePageDescendants", "searchConfluenceUsingCql"):
            with self.assertRaises(AttributeError, msg=tool):
                f.respond(tool, {"pageId": "20001"})

    def test_calls_are_recorded_in_order(self):
        f = world()
        ask(f, "searchConfluence", cql="id = 20001", limit=1)
        ask(f, "getConfluenceContent", content_id="20001")
        self.assertEqual([t for t, _ in f.calls], ["searchConfluence", "getConfluenceContent"])


class Content(unittest.TestCase):
    def test_full_read_parses_and_carries_the_version_and_token(self):
        f = world()
        _, obj = ask(f, "getConfluenceContent", content_id="20002", detail="full", content_format="markdown")
        page = lib.confluence_page(obj)
        self.assertEqual((page["id"], page["version"], page["snapshot_token"], page["stamp"], page["detail"]),
                         ("20002", 7, "v:7", "2026-09-24T05:52:51.612Z", "full"))
        self.assertEqual(page["body"], f.pages["20002"]["body"])

    def test_an_edit_increments_the_version_and_moves_the_stamp(self):
        f = world()
        before = lib.confluence_head(ask(f, "getConfluenceContent", content_id="20003")[1])
        f.edit_page("20003", body="Changed.", minutes_ago=10)
        after = lib.confluence_page(ask(f, "getConfluenceContent", content_id="20003", detail="full")[1])
        self.assertEqual((before["version"], after["version"]), (4, 5))
        self.assertEqual((before["snapshot_token"], after["snapshot_token"]), ("v:4", "v:5"))
        self.assertEqual((after["body"], after["stamp"]), ("Changed.", "2026-10-01T11:50:00.000Z"))

    def test_a_touch_moves_stamp_and_version_but_not_the_content(self):
        f = world()
        before = lib.confluence_page(ask(f, "getConfluenceContent", content_id="20003", detail="full")[1])
        f.touch_page("20003", minutes_ago=10)
        after = lib.confluence_page(ask(f, "getConfluenceContent", content_id="20003", detail="full")[1])
        self.assertEqual((before["body"], before["title"]), (after["body"], after["title"]))
        self.assertEqual((after["version"], after["stamp"]), (5, "2026-10-01T11:50:00.000Z"))

    def test_summary_is_the_default_and_holds_no_body(self):
        f = world()
        head = lib.confluence_head(ask(f, "getConfluenceContent", content_id="20003")[1])
        self.assertEqual((head["detail"], head["body"]), ("summary", ""))
        with self.assertRaises(lib.ParseError):
            lib.confluence_page(ask(f, "getConfluenceContent", content_id="20003")[1])

    def test_the_root_carries_a_content_state_and_a_folder_has_no_detail(self):
        f = world()
        self.assertEqual(lib.confluence_page(ask(f, "getConfluenceContent", content_id="20001", detail="full")[1])
                         ["content_state"], "Rough draft")
        folder = lib.confluence_head(ask(f, "getConfluenceContent", content_id="20010")[1])
        self.assertEqual((folder["type"], folder["detail"], folder["body"]), ("folder", None, ""))

    def test_a_draft_read_has_the_draft_token_family(self):
        f = world()
        draft = lib.confluence_head(ask(f, "getConfluenceContent", content_id="20006")[1])
        self.assertEqual((draft["status"], draft["snapshot_token"], draft["version"]), ("draft", "d1:1", 1))
        asked = lib.confluence_head(ask(f, "getConfluenceContent", content_id="20003", draft=True)[1])
        self.assertEqual((asked["status"], asked["snapshot_token"], asked["version"]), ("draft", "d1:4", 1))

    def test_errors(self):
        f = world()
        event, text = f.respond("getConfluenceContent", {"cloudId": SITE_URL, "content_id": "29999"})
        self.assertEqual(event, "PostToolUseFailure")
        cap = {"error": fakes.capture.parse_error(text)}
        self.assertEqual(lib.capture_error(cap)[0], 404)
        self.assertEqual(lib.capture_error({"error": fakes.capture.parse_error(
            f.respond("getConfluenceContent", {"cloudId": SITE_URL})[1])})[0], 400)
        self.assertEqual(lib.capture_error({"error": fakes.capture.parse_error(
            f.respond("getConfluenceContent", {"cloudId": SITE_URL, "content_id": "abc"})[1])})[0], 400)

    def test_a_truncated_body_is_cut_json(self):
        f = world()
        f.truncate.add("20003")
        _, text = f.respond("getConfluenceContent", {"cloudId": SITE_URL, "content_id": "20003", "detail": "full"})
        self.assertIsNone(lib.parse_json_text(text))


class Search(unittest.TestCase):
    def test_id_or_ancestor_gives_the_root_and_every_descendant_in_id_descending_order(self):
        f = world()
        page = search(f, "id = 20001 OR ancestor = 20001")
        self.assertEqual([h["id"] for h in page["hits"]], ["20010", "20005", "20004", "20003", "20002", "20001"])
        self.assertEqual((page["total"], page["next_cursor"]), (6, None))     # the draft 20006 is not search content

    def test_ancestor_alone_leaves_the_root_out(self):
        self.assertEqual([h["id"] for h in search(world(), "ancestor = 20001")["hits"]],
                         ["20010", "20005", "20004", "20003", "20002"])

    def test_type_page_leaves_the_folder_out_and_keeps_pages_under_it(self):
        f = world()
        ids = [h["id"] for h in search(f, "(id = 20001 OR ancestor = 20001) AND type = page")["hits"]]
        self.assertEqual(ids, ["20005", "20004", "20003", "20002", "20001"])
        self.assertEqual([h["id"] for h in search(f, "type = folder")["hits"]], ["20010"])

    def test_the_window(self):
        f = world()
        f.edit_page("20003", body="x", minutes_ago=30)
        page = search(f, 'ancestor = 20001 AND type = page AND lastmodified >= now("-60m")')
        self.assertEqual([(h["id"], h["stamp"]) for h in page["hits"]], [("20003", "2026-10-01T11:30:00Z")])
        self.assertEqual(search(f, 'ancestor = 20001 AND type = page AND lastmodified >= now("-1m")')["hits"], [])
        wide = search(f, '(id = 20001 OR ancestor = 20001) AND type = page AND lastmodified >= now("-1440m")')
        self.assertEqual([h["id"] for h in wide["hits"]], ["20003"])
        # AND binds tighter than OR, as in CQL: without the parentheses the root matches by id alone.
        loose = search(f, 'id = 20001 OR ancestor = 20001 AND lastmodified >= now("-1440m")')
        self.assertEqual([h["id"] for h in loose["hits"]], ["20003", "20001"])

    def test_the_echoed_query_is_normalized_like_the_live_one(self):
        f = world()
        _, obj = ask(f, "searchConfluence", cql='id = 20001 AND lastmodified >= now("-5m")', limit=1)
        self.assertIn('now ( "-5m" )', obj["data"]["cqlQuery"])

    def test_one_hit_has_the_link_and_the_escaped_title(self):
        f = world()
        f.pages["20005"]["title"] = "What's in a name?"
        page = search(f, "id = 20005", 1)
        hit = page["hits"][0]
        self.assertEqual(hit["title"], "What's in a name?")
        self.assertEqual(hit["url"], "https://example.atlassian.net/wiki/spaces/EX/pages/20005/What's+in+a+name?")
        _, obj = ask(f, "searchConfluence", cql="id = 20005", limit=1)
        self.assertEqual(obj["data"]["results"][0]["title"], "What&#39;s in a name?")

    def test_paging_at_a_small_limit_reads_every_page_once(self):
        f = world()
        f.search_cap = 2
        ids, pages = search_all(f, "id = 20001 OR ancestor = 20001")
        self.assertEqual((ids, pages), (["20010", "20005", "20004", "20003", "20002", "20001"], 3))
        self.assertEqual(len(set(ids)), 6)

    def test_paging_at_the_real_limit_is_one_page(self):
        f = world()
        for n in range(20100, 20300):
            f.pages[str(n)] = {"title": f"P{n}", "parent": "20001", "type": "page", "status": "current", "version": 1,
                               "modified": "2026-09-01T00:00:00.000Z", "body": ""}
        ids, pages = search_all(f, "id = 20001 OR ancestor = 20001 AND type = page")
        self.assertEqual((len(ids), pages), (205, 3))                 # the root, 4 pages and 200 new ones: 100 + 100 + 5

    def test_the_cursor_is_percent_encoded_in_the_link_and_must_be_passed_decoded(self):
        f = world()
        f.search_cap = 2
        _, obj = ask(f, "searchConfluence", cql="id = 20001 OR ancestor = 20001", limit=100)
        link = obj["data"]["_links"]["next"]
        self.assertIn("%3D", link)
        decoded = lib.cql_page(obj)["next_cursor"]
        self.assertNotIn("%", decoded)
        event, bad = ask(f, "searchConfluence", cql="id = 20001 OR ancestor = 20001", limit=100, cursor="x%3Dy")
        self.assertEqual(event, "PostToolUseFailure")
        self.assertEqual(bad["statusCode"], 400)
        event, ok = ask(f, "searchConfluence", cql="id = 20001 OR ancestor = 20001", limit=100, cursor=decoded)
        self.assertEqual(event, "PostToolUse")
        self.assertIn("prev", ok["data"]["_links"])

    def test_a_garbage_cursor_is_refused(self):
        event, bad = ask(world(), "searchConfluence", cql="id = 20001", limit=1, cursor="_t_AAAA_h_W10=")
        self.assertEqual((event, bad["statusCode"]), ("PostToolUseFailure", 400))

    def test_limit_above_100_is_refused_as_plain_text(self):
        event, text = ask(world(), "searchConfluence", cql="id = 20001", limit=101)
        self.assertEqual(event, "PostToolUseFailure")
        self.assertIn("Number must be less than or equal to 100 at limit", text)

    def test_bad_cql_and_an_unknown_field(self):
        f = world()
        event, bad = ask(f, "searchConfluence", cql="id = ", limit=1)
        self.assertEqual((event, bad["statusCode"]), ("PostToolUseFailure", 400))
        self.assertIn("Could not parse cql", bad["message"])
        event, bad = ask(f, "searchConfluence", cql="status = current", limit=1)
        self.assertIn("No field exists with the name", bad["message"])

    def test_an_unknown_site_is_refused_as_plain_text(self):
        f = world()
        f.known_hosts = {"example.atlassian.net"}
        event, text = ask(f, "searchConfluence", cloudId="nosuchsite.example.invalid", cql="id = 20001", limit=1)
        self.assertEqual((event, text), ("PostToolUseFailure", "No cloud ID found for hostname: nosuchsite.example.invalid"))
        for cloud in ("example.atlassian.net", SITE_URL):
            self.assertEqual(ask(f, "searchConfluence", cloudId=cloud, cql="id = 20001", limit=1)[0], "PostToolUse")


class Descendants(unittest.TestCase):
    def walk(self, f, **kw):
        items, cursor, pages = [], None, 0
        while True:
            event, obj = descendants(f, cursor=cursor, **kw)
            self.assertEqual(event, "PostToolUse", obj)
            page, cursor = lib.descendants_page(obj)
            items += page
            pages += 1
            if not cursor:
                return items, pages

    def test_pre_order_with_depth_and_no_stamp(self):
        items, pages = self.walk(world())
        self.assertEqual([(i["id"], i["parent"], i["depth"]) for i in items],
                         [("20002", "20001", 1), ("20003", "20001", 1), ("20004", "20003", 2), ("20006", "20001", 1),
                          ("20010", "20001", 1), ("20005", "20010", 2)])
        self.assertEqual(({i["lastModified"] for i in items}, pages), ({None}, 1))
        self.assertEqual([(i["id"], i["type"], i["status"]) for i in items if i["id"] in ("20006", "20010")],
                         [("20006", "page", "draft"), ("20010", "folder", "current")])

    def test_depth_one_gives_the_children_only(self):
        items, _ = self.walk(world(), depth=1)
        self.assertEqual([i["id"] for i in items], ["20002", "20003", "20006", "20010"])

    def test_paging_with_both_parameter_orders(self):
        f = world()
        f.page_size = 2
        _, first = descendants(f, limit=250)
        _, second = descendants(f, limit=250, cursor=lib.descendants_page(first)[1])
        link1, link2 = first["data"]["_links"]["next"], second["data"]["_links"]["next"]
        self.assertTrue(link1.split("?")[1].startswith("depth="))
        self.assertTrue(link2.split("?")[1].startswith("cursor="))
        items, pages = self.walk(f)
        self.assertEqual((len(items), pages), (6, 3))

    def test_a_small_limit_in_the_call_pages_too(self):
        items, pages = self.walk(world(), limit=4)
        self.assertEqual((len(items), pages), (6, 2))

    def test_the_last_page_has_empty_links_and_an_empty_tree_is_empty(self):
        f = world()
        _, obj = descendants(f, root="20004")
        self.assertEqual(obj["data"], {"results": [], "_links": {}})
        _, obj = descendants(f, root="20003")
        self.assertEqual(obj["data"]["_links"], {})

    def test_errors(self):
        f = world()
        event, bad = ask(f, "executeRead", name="getConfluenceContentDescendants", inputs={})
        self.assertIn("contentId: Required", bad["message"])
        event, bad = descendants(f, limit=500)
        self.assertIn("less than or equal to 250", bad["message"])
        event, bad = descendants(f, root="29999")
        self.assertEqual(bad["statusCode"], 404)
        event, bad = descendants(f, cursor="not a cursor")
        self.assertIn("Expected type is Cursor", bad["message"])
        event, bad = ask(f, "executeRead", name="getSomethingElse", inputs={"contentId": "20001"})
        self.assertIn("Unknown operation", bad["message"])

    def test_an_unknown_extra_input_is_ignored(self):
        f = world()
        event, obj = ask(f, "executeRead", name="getConfluenceContentDescendants",
                         inputs={"contentId": "20001", "bogusInput": 1})
        self.assertEqual(event, "PostToolUse")


class Jira(unittest.TestCase):
    def test_count(self):
        _, obj = ask(world(), "searchJiraIssuesUsingJql", jql="project = EX", searchResultMode="count")
        self.assertEqual(lib.jira_search(obj), ([], None, 2))

    def test_a_key_clause_narrows_the_world_before_the_window(self):
        f = world()

        def count(jql):
            return lib.jira_search(ask(f, "searchJiraIssuesUsingJql", jql=jql, searchResultMode="count")[1])[2]

        self.assertEqual(count("key = EX-101"), 1)
        self.assertEqual(count("key in (EX-101, EX-102)"), 2)
        self.assertEqual(count("key = EX-999"), 0)
        self.assertEqual(count("project = EX"), 2)
        self.assertEqual(count("(project = EX) AND key in (EX-101)"), 1)
        self.assertEqual(count("(key = EX-101) AND updated >= -14400m"), 1)      # the window still applies
        self.assertEqual(count("(key = EX-101) AND updated >= -1m"), 0)
        for jql in ("key = EX-102", "issuekey = EX-102", "key in (EX-102)", "KEY = ex-102 ORDER BY updated DESC",
                    "(key = EX-102) AND updated >= -14400m", 'key = "EX-102"'):
            _, obj = ask(f, "searchJiraIssuesUsingJql", jql=jql, fields=["updated"], maxResults=50, view="full")
            nodes, _, _ = lib.jira_search(obj)
            self.assertEqual([n["key"] for n in nodes], ["EX-102"], jql)

    def test_the_default_view_drops_the_listing_fields_and_full_keeps_them(self):
        f = world()
        _, thin = ask(f, "searchJiraIssuesUsingJql", jql="project = EX", fields=["updated", "summary"], maxResults=50)
        nodes, _, _ = lib.jira_search(thin)
        self.assertTrue(lib.jira_listing_is_thin(nodes))
        _, full = ask(f, "searchJiraIssuesUsingJql", jql="project = EX", fields=["updated", "summary"], maxResults=50,
                      view="full")
        nodes, _, _ = lib.jira_search(full)
        self.assertFalse(lib.jira_listing_is_thin(nodes))
        self.assertEqual([lib.jira_listing_entry(n)["key"] for n in nodes], ["EX-101", "EX-102"])

    def test_paging_by_token_until_the_last_page(self):
        f = world()
        f.jira_page_size = 1
        keys, token, pages = [], None, 0
        while True:
            params = {"jql": "project = EX", "fields": ["updated"], "maxResults": 50, "view": "full"}
            if token:
                params["nextPageToken"] = token
            nodes, token, _ = lib.jira_search(ask(f, "searchJiraIssuesUsingJql", **params)[1])
            keys += [n["key"] for n in nodes]
            pages += 1
            if not token:
                break
        self.assertEqual((keys, pages), (["EX-101", "EX-102"], 2))

    def test_an_issue_read(self):
        f = world()
        fields = ["summary", "description", "status", "issuetype", "priority", "labels", "components", "assignee",
                  "reporter", "created", "updated", "parent", "comment"]
        _, obj = ask(f, "getJiraIssue", issueIdOrKey="EX-101", fields=fields, view="full", responseContentFormat="markdown")
        issue = lib.jira_issue(obj)
        self.assertEqual((issue["key"], issue["parent"], issue["components"]), ("EX-101", "EX-100", ["Docs & Tools"]))
        self.assertEqual(len(issue["comments"]), 2)
        _, thin = ask(f, "getJiraIssue", issueIdOrKey="EX-101", fields=fields)
        self.assertEqual((lib.jira_issue(thin)["parent"], lib.jira_issue(thin)["comments"]), ("", []))

    def test_a_missing_issue_is_a_404_and_a_truncated_read_is_cut(self):
        f = world()
        event, bad = ask(f, "getJiraIssue", issueIdOrKey="EX-999")
        self.assertEqual((event, bad["statusCode"]), ("PostToolUseFailure", 404))
        f.truncate.add("EX-101")
        _, text = f.respond("getJiraIssue", {"cloudId": SITE_URL, "issueIdOrKey": "EX-101", "fields": ["summary"]})
        self.assertIsNone(lib.parse_json_text(text))


class Injected(unittest.TestCase):
    def test_status_errors_and_text_errors_follow_the_identifier_of_the_call(self):
        f = world()
        f.errors[("getConfluenceContent", "20002")] = 403
        f.errors[("executeRead", "20001")] = 403
        f.text_errors[("getJiraIssue", "EX-101")] = "403 The app is not installed on this instance"
        for tool, params in (("getConfluenceContent", {"content_id": "20002"}),
                             ("executeRead", {"name": "getConfluenceContentDescendants", "inputs": {"contentId": "20001"}})):
            event, text = f.respond(tool, dict(params, cloudId=SITE_URL))
            self.assertEqual(event, "PostToolUseFailure", tool)
            self.assertEqual(json.loads(text)["statusCode"], 403)
        event, text = f.respond("getJiraIssue", {"cloudId": SITE_URL, "issueIdOrKey": "EX-101"})
        self.assertEqual((event, text), ("PostToolUse", "403 The app is not installed on this instance"))

    def test_the_world_is_independent_per_instance(self):
        a, b = world(), world()
        a.edit_page("20003", body="x")
        self.assertNotEqual(a.pages["20003"]["body"], b.pages["20003"]["body"])
        a.edit_issue("EX-101", summary="Changed")
        self.assertNotEqual(a.issues["EX-101"]["fields"]["summary"], b.issues["EX-101"]["fields"]["summary"])


if __name__ == "__main__":
    unittest.main()
