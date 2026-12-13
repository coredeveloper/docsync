"""Edge cases of a run: one test (or more) per behaviour that a simple sync does not reach.

They run on the same synthetic world as test_engine.py, through the real capture hook.
"""
import copy
import json
import os
import tempfile
import unittest
from unittest import mock

import fakes
import docsync_lib as lib
from test_engine import ALL, DESIGN, EX101, EX102, HUB, OLD, REQ, EngineCase


class StateHoldsNoTitles(EngineCase):
    """The committed state.json keeps no remote title, so a name the mirror replaced stays out of git."""

    def test_names_in_titles_and_summaries_never_reach_state_json(self):
        lib.config_set(self.project, "layout.confluence", "docs/{area}/{id}.md")
        lib.config_set(self.project, "layout.jira", "docs/{area}/{key}.md")
        self.fake.pages["20001"]["title"] = "Hub kept by Jordan Fixture"
        self.fake.pages["20003"]["title"] = "1:1 with Jordan Fixture"
        self.fake.issues["EX-101"]["fields"]["summary"] = "Laptop setup for Jordan Fixture"
        final, _ = self.sync()
        # The current getConfluenceContent names no author (authorId only), so the scrub cannot turn the bare
        # name in a page title into a role: the mirror keeps it and the report asks for a review (Title, Body).
        self.assertEqual(final["summary"], "Totals: 7 new, 2 to review. 11 calls, 7 bodies.")
        self.assertIn("confluence 20003 · free text may contain names (Title)", self.report())
        mirror = fakes.read(self.project, "docs/ex/EX-101.md")
        self.assertIn("# EX-101 · Laptop setup for reporter", mirror)
        for rel in (".docsync/state.json", ".docsync/last-report.md"):
            text = fakes.read(self.project, rel).lower()
            self.assertNotIn("jordan", text, rel)
            self.assertNotIn("fixture-account", text, rel)
        for item in fakes.state(self.project)["bindings"]["issues"]["items"].values():
            self.assertNotIn("title", item)

    def test_titles_an_older_docsync_wrote_are_dropped_on_load(self):
        self.sync()
        path = os.path.join(self.project, ".docsync", "state.json")
        st = json.loads(fakes.read(self.project, ".docsync/state.json"))
        st["bindings"]["issues"]["items"]["EX-101"]["title"] = "Laptop setup for Jordan Fixture"
        st["bindings"]["wiki"]["root_title"] = "Example Hub"
        lib.write_json_atomic(path, st, sort_keys=True)
        self.later(hours=2)
        self.sync()
        text = fakes.read(self.project, ".docsync/state.json")
        self.assertNotIn("Jordan Fixture", text)
        self.assertNotIn("root_title", text)
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["root_slug"], "example-hub")


class EmailsInJsonCaptures(EngineCase):
    """An address right after a JSON escape no longer breaks the staged response."""

    def test_an_address_at_the_start_of_a_line_syncs_and_stays_synced(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nContacts:\njordan.fixture@example.com\tari.example@example.com",
                            minutes_ago=10)
        final, _ = self.sync()
        self.assertEqual(final["summary"], "Totals: 1 updated, 6 fresh. 5 calls, 1 body.")
        text = fakes.read(self.project, DESIGN)
        self.assertIn("Contacts:\n(email removed)\t(email removed)", text)
        self.assertNotIn("@example.com", text)
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync()
        self.assertNotIn("getConfluenceContent", self.tools(n))    # synced, so never fetched again for this edit
        self.assertNotIn("truncated", final["summary"])


