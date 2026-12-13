"""Response envelopes, the root page's change decision, and auth failures.

The Atlassian MCP answers a call either as a flat object or in the envelope
{"content": {"totalCount": N, "nodes": [...]}}, where lastModified is a friendly
string ("yesterday at 1:37 PM", "Aug 27, 2026") and a page carries no version.
Every parser accepts both, with one fixture per shape. No friendly string is
ever stored as a stamp. The tripwire reads only the count. The root page is an
ordinary search hit, and the content hash decides every write. A 401 or 403 is
UNREACHABLE (a body) or a binding error (a listing), both with the /mcp hint,
and never GONE.

The Catalog* classes, CursorExtraction, Unwrap and DottedKeys read the fixtures
in the shapes of the current Atlassian catalog:
every success is {"data": ...}; a read carries metadata.version and a
snapshotToken; a search carries an ISO lastModified to the second and a
percent-encoded cursor; the descendants carry no stamp. The classes above them
prove the legacy branches.
"""
import copy
import json
import os
import re
import unittest

import fakes
import docsync_lib as lib
from test_engine import DESIGN, EX101, HUB, REQ, EngineCase

EXACT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{3})?)?Z$")
FRIENDLY = ("yesterday at 1:37 PM", "today at 9:05 AM", "about an hour ago", "Aug 27, 2026", "3 days ago",
            "just now", "2026-08-27", "")


class Envelopes(unittest.TestCase):
    """One fixture per envelope for every parser."""

    def test_confluence_page_flat_and_wrapped(self):
        flat = lib.confluence_page(fakes.fixture("confluence-page-flat.json"))
        wrapped = lib.confluence_page(fakes.fixture("confluence-page-20002.json"))
        for page in (flat, wrapped):
            self.assertEqual((page["id"], page["title"], page["status"]),
                             ("20002", "Requirements for the Example Plugin", "current"))
        self.assertEqual(flat["body"], wrapped["body"])
        self.assertEqual(flat["stamp"], "2026-09-24T05:52:51.612Z")       # version.createdAt
        self.assertEqual((wrapped["stamp"], wrapped["lastModified"]), ("", "Sep 24, 2026"))
        # Same title and body, same content hash: a switch of envelope rewrites no mirror.
        self.assertEqual(lib.confluence_content_sha256(flat["title"], flat["body"]),
                         lib.confluence_content_sha256(wrapped["title"], wrapped["body"]))
        self.assertEqual(lib.strip_title_segment(flat["url"]), "https://example.atlassian.net/wiki/spaces/EX/pages/20002")

    def test_cql_flat_and_wrapped_with_friendly_strings(self):
        total, hits = lib.cql_hits(fakes.fixture("confluence-cql-friendly.json"))
        self.assertEqual((total, [h["id"] for h in hits]), (2, ["20001", "20003"]))
        self.assertEqual([h["lastModified"] for h in hits], ["yesterday at 1:37 PM", "about an hour ago"])
        total, hits = lib.cql_hits(fakes.fixture("confluence-cql-raw.json"))
        self.assertEqual((total, hits[0]["lastModified"]), (1, "2026-09-24T05:52:51.000Z"))
        self.assertEqual(lib.cql_hits(fakes.fixture("confluence-cql-empty.json")), (0, []))

    def test_descendants_flat_and_wrapped(self):
        items, cursor = lib.descendants_page(fakes.fixture("confluence-descendants-wrapped.json"))
        self.assertEqual([(i["id"], i["parent"], i["depth"]) for i in items],
                         [("20002", "20001", 1), ("20003", "20001", 1), ("20004", "20003", 2)])
        self.assertEqual(cursor, "eyJzdGFydCI6IDN9")                       # pageInfo.endCursor
        items, cursor = lib.descendants_page(fakes.fixture("confluence-descendants.json"))
        self.assertEqual((len(items), cursor), (6, None))
        self.assertEqual(items[0]["lastModified"], "2026-09-24T05:52:51.612Z")

    def test_jira_search_every_envelope(self):
        self.assertEqual(lib.jira_search(fakes.fixture("jira-count.json")), ([], None, 2))
        self.assertEqual(lib.jira_search(fakes.fixture("jira-count-wrapped.json")), ([], None, 2))
        nodes, token, total = lib.jira_search(fakes.fixture("jira-search-content.json"))
        self.assertEqual(([n["key"] for n in nodes], token, total), (["EX-101"], None, 1))
        nodes, token, total = lib.jira_search(fakes.fixture("jira-search-wrapped.json"))
        self.assertEqual(([n["key"] for n in nodes], token), (["EX-101"], None))
        nodes, token, total = lib.jira_search(fakes.fixture("jira-search-page1.json"))
        self.assertTrue(token.startswith("ClF1"))

    def test_jira_issue_flat_and_wrapped(self):
        self.assertEqual(lib.jira_issue(fakes.fixture("jira-issue-wrapped.json")),
                         lib.jira_issue(fakes.fixture("jira-issue-EX-101.json")))

    def test_write_response_flat_and_wrapped(self):
        flat = lib.confluence_write(fakes.fixture("confluence-update-response.json"))
        self.assertEqual((flat["id"], flat["version"], flat["created_at"]), ("20020", 4, "2026-10-01T12:05:00.651Z"))
        wrapped = lib.confluence_write(fakes.fixture("confluence-update-wrapped.json"))
        self.assertEqual((wrapped["id"], wrapped["version"], wrapped["created_at"], wrapped["status"]),
                         ("20020", None, None, "draft"))                    # "just now" is never recorded
        self.assertEqual(wrapped["url"], "https://example.atlassian.net/wiki/spaces/EX/pages/20020")

    def test_every_parser_refuses_other_shapes(self):
        for parse in (lib.cql_hits, lib.descendants_page, lib.confluence_page, lib.jira_search, lib.jira_issue,
                      lib.confluence_write):
            with self.assertRaises(lib.ParseError, msg=parse.__name__):
                parse({"unexpected": True})

    def test_no_friendly_string_is_an_exact_stamp(self):
        for text in FRIENDLY:
            self.assertEqual(lib.precise_stamp(text), "", text)
        self.assertEqual(lib.precise_stamp("2026-09-30T10:17:11.405-0500"), "2026-09-30T15:17:11.405Z")
        self.assertEqual(lib.precise_stamp("2026-09-24T05:52:51Z"), "2026-09-24T05:52:51Z")


def fx(name):
    return fakes.fixture(name)


def error_of(name):
    """(status code or None, message) the way the capture hook records an error fixture and the engine reads it."""
    return lib.capture_error({"error": fakes.capture.parse_error(fx(name)["error"])})


def reference_cursor(link):
    """An independent decoding of a link's cursor value (ASCII percent escapes), to check query_value against."""
    value = re.search(r"[?&]cursor=([^&#]*)", link).group(1)
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


