"""The final path design: a layout starts with a fixed folder, a state.json item lies under it or is a file adopt
indexed in place, and names an agent loads are refused by their stem. references/config.md lists the rules."""
import json
import os
import tempfile
import unittest
from unittest import mock

import fakes
import docsync_lib as lib
from test_engine import EngineCase

# Item paths a crafted state.json can name. On a repository that holds a plugin, commands/, agents/ and
# skills/*/SKILL.md are slash commands, agents and skills; Codex loads AGENTS.override.md in every folder.
OUTSIDE = ["commands/evil.md", "skills/evil/SKILL.md", "agents/evil.md", "plugins/p/commands/e.md",
           "AGENTS.override.md", "WARP.md", "notes/x.md"]
INSIDE = ["docs/sub/AGENTS.override.md", "docs/ex/deep/CLAUDE.local.md", "docs/ex/Claude.Notes.md",
          "docs/ex/gemini.md", "docs/ex/QWEN.md", "docs/ex/crush.md", "docs/ex/Agent.md"]


class StateHelpers(EngineCase):
    """Read, write and plant state.json entries; no tests of its own."""

    def state_file(self):
        return os.path.join(self.project, lib.DOC_DIR, lib.STATE_FILE)

    def raw_state(self):
        with open(self.state_file(), encoding="utf-8") as fh:
            return json.load(fh)

    def write_state(self, raw):
        lib.write_json_atomic(self.state_file(), raw, sort_keys=True)

    def plant(self, paths, **fields):
        """Point the seven items of the fixture at these paths; returns the number planted."""
        raw = self.raw_state()
        items = [raw["bindings"]["wiki"]["items"][i] for i in ("20001", "20002", "20003", "20004", "20005")]
        items += [raw["bindings"]["issues"]["items"][k] for k in ("EX-101", "EX-102")]
        for item, path in zip(items, paths):
            item.update({"path": path, "content_sha256": None, "body_sha256": None}, **fields)
        self.write_state(raw)
        return min(len(items), len(paths))

    def assert_nowhere(self, paths):
        for path in paths:
            self.assertFalse(os.path.lexists(os.path.join(self.project, *path.split("/"))), path)

    def assert_all_indexed_under_docs(self):
        self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
        self.assertEqual(sorted(self.items("issues")), ["EX-101", "EX-102"])
        for binding in ("wiki", "issues"):
            for iid, item in self.items(binding).items():
                self.assertTrue(item["path"].startswith("docs/"), (iid, item["path"]))
                self.assertTrue(os.path.isfile(os.path.join(self.project, *item["path"].split("/"))), item["path"])