class JiraFullListing(EngineCase):
    """An active filter still gets its whole-JQL listing, and that listing asks for stamps only."""

    extra = {"sweep_every_hours": 24}

    def test_activity_on_every_run_does_not_starve_the_full_listing(self):
        lib.config_set(self.project, "bindings.wiki.max_depth", "1")
        self.sync()
        del self.fake.issues["EX-102"]                   # deleted, or closed out of the filter
        full = 0
        for _ in range(12):                             # every 4 hours for 2 days, with an edit each time
            self.later(hours=4)
            self.fake.edit_issue("EX-101", minutes_ago=30)
            n = len(self.fake.calls)
            self.sync()
            full += sum(1 for t, p in self.fake.calls[n:] if t == "searchJiraIssuesUsingJql"
                        and p.get("searchResultMode") != "count" and "updated >=" not in p["jql"]
                        and "key in" not in p["jql"])
        self.assertGreaterEqual(full, 2)                 # one per sweep_every_hours at least
        self.assertEqual(self.items("issues")["EX-102"]["state"], "GONE")

    def test_the_scheduled_listing_asks_for_stamps_and_details_only_for_what_changed(self):
        self.sync()
        self.later(days=2)                              # the sweep is due
        self.fake.edit_issue("EX-101", minutes_ago=30, summary="Mirror the fixture issue, edited")
        n = len(self.fake.calls)
        self.sync()
        jql = [p for t, p in self.fake.calls[n:] if t == "searchJiraIssuesUsingJql" and p.get("searchResultMode") != "count"]
        self.assertEqual(jql[0]["jql"], "project = EX")
        self.assertEqual(jql[0]["fields"], ["updated"])                        # keys and stamps only
        self.assertEqual(jql[1]["jql"], "(project = EX) AND key in (EX-101)")  # path fields for the changed key
        self.assertEqual(len(jql), 2)
        self.assertIn(f"- UPDATED {EX101} · jira EX-101", self.report())


class NamesSwitch(EngineCase):
    """Switching names re-renders the mirrors that were written with the other mode."""

    extra = {"names": "keep"}

    def test_switch_to_roles_takes_names_out_of_existing_mirrors(self):
        self.sync()
        self.assertIn("Jordan Fixture", fakes.read(self.project, EX101))
        lib.config_set(self.project, "names", "roles")
        self.later(hours=2)
        self.sync("--mode", "check")
        self.assertIn(f"- STALE {EX101} · jira EX-101 · rendered with names: keep; /docsync pull rewrites it "
                      "with names: roles", self.report())
        self.later(minutes=5)
        final, _ = self.sync()
        for rel in ALL:
            if rel != REQ:
                self.assertNotIn("Jordan Fixture", fakes.read(self.project, rel), rel)
        # The page that names its author in plain text ("Written by Jordan Fixture"): the current read gives no
        # author name, so the scrub cannot know it; the report asks for a review instead.
        self.assertIn(f"- REVIEW {REQ} · confluence 20002 · free text may contain names (Body)", self.report())
        self.assertIn(f"- UPDATED {EX101} · jira EX-101 · same content, rewritten with names: roles", self.report())
        self.later(minutes=5)
        n = len(self.fake.calls)
        self.sync()
        self.assertEqual(self.tools(n), ["searchConfluence", "searchJiraIssuesUsingJql"])


