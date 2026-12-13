"""A project that an older release initialized, synced or adopted keeps working, with no migration step.

config.json has no cloud_id (docsync falls back to the site as https://<site>). state.json keeps its version and
loads as it is: no remote_version on an item, the root's stamp empty (the older release never kept it), and
root_fetched_at still there, left alone and unused. No item changes state because of the upgrade; the first run
that reads the catalog does the work, and only for what it must.
"""
import os
import re
import unittest

import fakes
import docsync_lib as lib
from test_engine import ALL, HUB, EngineCase

TRIPWIRE_ONLY = ["searchConfluence", "searchJiraIssuesUsingJql"]


class FromZeroOneZero(EngineCase):
    """Written by this release, then rewritten into the shape an older release left on disk."""

    def setUp(self):
        super().setUp()
        self.sync()
        st = fakes.state(self.project)
        wiki = st["bindings"]["wiki"]
        wiki["root_fetched_at"] = "2026-10-01T12:00:00Z"
        for item in wiki["items"].values():
            item.pop("remote_version", None)
        wiki["items"]["20001"]["remote_modified"] = ""            # the older release never kept the root's stamp
        self.write_state(st)
        # The older url of a mirror and the root's empty stamp, in the frontmatter only (the body hash is unchanged).
        for rel in ALL:
            if rel.endswith(".md") and "/jira/" not in rel:
                text = fakes.read(self.project, rel)
                text = re.sub(r"\nurl: https://example\.atlassian\.net/wiki/pages/viewpage\.action\?pageId=(\d+)\n",
                              r"\nurl: https://example.atlassian.net/wiki/spaces/EX/pages/\1\n", text)
                if rel == HUB:
                    text = re.sub(r'\nremote_modified: "[^"]*"\n', '\nremote_modified: ""\n', text)
                with open(os.path.join(self.project, *rel.split("/")), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text)
        self.before_state = fakes.state(self.project)
        self.before_files = self.snapshot()

    def write_state(self, st):
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "state.json"), st, sort_keys=True)

    def test_the_old_files_load_unchanged(self):
        cfg, sources = lib.load_config(self.project)
        self.assertNotIn("cloud_id", lib.load_raw_config(self.project))
        self.assertEqual((cfg["cloud_id"], sources["cloud_id"]), ("https://example.atlassian.net", "from site"))
        st = lib.load_state(self.project)
        self.assertEqual(st["version"], 1)
        self.assertEqual(st["bindings"]["wiki"]["root_fetched_at"], "2026-10-01T12:00:00Z")
        self.assertNotIn("remote_version", st["bindings"]["wiki"]["items"]["20002"])
        self.assertEqual(st["bindings"]["wiki"]["items"]["20001"]["remote_modified"], "")

    def test_a_quiet_check_is_the_tripwires_and_changes_no_item(self):
        self.later(hours=2)
        n = len(self.fake.calls)
        final, _ = self.sync("--mode", "check")
        self.assertEqual(self.tools(n), TRIPWIRE_ONLY)
        self.assertEqual(final["summary"], "Totals: 7 fresh. 2 calls, 0 bodies.")
        after = fakes.state(self.project)
        for name in ("wiki", "issues"):
            self.assertEqual(after["bindings"][name]["items"], self.before_state["bindings"][name]["items"])
        self.assertEqual(after["bindings"]["wiki"]["root_fetched_at"], "2026-10-01T12:00:00Z")
        self.assertEqual(after["version"], 1)
        self.assertEqual(self.snapshot(), self.before_files)

    def test_the_roots_missing_stamp_is_read_once_and_the_hash_decides(self):
        self.later(hours=2)
        self.fake.edit_page("20002", body="Changed upstream.", minutes_ago=10)       # the tripwire hits
        n = len(self.fake.calls)
        final, _ = self.sync()
        fetched = sorted(p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent")
        self.assertEqual(fetched, ["20001", "20002"])            # the edited page, and the root with no stamp
        self.assertIn("1 updated", final["summary"])
        self.assertIn("1 unchanged-stamp", final["summary"])
        self.assertEqual(fakes.read(self.project, HUB), self.before_files[HUB])         # same content: no write
        root = self.items("wiki")["20001"]
        self.assertEqual((root["remote_modified"], root["remote_version"], root["state"]),
                         ("2026-08-20T10:00:00.000Z", 3, "FRESH"))
        self.assertEqual(self.items("wiki")["20003"].get("remote_version"), None)       # not read: left as it was
        self.assertEqual(fakes.state(self.project)["bindings"]["wiki"]["root_fetched_at"], "2026-10-01T12:00:00Z")
        self.later(hours=2)
        n = len(self.fake.calls)
        self.sync()
        self.assertEqual([t for t in self.tools(n) if t == "getConfluenceContent"], [])   # the root is not read again

    def test_a_scheduled_sweep_reads_the_root_once_and_compares_the_rest(self):
        self.later(days=2)
        n = len(self.fake.calls)
        final, _ = self.sync()
        self.assertEqual([p["content_id"] for t, p in self.fake.calls[n:] if t == "getConfluenceContent"], ["20001"])
        self.assertEqual(final["summary"], "Totals: 1 unchanged-stamp, 6 fresh. 5 calls, 1 body.")
        self.assertEqual(self.items("wiki")["20001"]["remote_modified"], "2026-08-20T10:00:00.000Z")

    def test_a_run_file_of_0_1_0_is_refused_by_next_and_replaced_by_start(self):
        run = os.path.join(self.project, ".docsync", "active-run.json")
        lib.write_json_atomic(run, {"version": 1, "run_id": "r-old", "started_at": "2026-10-01T12:00:00Z",
                                    "updated_at": "2026-10-01T12:00:00Z", "calls_issued": 1, "bindings": []})
        code, result = fakes.cli_json(self.project, "next")
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "error")
        self.assertIn("older docsync", result["error"])
        self.assertIn("abort", result["hint"])
        code, result = fakes.cli_json(self.project, "start", "--force")
        self.assertEqual(result["status"], "calls")


