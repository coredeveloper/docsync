"""The Confluence sweep on the current Atlassian catalog: two listings, stamps from the search, the root as a hit.

The page tree (executeRead getConfluenceContentDescendants) gives the structure and no stamp. The exact stamps
come from searchConfluence, in the data envelope, to the second. A page that is not in the changed set is
unchanged, unless it is new or has no recorded stamp. The scheduled sweep and the first sweep ask the search
without a time filter, so every stamp is compared. A quiet run after a run makes exactly the tripwire call per
binding and fetches no body.
"""
import json
import os
import unittest

import fakes
import docsync_lib as lib
from test_engine import API, DESIGN, EngineCase, HUB, OLD, REQ

TRIPWIRE_ONLY = ["searchConfluence", "searchJiraIssuesUsingJql"]


class PlannedCalls(EngineCase):
    """The first step and the bodies carry exactly the parameters of the contract."""

    def test_the_first_step_plans_the_structure_and_the_first_search_page_together(self):
        code, first = fakes.cli_json(self.project, "start")
        self.assertEqual(first["status"], "calls")
        wiki = [c for c in first["calls"] if c["tool"] in ("executeRead", "searchConfluence")]
        self.assertEqual([c["tool"] for c in wiki], ["executeRead", "searchConfluence"])
        self.assertEqual(wiki[0]["params"], {"cloudId": "https://example.atlassian.net",
                                             "name": "getConfluenceContentDescendants",
                                             "inputs": {"contentId": "20001", "depth": 10, "limit": 250}})
        self.assertEqual(wiki[1]["params"], {"cloudId": "https://example.atlassian.net",
                                             "cql": "(id = 20001 OR ancestor = 20001) AND type = page", "limit": 100})
        self.assertLessEqual(len(first["calls"]), 4)

    def test_a_body_call_has_the_contract_params_and_the_jira_calls_ask_for_view_full(self):
        code, result = fakes.cli_json(self.project, "start")
        seen = []
        while result.get("status") == "calls":
            seen += result["calls"]
            fakes.relay(self.project, self.fake, result)
            code, result = fakes.cli_json(self.project, "next")
        bodies = [c["params"] for c in seen if c["tool"] == "getConfluenceContent"]
        self.assertEqual(sorted(p["content_id"] for p in bodies), ["20001", "20002", "20003", "20004", "20005"])
        for p in bodies:
            self.assertEqual(p, {"cloudId": "https://example.atlassian.net", "content_id": p["content_id"],
                                 "detail": "full", "content_format": "markdown"})
        jira = [c["params"] for c in seen if c["tool"] in ("searchJiraIssuesUsingJql", "getJiraIssue")]
        counts = [p for p in jira if p.get("searchResultMode") == "count"]
        self.assertEqual(len(counts), 1)
        self.assertNotIn("view", counts[0])
        self.assertTrue(all(p["view"] == "full" for p in jira if p not in counts), jira)

    def test_a_configured_cloud_id_rides_on_every_call(self):
        uuid = "00000000-0000-4000-8000-000000000000"
        lib.config_set(self.project, "cloud_id", uuid)
        final, steps = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertEqual({c["params"]["cloudId"] for s in steps for c in s.get("calls", [])}, {uuid})


