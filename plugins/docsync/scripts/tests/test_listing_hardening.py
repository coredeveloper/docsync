"""Hardening of the catalog read path against odd server answers."""
import json
import os
import time
import unittest

import fakes
import docsync_lib as lib
from test_engine import EngineCase


def tamper(fake, tool, edit):
    """Wrap the fake's handler for tool: edit(data, params) changes the {"data": ...} answer in place."""
    name = "do_" + tool
    original = getattr(fake, name)

    def wrapped(params):
        data = json.loads(original(params))["data"]
        edit(data, params)
        return json.dumps({"data": data})

    setattr(fake, name, wrapped)


class TrailingLineFeed(EngineCase):
    def test_the_patterns_refuse_a_trailing_line_feed(self):
        for pattern, good in ((lib.PAGE_ID, "20002"), (lib.SAFE_TOKEN, "AAAA"), (lib.ISSUE_KEY, "EX-1"),
                              (lib.SPACE_REF, "EX")):
            self.assertTrue(pattern.match(good))
            self.assertIsNone(pattern.match(good + "\n"), pattern.pattern)

    def test_a_tree_id_with_a_line_feed_is_never_planned_or_kept(self):
        def edit(data, params):
            data["results"].append({"id": "20077\n", "status": "current", "title": "x", "parentId": "20001",
                                    "depth": 1, "type": "page", "childPosition": 9})

        tamper(self.fake, "executeRead", edit)
        final, steps = self.sync()
        params = json.dumps([c["params"] for s in steps for c in s.get("calls", [])])
        self.assertNotIn("20077", params)
        self.assertNotIn("20077", json.dumps(fakes.state(self.project)))
        self.assertIn("an id that is not a page id; skipped", self.report())

    def test_a_real_page_id_with_a_line_feed_does_not_make_the_page_gone(self):
        self.sync()
        self.later(days=2)

        def edit(data, params):
            for r in data["results"]:
                if r["id"] == "20002":
                    r["id"] = "20002\n"

        tamper(self.fake, "executeRead", edit)
        self.sync()
        self.assertNotIn("- GONE", self.report())
        self.assertEqual(self.items("wiki")["20002"]["state"], "FRESH")
        self.assertIn("GONE detection skipped", self.report())

    def test_a_cursor_with_a_line_feed_is_not_passed_back(self):
        def edit(data, params):
            data["_links"]["next"] = "/wiki/api/v2/agentic/content/20001/descendants?cursor=AAAA%0A"

        tamper(self.fake, "executeRead", edit)
        final, steps = self.sync()
        cursors = [(c["params"].get("inputs") or {}).get("cursor") for s in steps for c in s.get("calls", [])]
        self.assertNotIn("AAAA\n", cursors)
        self.assertIn("listing treated as incomplete", self.report())

    def test_a_search_hit_id_with_a_line_feed_leaves_the_root_alone(self):
        self.sync()
        self.later(days=2)

        def edit(data, params):
            for r in data["results"]:
                r["content"]["id"] = r["content"]["id"] + "\n"

        tamper(self.fake, "searchConfluence", edit)
        self.sync()
        self.assertEqual(self.items("wiki")["20001"]["state"], "FRESH")
        self.assertNotIn("the root page is no longer found", self.report())


class ShortSearchKeepsTheRoot(EngineCase):
    def test_a_search_that_skips_its_hits_does_not_mark_the_root_gone(self):
        self.sync()
        self.later(days=2)                                       # a scheduled sweep: unfiltered search

        def edit(data, params):
            for r in data["results"]:
                r["content"]["id"] = "not-an-id"

        tamper(self.fake, "searchConfluence", edit)
        self.sync()
        report = self.report()
        self.assertEqual(self.items("wiki")["20001"]["state"], "FRESH")
        self.assertNotIn("the root page is no longer found", report)
        self.assertIn("the search returned 0 of 5 pages", report)
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["last_sweep"], "2026-10-01T12:00:00Z")