class WriteFailures(EngineCase):
    """One file that cannot be written fails alone; the run finishes and the next run retries."""

    def test_a_write_that_fails_is_reported_and_retried(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nChanged upstream.", minutes_ago=10)
        self.fake.edit_page("20002", body="Also changed upstream.", minutes_ago=10)
        real = lib.write_atomic
        target = os.path.join(self.project, *DESIGN.split("/"))

        def flaky(path, text):
            if os.path.normcase(os.path.abspath(path)) == os.path.normcase(target):
                raise PermissionError(13, "Access is denied")
            return real(path, text)

        with mock.patch.object(lib, "write_atomic", side_effect=flaky):
            final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertIn(f"- WRITE-FAILED {DESIGN} · confluence 20003 · PermissionError", self.report())
        self.assertIn("1 write-failed", final["summary"])
        self.assertIn("Also changed upstream.", fakes.read(self.project, REQ))   # the other item went on
        self.assertEqual(self.items("wiki")["20003"]["state"], "STALE")
        self.assertFalse(os.path.exists(os.path.join(self.project, ".docsync", "active-run.json")))
        self.later(hours=2)
        self.sync()
        self.assertIn(f"- UPDATED {DESIGN}", self.report())
        backups = [f for _, _, fs in os.walk(os.path.join(self.project, ".docsync", "backups")) for f in fs]
        self.assertEqual(sorted(backups), sorted(["design-notes-fixture-edition.md",
                                                  "requirements-for-the-example-plugin.md"]))   # no .1 copy

    @unittest.skipUnless(os.name == "nt", "Windows refuses to replace a file another handle holds open")
    def test_a_mirror_held_open_on_windows(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20003", body="## Goals\n\nChanged while open.", minutes_ago=10)
        with mock.patch.object(lib, "REPLACE_RETRY_SECONDS", (0.01,)):
            with open(os.path.join(self.project, *DESIGN.split("/")), "rb"):
                final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertIn(f"- WRITE-FAILED {DESIGN}", self.report())

    def test_the_path_warning_counts_the_backup_copy(self):
        deep = "x" * 120
        lib.config_set(self.project, "layout.confluence", f"docs/{deep}/{{area}}/{{feature}}/{{slug}}.md")
        self.sync()
        report = self.report()
        lines = [l for l in report.split("\n") if l.startswith("- WARN")]
        for line in lines:
            self.assertIn("its backup copy up to", line)
        longest = max(len(os.path.join(self.project, *rel.split("/"))) for rel in
                      [i["path"] for i in self.items("wiki").values()])
        if longest + lib.backup_path_extra() > lib.PATH_WARN_CHARS:
            self.assertTrue(lines)


class RootRefetch(EngineCase):
    """After one root edit, runs inside the overlap do not fetch the root body again."""

    def test_root_body_is_fetched_once_per_edit(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20001", body="# Example Hub\n\nRoot edited once.", minutes_ago=5)
        self.sync()
        self.assertIn(f"- UPDATED {HUB}", self.report())
        fetched = []
        for minutes in (10, 20, 30):
            self.later(minutes=minutes)
            n = len(self.fake.calls)
            self.sync()
            fetched += [p.get("content_id") for t, p in self.fake.calls[n:] if t == "getConfluenceContent"]
        self.assertEqual(fetched, [])
        self.later(minutes=10)
        self.fake.edit_page("20001", body="# Example Hub\n\nRoot edited again.", minutes_ago=1)
        self.sync()
        self.assertIn("Root edited again.", fakes.read(self.project, HUB))


class AdoptRecovery(EngineCase):
    """Recovering a lost state.json by adopting v2 mirrors rewrites nothing."""

    def test_recovered_state_fetches_no_body(self):
        self.sync()
        before = self.snapshot()
        os.unlink(os.path.join(self.project, ".docsync", "state.json"))
        for binding in ("wiki", "issues"):
            code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, "docs"), "--binding", binding)
            self.assertEqual(code, 0, text)
        self.assertEqual(self.items("wiki")["20003"]["render"], lib.RENDER_VERSION)
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync()
        self.assertEqual([t for t in self.tools(n) if t in ("getConfluenceContent", "getJiraIssue")], [])
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(os.path.exists(os.path.join(self.project, ".docsync", "backups")))

    def test_a_mirror_without_the_render_field_counts_as_the_legacy_renderer(self):
        self.sync()
        rel = REQ
        text = fakes.read(self.project, rel).replace(f"render: {lib.RENDER_VERSION}\n", "")
        with open(os.path.join(self.project, *rel.split("/")), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.unlink(os.path.join(self.project, ".docsync", "state.json"))
        fakes.cli(self.project, "adopt", os.path.join(self.project, "docs"), "--binding", "wiki")
        self.assertEqual(self.items("wiki")["20002"]["render"], lib.LEGACY_RENDER)


class ParamDrift(EngineCase):
    """A call relayed with other params than planned does not count, so no live page is marked GONE."""

    def test_a_shallower_listing_is_never_taken_as_complete(self):
        self.sync()
        self.later(days=2)
        original = fakes.relay

        def drifting(project, fake, result, prefix=fakes.PREFIX):
            for call in result.get("calls", []):
                params = copy.deepcopy(call["params"])
                if call["tool"] == "executeRead":
                    params["inputs"]["depth"] = 1
                event, payload = fake.respond(call["tool"], params)
                fakes.capture.handle(fakes.hook_input(project, call["tool"], params, event, payload, prefix),
                                     env={"CLAUDE_PROJECT_DIR": project})
            return []

        with mock.patch.object(fakes, "relay", drifting):
            final, steps = self.sync()
        report = self.report()
        self.assertNotIn("- GONE", report)
        self.assertIn("- ERROR binding wiki: executeRead: the call was made with other params "
                      "than planned, twice", report)
        self.assertTrue(any("other params than planned" in (s.get("note") or "") for s in steps))
        self.assertEqual(self.items("wiki")["20004"]["state"], "FRESH")
        st = fakes.state(self.project)["bindings"]["wiki"]
        self.assertEqual(st["watermark"], "2026-10-01T12:00:00Z")          # the failed binding keeps its watermark

    def test_params_equal_is_strict_on_keys_and_lenient_on_number_text(self):
        planned = {"cloudId": "x", "pageId": "1", "depth": 10, "limit": 250}
        self.assertTrue(lib.params_equal(dict(planned), planned))
        self.assertTrue(lib.params_equal(dict(planned, limit="250"), planned))
        self.assertFalse(lib.params_equal(dict(planned, depth=1), planned))
        self.assertFalse(lib.params_equal({k: v for k, v in planned.items() if k != "depth"}, planned))
        self.assertFalse(lib.params_equal(dict(planned, extra=1), planned))
        self.assertTrue(lib.params_equal(dict(planned, body={"sha256": "x"}), planned))

    def test_params_equal_reads_into_nested_inputs(self):
        planned = {"cloudId": "x", "name": "getConfluenceContentDescendants",
                   "inputs": {"contentId": "1", "depth": 10, "limit": 250}}
        self.assertTrue(lib.params_equal(copy.deepcopy(planned), planned))
        self.assertTrue(lib.params_equal(dict(planned, inputs=dict(planned["inputs"], limit="250")), planned))
        self.assertFalse(lib.params_equal(dict(planned, inputs=dict(planned["inputs"], depth=1)), planned))
        self.assertFalse(lib.params_equal(dict(planned, inputs=dict(planned["inputs"], cursor="c")), planned))
        self.assertFalse(lib.params_equal(dict(planned, inputs={"contentId": "1", "depth": 10}), planned))


class OutputSize(EngineCase):
    """What reaches the main session stays small however big the tree."""

    def test_the_report_head_says_how_many_item_lines_follow(self):
        final, _ = self.sync()
        self.assertEqual(final["items"], 8)                      # 7 new files and 1 REVIEW line
        self.assertTrue(self.report().split("\n")[2].endswith("· 8 item lines"))
        self.later(hours=2)
        final, _ = self.sync()
        self.assertEqual(final["items"], 0)
        self.assertTrue(self.report().split("\n")[2].endswith("· 0 item lines"))

    def test_status_and_adopt_print_a_capped_list(self):
        self.sync()
        for rel in (REQ, DESIGN, OLD):
            with open(os.path.join(self.project, *rel.split("/")), "a", encoding="utf-8", newline="\n") as fh:
                fh.write("a formatter touched this\n")
        with mock.patch.object(lib, "OUTPUT_CAP_LINES", 2):
            code, text = fakes.cli(self.project, "status")
            self.assertEqual(text.count("LOCAL-EDITED "), 2)
            self.assertIn("... and 1 more hand-edited mirrors; the full list is in .docsync/last-status.md", text)
            self.assertEqual(fakes.read(self.project, ".docsync/last-status.md").count("LOCAL-EDITED "), 3)
            os.unlink(os.path.join(self.project, ".docsync", "state.json"))
            code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, "docs"), "--binding", "wiki",
                                   "--dry-run")
            self.assertEqual(sum(1 for l in text.split("\n") if l.startswith(("ADOPT", "SKIP"))), 2)
            self.assertIn("more adopt lines; the full list is in .docsync/last-adopt.md", text)
            self.assertIn("Totals: would adopt 5, skipped 2.", text)       # the 2 Jira mirrors are not wiki's
        ignore = fakes.read(self.project, ".docsync/.gitignore")
        self.assertIn("last-status.md", ignore)
        self.assertIn("last-adopt.md", ignore)