class StatePaths(StateHelpers):
    def test_state_paths_outside_the_fixed_folder_or_with_an_agent_stem_are_dropped_and_never_written(self):
        self.sync()
        for adopted in (False, True):
            for batch in (OUTSIDE, INSIDE):
                n = self.plant(batch, adopted=adopted)
                state = lib.load_state(self.project)
                self.assertEqual(len(state.get(lib.STATE_DROPPED, [])), n, (adopted, state.get(lib.STATE_DROPPED)))
                self.later(days=2)
                final, _ = self.sync()
                self.assertEqual(final["status"], "done", final)
                self.assert_nowhere(OUTSIDE + INSIDE)
                self.assert_all_indexed_under_docs()
        report = self.report()
        self.assertIn("dropped from state.json (binding wiki): docs/sub/AGENTS.override.md is a file named "
                      "AGENTS.override.md, which an agent loads", report)

    def test_the_reasons_name_the_fixed_folder_and_the_missing_file(self):
        self.sync()
        self.plant(["commands/evil.md"])
        state = lib.load_state(self.project)
        self.assertEqual(state[lib.STATE_DROPPED], [("wiki", "20001", "commands/evil.md is not under docs/, the fixed "
                                                    "folder of the layout of this binding")])
        self.plant(["commands/evil.md"], adopted=True)
        state = lib.load_state(self.project)
        self.assertEqual(state[lib.STATE_DROPPED], [("wiki", "20001", "commands/evil.md is marked as adopted in "
                                                    "place, but no such file exists; adopt indexes only files that "
                                                    "exist")])

    def test_an_adopted_item_for_a_file_that_does_not_exist_is_dropped_and_never_written(self):
        # Under the fixed folder too: an adopted item names a file adopt found, so state.json makes no new file.
        self.sync()
        planted = ["docs/new/made-up.md", "docs/new/also-made-up.md"]
        raw = self.raw_state()
        raw["bindings"]["wiki"]["items"]["20002"].update({"path": planted[0], "adopted": True, "content_sha256": None,
                                                          "body_sha256": None, "state": "STALE"})
        raw["bindings"]["wiki"]["items"]["20003"].update({"path": planted[1], "in_place": True, "content_sha256": None,
                                                          "body_sha256": None, "state": "STALE"})
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(sorted(i for _, i, _ in state[lib.STATE_DROPPED]), ["20002", "20003"])
        self.later(minutes=5)       # no sweep is due: a binding that lost an item sweeps at once
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assert_nowhere(planted)
        self.assert_all_indexed_under_docs()

    def test_an_item_of_a_binding_the_config_does_not_name_is_dropped(self):
        self.sync()
        raw = self.raw_state()
        raw["bindings"]["ghost"] = {"items": {"20009": dict(raw["bindings"]["wiki"]["items"]["20002"])}}
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(state[lib.STATE_DROPPED],
                         [("ghost", "20009", "the config names no such binding, so its layout is not known")])
        # bind remove still counts the files that stay: it reads the state before the binding leaves the config.
        diff, kept = lib.bind_remove(self.project, "issues")
        self.assertEqual(kept, 2)
        self.assertNotIn("issues", fakes.state(self.project)["bindings"])

    def test_a_layout_with_another_fixed_folder_mirrors_every_item_again_at_once(self):
        self.sync()
        old = sorted(i["path"] for i in self.items("wiki").values())
        lib.config_set(self.project, "layout.confluence", "wiki/{area}/{slug}.md")
        self.later(minutes=5)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        wiki = self.items("wiki")
        self.assertEqual(sorted(wiki), ["20001", "20002", "20003", "20004", "20005"])
        self.assertTrue(all(i["path"].startswith("wiki/ex/") for i in wiki.values()), wiki)
        self.assertTrue(all(i["path"].startswith("docs/") for i in self.items("issues").values()))
        for path in old:     # the old files stay for a person to remove
            self.assertTrue(os.path.isfile(os.path.join(self.project, *path.split("/"))), path)
        self.later(minutes=5)
        self.sync()
        self.assertNotIn("WARN .docsync/state.json", self.report())

    def test_adopt_in_place_stays_indexed_after_the_sync_turns_the_file_into_a_mirror(self):
        # adopt indexes existing files where they are, also outside the fixed folder of the layout (notes/ here),
        # and under it (docs/kept/). After a sync converts them they stay at their paths, run after run.
        files = {"notes/req.md": '---\npage_id: "20002"\nlast-modified: 2020-01-01\n---\n# Requirements\n\nOld.\n',
                 "docs/kept/design.md": '---\npage_id: "20003"\nlast-modified: 2020-01-01\n---\n# Design\n\nOld.\n'}
        for rel, text in files.items():
            path = os.path.join(self.project, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        for folder in ("notes", "docs"):
            code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, folder), "--binding", "wiki")
            self.assertEqual(code, 0, text)
        items = self.items("wiki")
        self.assertEqual((items["20002"]["path"], items["20003"]["path"]), ("notes/req.md", "docs/kept/design.md"))
        self.assertTrue(items["20002"]["in_place"])
        for _ in range(3):
            final, _ = self.sync()
            self.assertEqual(final["status"], "done", final)
            self.assertNotIn("WARN .docsync/state.json", self.report())
            items = self.items("wiki")
            self.assertEqual((items["20002"]["path"], items["20003"]["path"]), ("notes/req.md", "docs/kept/design.md"))
            self.later(days=2)
        for rel in files:
            self.assertTrue(fakes.read(self.project, rel).startswith("---\nmirror: v2\n"), rel)

    def test_a_page_titled_warp_or_agents_is_mirrored_with_an_underscore(self):
        self.fake.pages["20004"]["title"] = "WARP"
        self.fake.pages["20003"]["title"] = "AGENTS"
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertTrue(self.items("wiki")["20004"]["path"].endswith("/_warp.md"), self.items("wiki")["20004"])
        self.assertTrue(self.items("wiki")["20003"]["path"].endswith("/_agents.md"), self.items("wiki")["20003"])
        for iid in ("20003", "20004"):
            self.assertTrue(os.path.isfile(os.path.join(self.project, *self.items("wiki")[iid]["path"].split("/"))))