class UnreadableTreeEntries(EngineCase):
    def test_an_entry_without_an_id_makes_the_listing_incomplete(self):
        self.sync()
        self.later(days=2)

        def edit(data, params):
            for r in data["results"]:
                r.pop("id")

        tamper(self.fake, "executeRead", edit)
        self.sync()
        report = self.report()
        self.assertNotIn("- GONE", report)
        self.assertIn("GONE detection skipped", report)
        for iid in ("20002", "20003", "20004", "20005"):
            self.assertEqual(self.items("wiki")[iid]["state"], "FRESH", iid)
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["watermark"], "2026-10-01T12:00:00Z")

    def test_one_entry_without_an_id_keeps_the_page_it_stood_for(self):
        self.sync()
        self.later(days=2)

        def edit(data, params):
            for r in data["results"]:
                if r["id"] == "20004":
                    r.pop("id")

        tamper(self.fake, "executeRead", edit)
        self.sync()
        self.assertNotIn("- GONE", self.report())
        self.assertEqual(self.items("wiki")["20004"]["state"], "FRESH")

    def test_a_row_that_is_not_an_object_makes_the_listing_incomplete(self):
        self.sync()
        self.later(days=2)
        tamper(self.fake, "executeRead", lambda data, params: data["results"].append("not an object"))
        self.sync()
        self.assertNotIn("- GONE", self.report())
        self.assertIn("GONE detection skipped", self.report())

    def test_an_entry_without_a_parent_never_moves_a_file(self):
        lib.config_set(self.project, "apply_moves", "true")
        self.sync()
        self.later(days=2)
        before = self.snapshot()
        parents = {k: v["parent_id"] for k, v in self.items("wiki").items()}

        def edit(data, params):
            for r in data["results"]:
                r.pop("parentId", None)

        tamper(self.fake, "executeRead", edit)
        self.sync()
        self.assertNotIn("- MOVED", self.report())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual({k: v["parent_id"] for k, v in self.items("wiki").items()}, parents)

    def test_the_parser_gives_none_for_a_missing_parent(self):
        items, _ = lib.descendants_page({"data": {"results": [{"id": "20002", "type": "page", "title": "A"}],
                                                  "_links": {}}})
        self.assertIsNone(items[0]["parent"])


class EndlessListings(EngineCase):
    def assert_ended_incomplete(self, final, steps):
        self.assertEqual(final["status"], "done", final)
        self.assertLess(len(steps), 40)
        self.assertFalse(os.path.exists(os.path.join(self.project, ".docsync", "active-run.json")))
        report = self.report()
        self.assertNotIn("- GONE", report)
        self.assertIn("cursor repeats", report)

    def test_a_tree_cursor_that_never_changes_ends_the_listing(self):
        self.sync()
        self.later(days=2)
        original = self.fake.do_executeRead

        def same_cursor(params):
            inputs = {k: v for k, v in params["inputs"].items() if k != "cursor"}
            data = json.loads(original(dict(params, inputs=inputs)))["data"]
            data["_links"] = {"next": "/wiki/api/v2/agentic/content/20001/descendants?cursor=SAME&depth=10&limit=250"}
            return json.dumps({"data": data})

        self.fake.do_executeRead = same_cursor
        final, steps = self.sync()
        self.assert_ended_incomplete(final, steps)
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["last_sweep"], "2026-10-01T12:00:00Z")
        self.assertEqual(self.items("wiki")["20005"]["state"], "FRESH")

    def test_a_search_cursor_that_never_changes_ends_the_listing(self):
        self.sync()
        self.later(days=2)
        original = self.fake.do_searchConfluence

        def same_cursor(params):
            data = json.loads(original({k: v for k, v in params.items() if k != "cursor"}))["data"]
            data["_links"]["next"] = "/rest/api/search?next=true&cursor=SAME&limit=100"
            data["totalSize"] = 500
            return json.dumps({"data": data})

        self.fake.do_searchConfluence = same_cursor
        final, steps = self.sync()
        self.assert_ended_incomplete(final, steps)
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["last_sweep"], "2026-10-01T12:00:00Z")

    def test_a_jira_token_that_never_changes_ends_the_listing(self):
        self.sync()
        self.later(days=2)
        original = self.fake.do_searchJiraIssuesUsingJql

        def same_token(params):
            data = json.loads(original({k: v for k, v in params.items() if k != "nextPageToken"}))["data"]
            if params.get("searchResultMode") != "count":
                data["nextPageToken"] = "SAME"
                data["isLast"] = False
            return json.dumps({"data": data})

        self.fake.do_searchJiraIssuesUsingJql = same_token
        final, steps = self.sync()
        self.assert_ended_incomplete(final, steps)

    def test_the_page_bound_is_a_constant_far_above_a_real_tree(self):
        self.assertGreaterEqual(lib.LISTING_PAGE_LIMIT * lib.DESCENDANTS_LIMIT, 100000)


class EmailScrubIsLinear(unittest.TestCase):
    def test_a_long_run_without_an_at_sign_scrubs_fast(self):
        for text in ("A" * 300000, "a." * 150000, "a@" + "a" * 300000, "a@" * 150000):
            started = time.time()
            lib.strip_emails(text)
            self.assertLess(time.time() - started, 2.0)

    def test_an_address_still_goes(self):
        self.assertEqual(lib.strip_emails("write to jordan.fixture@example.com now"),
                         "write to (email removed) now")


if __name__ == "__main__":
    unittest.main()