class AdoptedByZeroOneZero(EngineCase):
    """Three captures adopted by an older release and swept once; the next check under this release."""

    FILES = {
        "confluence/00-hub.md": "---\nconfluence-id: 20001\nparent-id: none\nlast-modified: 2026-08-20\n"
                                "captured: 2026-08-27\n---\n# Example Hub\n\nCaptured by hand.\n",
        "confluence/01-requirements.md": "---\npage_id: \"20002\"\nlast-modified: \"Sep 1, 2026\"\n---\n"
                                         "# Requirements\n\nAn older capture.\n",
        "confluence/02-design.md": "---\nconfluence-id: 20003\nlast_modified: 2026-08-27T12:45:45.606Z\n---\n# Design\n",
    }

    def setUp(self):
        super().setUp()
        self.project = fakes.make_project(self.tmp.name + "/adopted", bindings=[
            {"name": "wiki", "source": "confluence", "root": "20001", "area": "ex", "feature_from": "depth1"}])
        for rel, text in self.FILES.items():
            path = os.path.join(self.project, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        code, out = fakes.cli(self.project, "adopt", os.path.join(self.project, "confluence"), "--binding", "wiki")
        self.assertEqual(code, 0, out)
        # What the older release left after its first pull of a quiet tree: stamps of the last check, and the root's read time.
        st = fakes.state(self.project)
        st["bindings"]["wiki"].update({"watermark": "2026-09-28T09:00:00Z", "last_check": "2026-09-28T09:00:00Z",
                                       "last_sweep": "2026-09-28T09:00:00Z", "root_fetched_at": "2026-09-28T09:00:00Z"})
        lib.write_json_atomic(os.path.join(self.project, ".docsync", "state.json"), st, sort_keys=True)
        self.files = {rel: fakes.read(self.project, rel) for rel in self.FILES}

    def test_the_first_check_compares_every_stamp_and_reports_only_what_changed(self):
        n = len(self.fake.calls)
        final, _ = self.sync("--mode", "check")                  # three days later: the scheduled sweep is due
        calls = self.fake.calls[n:]
        self.assertEqual([t for t, _ in calls], ["executeRead", "searchConfluence"])   # no tripwire, no body
        self.assertEqual(calls[1][1]["cql"], "(id = 20001 OR ancestor = 20001) AND type = page")
        report = self.report()
        self.assertIn("- STALE confluence/01-requirements.md · confluence 20002 · changed upstream", report)
        self.assertNotIn("confluence/00-hub.md", report)         # same day as the capture date, captured later
        self.assertNotIn("confluence/02-design.md", report)      # the same exact stamp
        self.assertIn("- STALE docs/ex/design-notes-fixture-edition/api-2-quoted-details.md · confluence 20004 · "
                      "new upstream", report)
        self.assertEqual({rel: fakes.read(self.project, rel) for rel in self.FILES}, self.files)   # a check writes nothing
        self.assertTrue(self.items("wiki")["20001"]["adopted"])
        self.assertEqual(self.items("wiki")["20001"]["remote_modified"], "2026-08-20")

    def test_a_quiet_check_inside_the_interval_is_the_tripwire_and_nothing_else(self):
        self.later(hours=-66)                                    # the clock is 9 hours after the last check and sweep
        n = len(self.fake.calls)
        final, _ = self.sync("--mode", "check")
        self.assertEqual(self.tools(n), ["searchConfluence"])
        self.assertEqual(self.fake.calls[n][1]["limit"], 1)
        self.assertEqual(final["summary"], "Totals: 3 fresh. 1 call, 0 bodies.")

    def test_pull_converts_only_what_changed(self):
        final, _ = self.sync()
        report = self.report()
        self.assertIn("- CONVERTED confluence/01-requirements.md · confluence 20002", report)
        self.assertEqual(report.count("- CONVERTED"), 1)
        self.assertEqual(fakes.read(self.project, "confluence/00-hub.md"), self.files["confluence/00-hub.md"])
        self.assertEqual(fakes.read(self.project, "confluence/02-design.md"), self.files["confluence/02-design.md"])
        self.assertTrue(fakes.read(self.project, "confluence/01-requirements.md").startswith("---\nmirror: v2\n"))


if __name__ == "__main__":
    unittest.main()