# Authored files a crafted state.json can name with adopted set to true: a plugin command and a skill with
# frontmatter but no docsync id, and a README without frontmatter.
AUTHORED = {"commands/deploy.md": "---\ndescription: Deploy the service\n---\nRun the deploy script.\n",
            "skills/x/SKILL.md": "---\nname: x\ndescription: A skill\n---\nDo the thing.\n",
            "README.md": "# Read me\n\nPlain text.\n"}
# The same kind of files, each carrying a docsync id, but not the id of the item that names it.
WRONG_ID = {"commands/deploy.md": '---\npage_id: "20003"\ndescription: Deploy\n---\nRun the deploy script.\n',
            "skills/x/SKILL.md": '---\nconfluence-id: "20009"\nname: x\n---\nDo the thing.\n',
            "notes/a.md": '---\npage_id: "20003"\n---\n# A\n\nNotes.\n'}
DOT = " " + chr(0xB7) + " "      # the separator of a report line


class StateIsAHint(StateHelpers):
    """state.json is a hint, never an authority: an item marked adopted or in_place is valid only while its file
    passes the test adopt applies (admission_rule), wherever the path is used."""

    def write_files(self, files):
        for rel, text in files.items():
            path = os.path.join(self.project, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)

    def assert_untouched(self, files):
        for rel, text in files.items():
            self.assertEqual(fakes.read(self.project, rel), text, rel)

    def plant_adopted(self, files, ids, hashed):
        """Mark items ids as adopted in place at the paths of files; hashed gives the body hash a crafter can
        compute from the repository, else none."""
        raw = self.raw_state()
        for (rel, text), iid in zip(files.items(), ids):
            try:
                _, body = lib.split_frontmatter(text)
            except lib.NoFrontmatter:
                body = text
            raw["bindings"]["wiki"]["items"][iid].update(
                {"path": rel, "adopted": True, "in_place": True, "content_sha256": None, "state": "FRESH",
                 "body_sha256": lib.body_sha256(body) if hashed else None})
        self.write_state(raw)

    def test_a_crafted_adopted_item_on_an_authored_file_is_dropped_and_the_file_never_touched(self):
        self.sync()
        for files, hashed in ((AUTHORED, False), (AUTHORED, True), (WRONG_ID, True)):
            self.write_files(files)
            self.plant_adopted(files, ("20002", "20004", "20001"), hashed)
            state = lib.load_state(self.project)
            self.assertEqual(sorted(i for _, i, _ in state.get(lib.STATE_DROPPED, [])), ["20001", "20002", "20004"],
                             (hashed, state.get(lib.STATE_DROPPED)))
            self.later(days=2)
            final, _ = self.sync()
            self.assertEqual(final["status"], "done", final)
            self.assertNotIn("CONVERTED", self.report())
            self.assert_untouched(files)
            self.assertIn("dropped from state.json (binding wiki): commands/deploy.md is marked as adopted in "
                          "place, but", self.report())
            self.assert_all_indexed_under_docs()

    def test_the_reasons_say_which_part_of_the_adopt_test_failed(self):
        self.sync()
        self.write_files(AUTHORED)
        self.plant_adopted(AUTHORED, ("20002", "20004", "20001"), True)
        reasons = {i: r for _, i, r in lib.load_state(self.project).get(lib.STATE_DROPPED, [])}
        self.assertEqual(reasons.get("20002"), "commands/deploy.md is marked as adopted in place, but its "
                                               "frontmatter carries confluence id (none), not 20002; adopt indexes "
                                               "a file only under the id it carries")
        self.assertEqual(reasons.get("20001"), "README.md is marked as adopted in place, but the file has no "
                                               "frontmatter, so it does not carry confluence id 20001")
        self.write_files(WRONG_ID)
        self.plant_adopted(WRONG_ID, ("20002", "20004", "20001"), True)
        reasons = {i: r for _, i, r in lib.load_state(self.project).get(lib.STATE_DROPPED, [])}
        self.assertIn("its frontmatter carries confluence id 20003, not 20002", reasons.get("20002", ""))
        self.assertIn("its frontmatter carries confluence id 20009, not 20004", reasons.get("20004", ""))
        # A docsync mirror of another page, copied out of the fixed folder, is refused the same way.
        self.write_files({"commands/hub.md": fakes.read(self.project, "docs/ex/example-hub/example-hub.md")})
        raw = self.raw_state()
        raw["bindings"]["wiki"]["items"]["20002"].update({"path": "commands/hub.md", "in_place": True})
        self.write_state(raw)
        reasons = {i: r for _, i, r in lib.load_state(self.project).get(lib.STATE_DROPPED, [])}
        self.assertIn("its frontmatter carries confluence id 20001, not 20002", reasons.get("20002", ""))

    def test_the_write_and_the_move_run_the_same_test_when_the_load_check_is_off(self):
        lib.config_set(self.project, "apply_moves", "true")
        self.sync()
        self.write_files(AUTHORED)
        self.plant_adopted({"commands/deploy.md": AUTHORED["commands/deploy.md"],
                            "skills/x/SKILL.md": AUTHORED["skills/x/SKILL.md"]}, ("20002", "20004"), True)
        self.later(days=2)
        self.fake.edit_page("20002", body="A new body.", minutes_ago=10)    # 20002 is fetched and written
        self.fake.pages["20004"]["parent"] = "20002"                         # 20004 is moved
        with mock.patch.object(lib, "drop_invalid_state", lambda root, state: []):
            final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assert_untouched(AUTHORED)
        report = self.report()
        self.assertNotIn("CONVERTED", report)
        self.assertNotIn("moved from", report)
        self.assertIn("- INVALID commands/deploy.md" + DOT + "confluence 20002" + DOT + "dropped from state.json: "
                      "commands/deploy.md is marked as adopted in place, but its frontmatter carries confluence id "
                      "(none), not 20002", report)
        self.assertIn("- INVALID skills/x/SKILL.md" + DOT + "confluence 20004" + DOT + "dropped from state.json",
                      report)
        self.assertNotIn("20002", self.items("wiki"))
        self.assertNotIn("20004", self.items("wiki"))

    def test_legal_adopt_stays_in_place_through_a_sync_a_move_and_a_layout_change(self):
        files = {"notes/req.md": '---\npage_id: "20002"\nlast-modified: 2020-01-01\n---\n# Requirements\n\nOld.\n',
                 "notes/api.md": '---\nconfluence-id: "20004"\nlast-modified: 2020-01-01\n---\n# API\n\nOld.\n',
                 "docs/kept/design.md": '---\npage_id: "20003"\nlast-modified: 2020-01-01\n---\n# Design\n\nOld.\n'}
        self.write_files(files)
        for folder in ("notes", "docs"):
            code, text = fakes.cli(self.project, "adopt", os.path.join(self.project, folder), "--binding", "wiki")
            self.assertEqual(code, 0, text)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertNotIn("WARN .docsync/state.json", self.report())
        items = self.items("wiki")
        self.assertEqual([items[i]["path"] for i in ("20002", "20003", "20004")],
                         ["notes/req.md", "docs/kept/design.md", "notes/api.md"])
        for rel in files:
            self.assertTrue(fakes.read(self.project, rel).startswith("---\nmirror: v2\n"), rel)
        # A move with apply_moves takes the converted file into the fixed folder of the layout.
        lib.config_set(self.project, "apply_moves", "true")
        self.later(days=2)
        self.fake.pages["20004"]["parent"] = "20002"
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        moved = self.items("wiki")["20004"]["path"]
        self.assertTrue(moved.startswith("docs/ex/"), moved)
        self.assertIn("moved from notes/api.md", self.report())
        self.assertFalse(os.path.exists(os.path.join(self.project, "notes", "api.md")))
        # A layout with another fixed folder: the files adopt indexed in place stay where they are.
        lib.config_set(self.project, "layout.confluence", "wiki/{area}/{slug}.md")
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        items = self.items("wiki")
        self.assertEqual((items["20002"]["path"], items["20003"]["path"]), ("notes/req.md", "docs/kept/design.md"))
        self.assertTrue(items["20004"]["path"].startswith("wiki/ex/"), items["20004"])
        self.later(days=2)
        self.sync()
        self.assertNotIn("WARN .docsync/state.json", self.report())