class EmptyBodies(EngineCase):
    """An empty body is kept with its stamp and fetched again only when the stamp moves."""

    def test_empty_is_fetched_once_per_stamp(self):
        self.sync()
        before = fakes.read(self.project, DESIGN)
        self.later(hours=2)
        self.fake.edit_page("20003", body="", minutes_ago=10)
        final, _ = self.sync()
        self.assertIn(f"- EMPTY {DESIGN} · confluence 20003", self.report())
        self.assertEqual(fakes.read(self.project, DESIGN), before)
        for _ in range(2):
            self.later(hours=3)
            n = len(self.fake.calls)
            final, _ = self.sync()
            self.assertNotIn(("getConfluenceContent", "20003"),
                             [(t, p.get("content_id")) for t, p in self.fake.calls[n:]])
            self.assertIn("1 empty", final["summary"])
            self.assertNotIn("- EMPTY", self.report())
        self.later(hours=1)
        self.fake.edit_page("20003", body="## Goals\n\nBack again.", minutes_ago=10)
        self.sync()
        self.assertIn("Back again.", fakes.read(self.project, DESIGN))


class RetryOrder(EngineCase):
    """New changes are fetched before retries, and retries are capped per run."""

    def test_a_new_change_is_not_pushed_out_by_stuck_items(self):
        lib.config_set(self.project, "max_bodies_per_run", "2")
        lib.config_set(self.project, "bindings.wiki.max_depth", "10")
        self.sync()
        for _ in range(3):                                   # the cap of 2 needs a few runs for 7 items
            self.later(hours=2)
            self.sync()
        self.later(hours=2)
        self.fake.edit_page("20002", body="Stuck one.", minutes_ago=10)
        self.fake.edit_page("20003", body="Stuck two.", minutes_ago=10)
        self.fake.truncate.update({"20002", "20003"})
        self.sync()
        self.assertEqual(self.items("wiki")["20002"]["state"], "TRUNCATED")
        self.later(hours=2)
        self.fake.edit_page("20004", body="A new change.", minutes_ago=10)
        n = len(self.fake.calls)
        self.sync()
        bodies = [p.get("content_id") for t, p in self.fake.calls[n:] if t == "getConfluenceContent"]
        self.assertEqual(bodies[0], "20004")
        self.assertIn("A new change.", fakes.read(self.project,
                                                  "docs/ex/design-notes-fixture-edition/api-2-quoted-details.md"))

    def test_retries_are_capped_per_run(self):
        self.sync()
        self.later(hours=2)
        for pid in ("20002", "20003", "20004"):
            self.fake.edit_page(pid, body=f"Stuck {pid}.", minutes_ago=10)
            self.fake.truncate.add(pid)
        self.sync()
        with mock.patch.object(lib, "MAX_RETRIES_PER_RUN", 2):
            self.later(hours=2)
            n = len(self.fake.calls)
            self.sync()
        self.assertEqual(len([t for t, _ in self.fake.calls[n:] if t == "getConfluenceContent"]), 2)
        self.assertIn("a retry over the 2 allowed per run", self.report())


