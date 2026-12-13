"""Adopt existing id-tagged files in place, with the three date forms the existing captures use."""
import os
import tempfile
import unittest

import fakes
import docsync_lib as lib

FILES = {
    "confluence/00-hub.md": "---\nconfluence-id: 20001\ntitle: Example Hub\nparent-id: none\nspace: EX\n"
                            "last-modified: 2026-08-20\ncaptured: 2026-08-27\n---\n# Example Hub\n\nCaptured by hand.\n",
    "confluence/01-requirements.md": "---\npage_id: \"20002\"\ntitle: Requirements\nlast-modified: \"Sep 1, 2026\"\n---\n"
                                     "# Requirements\n\nAn older capture.\n",
    "confluence/02-design.md": "---\nconfluence-id: 20003\nlast_modified: 2026-08-27T12:45:45.606Z\n---\n# Design\n",
    "confluence/notes.md": "---\ntitle: Notes without an id\n---\nIgnored.\n",
    "confluence/jira-thing.md": "---\nkey: EX-1\n---\nA Jira capture.\n",
    "confluence/plain.md": "No frontmatter at all.\n",
}


class AdoptCase(unittest.TestCase):
    def setUp(self):
        self.clock = fakes.Clock()
        self.tmp = tempfile.TemporaryDirectory()
        self.project = fakes.make_project(self.tmp.name, bindings=[
            {"name": "wiki", "source": "confluence", "root": "20001", "area": "ex", "feature_from": "depth1"}])
        for rel, text in FILES.items():
            path = os.path.join(self.project, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        self.fake = fakes.FakeAtlassian(self.clock.dt)

    def tearDown(self):
        self.clock.close()
        self.tmp.cleanup()

    def adopt(self, *extra):
        return fakes.cli(self.project, "adopt", os.path.join(self.project, "confluence"), "--binding", "wiki", *extra)

    def items(self):
        return fakes.state(self.project)["bindings"]["wiki"]["items"]


class Adopt(AdoptCase):
    def test_dry_run_writes_nothing(self):
        code, text = self.adopt("--dry-run")
        self.assertEqual(code, 0, text)
        self.assertIn("ADOPT confluence 20001 confluence/00-hub.md · remote_modified 2026-08-20", text)
        self.assertIn("ADOPT confluence 20002 confluence/01-requirements.md · remote_modified 2026-09-01", text)
        self.assertIn("ADOPT confluence 20003 confluence/02-design.md · remote_modified 2026-08-27T12:45:45.606Z", text)
        self.assertIn("SKIP confluence/jira-thing.md: carries a jira id, but wiki is a confluence binding", text)
        self.assertIn("Totals: would adopt 3, skipped 1. Nothing was indexed (dry run).", text)
        self.assertFalse(os.path.exists(os.path.join(self.project, ".docsync", "state.json")))

    def test_adopt_indexes_in_place(self):
        code, text = self.adopt()
        self.assertIn("Totals: adopted 3, skipped 1.", text)
        items = self.items()
        self.assertEqual(sorted(items), ["20001", "20002", "20003"])
        self.assertEqual(items["20002"]["path"], "confluence/01-requirements.md")
        self.assertIsNone(items["20002"]["content_sha256"])
        self.assertTrue(items["20002"]["adopted"])
        self.assertEqual(items["20001"]["parent_id"], "")
        code, again = self.adopt()
        self.assertIn("SKIP confluence/00-hub.md: confluence 20001 is already indexed", again)

    def test_pull_converts_only_what_changed(self):
        self.adopt()
        before = {rel: fakes.read(self.project, rel) for rel in FILES}
        final, _ = fakes.run_sync(self.project, self.fake)
        report = fakes.read(self.project, ".docsync/last-report.md")
        self.assertIn("- CONVERTED confluence/01-requirements.md · confluence 20002", report)
        self.assertNotIn("confluence/00-hub.md", report)        # same day: not later than the adopted date
        self.assertNotIn("confluence/02-design.md", report)     # the same ISO stamp
        converted = fakes.read(self.project, "confluence/01-requirements.md")
        self.assertTrue(converted.startswith("---\nmirror: v2\norigin: confluence\n"))
        self.assertIn("Every example plugin must have the following properties.", converted)
        backup = os.path.join(self.project, ".docsync", "backups", "2026-10-01", "confluence", "01-requirements.md")
        with open(backup, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before["confluence/01-requirements.md"])
        self.assertEqual(fakes.read(self.project, "confluence/00-hub.md"), before["confluence/00-hub.md"])
        self.assertTrue(self.items()["20001"]["adopted"])
        self.assertFalse(self.items()["20002"]["adopted"])
        self.assertIn("- NEW docs/ex/design-notes-fixture-edition/api-2-quoted-details.md", report)

    def test_check_mode_only_reports(self):
        self.adopt()
        before = fakes.read(self.project, "confluence/01-requirements.md")
        fakes.run_sync(self.project, self.fake, "--mode", "check")
        report = fakes.read(self.project, ".docsync/last-report.md")
        self.assertIn("- STALE confluence/01-requirements.md · confluence 20002 · changed upstream", report)
        self.assertEqual(fakes.read(self.project, "confluence/01-requirements.md"), before)

    def test_an_adopted_file_edited_after_adopt_is_not_converted(self):
        self.adopt()
        with open(os.path.join(self.project, "confluence", "01-requirements.md"), "a", encoding="utf-8") as fh:
            fh.write("\nA note added after adopt.\n")
        fakes.run_sync(self.project, self.fake)
        report = fakes.read(self.project, ".docsync/last-report.md")
        self.assertIn("- LOCAL-EDITED confluence/01-requirements.md · confluence 20002", report)
        self.assertIn("A note added after adopt.", fakes.read(self.project, "confluence/01-requirements.md"))

    def test_adopting_a_v2_mirror_recovers_its_hashes(self):
        fakes.run_sync(self.project, self.fake)
        state_path = os.path.join(self.project, ".docsync", "state.json")
        os.unlink(state_path)
        code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, "docs"), "--binding", "wiki")
        self.assertIn("adopted 5, skipped 0.", text.split("Totals:")[1])
        item = next(i for i in self.items().values() if i["path"].startswith("docs/"))
        self.assertFalse(item["adopted"])
        self.assertTrue(item["content_sha256"].startswith("sha256:"))

    def test_a_render_field_of_unicode_digits_counts_as_the_legacy_renderer(self):
        # str.isdigit() is True for a superscript two and an Arabic-Indic one, but neither is a render number:
        # int() refuses the first and reads the second as 1. adopt takes 0 to 9 only.
        fakes.run_sync(self.project, self.fake)
        os.unlink(os.path.join(self.project, ".docsync", "state.json"))
        rels = {}
        docs =sorted(os.path.relpath(os.path.join(d, n), self.project).replace(os.sep, "/")
                      for d, _, names in os.walk(os.path.join(self.project, "docs")) for n in names if n.endswith(".md"))
        for rel, value in zip(docs, (chr(0xB2), chr(0x661))):
            path = os.path.join(self.project, *rel.split("/"))
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("render: %d" % lib.RENDER_VERSION, text)
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text.replace("render: %d" % lib.RENDER_VERSION, "render: " + value, 1))
            rels[rel] = value
        code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, "docs"), "--binding", "wiki")
        self.assertEqual(code, 0, text)
        self.assertNotIn("internal error", text)
        by_path = {i["path"]: i for i in self.items().values()}
        for rel in rels:
            self.assertEqual(by_path[rel]["render"], lib.LEGACY_RENDER, rel)

    def test_near_places_new_pages_next_to_adopted_siblings(self):
        # A hand-made layout: the root at the top, its children in a folder nobody would derive from a title.
        for rel in list(FILES):
            os.unlink(os.path.join(self.project, *rel.split("/")))
        hand = {
            "confluence/00-hub.md": FILES["confluence/00-hub.md"],
            "confluence/wiki-pages/requirements.md": "---\nconfluence-id: 20002\nparent-id: 20001\n"
                                                     "last-modified: 2026-09-24\n---\n# Requirements\n",
        }
        for rel, text in hand.items():
            path = os.path.join(self.project, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        lib.config_set(self.project, "layout.confluence", "confluence/{near}/{slug}.md")
        self.adopt()
        fakes.run_sync(self.project, self.fake, "--mode", "check")
        items = self.items()
        self.assertEqual(items["20003"]["path"], "confluence/wiki-pages/design-notes-fixture-edition.md")   # siblings
        self.assertEqual(items["20004"]["path"],                                                           # its parent
                         "confluence/wiki-pages/design-notes-fixture-edition/api-2-quoted-details.md")
        self.assertEqual(items["20005"]["path"], "confluence/archive/old-notes.md")   # nothing indexed: parent_path
        for rel, text in hand.items():
            self.assertEqual(fakes.read(self.project, rel), text)                      # check mode wrote nothing

    def test_near_uses_the_folder_of_an_index_file(self):
        for rel in list(FILES):
            os.unlink(os.path.join(self.project, *rel.split("/")))
        path = os.path.join(self.project, "confluence", "hub", "00-hub.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(FILES["confluence/00-hub.md"])
        lib.config_set(self.project, "layout.confluence", "confluence/{near}/{slug}.md")
        self.adopt()
        fakes.run_sync(self.project, self.fake, "--mode", "check")
        self.assertEqual(self.items()["20002"]["path"], "confluence/hub/requirements-for-the-example-plugin.md")

    def test_config_adopt_list(self):
        lib.config_set(self.project, "adopt", '[{"folder": "confluence", "binding": "wiki"}]')
        code, text = fakes.cli(self.project, "adopt")
        self.assertIn("Totals: adopted 3, skipped 1.", text)


if __name__ == "__main__":
    unittest.main()