class CatalogConfluence(unittest.TestCase):
    """getConfluenceContent at every detail level: one test per fixture."""

    def test_full_page(self):
        page = lib.confluence_page(fx("confluence-content-full.json"))
        self.assertEqual((page["id"], page["type"], page["title"], page["status"]),
                         ("20003", "page", "Design Notes: Fixture Edition", "current"))
        self.assertEqual((page["version"], page["snapshot_token"], page["space_id"], page["detail"]),
                         (4, "v:4", "30001", "full"))
        self.assertEqual((page["stamp"], page["lastModified"]), ("2026-10-12T09:15:22.318Z", "2026-10-12T09:15:22.318Z"))
        self.assertEqual(page["body_format"], "markdown")
        self.assertTrue(page["body"].startswith("\n\nThis page holds the design notes"))
        self.assertTrue(page["body"].endswith("A closing line with *emphasis*.\n"))
        # This tool gives no web link and no author name: both stay empty, and names: roles still scrubs the text.
        self.assertEqual((page["url"], page["author"], page["content_state"]), (None, None, ""))

    def test_root_page_carries_a_content_state(self):
        page = lib.confluence_page(fx("confluence-content-full-root.json"))
        self.assertEqual((page["id"], page["title"], page["version"], page["snapshot_token"], page["content_state"]),
                         ("20001", "Example Plugin Handbook", 11, "v:11", "Rough draft"))
        self.assertEqual(page["stamp"], "2026-08-13T17:26:36.572Z")

    def test_summary_outline_and_draft_reads_have_a_head_but_no_page_body(self):
        for name, token, version, status, detail in (
                ("confluence-content-summary.json", "v:4", 4, "current", "summary"),
                ("confluence-content-outline.json", "v:4", 4, "current", "outline"),
                ("confluence-content-draft.json", "d1:474", 1, "draft", "summary")):
            head = lib.confluence_head(fx(name))
            self.assertEqual((head["id"], head["title"], head["status"], head["body"], head["detail"]),
                             ("20006", "Fixture Sync Overview", status, "", detail), name)
            self.assertEqual((head["snapshot_token"], head["version"]), (token, version), name)
            with self.assertRaises(lib.ParseError, msg=name):
                lib.confluence_page(fx(name))

    def test_a_draft_read_has_its_own_version_family(self):
        draft = lib.confluence_head(fx("confluence-content-draft.json"))
        published = lib.confluence_head(fx("confluence-content-summary.json"))
        self.assertTrue(draft["snapshot_token"].startswith("d1:"))
        self.assertTrue(published["snapshot_token"].startswith("v:"))
        self.assertEqual(draft["stamp"], "2026-10-15T14:16:04.854Z")           # the draft's own stamp

    def test_folder_and_database_hold_no_page_body(self):
        folder = lib.confluence_head(fx("confluence-content-folder.json"))
        self.assertEqual((folder["id"], folder["type"], folder["title"], folder["body"], folder["detail"],
                          folder["snapshot_token"], folder["version"]),
                         ("20009", "folder", "Fixture Folder", "", None, "v:1", 1))
        db = lib.confluence_head(fx("confluence-content-database.json"))
        self.assertEqual((db["id"], db["type"], db["body_format"]), ("20010", "database", "csv"))
        for name in ("confluence-content-folder.json", "confluence-content-database.json"):
            with self.assertRaises(lib.ParseError, msg=name):
                lib.confluence_page(fx(name))

    def test_the_stable_page_url_is_built_from_the_site_and_the_id(self):
        self.assertEqual(lib.confluence_page_url("example.atlassian.net", "20003"),
                         "https://example.atlassian.net/wiki/pages/viewpage.action?pageId=20003")
        self.assertEqual(lib.confluence_page_url("https://Example.Atlassian.net/", " 20003 "),
                         "https://example.atlassian.net/wiki/pages/viewpage.action?pageId=20003")

    def test_the_same_text_in_the_legacy_flat_shape_gives_the_same_content_hash(self):
        new = lib.confluence_page(fx("confluence-content-full.json"))
        flat = lib.confluence_page({"id": "20003", "title": new["title"], "status": "current", "body": new["body"]})
        self.assertEqual(lib.confluence_content_sha256(new["title"], new["body"]),
                         lib.confluence_content_sha256(flat["title"], flat["body"]))

    def test_a_read_stamp_in_milliseconds_compares_with_a_search_stamp_at_seconds(self):
        page = lib.confluence_page(fx("confluence-content-full.json"))
        hit = next(h for h in lib.cql_page(fx("confluence-search-tree-all.json"))["hits"] if h["id"] == "20003")
        self.assertFalse(lib.stamp_differs(page["stamp"], lib.parse_stamp(hit["stamp"])))      # ...22.318Z against ...22Z
        self.assertTrue(lib.stamp_differs("2026-10-12T09:15:21.900Z", lib.parse_stamp(hit["stamp"])))