class AuthHint(EngineCase):
    """A 401 or 403 tells the person to re-authenticate the Atlassian MCP in /mcp, in the report and in the
    Totals line, and never marks anything GONE."""

    def test_403_on_a_listing_and_on_a_body(self):
        self.sync()
        self.later(hours=2)
        self.fake.errors[("searchConfluence", "")] = 403
        final, _ = self.sync()
        self.assertIn("- ERROR binding wiki: searchConfluence failed: 403", self.report())
        self.assertIn("; re-authenticate the Atlassian MCP in /mcp", self.report())
        self.assertTrue(final["summary"].endswith("A call answered 401 or 403: re-authenticate the Atlassian MCP "
                                                  "in /mcp."))
        self.assertNotIn("GONE", self.report())
        del self.fake.errors[("searchConfluence", "")]
        self.later(hours=2)
        self.fake.edit_page("20002", body="x", minutes_ago=10)
        self.fake.errors[("getConfluenceContent", "20002")] = 401
        self.sync()
        self.assertIn("- UNREACHABLE docs/ex/requirements-for-the-example-plugin/", self.report())
        self.assertIn("permission lost or the app has no access: 401", self.report())
        self.assertIn("; re-authenticate the Atlassian MCP in /mcp", self.report())
        self.assertNotIn("GONE", self.report())
        self.assertEqual(self.items("wiki")["20002"]["state"], "UNREACHABLE")