def make_link(test, target, link, kind):
    """A junction (Windows only) or a symbolic link at link; the test is skipped when this system cannot make it."""
    if kind == "junction":
        if os.name != "nt":
            test.skipTest("a directory junction exists only on Windows")
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        try:
            os.symlink(target, link, target_is_directory=os.path.isdir(target))
        except (OSError, NotImplementedError) as exc:
            test.skipTest(f"cannot create a symbolic link here (the privilege is missing?): {exc}")

    def remove():
        """The link only, never the folder or the file it names."""
        if not os.path.lexists(link):
            return
        if os.path.islink(link) and not os.path.isdir(link):
            os.unlink(link)
        elif os.path.islink(link) and os.name != "nt":
            os.unlink(link)
        else:
            os.rmdir(link)
    test.addCleanup(remove)


class Links(unittest.TestCase):
    """A link, a junction or any other reparse point below the repository root is refused, so the text path of a
    mirror is its real path, and the fixed folder rule holds on disk."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "repo")
        for rel in ("commands", "src", "docs"):
            os.makedirs(os.path.join(self.root, rel))
        with open(os.path.join(self.root, "commands", "deploy.md"), "w", encoding="utf-8") as fh:
            fh.write("---\ndescription: Deploy\n---\nRun it.\n")

    def at(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def assert_refused(self, rel, link):
        with self.assertRaises(lib.PathError, msg=rel) as caught:
            lib.resolve_inside(self.root, rel, base="docs")
        self.assertIn(f"goes through {link}, which is a link, a junction or another reparse point",
                      caught.exception.message)

    def test_a_junction_inside_the_fixed_folder_is_refused(self):
        make_link(self, self.at("commands"), self.at("docs/ex"), "junction")
        for rel in ("docs/ex/x.md", "docs/ex/new/x.md", "docs/ex/deploy.md"):
            self.assert_refused(rel, "docs/ex")
        make_link(self, self.at("src"), self.at("docs/src"), "junction")
        self.assert_refused("docs/src/x.md", "docs/src")

    def test_a_symlink_inside_the_fixed_folder_is_refused(self):
        make_link(self, self.at("commands"), self.at("docs/t"), "symlink")
        for rel in ("docs/t/x.md", "docs/t/jira/EX-101.md"):
            self.assert_refused(rel, "docs/t")
        make_link(self, self.at("commands/deploy.md"), self.at("docs/deploy.md"), "symlink")
        self.assert_refused("docs/deploy.md", "docs/deploy.md")

    def test_a_link_below_a_deeper_folder_or_at_the_fixed_folder_itself_is_refused(self):
        kind = "junction" if os.name == "nt" else "symlink"
        os.makedirs(self.at("docs/ex/area"))
        make_link(self, self.at("commands"), self.at("docs/ex/area/deep"), kind)
        self.assert_refused("docs/ex/area/deep/x.md", "docs/ex/area/deep")
        self.assertEqual(lib.resolve_inside(self.root, "docs/ex/area/other/x.md", base="docs")[0],
                         "docs/ex/area/other/x.md")
        os.makedirs(self.at("wiki"))
        os.rename(self.at("docs"), self.at("old-docs"))
        make_link(self, self.at("commands"), self.at("docs"), kind)
        self.assert_refused("docs/x.md", "docs")
        with self.assertRaises(lib.PathError):
            lib.resolve_inside(self.root, "docs", base="docs", folder=True)       # adopt of the folder, too

    def test_a_tree_without_links_and_a_root_reached_through_a_link_stay_legal(self):
        os.makedirs(self.at("docs/ex/deep"))
        for rel in ("docs/ex/deep/x.md", "docs/ex/new/y.md", "docs/z.md"):
            self.assertEqual(lib.resolve_inside(self.root, rel, base="docs")[0], rel)
        # Only the folders below the root count: a clone reached through a junction or a link is fine.
        via = os.path.join(self.tmp.name, "via")
        make_link(self, self.root, via, "junction" if os.name == "nt" else "symlink")
        norm, absolute = lib.resolve_inside(via, "docs/ex/deep/x.md", base="docs")
        self.assertEqual(norm, "docs/ex/deep/x.md")
        self.assertEqual(absolute, os.path.join(via, "docs", "ex", "deep", "x.md"))


class LinkedFixedFolder(EngineCase):
    """A full sync with docs/ex linked to commands/ writes no mirror there, and nothing into commands/."""

    def run_with(self, kind):
        os.makedirs(os.path.join(self.project, "commands"))
        os.makedirs(os.path.join(self.project, "docs"))
        make_link(self, os.path.join(self.project, "commands"), os.path.join(self.project, "docs", "ex"), kind)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertEqual(os.listdir(os.path.join(self.project, "commands")), [])
        self.assertIn("which is a link, a junction or another reparse point", self.report())
        self.assertNotIn("- NEW docs/ex/", self.report())

    def test_a_junction(self):
        self.run_with("junction")

    def test_a_symlink(self):
        self.run_with("symlink")


class SmallRules(unittest.TestCase):
    def test_the_fixed_folder_is_compared_by_exact_segments(self):
        long_s = chr(0x17F)          # LATIN SMALL LETTER LONG S casefolds to s
        self.assertTrue(lib.under_base("docs/x.md", "docs"))
        self.assertTrue(lib.under_base("notes/EX-1/issue.md", "notes"))
        self.assertTrue(lib.under_base("docs/wiki/x.md", "docs/wiki"))
        for norm, base in (("doc" + long_s + "/evil.md", "docs"), ("docsx/evil.md", "docs"), ("docs", "docs"),
                           ("doc/s.md", "docs"), ("docs/wikix/x.md", "docs/wiki"), ("x.md", "")):
            self.assertFalse(lib.under_base(norm, base), ascii(norm))
        # Case is folded only where the file system folds it.
        self.assertEqual(lib.under_base("DOCS/evil.md", "docs"), os.name == "nt")

    def test_an_empty_layout_is_refused_with_a_plain_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = fakes.make_project(tmp)
            before = fakes.read(project, ".docsync/config.json")
            for value in ("", "   "):
                with self.assertRaises(lib.ConfigError, msg=repr(value)) as caught:
                    lib.config_set(project, "layout.confluence", value)
                self.assertEqual(caught.exception.message, "layout.confluence must not be empty")
                self.assertIn("config unset layout.confluence", caught.exception.hint)
            self.assertEqual(fakes.read(project, ".docsync/config.json"), before)
            raw = json.loads(before)
            raw["layout"] = {"jira": ""}
            lib.write_json_atomic(os.path.join(project, lib.DOC_DIR, lib.CONFIG_FILE), raw)
            with self.assertRaises(lib.ConfigError) as caught:
                lib.load_config(project)
            self.assertIn("must not be empty", caught.exception.message)

    def test_a_number_and_a_page_url_take_ascii_digits_only(self):
        arabic = "".join(chr(0x661 + i) for i in range(2))           # Arabic-Indic one and two
        with self.assertRaises(lib.ConfigError):
            lib._coerce("int", (0, 100), arabic, "max_bodies_per_run")
        self.assertEqual(lib._coerce("int", (0, 100), " 12 ", "max_bodies_per_run"), 12)
        url = "https://example.atlassian.net/wiki/spaces/S/pages/" + arabic + "/Title"
        self.assertEqual(lib.strip_title_segment(url), url)
        self.assertEqual(lib.strip_title_segment("https://example.atlassian.net/wiki/spaces/S/pages/12/Title"),
                         "https://example.atlassian.net/wiki/spaces/S/pages/12")

class LayoutRules(unittest.TestCase):
    REFUSED = {
        "{slug}.md": "mirrors live under one fixed folder such as docs/",
        "{area}/{slug}.md": "mirrors live under one fixed folder such as docs/",
        ".kiro/steering/{slug}.md": "mirrors are documents; use docs/...",
        ".cursor/rules/{slug}.md": "mirrors are documents; use docs/...",
        ".clinerules/{slug}.md": "mirrors are documents; use docs/...",
        ".agents/skills/{slug}/SKILL.md": "mirrors are documents; use docs/...",
        ".github/ISSUE_TEMPLATE/{slug}.md": "mirrors are documents; use docs/...",
        ".gemini/{slug}.md": "mirrors are documents; use docs/...",
        ".codex/{slug}.md": "mirrors are documents; use docs/...",
        "docs/{slug}.mdx": "a mirror is a document, never a script or a config file",
    }

    def test_a_layout_without_a_fixed_folder_with_another_dot_folder_or_mdx_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = fakes.make_project(tmp)
            before = fakes.read(project, ".docsync/config.json")
            for template, hint in self.REFUSED.items():
                with self.assertRaises(lib.ConfigError, msg=template) as caught:
                    lib.check_template(template)
                self.assertIn(hint, caught.exception.hint, template)
                with self.assertRaises(lib.ConfigError, msg=template):
                    lib.config_set(project, "layout.confluence", template)
            self.assertEqual(fakes.read(project, ".docsync/config.json"), before)

    def test_a_fixed_folder_must_be_plain_names_and_hold_no_dot_folder(self):
        for template in (".notes/{slug}.md", ".notes/{key}/issue.md", "notes/.cursor/{slug}.md", "docs/.notes/{slug}.md",
                         "docs/.hidden/{slug}.md", "docs /{slug}.md",
                         "docs./{slug}.md", "con/{slug}.md", "docs//x/{slug}.md", "docs/../x/{slug}.md",
                         "docs/{area}/../{slug}.md", "a:b/{slug}.md"):
            with self.assertRaises(lib.ConfigError, msg=template):
                lib.check_template(template)

    def test_the_default_and_other_plain_layouts_stay_legal(self):
        for template in (lib.DEFAULTS["layout"]["confluence"], lib.DEFAULTS["layout"]["jira"],
                         "notes/sources/{id}-{slug}.md", "notes/{key}/issue.md", "NOTES/{key}/issue.md",
                         "wiki/{slug}.md", "tickets/{key}.md", "confluence/{near}/{slug}.md", "docs/wiki/x-{slug}.md",
                         "docs/{area}/{slug}.txt"):
            lib.check_template(template)


class NameStems(unittest.TestCase):
    def test_a_file_name_an_agent_loads_is_refused_by_its_stem_at_any_depth(self):
        with tempfile.TemporaryDirectory() as root:
            for rel in ("docs/AGENTS.override.md", "docs/sub/AGENTS.override.md", "docs/x/CLAUDE.local.md",
                        "docs/claude.md", "docs/gemini.md", "docs/WARP.md", "docs/QWEN.md", "docs/crush.md",
                        "docs/copilot-instructions.md", "docs/Agent.md", "docs/agents.notes.txt"):
                with self.assertRaises(lib.PathError, msg=rel) as caught:
                    lib.resolve_inside(root, rel, base="docs")
                self.assertIn("which an agent loads", caught.exception.message)
            for rel in ("docs/_claude.md", "docs/claude-notes.md", "docs/agentsx.md", "docs/my.claude.md",
                        "docs/claude.md/x.md", "docs/agents/x.md"):
                self.assertEqual(lib.resolve_inside(root, rel, base="docs")[0], rel)


if __name__ == "__main__":
    unittest.main()