class CatalogSearch(unittest.TestCase):
    """searchConfluence: hits, stamps, links, the cursor and the empty case."""

    def hits(self, name):
        return lib.cql_page(fx(name))

    def test_one_hit_for_the_tripwire(self):
        page = self.hits("confluence-search-one.json")
        self.assertEqual((page["total"], page["next_cursor"], page["base"]), (1, None, "https://example.atlassian.net/wiki"))
        hit = page["hits"][0]
        self.assertEqual((hit["id"], hit["type"], hit["status"], hit["title"]),
                         ("20006", "page", "current", "Fixture Sync Overview"))
        self.assertEqual((hit["lastModified"], hit["stamp"]), ("2026-10-15T14:16:03.000Z", "2026-10-15T14:16:03Z"))
        self.assertEqual(hit["url"], "https://example.atlassian.net/wiki/spaces/EX/pages/20006/Fixture+Sync+Overview")
        self.assertEqual(lib.cql_hits(fx("confluence-search-one.json")), (1, page["hits"]))

    def test_window_hits(self):
        page = self.hits("confluence-search-hits.json")
        self.assertEqual((page["total"], page["next_cursor"]), (3, None))
        self.assertEqual([(h["id"], h["stamp"]) for h in page["hits"]],
                         [("20008", "2026-10-15T09:59:51Z"), ("20007", "2026-10-15T14:14:08Z"),
                          ("20006", "2026-10-15T14:16:03Z")])

    def test_empty_search(self):
        page = self.hits("confluence-search-empty.json")
        self.assertEqual((page["total"], page["hits"], page["next_cursor"]), (0, [], None))
        self.assertEqual(lib.cql_hits(fx("confluence-search-empty.json")), (0, []))

    def test_the_whole_tree_in_one_page_holds_the_root_as_a_plain_hit(self):
        page = self.hits("confluence-search-tree-all.json")
        self.assertEqual((page["total"], page["next_cursor"], len(page["hits"])), (8, None, 8))
        self.assertEqual([h["id"] for h in page["hits"]],
                         ["20008", "20007", "20006", "20002", "20004", "20003", "20005", "20001"])   # the server's order
        root = page["hits"][-1]
        self.assertEqual((root["id"], root["stamp"]), ("20001", "2026-08-13T17:26:36Z"))
        self.assertTrue(all(h["stamp"] for h in page["hits"]))

    def test_the_hit_title_is_the_raw_content_title_never_the_escaped_one(self):
        raw = fx("confluence-search-page-last.json")["data"]["results"][0]
        self.assertEqual(raw["title"], "What&#39;s in a Fixture Name?")                  # the hit title is escaped
        self.assertEqual(self.hits("confluence-search-page-last.json")["hits"][0]["title"], "What's in a Fixture Name?")

    def test_first_page_gives_the_decoded_cursor(self):
        page = self.hits("confluence-search-page1.json")
        self.assertEqual((page["total"], len(page["hits"])), (8, 2))
        self.assertEqual(page["next_cursor"], "_t_CTIwMDA3IEZJWFRVUkVDVVJTT1ItQQ==_h_W10=")
        self.assertNotIn("%", page["next_cursor"])

    def test_the_cursor_is_percent_decoded_not_kept_encoded(self):
        link = fx("confluence-search-page2.json")["data"]["_links"]["next"]
        self.assertIn("%2F", link)                                                       # the link carries %2F and %3D
        self.assertIn("%3D", link)
        page = self.hits("confluence-search-page2.json")
        self.assertEqual(page["next_cursor"], "_t_WyJcdDIwMDA2/yBGSVhUVVJFQ1VSU09SLUIiXQ==_h_W10=")
        self.assertIn("/", page["next_cursor"])
        self.assertEqual(page["next_cursor"], reference_cursor(link))

    def test_a_page_with_prev_but_no_next_is_the_last(self):
        page = self.hits("confluence-search-page-last.json")
        self.assertEqual((page["total"], page["next_cursor"], [h["id"] for h in page["hits"]]),
                         (8, None, ["20005", "20001"]))
        self.assertIn("prev", fx("confluence-search-page-last.json")["data"]["_links"])

    def test_a_folder_is_a_hit_with_its_type_kept(self):
        page = self.hits("confluence-search-folder-hit.json")
        folder = page["hits"][0]
        self.assertEqual((page["total"], folder["id"], folder["type"], folder["status"]), (3, "20009", "folder", "current"))
        self.assertEqual(folder["url"], "https://example.atlassian.net/wiki/spaces/EX/folder/20009")
        self.assertIsNotNone(page["next_cursor"])

    def test_the_older_envelopes_still_read_and_carry_a_stamp_only_when_exact(self):
        friendly = lib.cql_page(fx("confluence-cql-friendly.json"))
        self.assertEqual((friendly["total"], [h["stamp"] for h in friendly["hits"]]), (2, ["", ""]))
        raw = lib.cql_page(fx("confluence-cql-raw.json"))
        self.assertEqual((raw["hits"][0]["stamp"], raw["next_cursor"]), ("2026-09-24T05:52:51Z", None))

    def test_a_search_stamp_has_no_milliseconds_to_invent(self):
        self.assertEqual(lib._second_stamp("2026-10-15T14:16:03.000Z"), "2026-10-15T14:16:03Z")
        self.assertEqual(lib._second_stamp("2026-10-15T14:16:03.405Z"), "2026-10-15T14:16:03Z")
        self.assertEqual(lib._second_stamp("about an hour ago"), "")
        self.assertEqual(lib._second_stamp("Sep 24, 2026"), "")
        self.assertEqual(lib._second_stamp(None), "")


class CursorExtraction(unittest.TestCase):
    """query_value: the percent-decoded value of one query parameter, in any position."""

    def test_agrees_with_the_standard_library_on_every_recorded_link(self):
        links = []
        for name in ("confluence-search-page1.json", "confluence-search-page2.json", "confluence-search-folder-hit.json",
                     "confluence-descendants-v2-page1.json", "confluence-descendants-v2-page2.json",
                     "confluence-descendants-v2-page3.json"):
            links += [v for k, v in fx(name)["data"]["_links"].items() if k in ("next", "prev")]
        self.assertGreaterEqual(len(links), 7)
        for link in links:
            self.assertEqual(lib.query_value(link, "cursor"), reference_cursor(link), link)

    def test_position_does_not_matter(self):
        first = "/wiki/api/v2/agentic/content/20001/descendants?depth=10&limit=2&cursor=abc123=="
        later = "/wiki/api/v2/agentic/content/20001/descendants?cursor=abc123==&depth=10&limit=2"
        self.assertEqual((lib.query_value(first, "cursor"), lib.query_value(later, "cursor")), ("abc123==", "abc123=="))
        self.assertEqual((lib.query_value(first, "depth"), lib.query_value(later, "limit")), ("10", "2"))

    def test_a_plus_sign_stays_a_plus_sign(self):
        self.assertEqual(lib.query_value("/x?cursor=a+b/c%2Bd%3D", "cursor"), "a+b/c+d=")

    def test_nothing_to_extract(self):
        for link in ("", None, "/wiki/api/x", "/wiki/api/x?depth=1", 5):
            self.assertIsNone(lib.query_value(link, "cursor"), repr(link))
        self.assertEqual(lib.query_value("/wiki/api/x?cursor", "cursor"), "")
        self.assertIsNone(lib.query_value("/x?a=1#cursor=zzz", "cursor"))

    def test_the_fragment_is_cut_off(self):
        self.assertEqual(lib.query_value("/x?cursor=abc#frag", "cursor"), "abc")