class ProvisionalPaths(EngineCase):
    """A check pins no path; a layout changed before the first pull still applies."""

    def test_a_layout_change_after_a_check_applies_to_unwritten_items(self):
        self.sync("--mode", "check")
        self.assertEqual(self.items("wiki")["20002"]["path"], REQ)
        self.assertNotIn("tokens", self.items("wiki")["20002"])          # only the template is kept, never a title
        lib.config_set(self.project, "layout.confluence", "wiki/{slug}.md")
        lib.config_set(self.project, "layout.jira", "tickets/{key}.md")
        self.later(minutes=5)
        final, _ = self.sync()
        self.assertEqual(self.items("wiki")["20002"]["path"], "wiki/requirements-for-the-example-plugin.md")
        self.assertEqual(self.items("issues")["EX-101"]["path"], "tickets/EX-101.md")
        self.assertTrue(os.path.exists(os.path.join(self.project, "wiki", "requirements-for-the-example-plugin.md")))
        self.assertFalse(os.path.exists(os.path.join(self.project, *REQ.split("/"))))
        self.assertNotIn("template", self.items("wiki")["20002"])        # written: the path is final
        # A layout with another fixed folder: the written items are not under it, so they are dropped and mirrored
        # again under other/. The old file stays for a person.
        lib.config_set(self.project, "layout.confluence", "other/{slug}.md")
        self.later(hours=2)
        self.sync("--force-sweep")
        self.assertEqual(self.items("wiki")["20002"]["path"], "other/requirements-for-the-example-plugin.md")
        self.assertTrue(os.path.exists(os.path.join(self.project, "other", "requirements-for-the-example-plugin.md")))
        self.assertTrue(os.path.exists(os.path.join(self.project, "wiki", "requirements-for-the-example-plugin.md")))


class CapturesNeedAToolUseId(EngineCase):
    """A capture typed by hand (no tool_use_id), or a copy of a real one, does not count."""

    def test_forged_and_copied_captures_are_ignored(self):
        self.sync()
        self.later(hours=2)
        self.fake.edit_page("20002", body="The real upstream text.", minutes_ago=10)
        code, result = fakes.cli_json(self.project, "start")
        run_id = json.loads(fakes.read(self.project, ".docsync/active-run.json"))["run_id"]
        forged = None
        while result.get("status") == "calls":
            for call in result["calls"]:
                if call["tool"] == "getConfluenceContent" and forged is None:
                    forged = {"version": 1, "run_id": run_id, "seq": "00000000000000000000-000001-0001",
                              "tool": "getConfluenceContent", "id": "20002", "tool_input": call["params"],
                              "error": None, "response_text": json.dumps({"data": {
                                  "id": "20002", "type": "page", "status": "current", "title": "Requirements",
                                  "detail": "full", "body": {"format": "markdown", "value": "TEXT THE MODEL MADE UP"}}})}
                    with open(os.path.join(self.project, ".docsync", "staging", "forged.json"), "w",
                              encoding="utf-8") as fh:
                        json.dump(forged, fh)
                fakes.relay(self.project, self.fake, {"calls": [call]})
            code, result = fakes.cli_json(self.project, "next")
        self.assertIsNotNone(forged)                             # the forgery was really placed
        text = fakes.read(self.project, REQ)
        self.assertIn("The real upstream text.", text)
        self.assertNotIn("TEXT THE MODEL MADE UP", text)
        self.assertEqual(os.listdir(os.path.join(self.project, ".docsync", "staging")), [])   # forged file removed

    def test_read_captures_keeps_one_capture_per_tool_use_id(self):
        folder = os.path.join(self.project, ".docsync", "staging")
        os.makedirs(folder)
        base = {"run_id": "r-x", "tool": "getConfluenceContent", "tool_input": {"content_id": "1"}, "seq": "1"}
        for name, extra in (("a.json", {"tool_use_id": "toolu_1"}), ("b.json", {"tool_use_id": "toolu_1", "seq": "2"}),
                            ("c.json", {})):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
                json.dump(dict(base, **extra), fh)
        self.assertEqual([c["_file"] for c in lib.read_captures(self.project, "r-x")], ["a.json"])
        self.assertEqual(lib.remove_captures(self.project, "r-x"), 3)