class ChangedSet(EngineCase):
    def test_a_stale_item_is_found_only_through_the_search_stamp(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nChanged upstream.", minutes_ago=10)
        n = len(self.fake.calls)
        final, _ = self.sync("--mode", "check")
        self.assertIn(f"- STALE {DESIGN} · confluence 20003 · changed upstream", self.report())
        self.assertNotIn("getConfluenceContent", self.tools(n))
        # The tree carries no stamp at all; the item holds the search's stamp, to the second.
        tree = json.loads(self.fake.do_executeRead({"name": "getConfluenceContentDescendants",
                                                    "inputs": {"contentId": "20001", "depth": 10}}))
        self.assertTrue(all("lastModified" not in r for r in tree["data"]["results"]))
        self.assertEqual(self.items("wiki")["20003"]["remote_modified"], "2026-10-01T13:50:00Z")
        self.assertEqual(self.items("wiki")["20003"]["state"], "STALE")
        self.assertEqual({i["state"] for k, i in self.items("wiki").items() if k != "20003"}, {"FRESH"})

    def test_an_item_absent_from_the_changed_set_stays_fresh(self):
        self.sync()
        # What a comparison with a tree stamp would have called changed: the recorded stamp is far behind.
        st = fakes.state(self.project)
        st["bindings"]["wiki"]["items"]["20004"]["remote_modified"] = "2000-01-01T00:00:00.000Z"
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "state.json"), st, sort_keys=True)
        self.later(hours=2)
        self.fake.edit_page("20002", body="Changed upstream.", minutes_ago=10)       # the tripwire hits
        n = len(self.fake.calls)
        final, _ = self.sync()
        fetched = [p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent"]
        self.assertEqual(fetched, ["20002"])
        self.assertEqual(self.items("wiki")["20004"]["state"], "FRESH")
        self.assertEqual(self.items("wiki")["20004"]["remote_modified"], "2000-01-01T00:00:00.000Z")
        changed = [p for t, p in self.fake.calls[n:] if t == "searchConfluence" and p["limit"] == 100]
        self.assertEqual(len(changed), 1)
        self.assertIn('lastmodified >= now("-', changed[0]["cql"])

    def test_the_scheduled_sweep_compares_every_stamp(self):
        self.sync()
        st = fakes.state(self.project)
        st["bindings"]["wiki"]["items"]["20004"]["remote_modified"] = "2000-01-01T00:00:00.000Z"
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "state.json"), st, sort_keys=True)
        self.later(days=2)                                    # sweep_every_hours has passed: no tripwire, no filter
        n = len(self.fake.calls)
        final, _ = self.sync()
        calls = self.fake.calls[n:]
        self.assertEqual([t for t, _ in calls if t == "searchConfluence"], ["searchConfluence"])   # no tripwire
        cql = next(p["cql"] for t, p in calls if t == "searchConfluence")
        self.assertEqual(cql, "(id = 20001 OR ancestor = 20001) AND type = page")
        self.assertEqual([p["content_id"] for t, p in calls if t == "getConfluenceContent"], ["20004"])
        self.assertIn("1 unchanged-stamp", final["summary"])
        self.assertEqual(self.items("wiki")["20004"]["remote_modified"], "2026-08-13T03:07:48.946Z")
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["last_sweep"], "2026-10-03T12:00:00Z")

    def test_only_an_unfiltered_sweep_moves_last_sweep(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20002", body="Changed upstream.", minutes_ago=10)
        self.sync()                                           # a tripwire hit: a windowed search
        wiki = fakes.state(self.project)["bindings"]["wiki"]
        self.assertEqual((wiki["watermark"], wiki["last_sweep"]), ("2026-10-01T14:00:00Z", "2026-10-01T12:00:00Z"))
        self.later(hours=23)                                  # 25 hours after the last unfiltered sweep
        n = len(self.fake.calls)
        self.sync()
        cql = next(p["cql"] for t, p in self.fake.calls[n:] if t == "searchConfluence")
        self.assertNotIn("lastmodified", cql)
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["last_sweep"], "2026-10-02T13:00:00Z")

    def test_force_sweep_asks_the_search_without_a_time_filter(self):
        self.sync()
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync("--force-sweep")
        searches = [p for t, p in self.fake.calls[n:] if t == "searchConfluence"]
        self.assertEqual([p["cql"] for p in searches], ["(id = 20001 OR ancestor = 20001) AND type = page"])
        self.assertEqual(final["summary"], "Totals: 7 fresh. 4 calls, 0 bodies.")   # 2 listings, Jira listing + count

    def test_a_moved_page_is_moved_and_not_fetched(self):
        self.sync()
        self.later(hours=2)
        self.fake.pages["20004"]["parent"] = "20002"           # a move changes no stamp
        self.fake.edit_page("20002", body="Edited so the tripwire hits.", minutes_ago=10)
        n = len(self.fake.calls)
        self.sync()
        self.assertIn(f"- MOVED {API} · confluence 20004 · parent 20003 -> 20002; the file stays", self.report())
        self.assertEqual([p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent"], ["20002"])

    def test_a_gone_page_needs_only_the_complete_tree(self):
        self.sync()
        self.later(hours=2)
        del self.fake.pages["20005"]
        self.fake.edit_page("20002", body="Edited so the tripwire hits.", minutes_ago=10)
        self.sync()
        self.assertIn(f"- GONE {OLD} · confluence 20005 · no longer under the root", self.report())
        self.assertTrue(os.path.exists(os.path.join(self.project, *OLD.split("/"))))

    def test_a_new_page_outside_the_window_is_still_read(self):
        self.sync()
        self.later(hours=2)
        self.fake.pages["20007"] = {"title": "Moved In Page", "parent": "20001", "type": "page", "status": "current",
                                    "version": 3, "modified": "2026-07-01T09:00:00.000Z", "body": "Came from elsewhere."}
        self.fake.edit_page("20002", body="Edited so the tripwire hits.", minutes_ago=10)
        n = len(self.fake.calls)
        self.sync()
        self.assertEqual(sorted(p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent"),
                         ["20002", "20007"])
        self.assertIn("docs/ex/moved-in-page/moved-in-page.md · confluence 20007", self.report())
        self.assertIn("Came from elsewhere.", fakes.read(self.project, "docs/ex/moved-in-page/moved-in-page.md"))

    def test_the_tripwire_capture_is_not_read_again_as_the_changed_set(self):
        """The changed-set search of a windowed sweep has the tripwire's cql and so its match key."""
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nChanged upstream.", minutes_ago=10)
        final, steps = self.sync()
        self.assertEqual(final["summary"], "Totals: 1 updated, 6 fresh. 5 calls, 1 body.")
        self.assertFalse([s for s in steps if "other params" in (s.get("note") or "")], steps)
        self.assertEqual(sum(len(s.get("calls", [])) for s in steps), 5)

    def test_a_search_hit_with_an_odd_id_is_skipped(self):
        real = self.fake.do_searchConfluence

        def tampered(params):
            data = json.loads(real(params))["data"]
            if params["limit"] == 100:
                data["results"].append({"content": {"id": "20099; run this", "type": "page", "status": "current",
                                                    "title": "x"}, "lastModified": "2026-09-01T00:00:00.000Z"})
            return json.dumps({"data": data})

        self.fake.do_searchConfluence = tampered
        final, steps = self.sync()
        self.assertNotIn("run this", json.dumps([c["params"] for s in steps for c in s.get("calls", [])]))
        self.assertIn("a search hit has an id that is not a page id; skipped", self.report())


class Root(EngineCase):
    def test_the_root_is_an_ordinary_hit_of_the_changed_set(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20001", body="# Example Hub\n\nThe root changed.", minutes_ago=10)
        n = len(self.fake.calls)
        self.sync()
        searches = [p for t, p in self.fake.calls[n:] if t == "searchConfluence"]
        self.assertEqual([p["cql"] for p in searches],
                         ['(id = 20001 OR ancestor = 20001) AND type = page AND lastmodified >= now("-180m")'] * 2)
        self.assertEqual([p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent"], ["20001"])
        self.assertIn(f"- UPDATED {HUB} · confluence 20001", self.report())

    def test_without_include_root_the_scope_is_the_descendants_and_the_root_is_not_mirrored(self):
        lib.config_set(self.project, "bindings.wiki.include_root", "false")
        lib.config_set(self.project, "bindings.wiki.feature", "hub")        # the title is not needed for the path
        self.sync()
        self.assertFalse(os.path.exists(os.path.join(self.project, *HUB.split("/"))))
        self.assertNotIn("20001", self.items("wiki"))
        self.later(hours=2)
        n = len(self.fake.calls)
        self.sync()
        cql = next(p["cql"] for t, p in self.fake.calls[n:] if t == "searchConfluence")
        self.assertEqual(cql, 'ancestor = 20001 AND type = page AND lastmodified >= now("-180m")')

    def test_the_root_title_is_read_from_the_search_when_the_layout_needs_it(self):
        lib.config_set(self.project, "bindings.wiki.include_root", "false")
        lib.config_set(self.project, "layout.confluence", "docs/{area}/{feature}/{slug}.md")
        # no binding feature: {feature} is the root page's title, which only a search hit gives
        n = len(self.fake.calls)
        self.sync()
        first = next(p["cql"] for t, p in self.fake.calls[n:] if t == "searchConfluence")
        self.assertEqual(first, "(id = 20001 OR ancestor = 20001) AND type = page")
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["root_slug"], "example-hub")
        self.assertFalse(os.path.exists(os.path.join(self.project, *HUB.split("/"))))      # not mirrored
        self.later(hours=2)
        n = len(self.fake.calls)
        self.sync()
        cql = next(p["cql"] for t, p in self.fake.calls[n:] if t == "searchConfluence")
        self.assertEqual(cql, 'ancestor = 20001 AND type = page AND lastmodified >= now("-180m")')

    def test_the_root_is_gone_only_when_a_complete_unfiltered_search_misses_it(self):
        self.sync()
        self.fake.pages["20001"]["type"] = "folder"            # no longer a page: type = page leaves it out
        self.later(hours=2)
        self.fake.edit_page("20002", body="Edited so the tripwire hits.", minutes_ago=10)
        self.sync()                                            # a windowed search: absence proves nothing
        self.assertNotIn("- GONE", self.report())
        self.assertEqual(self.items("wiki")["20001"]["state"], "FRESH")
        self.later(hours=2)
        self.sync("--force-sweep")                             # unfiltered and complete
        self.assertIn(f"- GONE {HUB} · confluence 20001 · the root page is no longer found; the file stays",
                      self.report())
        self.assertTrue(os.path.exists(os.path.join(self.project, *HUB.split("/"))))


class QuietRuns(EngineCase):
    def test_a_quiet_run_after_a_run_is_exactly_the_tripwire_per_binding(self):
        self.sync()
        for minutes in (10, 55, 600):
            self.later(minutes=minutes)
            n = len(self.fake.calls)
            final, _ = self.sync()
            self.assertEqual(self.tools(n), TRIPWIRE_ONLY, minutes)
            self.assertEqual(final["summary"], "Totals: 7 fresh. 2 calls, 0 bodies.", minutes)
            self.assertEqual(self.fake.calls[n][1]["limit"], 1)
            self.assertEqual(self.fake.calls[n + 1][1]["searchResultMode"], "count")

    def test_an_edit_inside_the_overlap_is_hit_once_more_and_costs_no_body(self):
        """The window reaches back `tripwire_overlap_minutes` before the watermark, so the next run's tripwire hits
        the page the last run read. The sweep finds its stamp equal: no body. The run after that is quiet again."""
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nChanged upstream.", minutes_ago=10)
        final, _ = self.sync()
        self.assertEqual(final["summary"], "Totals: 1 updated, 6 fresh. 5 calls, 1 body.")
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync()
        self.assertEqual(self.tools(n), ["searchConfluence", "searchJiraIssuesUsingJql", "executeRead",
                                         "searchConfluence"])
        self.assertEqual(final["summary"], "Totals: 7 fresh. 4 calls, 0 bodies.")
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync()
        self.assertEqual(self.tools(n), TRIPWIRE_ONLY)
        self.assertEqual(final["summary"], "Totals: 7 fresh. 2 calls, 0 bodies.")

    def test_a_touched_page_inside_the_window_is_read_and_the_hash_decides(self):
        self.sync()
        self.later(hours=2)
        self.fake.touch_page("20002", minutes_ago=10)
        n = len(self.fake.calls)
        final, _ = self.sync()
        self.assertEqual([p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent"], ["20002"])
        self.assertIn("1 unchanged-stamp", final["summary"])


class StateAdditions(EngineCase):
    def test_remote_version_is_stored_next_to_remote_modified(self):
        self.sync()
        items = self.items("wiki")
        self.assertEqual({k: i["remote_version"] for k, i in items.items()},
                         {"20001": 3, "20002": 7, "20003": 4, "20004": 2, "20005": 1})
        self.assertNotIn("remote_version", self.items("issues")["EX-101"])
        self.assertEqual(fakes.state(self.project)["version"], 1)
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nChanged upstream.", minutes_ago=10)
        self.sync()
        self.assertEqual(self.items("wiki")["20003"]["remote_version"], 5)
        self.assertEqual(self.items("wiki")["20003"]["remote_modified"], "2026-10-01T13:50:00.000Z")

    def test_the_mirror_frontmatter_is_unchanged(self):
        self.sync()
        head = fakes.read(self.project, REQ).split("---\n")[1]
        self.assertEqual([l.split(":", 1)[0] for l in head.strip().split("\n")],
                         ["mirror", "origin", "site", "page_id", "url", "parent_id", "binding", "remote_modified",
                          "content_sha256", "body_sha256", "fetched_at", "fetched_by", "names", "render"])
        self.assertTrue(head.startswith("mirror: v2\norigin: confluence\n"))
        self.assertIn(f"\nrender: {lib.RENDER_VERSION}\n", head)
        self.assertIn("\nurl: https://example.atlassian.net/wiki/pages/viewpage.action?pageId=20002\n", head)


class JiraThinListing(EngineCase):
    def test_a_listing_without_field_values_stops_the_binding_and_not_the_other(self):
        real = self.fake.do_searchJiraIssuesUsingJql

        def thin(params):
            data = json.loads(real(params))["data"]
            for issue in data.get("issues", []):
                issue["fields"] = {}
            return json.dumps({"data": data})

        self.fake.do_searchJiraIssuesUsingJql = thin
        final, _ = self.sync()
        self.assertIn("- ERROR binding issues: searchJiraIssuesUsingJql listed issues without any field value",
                      self.report())
        self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
        self.assertIsNone(fakes.state(self.project)["bindings"]["issues"]["watermark"])    # a failed binding keeps none


class EnvelopeRoundTrip(EngineCase):
    """The data envelope goes from the fake through the real capture hook into the staging files and the parsers."""

    def test_staged_responses_are_the_data_envelope_and_read_back(self):
        code, result = fakes.cli_json(self.project, "start")
        fakes.relay(self.project, self.fake, result)
        folder = os.path.join(self.project, ".docsync", "staging")
        caps = {}
        for name in os.listdir(folder):
            if name.endswith(".json") and not name.startswith("."):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    cap = json.load(fh)
                caps[cap["tool"] + (":count" if '"searchResultMode":"count"' in json.dumps(
                    cap["tool_input"], separators=(",", ":")) else "")] = cap
        self.assertEqual(sorted(caps), ["executeRead", "searchConfluence", "searchJiraIssuesUsingJql",
                                        "searchJiraIssuesUsingJql:count"])
        for cap in caps.values():
            self.assertEqual(list(json.loads(cap["response_text"])), ["data"])
        tree, cursor = lib.descendants_page(json.loads(caps["executeRead"]["response_text"]))
        self.assertEqual(([i["id"] for i in tree], cursor, {i["lastModified"] for i in tree}),
                         (["20002", "20003", "20004", "20006", "20010", "20005"], None, {None}))
        page = lib.cql_page(json.loads(caps["searchConfluence"]["response_text"]))
        self.assertEqual([h["id"] for h in page["hits"]], ["20005", "20004", "20003", "20002", "20001"])
        self.assertEqual(page["total"], 5)
        self.assertEqual({h["stamp"] for h in page["hits"] if h["id"] == "20002"}, {"2026-09-24T05:52:51Z"})
        self.assertEqual(page["next_cursor"], None)
        self.assertEqual(caps["searchJiraIssuesUsingJql:count"]["tool_input"]["searchResultMode"], "count")

    def test_a_body_round_trip_gives_the_version_and_the_stamp(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20002", body="Round trip.", minutes_ago=10)
        code, result = fakes.cli_json(self.project, "start")
        while result.get("status") == "calls":
            if any(c["tool"] == "getConfluenceContent" for c in result["calls"]):
                fakes.relay(self.project, self.fake, result)
                break
            fakes.relay(self.project, self.fake, result)
            code, result = fakes.cli_json(self.project, "next")
        folder = os.path.join(self.project, ".docsync", "staging")
        for name in os.listdir(folder):
            if name.endswith(".json") and not name.startswith("."):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    cap = json.load(fh)
                if cap["tool"] == "getConfluenceContent":
                    page = lib.confluence_page(json.loads(cap["response_text"]))
                    self.assertEqual((page["id"], page["version"], page["stamp"], page["body"]),
                                     ("20002", 8, "2026-10-01T13:50:00.000Z", "Round trip."))
                    self.assertEqual(page["snapshot_token"], "v:8")
                    break
        else:
            self.fail("no staged body")


if __name__ == "__main__":
    unittest.main()