class CatalogDescendants(unittest.TestCase):
    """executeRead getConfluenceContentDescendants: no stamp, a cursor in either parameter order."""

    def page(self, name):
        return lib.descendants_page(fx(name))

    def test_direct_children(self):
        items, cursor = self.page("confluence-descendants-v2-complete.json")
        self.assertEqual([(i["id"], i["parent"], i["depth"], i["type"], i["status"]) for i in items],
                         [(n, "20001", 1, "page", "current") for n in ("20002", "20003", "20004", "20005", "20006")])
        self.assertEqual(items[3]["title"], "What's in a Fixture Name?")
        self.assertIsNone(cursor)

    def test_no_item_carries_a_stamp(self):
        for name in ("confluence-descendants-v2-complete.json", "confluence-descendants-v2-depth2-complete.json",
                     "confluence-descendants-v2-page1.json", "confluence-descendants-v2-page3.json"):
            items, _ = self.page(name)
            self.assertTrue(items, name)
            self.assertEqual({i["lastModified"] for i in items}, {None}, name)

    def test_two_levels_in_pre_order(self):
        items, cursor = self.page("confluence-descendants-v2-depth2-complete.json")
        self.assertEqual([(i["id"], i["parent"], i["depth"]) for i in items][-3:],
                         [("20006", "20001", 1), ("20007", "20006", 2), ("20008", "20006", 2)])
        self.assertIsNone(cursor)

    def test_cursor_in_both_parameter_orders(self):
        items, cursor = self.page("confluence-descendants-v2-page1.json")           # depth, limit, cursor
        self.assertEqual(([i["id"] for i in items], cursor),
                         (["20002", "20003"], "eyJpZCI6IjIwMDAzIiwicGF0aCI6WzkwMDAwMDAwMSwyMTY0XX0="))
        items, cursor = self.page("confluence-descendants-v2-page2.json")           # cursor, depth, limit
        self.assertEqual(([i["id"] for i in items], cursor),
                         (["20004", "20005"], "eyJpZCI6IjIwMDA1IiwicGF0aCI6WzkwMDAwMDAwMSwyNjI4XX0="))

    def test_a_parent_and_its_first_child_share_a_page_and_the_second_child_comes_last(self):
        items, cursor = self.page("confluence-descendants-v2-page3.json")
        self.assertEqual([(i["id"], i["parent"], i["depth"]) for i in items], [("20006", "20001", 1), ("20007", "20006", 2)])
        self.assertTrue(cursor)
        items, cursor = self.page("confluence-descendants-v2-last.json")
        self.assertEqual(([(i["id"], i["parent"], i["depth"]) for i in items], cursor), ([("20008", "20006", 2)], None))

    def test_no_children(self):
        self.assertEqual(self.page("confluence-descendants-v2-empty.json"), ([], None))

    def test_the_whole_walk_reads_every_page_once(self):
        seen, cursor = [], None
        for name in ("confluence-descendants-v2-page1.json", "confluence-descendants-v2-page2.json",
                     "confluence-descendants-v2-page3.json", "confluence-descendants-v2-last.json"):
            items, cursor = self.page(name)
            seen += [i["id"] for i in items]
        self.assertEqual((seen, cursor), (["20002", "20003", "20004", "20005", "20006", "20007", "20008"], None))

    def test_the_legacy_stamped_listing_still_carries_its_stamp(self):
        items, _ = lib.descendants_page(fx("confluence-descendants.json"))
        self.assertEqual(items[0]["lastModified"], "2026-09-24T05:52:51.612Z")


class CatalogJira(unittest.TestCase):
    """Jira reads inside {"data": ...}: counts, pages, thin results, HTML bodies."""

    def test_count(self):
        self.assertEqual(lib.jira_search(fx("jira-count-data.json")), ([], None, 18))

    def test_first_page_has_a_token_and_the_last_page_none(self):
        nodes, token, total = lib.jira_search(fx("jira-search-data-page1.json"))
        self.assertEqual(([n["key"] for n in nodes], token, total),
                         (["EX-101", "EX-102"], "Zml4dHVyZSBqaXJhIHBhZ2UgdG9rZW4gb25lIG9mIHR3bw", None))
        nodes, token, total = lib.jira_search(fx("jira-search-data-page2.json"))
        self.assertEqual(([n["key"] for n in nodes], token, total), (["EX-103"], None, None))

    def test_all_mode_gives_the_total_and_the_issues(self):
        nodes, token, total = lib.jira_search(fx("jira-search-data-all.json"))
        self.assertEqual((len(nodes), total, bool(token)), (1, 18, True))

    def test_listing_entries(self):
        nodes, _, _ = lib.jira_search(fx("jira-search-data-page1.json"))
        entry = lib.jira_listing_entry(nodes[0])
        self.assertEqual((entry["key"], entry["updated"], entry["parent"], entry["summary"]),
                         ("EX-101", "2026-10-02T10:17:09.181-0500", "EX-100", "Mirror the fixture issue end to end"))
        nodes, _, _ = lib.jira_search(fx("jira-search-data-components.json"))
        self.assertEqual(lib.jira_listing_entry(nodes[0])["components"], ["Docs & Tools"])
        nodes, _, _ = lib.jira_search(fx("jira-search-data-full.json"))
        entry = lib.jira_listing_entry(nodes[0])
        self.assertEqual((entry["status"], entry["issuetype"], entry["parent"], entry["components"], entry["updated"]),
                         ("Done", "Story", "EX-100", ["Docs & Tools"], "2026-10-02T10:17:09.181-0500"))

    def test_a_thin_listing_is_reported_and_does_not_crash(self):
        nodes, token, _ = lib.jira_search(fx("jira-search-data-fields-empty.json"))
        self.assertEqual([n["key"] for n in nodes], ["EX-103", "EX-104"])
        self.assertTrue(lib.jira_listing_is_thin(nodes))
        self.assertIsNone(lib.jira_listing_entry(nodes[0])["updated"])
        full, _, _ = lib.jira_search(fx("jira-search-data-page1.json"))
        self.assertFalse(lib.jira_listing_is_thin(full))
        self.assertFalse(lib.jira_listing_is_thin([]))                                # nothing listed is not thin

    def test_issue_full_view(self):
        issue = lib.jira_issue(fx("jira-issue-data.json"))
        self.assertEqual((issue["key"], issue["id"], issue["status"], issue["issuetype"], issue["priority"], issue["parent"]),
                         ("EX-101", "10101", "Done", "Story", "Medium", "EX-100"))
        self.assertEqual((issue["components"], issue["labels"], issue["updated"]),
                         (["Docs & Tools"], [], "2026-10-02T10:17:09.151-0500"))
        self.assertEqual((issue["reporter"]["accountId"], issue["assignee"]["displayName"]),
                         ("fixture-account-1", "Ari Example"))
        self.assertTrue(issue["description"].startswith("**Goal.** Every fixture repo builds"))
        self.assertEqual(issue["comments"], [])

    def test_issue_whose_bodies_came_back_as_html_is_read_as_text(self):
        raw = fx("jira-issue-data-comments.json")
        self.assertEqual(raw["data"]["appliedContentFormat"], "html")
        issue = lib.jira_issue(raw)
        self.assertEqual([c["id"] for c in issue["comments"]], ["40001", "40002", "40003"])
        first, second, third = (c["body"] for c in issue["comments"])
        self.assertTrue(first.startswith("[~accountid:fixture-account-1] - the same note applies here"))
        self.assertIn("cc [~accountid:fixture-account-2]", first)
        self.assertNotIn("<", first + second + third)
        self.assertIn("```\n* @example/fixture-team\n/docs/ @example/docs-team\n```", second)
        self.assertIn("- First point, with a 'quoted' word.", second)
        self.assertEqual(third, "Scope: confirmed. Done: the change is merged.\n\nAcceptance Criteria:\n\n"
                                "file present: done\nreview required: done")
        self.assertEqual(issue["comments"][0]["author"]["accountId"], "fixture-account-3")
        self.assertEqual(issue["comments"][0]["created"], "2026-09-02T00:08:56.128-0500")

    def test_a_markdown_issue_is_not_run_through_the_html_reader(self):
        raw = copy.deepcopy(fx("jira-issue-data.json"))
        raw["data"]["fields"]["description"] = "a <b> c & d"
        self.assertEqual(lib.jira_issue(raw)["description"], "a <b> c & d")

    def test_thin_issue_reads_parse_with_empty_values(self):
        evidence = lib.jira_issue(fx("jira-issue-data-evidence.json"))
        self.assertEqual((evidence["key"], evidence["status"], evidence["parent"], evidence["comments"], evidence["components"]),
                         ("EX-101", "Done", "EX-100", [], []))
        compact = lib.jira_issue(fx("jira-issue-data-compact.json"))
        self.assertEqual((compact["key"], compact["summary"], compact["reporter"], compact["parent"], compact["issuetype"]),
                         ("EX-101", "Mirror the fixture issue end to end", None, "", None))

    def test_html_text_cases(self):
        self.assertEqual(lib.html_text("<p>a</p><p>b</p>"), "a\n\nb")
        self.assertEqual(lib.html_text("a<br>b"), "a\nb")
        self.assertEqual(lib.html_text("<ul><li><p>one</p></li><li>two</li></ul>after"), "- one\n- two\n\nafter")
        self.assertEqual(lib.html_text('<p>see <a href="http://x.test/p">the page</a> and <strong>this</strong></p>'),
                         "see [the page](http://x.test/p) and **this**")
        self.assertEqual(lib.html_text('<p><span data-type="mention" data-user-id="u1">@Priya Sample</span> hi</p>'),
                         "[~accountid:u1] hi")
        self.assertEqual(lib.html_text("&lt;tag&gt; &amp; &#039;q&#039;"), "<tag> & 'q'")
        self.assertEqual(lib.html_text(None), "")