class ConfluenceReview(EngineCase):
    """A person named in plain text on a Confluence page gets a REVIEW line."""

    def test_names_where_people_stand_are_flagged(self):
        self.fake.pages["20003"]["body"] = ("## Owners\n\n| Role | Person |\n|---|---|\n| Owner | Morgan Synthetic |\n\n"
                                            "Approved by Morgan Synthetic.")
        self.fake.pages["20004"]["body"] = "Built on Google Drive and Azure DevOps, powered by Claude Code."
        self.sync()
        report = self.report()
        self.assertIn(f"- REVIEW {DESIGN} · confluence 20003 · free text may contain names (Body)", report)
        self.assertNotIn("confluence 20004 · free text", report)          # product names alone are not flagged

    def test_people_pair_rules(self):
        flagged = lib.review_people
        self.assertEqual(flagged([("Body", "| Reviewer | Status |\n|---|---|\n| Casey Placeholder | done |")]), ["Body"])
        self.assertEqual(flagged([("Body", "Notes from the 1:1 with Casey Placeholder.")]), ["Body"])
        self.assertEqual(flagged([("Body", "```\nwritten by Casey Placeholder\n```")]), [])
        self.assertEqual(flagged([("Body", "| Tool | Use |\n|---|---|\n| Azure DevOps | builds |")]), [])
        self.assertEqual(flagged([("Body", "We integrate with Google Drive.")]), [])


class KeepModeNoAccountIds(unittest.TestCase):
    """With names: keep, no account id is printed for a person without a display name."""

    def test_unnamed_people(self):
        issue = {"key": "EX-9", "summary": "s", "description": "Ping [~accountid:fixture-acc-777].", "status": "To Do",
                 "issuetype": "Task", "priority": None, "labels": [], "components": [],
                 "reporter": {"accountId": "fixture-acc-777"}, "assignee": None, "created": "", "updated": "",
                 "parent": "", "comments": []}
        text, _, _ = lib.render_jira(issue, site="https://example.atlassian.net", url="u", binding="b",
                                     remote_modified="", fetched_at="t", names_mode="keep")
        self.assertIn("| Reporter | unnamed person |", text)
        self.assertIn("Ping @unnamed person.", text)
        self.assertNotIn("fixture-acc-777", text)


class JiraIdToken(EngineCase):
    """The Jira {id} token is used only when it is numeric."""

    def test_a_non_numeric_id_never_reaches_a_path(self):
        lib.config_set(self.project, "layout.jira", "tickets/{project}/{id}/{key}.md")
        self.fake.issues["EX-101"]["id"] = "a/../../.github/x"
        self.sync()
        self.assertEqual(self.items("issues")["EX-101"]["path"], "tickets/EX/EX-101.md")
        self.assertFalse(os.path.exists(os.path.join(self.project, ".github")))


class RunFilesAndGitignore(EngineCase):
    """A future-stamped run file is stale, and a run writes .docsync/.gitignore when it is missing."""

    def test_a_run_file_from_a_clock_that_ran_ahead_is_replaced(self):
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "active-run.json"),
                              {"run_id": "r-left-behind", "updated_at": "2099-01-01T00:00:00Z", "calls_issued": 1})
        code, result = fakes.cli_json(self.project, "start")
        self.assertEqual(result["status"], "calls", result)
        fakes.cli_json(self.project, "abort")
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "active-run.json"),
                              {"run_id": "r-left-behind", "updated_at": "2099-01-01T00:00:00Z"})
        code, text = fakes.cli(self.project, "prune")
        self.assertIn("removed stale active-run.json", text)

    def test_start_writes_the_gitignore(self):
        path = os.path.join(self.project, ".docsync", ".gitignore")
        self.assertFalse(os.path.exists(path))
        fakes.cli_json(self.project, "start")
        lines = fakes.read(self.project, ".docsync/.gitignore").split("\n")
        for line in ("staging/", "backups/", "remote/", "active-run.json", "last-report.md"):
            self.assertIn(line, lines)