class CatalogErrors(unittest.TestCase):
    """Every recorded failure reads as a status and one line; none parses as a success."""

    JSON_ERRORS = {
        "error-404-content.json": 404,
        "error-content-bad-id.json": 400,
        "error-content-missing-locator.json": 400,
        "error-executeread-unknown.json": 400,
        "error-executeread-missing-input.json": 400,
        "error-executeread-limit-too-large.json": 400,
        "error-executeread-404.json": 404,
        "error-executeread-bad-cursor.json": 400,
        "error-search-invalid-cql.json": 400,
        "error-search-unknown-field.json": 400,
        "error-search-bad-cursor.json": 400,
        "error-jira-404.json": 404,
        "error-jira-unknown-project.json": 400,
    }

    def test_the_status_of_each_error(self):
        for name, code in self.JSON_ERRORS.items():
            self.assertEqual(error_of(name)[0], code, name)

    def test_the_message_names_the_cause(self):
        self.assertIn("No content found with id", error_of("error-404-content.json")[1])
        self.assertIn("Unknown operation", error_of("error-executeread-unknown.json")[1])
        self.assertIn("contentId: Required", error_of("error-executeread-missing-input.json")[1])
        self.assertIn("less than or equal to 250", error_of("error-executeread-limit-too-large.json")[1])
        self.assertIn("Could not parse cql", error_of("error-search-invalid-cql.json")[1])
        self.assertIn("not found", error_of("error-jira-404.json")[1])

    def test_plain_text_errors_have_no_status_and_still_read(self):
        code, message = error_of("error-search-unknown-site.json")
        self.assertEqual((code, message), (None, "No cloud ID found for hostname: nosuchsite.example.invalid"))
        code, message = error_of("error-search-limit-over.json")
        self.assertIsNone(code)
        self.assertIn("Number must be less than or equal to 100 at limit", message)

    def test_an_error_text_is_not_json_or_not_a_success_shape(self):
        for name in ("error-search-unknown-site.json", "error-search-limit-over.json"):
            self.assertIsNone(lib.parse_json_text(fx(name)["error"]), name)
        for name in self.JSON_ERRORS:
            obj = lib.parse_json_text(fx(name)["error"])
            self.assertIsInstance(obj, dict, name)
            self.assertTrue(obj["error"], name)
            for parse in (lib.cql_hits, lib.descendants_page, lib.confluence_head, lib.jira_search, lib.jira_issue):
                with self.assertRaises(lib.ParseError, msg=f"{name} {parse.__name__}"):
                    parse(obj)

    def test_extra_keys_on_a_field_error_are_kept_out_of_the_message(self):
        raw = lib.parse_json_text(fx("error-search-unknown-field.json")["error"])
        self.assertIn("field", raw)
        self.assertIn("repairHint", raw)
        self.assertNotIn("repairHint", error_of("error-search-unknown-field.json")[1])


class CatalogMutations(unittest.TestCase):
    """Every ParseError path, reached by breaking one fixture."""

    def refuses(self, parse, obj, msg=""):
        with self.assertRaises(lib.ParseError, msg=msg):
            parse(obj)

    def test_confluence_head_paths(self):
        good = fx("confluence-content-full.json")
        lib.confluence_head(good)
        for label, change in (
                ("no id", lambda d: d["data"].pop("id")),
                ("no title and no body", lambda d: (d["data"].pop("title"), d["data"].pop("body"))),
                ("data is a list", lambda d: d.update(data=[d["data"]])),
                ("data is a string", lambda d: d.update(data="x")),
                ("an error object", lambda d: (d.clear(), d.update(error=True, message="m", statusCode=404)))):
            bad = copy.deepcopy(good)
            change(bad)
            self.refuses(lib.confluence_head, bad, label)
        self.refuses(lib.confluence_head, {"content": {"nodes": []}}, "empty wrapped node set")
        self.refuses(lib.confluence_head, [], "a list")
        self.refuses(lib.confluence_head, None, "none")

    def test_confluence_page_paths(self):
        for detail in ("summary", "outline"):
            bad = copy.deepcopy(fx("confluence-content-full.json"))
            bad["data"]["detail"] = detail
            self.refuses(lib.confluence_page, bad, detail)
        for kind in lib.NON_PAGE_TYPES:
            bad = copy.deepcopy(fx("confluence-content-full.json"))
            bad["data"]["type"] = kind
            self.refuses(lib.confluence_page, bad, kind)

    def test_odd_but_legal_confluence_values_do_not_crash(self):
        d = copy.deepcopy(fx("confluence-content-full.json"))
        d["data"]["metadata"]["version"]["number"] = "4"          # a string number is not trusted
        d["data"]["snapshotToken"] = 4                              # nor a numeric token
        d["data"].pop("spaceId")
        page = lib.confluence_page(d)
        self.assertEqual((page["version"], page["snapshot_token"], page["space_id"]), (None, "", ""))
        d["data"]["metadata"] = "x"
        self.assertEqual(lib.confluence_page(d)["stamp"], "")

    def test_cql_page_paths(self):
        good = fx("confluence-search-page1.json")
        lib.cql_page(good)
        for label, change in (
                ("no results", lambda d: d["data"].pop("results")),
                ("results is a dict", lambda d: d["data"].update(results={})),
                ("an error object", lambda d: (d.clear(), d.update(error=True, message="m", statusCode=400)))):
            bad = copy.deepcopy(good)
            change(bad)
            self.refuses(lib.cql_page, bad, label)
            self.refuses(lib.cql_hits, bad, label)
        self.refuses(lib.cql_page, {"unexpected": True})
        self.refuses(lib.cql_page, "text")

    def test_cql_page_tolerates_odd_hits(self):
        d = copy.deepcopy(fx("confluence-search-one.json"))
        d["data"]["results"] = ["junk", {"content": "junk", "lastModified": None, "title": "T&amp;U"}]
        d["data"]["totalSize"] = "many"
        d["data"]["_links"]["next"] = 5
        page = lib.cql_page(d)
        self.assertEqual((page["total"], page["next_cursor"], len(page["hits"])), (1, None, 1))
        self.assertEqual((page["hits"][0]["id"], page["hits"][0]["title"], page["hits"][0]["stamp"]), ("", "T&U", ""))

    def test_a_next_link_without_a_cursor_gives_none(self):
        d = copy.deepcopy(fx("confluence-search-page1.json"))
        d["data"]["_links"]["next"] = "/rest/api/search?next=true&limit=2"
        self.assertIsNone(lib.cql_page(d)["next_cursor"])

    def test_descendants_paths(self):
        good = fx("confluence-descendants-v2-page1.json")
        lib.descendants_page(good)
        for label, change in (
                ("no results", lambda d: d["data"].pop("results")),
                ("results is a string", lambda d: d["data"].update(results="x")),
                ("an error object", lambda d: (d.clear(), d.update(error=True, message="m", statusCode=404)))):
            bad = copy.deepcopy(good)
            change(bad)
            self.refuses(lib.descendants_page, bad, label)
        self.refuses(lib.descendants_page, {"unexpected": True})
        self.refuses(lib.descendants_page, [])

    def test_descendants_flags_a_node_without_an_id_and_keeps_an_unknown_type(self):
        d = copy.deepcopy(fx("confluence-descendants-v2-complete.json"))
        d["data"]["results"] = [{"title": "no id"}, "junk",
                                {"id": 20009, "type": "folder", "title": "F", "parentId": 20001, "depth": "x"}]
        items, cursor = lib.descendants_page(d)
        # An entry that cannot be read comes back with an empty id, so the engine marks the listing incomplete.
        unreadable = {"id": "", "title": "", "parent": None, "depth": None, "type": "page", "status": None,
                      "lastModified": None}
        self.assertEqual(items, [unreadable, unreadable, {"id": "20009", "title": "F", "parent": "20001",
                                                          "depth": None, "type": "folder", "status": None,
                                                          "lastModified": None}])

    def test_jira_search_paths(self):
        lib.jira_search(fx("jira-search-data-page1.json"))
        bad = copy.deepcopy(fx("jira-search-data-page1.json"))
        bad["data"]["issues"] = "x"
        self.refuses(lib.jira_search, bad, "issues is a string")
        bad["data"].pop("issues")
        self.refuses(lib.jira_search, bad, "no issues")
        self.refuses(lib.jira_search, {"error": True, "message": "m", "statusCode": 400}, "an error object")
        self.refuses(lib.jira_search, [], "a list")

    def test_jira_search_ignores_a_token_when_the_page_is_last(self):
        d = copy.deepcopy(fx("jira-search-data-page1.json"))
        d["data"]["isLast"] = True
        self.assertIsNone(lib.jira_search(d)[1])

    def test_jira_issue_paths(self):
        lib.jira_issue(fx("jira-issue-data.json"))
        for label, change in (
                ("no key", lambda d: d["data"].pop("key")),
                ("fields is a list", lambda d: d["data"].update(fields=[])),
                ("no fields", lambda d: d["data"].pop("fields")),
                ("an error object", lambda d: (d.clear(), d.update(error=True, message="m", statusCode=404)))):
            bad = copy.deepcopy(fx("jira-issue-data.json"))
            change(bad)
            self.refuses(lib.jira_issue, bad, label)
        self.refuses(lib.jira_issue, [])

    def test_the_write_parser_is_unchanged_and_still_refuses_an_error(self):
        self.refuses(lib.confluence_write, {"error": True, "message": "m", "statusCode": 400})
        self.refuses(lib.confluence_write, {"unexpected": True})


class Unwrap(unittest.TestCase):
    """The {"data": ...} envelope is peeled once, and only when it holds an object."""

    def test_unwrap_data(self):
        self.assertEqual(lib.unwrap_data({"data": {"a": 1}}), {"a": 1})
        self.assertEqual(lib.unwrap_data({"a": 1}), {"a": 1})
        self.assertEqual(lib.unwrap_data({"data": [1]}), {"data": [1]})
        self.assertEqual(lib.unwrap_data({"data": None, "x": 1}), {"data": None, "x": 1})
        self.assertEqual(lib.unwrap_data([1]), [1])
        self.assertIsNone(lib.unwrap_data(None))

    def test_jira_enveloped_and_flat_give_the_same_parse(self):
        for parse, name in ((lib.jira_search, "jira-search-data-page1.json"), (lib.jira_issue, "jira-issue-data.json"),
                            (lib.jira_search, "jira-count-data.json")):
            raw = fx(name)
            self.assertEqual(parse(raw), parse(raw["data"]), name)

    def test_confluence_enveloped_and_flat_give_the_same_parse(self):
        for parse, name in ((lib.confluence_page, "confluence-content-full.json"),
                            (lib.cql_page, "confluence-search-page2.json"),
                            (lib.descendants_page, "confluence-descendants-v2-page2.json")):
            raw = fx(name)
            self.assertEqual(parse(raw), parse(raw["data"]), name)

    def test_the_wrapped_legacy_envelope_inside_data_is_also_read(self):
        legacy = fx("confluence-descendants-wrapped.json")
        self.assertEqual(lib.descendants_page({"data": legacy}), lib.descendants_page(legacy))