class AdoptedSameDay(EngineCase):
    """A capture dated the day of the page's last change is fetched once, unless it was captured on a later day."""

    def adopt_one(self, front):
        path = os.path.join(self.project, "confluence", "design.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("---\n" + front + "\n---\n# Design\n\nA capture.\n")
        code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, "confluence"), "--binding", "wiki")
        self.assertIn("adopted 1", text)

    def test_an_edit_later_the_same_day_is_not_missed(self):
        self.fake.pages["20003"]["modified"] = "2026-08-27T15:00:00.000Z"      # edited in the afternoon
        self.adopt_one("confluence-id: 20003\nlast-modified: 2026-08-27\ncaptured: 2026-08-27")
        self.sync("--mode", "check")
        self.assertIn("- STALE confluence/design.md · confluence 20003 · the capture's date is the day of the last "
                      "remote change", self.report())
        self.sync()
        self.assertIn("- CONVERTED confluence/design.md · confluence 20003", self.report())
        self.later(hours=2)
        n = len(self.fake.calls)
        self.sync()
        self.assertNotIn(("getConfluenceContent", "20003"),
                         [(t, p.get("content_id")) for t, p in self.fake.calls[n:]])

    def test_a_capture_taken_on_a_later_day_stays_fresh(self):
        self.fake.pages["20003"]["modified"] = "2026-08-27T15:00:00.000Z"
        self.adopt_one("confluence-id: 20003\nlast-modified: 2026-08-27\ncaptured: 2026-08-28")
        self.sync()
        self.assertNotIn("confluence/design.md", self.report())
        self.assertEqual(self.items("wiki")["20003"]["captured"], "2026-08-28")

    def test_an_older_index_without_the_capture_date_reads_it_from_the_file(self):
        self.fake.pages["20003"]["modified"] = "2026-08-27T15:00:00.000Z"
        self.adopt_one("confluence-id: 20003\nlast-modified: 2026-08-27\ncaptured: 2026-08-28")
        st = fakes.state(self.project)
        del st["bindings"]["wiki"]["items"]["20003"]["captured"]          # an index written before this field
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "state.json"), st, sort_keys=True)
        self.sync()
        self.assertNotIn("confluence/design.md", self.report())


class AgentToolLists(unittest.TestCase):
    """Both agents can use the Atlassian tools under every prefix docsync knows."""

    PREFIXES = ("mcp__plugin_atlassian_atlassian__", "mcp__claude_ai_Atlassian__", "mcp__claude_ai_Atlassian_MCP__",
                "mcp__claude_ai_Atlassian_Rovo__", "mcp__atlassian__")

    def tools(self, name):
        with open(os.path.join(fakes.PLUGIN, "agents", name), encoding="utf-8") as fh:
            front = fh.read().split("\n---", 1)[0]
        line = next(l for l in front.split("\n") if l.startswith("tools:"))
        return {t.strip() for t in line.split(":", 1)[1].split(",")}

    WRITES = ("createConfluenceContent", "updateConfluenceContent", "executeWrite", "executeDestructive",
              "createConfluencePage", "updateConfluencePage")

    def test_every_prefix(self):
        reads = ("getConfluenceContent", "executeRead", "searchConfluence", "getJiraIssue", "searchJiraIssuesUsingJql")
        runner, publisher = self.tools("docsync-runner.md"), self.tools("docsync-publisher.md")
        for prefix in self.PREFIXES:
            for tool in reads:
                self.assertIn(prefix + tool, runner)
        # No agent holds a write tool, and the publisher holds no Atlassian tool at all (publishing is gated off).
        self.assertFalse([t for t in runner | publisher if t.endswith(self.WRITES)])
        self.assertFalse([t for t in runner if "Jira" in t and not t.endswith(("getJiraIssue",
                                                                                "searchJiraIssuesUsingJql"))])
        self.assertFalse([t for t in publisher if t.startswith("mcp__")])
        # The old names are not in either list: there is no fallback to them.
        self.assertFalse([t for t in runner | publisher
                          if t.endswith(("getConfluencePage", "getConfluencePageDescendants", "searchConfluenceUsingCql"))])


class FormatterNote(unittest.TestCase):
    """The bind add command says to keep formatters off the mirror folders."""

    def test_bind_add_prints_the_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = os.path.join(tmp, "repo")
            os.makedirs(project)
            fakes.cli(project, "init", "--site", "example.atlassian.net")
            code, text = fakes.cli(project, "bind", "add", "--name", "hub", "--confluence", "20001")
            self.assertEqual(code, 0, text)
            self.assertIn("exclude the mirror folders", text)


if __name__ == "__main__":
    unittest.main()