class DottedKeys(unittest.TestCase):
    """KEY_PARAMS with dotted paths, match_key walking them."""

    def test_the_key_table_is_the_contract(self):
        self.assertEqual(lib.KEY_PARAMS, {
            "getConfluenceContent": ("content_id",),
            "searchConfluence": ("cql", "cursor"),
            "executeRead": ("name", "inputs.contentId", "inputs.cursor"),
            "getJiraIssue": ("issueIdOrKey",),
            "searchJiraIssuesUsingJql": ("jql", "searchResultMode", "nextPageToken"),
            "createConfluenceContent": ("title", "parent.parentContentId"),
            "updateConfluenceContent": ("contentId",),
        })
        for old in ("getConfluencePage", "getConfluencePageDescendants", "searchConfluenceUsingCql",
                    "createConfluencePage", "updateConfluencePage"):
            self.assertNotIn(old, lib.KEY_PARAMS)

    def test_dotted_paths_walk_nested_objects(self):
        params = {"cloudId": "x", "name": "getConfluenceContentDescendants",
                  "inputs": {"contentId": "20001", "depth": 10, "limit": 250}}
        self.assertEqual(lib.match_key("executeRead", params),
                         "executeRead|name=getConfluenceContentDescendants|inputs.contentId=20001|inputs.cursor=")
        params["inputs"]["cursor"] = "abc=="
        self.assertEqual(lib.match_key("executeRead", params),
                         "executeRead|name=getConfluenceContentDescendants|inputs.contentId=20001|inputs.cursor=abc==")
        self.assertEqual(lib.match_key("createConfluenceContent",
                                       {"title": "T  x", "parent": {"parentContentId": "20001"},
                                        "body": {"format": "markdown", "value": "b"}}),
                         "createConfluenceContent|title=T x|parent.parentContentId=20001")

    def test_a_missing_or_non_object_level_gives_the_empty_string(self):
        self.assertEqual(lib.match_key("executeRead", {}), "executeRead|name=|inputs.contentId=|inputs.cursor=")
        self.assertEqual(lib.match_key("executeRead", {"name": "n", "inputs": "text"}),
                         "executeRead|name=n|inputs.contentId=|inputs.cursor=")
        self.assertEqual(lib.match_key("executeRead", {"name": "n", "inputs": None}),
                         "executeRead|name=n|inputs.contentId=|inputs.cursor=")
        self.assertEqual(lib.match_key("createConfluenceContent", {"title": "T", "parent": [1]}),
                         "createConfluenceContent|title=T|parent.parentContentId=")
        self.assertEqual(lib.match_key("executeRead", None), "executeRead|name=|inputs.contentId=|inputs.cursor=")

    def test_a_number_and_a_null_inside_the_path(self):
        self.assertEqual(lib.match_key("executeRead", {"name": "n", "inputs": {"contentId": 20001, "cursor": None}}),
                         "executeRead|name=n|inputs.contentId=20001|inputs.cursor=")

    def test_flat_keys_still_work_and_an_unknown_tool_has_no_parameters(self):
        self.assertEqual(lib.match_key("getConfluenceContent", {"cloudId": "x", "content_id": "20003", "detail": "full"}),
                         "getConfluenceContent|content_id=20003")
        self.assertEqual(lib.match_key("searchConfluence", {"cql": "id  = 1", "limit": 100}),
                         "searchConfluence|cql=id = 1|cursor=")
        self.assertEqual(lib.match_key("updateConfluenceContent", {"contentId": "20003", "snapshotToken": "v:4"}),
                         "updateConfluenceContent|contentId=20003")
        self.assertEqual(lib.match_key("executeWrite", {"name": "x"}), "executeWrite")
        self.assertEqual(lib.match_key("getConfluencePage", {"pageId": "1"}), "getConfluencePage")      # no old names

    def test_param_at(self):
        self.assertEqual(lib.param_at({"a": {"b": {"c": 1}}}, "a.b.c"), 1)
        self.assertEqual(lib.param_at({"a": {"b": 1}}, "a.b"), 1)
        self.assertIsNone(lib.param_at({"a": {"b": 1}}, "a.b.c"))
        self.assertIsNone(lib.param_at({"a": 1}, "x.y"))
        self.assertIsNone(lib.param_at({"a.b": 1}, "a.b"))                           # a dot always means a level

    def test_the_hook_capture_copy_uses_the_same_walk(self):
        cap = fakes.capture
        for tool, params in (("executeRead", {"name": "n", "inputs": {"contentId": "1", "cursor": "c"}}),
                             ("executeRead", {"name": "n"}),
                             ("createConfluenceContent", {"title": "T", "parent": {"parentContentId": "9"}}),
                             ("getConfluenceContent", {"content_id": "2"})):
            self.assertEqual(cap.match_key(tool, params), lib.match_key(tool, params), (tool, params))


class Tripwire(EngineCase):
    """The tripwire reads only the count: the hits' stamps are never parsed."""

    def answer_count(self, total, hits=True):
        """Answer the tripwire (limit 1) with a count, and a hit whose stamp is not a date at all."""
        real = self.fake.do_searchConfluence

        def fake_search(params):
            if params.get("limit") == 1:
                nodes = [{"content": {"id": "20003", "type": "page", "status": "current", "title": "x"},
                          "lastModified": "not a date at all"}][:total] if hits else []
                return json.dumps({"data": {"results": nodes, "size": len(nodes), "totalSize": total,
                                            "_links": {"base": fakes.BASE}}})
            return real(params)
        self.fake.do_searchConfluence = fake_search

    def test_a_count_above_zero_sweeps_and_zero_does_not(self):
        self.sync()
        self.later(hours=2)
        self.answer_count(1)
        n = len(self.fake.calls)
        self.sync()
        self.assertIn("executeRead", self.tools(n))
        self.later(hours=2)
        self.answer_count(0)
        n = len(self.fake.calls)
        self.sync()
        self.assertEqual(self.tools(n), ["searchConfluence", "searchJiraIssuesUsingJql"])

    def test_the_count_is_totalSize_not_the_number_of_hits(self):
        self.sync()
        self.later(hours=2)
        self.answer_count(3, hits=False)                     # limit 1 and no hit listed, but the total says 3
        n = len(self.fake.calls)
        self.sync()
        self.assertIn("executeRead", self.tools(n))


class RootAsAnOrdinaryHit(EngineCase):
    """The root page is one more search hit: its stamp is exact, from the search and from the body read, and the
    content hash decides every write. Nothing friendly is ever stored."""

    def stamps(self, binding="wiki"):
        return {iid: it.get("remote_modified") for iid, it in self.items(binding).items()}

    def test_no_friendly_string_is_stored(self):
        self.sync()
        stamps = self.stamps()
        self.assertEqual(stamps["20001"], "2026-08-20T10:00:00.000Z")       # the root's own exact stamp
        self.assertTrue(all(EXACT.match(s) for s in stamps.values()), stamps)
        self.assertIn('\nremote_modified: "2026-08-20T10:00:00.000Z"\n', fakes.read(self.project, HUB))
        self.assertEqual(stamps["20002"], "2026-09-24T05:52:51.612Z")        # the page's exact stamp

    def test_a_hit_fetches_the_root_and_the_hash_decides(self):
        self.sync()
        before = fakes.read(self.project, HUB)
        self.later(hours=2)
        self.fake.touch_page("20001", minutes_ago=10)                       # stamp moves, content does not
        n = len(self.fake.calls)
        self.sync()
        self.assertIn(("getConfluenceContent", "20001"), [(t, p.get("content_id")) for t, p in self.fake.calls[n:]])
        self.assertIn("1 unchanged-stamp", self.report())
        self.assertEqual(fakes.read(self.project, HUB), before)
        self.later(hours=2)
        self.fake.edit_page("20001", body="# Example Hub\n\nEdited.", minutes_ago=10)
        self.sync()
        self.assertIn(f"- UPDATED {HUB} · confluence 20001", self.report())

    def test_a_same_day_edit_is_not_missed_when_only_a_day_is_recorded(self):
        """An older docsync could hold only the day of the root's last change. A second edit that day is
        fetched now; comparing days would have missed it."""
        self.sync()
        path = os.path.join(self.project, ".docsync", "state.json")
        st = fakes.state(self.project)
        wiki = st["bindings"]["wiki"]
        wiki["items"]["20001"]["remote_modified"] = "2026-10-01"
        for key in ("root_fetched_at", "watermark", "last_sweep"):
            wiki.pop(key, None)
        lib.write_json_atomic(path, st, sort_keys=True)
        self.later(hours=3)
        self.fake.edit_page("20001", body="# Example Hub\n\nA second edit today.", minutes_ago=10)
        self.sync()
        self.assertIn(f"- UPDATED {HUB} · confluence 20001", self.report())
        self.assertEqual(self.stamps()["20001"], "2026-10-01T14:50:00.000Z")   # now an exact stamp

    def test_adopt_no_longer_writes_root_fetched_at_and_an_old_value_is_left_alone(self):
        self.sync()
        os.unlink(os.path.join(self.project, ".docsync", "state.json"))
        fakes.cli(self.project, "adopt", os.path.join(self.project, "docs"), "--binding", "wiki")
        wiki = fakes.state(self.project)["bindings"]["wiki"]
        self.assertNotIn("root_fetched_at", wiki)
        self.assertEqual(wiki["items"]["20001"]["state"], "FRESH")
        st = fakes.state(self.project)
        st["bindings"]["wiki"]["root_fetched_at"] = "2026-09-01T00:00:00Z"      # a state file of an older release
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "state.json"), st, sort_keys=True)
        self.later(hours=2)
        self.sync()
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["root_fetched_at"], "2026-09-01T00:00:00Z")

    def test_an_adopted_capture_of_the_root_keeps_the_date_rule(self):
        """A capture taken after the root's last change stays as it is: fetching it would rewrite it."""
        project = fakes.make_project(self.tmp.name + "/adopt", bindings=[
            {"name": "wiki", "source": "confluence", "root": "20001", "area": "ex", "feature_from": "depth1"}])
        rel = "notes/hub.md"
        os.makedirs(os.path.join(project, "notes"))
        text = '---\nconfluence-id: "20001"\nlast-modified: 2026-08-20\ncaptured: 2026-09-01\n---\n# Hub\n\nCaptured.\n'
        with open(os.path.join(project, "notes", "hub.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        code, out = fakes.cli(project, "adopt", os.path.join(project, "notes"), "--binding", "wiki")
        self.assertEqual(code, 0, out)
        n = len(self.fake.calls)
        fakes.run_sync(project, self.fake)
        self.assertNotIn(("getConfluenceContent", "20001"), [(t, p.get("content_id")) for t, p in self.fake.calls[n:]])
        self.assertEqual(fakes.read(project, rel), text)


class FriendlySearchStamps(EngineCase):
    """A search answered in the legacy wrapped shape, with friendly stamps: nothing friendly is stored, and every
    hit is read because a friendly stamp cannot order two edits; the content hash then decides the write."""

    FRIENDLY_STAMPS = {"20001": "Aug 20, 2026", "20002": "Sep 24, 2026", "20003": "yesterday at 1:37 PM",
                       "20004": "about an hour ago", "20005": "Aug 13, 2026"}

    def setUp(self):
        super().setUp()
        real = self.fake.do_searchConfluence

        def wrapped(params):
            if params.get("limit") == 1:
                return real(params)
            data = json.loads(real(params))["data"]
            nodes = [{"id": r["content"]["id"], "type": "page", "status": "current", "title": r["content"]["title"],
                      "lastModified": self.FRIENDLY_STAMPS.get(r["content"]["id"], "Aug 13, 2026")}
                     for r in data["results"]]
            return json.dumps({"content": {"totalCount": data["totalSize"], "nodes": nodes}})
        self.fake.do_searchConfluence = wrapped

    def test_first_pull_stores_no_friendly_stamp(self):
        final, _ = self.sync()
        self.assertEqual(final["summary"], "Totals: 7 new, 1 to review. 11 calls, 7 bodies.")
        self.assertTrue(all(EXACT.match(it["remote_modified"]) for it in self.items("wiki").values()))

    def test_every_hit_is_read_again_and_the_hash_decides(self):
        self.sync()
        before = {rel: fakes.read(self.project, rel) for rel in (HUB, REQ, DESIGN)}
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync("--force-sweep")
        fetched = sorted(p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent")
        self.assertEqual(fetched, ["20001", "20002", "20003", "20004", "20005"])
        self.assertIn("5 unchanged-stamp", final["summary"])
        for rel, text in before.items():
            self.assertEqual(fakes.read(self.project, rel), text)          # the hash decided: no write
        self.assertTrue(all(EXACT.match(it["remote_modified"]) for it in self.items("wiki").values()))


class AuthFailures(EngineCase):
    """A 401 or 403 is UNREACHABLE or a binding error with the /mcp hint, never GONE; only a 404 is GONE."""

    HINT = "re-authenticate the Atlassian MCP in /mcp"

    def test_403_on_the_structure_listing_marks_nothing_gone(self):
        self.sync()
        st_before = fakes.state(self.project)["bindings"]["wiki"]
        self.later(hours=2)
        self.fake.errors[("executeRead", "20001")] = 403
        final, _ = self.sync("--force-sweep")
        report = self.report()
        self.assertIn("- ERROR binding wiki: executeRead failed: 403", report)
        self.assertIn("; " + self.HINT, report)
        self.assertTrue(final["summary"].endswith(lib.AUTH_SUMMARY))
        self.assertNotIn("GONE", report)
        wiki = fakes.state(self.project)["bindings"]["wiki"]
        self.assertEqual(wiki["watermark"], st_before["watermark"])           # the window is read again next time
        self.assertEqual({it["state"] for it in wiki["items"].values()}, {"FRESH"})

    def test_a_plain_text_403_on_a_body_is_unreachable_and_retried(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20002", body="Changed.", minutes_ago=10)
        self.fake.text_errors[("getConfluenceContent", "20002")] = "403 The app is not installed on this instance"
        self.sync()
        self.assertIn(f"- UNREACHABLE {REQ} · confluence 20002 · permission lost or the app has no access: 403",
                      self.report())
        self.assertIn(self.HINT, self.report())
        self.assertNotIn("TRUNCATED", self.report())
        self.assertNotIn("GONE", self.report())
        del self.fake.text_errors[("getConfluenceContent", "20002")]
        self.later(hours=2)
        self.sync()
        self.assertIn(f"- UPDATED {REQ} · confluence 20002", self.report())

    def test_401_on_a_jira_body_is_unreachable_and_only_404_is_gone(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_issue("EX-101", summary="Changed", minutes_ago=10)
        self.fake.edit_issue("EX-102", summary="Changed too", minutes_ago=10)
        self.fake.errors[("getJiraIssue", "EX-101")] = 401
        self.fake.errors[("getJiraIssue", "EX-102")] = 404
        self.sync()
        report = self.report()
        self.assertIn(f"- UNREACHABLE {EX101} · jira EX-101 · permission lost or the app has no access: 401", report)
        self.assertIn("- GONE docs/ex/issues/jira/EX-102.md · jira EX-102 · the fetch answered 404", report)
        self.assertEqual(self.items("issues")["EX-101"]["state"], "UNREACHABLE")


if __name__ == "__main__":
    unittest.main()
