"""A committed state.json is checked on load: crafted ids and paths are dropped, never trusted."""
import json
import os
import unittest
from unittest import mock

import fakes
import docsync_lib as lib
from test_engine import API, EngineCase

SECRET = "---\ntitle: outside\n---\nA file outside the repository.\n"


class HostileState(EngineCase):
    def state_file(self):
        return os.path.join(self.project, lib.DOC_DIR, lib.STATE_FILE)

    def raw_state(self):
        with open(self.state_file(), encoding="utf-8") as fh:
            return json.load(fh)

    def write_state(self, raw):
        lib.write_json_atomic(self.state_file(), raw, sort_keys=True)

    def outside_file(self):
        """A Markdown file next to the repository folder, which "../outside.md" names from the root."""
        path = os.path.join(os.path.dirname(self.project), "outside.md")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(SECRET)
        return path

    def point_item_outside(self):
        raw = self.raw_state()
        item = raw["bindings"]["wiki"]["items"]["20004"]
        item.update({"path": "../outside.md", "adopted": True, "body_sha256": None})
        self.write_state(raw)

    def repo_texts(self):
        found = []
        for dirpath, _, names in os.walk(self.project):
            for name in names:
                with open(os.path.join(dirpath, name), "rb") as fh:
                    found.append(fh.read())
        return found

    def assert_outside_untouched(self, outside):
        self.assertTrue(os.path.isfile(outside), "the outside file was moved away")
        with open(outside, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), SECRET)
        self.assertFalse(any(b"A file outside the repository." in t for t in self.repo_texts()),
                         "the outside file reached the repository")

    def test_a_crafted_path_with_apply_moves_neither_reads_nor_moves_the_outside_file(self):
        lib.config_set(self.project, "apply_moves", "true")
        self.sync()
        outside = self.outside_file()
        self.point_item_outside()
        self.later(days=2)
        self.fake.pages["20004"]["parent"] = "20002"
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assert_outside_untouched(outside)
        self.assertIn("- WARN .docsync/state.json · confluence 20004 · dropped from state.json (binding wiki): "
                      "../outside.md resolves outside the repository root", self.report())
        raw = self.raw_state()
        self.assertNotIn(lib.STATE_DROPPED, raw)
        self.assertNotIn("../outside.md", json.dumps(raw))
        path = raw["bindings"]["wiki"]["items"]["20004"]["path"]      # the sweep indexed the page again, inside
        self.assertEqual(lib.resolve_inside(self.project, path)[0], path)

    def test_the_move_checks_its_source_path_even_when_the_load_check_is_off(self):
        lib.config_set(self.project, "apply_moves", "true")
        self.sync()
        outside = self.outside_file()
        self.point_item_outside()
        self.later(days=2)
        self.fake.pages["20004"]["parent"] = "20002"
        with mock.patch.object(lib, "drop_invalid_state", lambda root, state: []):
            self.sync()
        self.assert_outside_untouched(outside)
        # The move uses item_path too: the item is dropped (the next sweep indexes it again), and nothing moves.
        self.assertIn("- INVALID ../outside.md · confluence 20004 · dropped from state.json: "
                      "../outside.md resolves outside the repository root; nothing written", self.report())
        self.assertNotIn("20004", self.items("wiki"))

    def test_ids_that_are_not_page_ids_or_issue_keys_are_dropped(self):
        self.sync()
        raw = self.raw_state()
        good = raw["bindings"]["wiki"]["items"]["20002"]
        # Arabic-Indic and fullwidth digits are Unicode digits, but no page id or issue key: ids are ASCII only.
        arabic, fullwidth = "".join(chr(0x661 + i) for i in range(3)), "".join(chr(0xFF11 + i) for i in range(3))
        for bad in ("../../x", "20002 OR 1=1", "EX-1\nnext", "abc", "", arabic, fullwidth):
            raw["bindings"]["wiki"]["items"][bad] = dict(good)
        raw["bindings"]["issues"]["items"]["ex 101"] = dict(raw["bindings"]["issues"]["items"]["EX-101"])
        raw["bindings"]["issues"]["items"]["EX-" + chr(0x661)] = dict(raw["bindings"]["issues"]["items"]["EX-101"])
        raw["bindings"]["odd"] = ["not", "an", "object"]
        raw["bindings"]["empty"] = {"items": "not an object"}
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(sorted(state["bindings"]["wiki"]["items"]), ["20001", "20002", "20003", "20004", "20005"])
        self.assertEqual(sorted(state["bindings"]["issues"]["items"]), ["EX-101", "EX-102"])
        self.assertNotIn("odd", state["bindings"])
        self.assertEqual(state["bindings"]["empty"]["items"], {})
        reasons = {(b, i): r for b, i, r in state[lib.STATE_DROPPED]}
        self.assertEqual(reasons[("wiki", "../../x")], "the id is not a page id or an issue key")
        self.assertEqual(reasons[("issues", "ex 101")], "the id is not a page id or an issue key")
        self.assertEqual(reasons[("odd", None)], "the binding entry is not an object")
        for bad in (("wiki", arabic), ("wiki", fullwidth), ("issues", "EX-" + chr(0x661))):
            self.assertEqual(reasons[bad], "the id is not a page id or an issue key", ascii(bad))
        self.assertEqual(len(reasons), 11)

    def test_paths_that_leave_the_repository_or_enter_a_tool_folder_are_dropped(self):
        self.sync()
        raw = self.raw_state()
        items = raw["bindings"]["wiki"]["items"]
        for iid, path in (("20001", "../outside.md"), ("20002", "C:/Windows/x.md"), ("20003", ".git/config"),
                          ("20004", ".claude/commands/x.md"), ("20005", 7)):
            items[iid]["path"] = path
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(state["bindings"]["wiki"]["items"], {})
        self.assertEqual([i for _, i, _ in state[lib.STATE_DROPPED]], ["20001", "20002", "20003", "20004", "20005"])

    def test_paths_that_windows_reads_as_a_tool_folder_are_dropped(self):
        self.sync()
        os.makedirs(os.path.join(self.project, ".claude", "commands"), exist_ok=True)
        raw = self.raw_state()
        items = raw["bindings"]["wiki"]["items"]
        for iid, path in (("20001", ".claude./commands/x.md"), ("20002", ".claude /commands/x.md"),
                          ("20003", ".git./hooks/pre-commit"), ("20004", ".claude::$INDEX_ALLOCATION/commands/x.md")):
            items[iid]["path"] = path
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(sorted(state["bindings"]["wiki"]["items"]), ["20005"])
        self.assertEqual([i for _, i, _ in state[lib.STATE_DROPPED]], ["20001", "20002", "20003", "20004"])
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertEqual(os.listdir(os.path.join(self.project, ".claude", "commands")), [])

    def agent_files(self):
        """Every file under the project whose name an agent loads, or anything under .github/."""
        found = []
        for dirpath, _, names in os.walk(self.project):
            for name in names:
                rel = os.path.relpath(os.path.join(dirpath, name), self.project).replace(os.sep, "/")
                if lib.agent_name_rule(name) or rel.casefold().startswith(".github/"):
                    found.append(rel)
        return found

    def test_paths_to_files_an_agent_loads_or_github_runs_are_dropped(self):
        # One committed state.json line must not make a sync write page text into a file a tool loads.
        self.sync()
        raw = self.raw_state()
        wiki, issues = raw["bindings"]["wiki"]["items"], raw["bindings"]["issues"]["items"]
        for item, path in ((wiki["20001"], "CLAUDE.md"), (wiki["20002"], "docs/x/CLAUDE.md"),
                           (wiki["20003"], ".github/workflows/x.yml"), (wiki["20004"], ".github/copilot-instructions.md"),
                           (wiki["20005"], "cLaUdE.mD"), (issues["EX-101"], "AGENTS.md"), (issues["EX-102"], ".mcp.json")):
            item.update({"path": path, "content_sha256": None})
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(state["bindings"]["wiki"]["items"], {})
        self.assertEqual(state["bindings"]["issues"]["items"], {})
        self.assertEqual(len(state[lib.STATE_DROPPED]), 7)
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertEqual(self.agent_files(), [])
        self.assertIn("dropped from state.json (binding wiki): CLAUDE.md is a file named CLAUDE.md, which an agent "
                      "loads", self.report())
        # The sweep indexed every item again, at its layout path.
        self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
        self.assertEqual(sorted(self.items("issues")), ["EX-101", "EX-102"])
        for iid, item in self.items("wiki").items():
            self.assertEqual(lib.resolve_inside(self.project, item["path"])[0], item["path"], iid)

    def test_a_path_that_does_not_end_in_md_is_dropped_while_the_layout_makes_md(self):
        self.sync()
        raw = self.raw_state()
        wiki = raw["bindings"]["wiki"]["items"]
        for iid, path in (("20001", "package.json"), ("20002", "Makefile"), ("20003", "docs/x.txt"),
                          ("20004", "docs/ex/x.MD")):
            wiki[iid]["path"] = path
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(sorted(state["bindings"]["wiki"]["items"]), ["20004", "20005"])
        reasons = {i: r for _, i, r in state[lib.STATE_DROPPED]}
        self.assertEqual(reasons["20001"], "package.json does not end in a documentation suffix "
                                           "(.md .markdown .txt .rst .adoc), so it is no mirror")
        self.assertEqual(reasons["20003"], "docs/x.txt does not end in .md, the suffix the layout of this binding makes")
        # A .txt layout keeps .txt paths and .md paths (adopt indexes .md files in place). A script or a config file
        # is never kept, and a layout such as docs/{area}/{slug} is refused.
        with self.assertRaises(lib.ConfigError):
            lib.config_set(self.project, "layout.confluence", "docs/{area}/{slug}")
        lib.config_set(self.project, "layout.confluence", "docs/{area}/{slug}.txt")
        state = lib.load_state(self.project)
        self.assertEqual(sorted(state["bindings"]["wiki"]["items"]), ["20003", "20004", "20005"])
        self.assertEqual(len(state["bindings"]["issues"]["items"]), 2)

    def assert_nowhere(self, paths):
        for path in paths:
            self.assertFalse(os.path.lexists(os.path.join(self.project, *path.split("/"))), path)

    def test_paths_into_a_nested_tool_folder_or_another_tools_dot_folder_are_dropped_and_never_written(self):
        # A deny list of tool folders cannot be complete, so the rule is by shape: a tool folder at any depth, and
        # any folder that starts with a dot, is refused.
        paths = ["docs/ex/.claude/skills/evil/SKILL.md", "docs/.claude/commands/x.md", "docs/.claude/agents/x.md",
                 "AGENT.md", ".github/chatmodes/x.chatmode.md", ".clinerules/x.md", ".cursor/rules/x.md",
                 ".gemini/x.md", ".windsurf/rules/x.md", ".kiro/steering/x.md"]
        self.sync()
        for batch in (paths[:7], paths[7:]):
            raw = self.raw_state()
            items = [raw["bindings"]["wiki"]["items"][i] for i in ("20001", "20002", "20003", "20004", "20005")]
            items += [raw["bindings"]["issues"]["items"][k] for k in ("EX-101", "EX-102")]
            for item, path in zip(items, batch):
                item.update({"path": path, "content_sha256": None})
            self.write_state(raw)
            state = lib.load_state(self.project)
            self.assertEqual(len(state[lib.STATE_DROPPED]), len(batch), state[lib.STATE_DROPPED])
            self.later(days=2)
            final, _ = self.sync()
            self.assertEqual(final["status"], "done", final)
            self.assert_nowhere(paths)
            self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
            self.assertEqual(sorted(self.items("issues")), ["EX-101", "EX-102"])
        self.assertIn("dropped from state.json (binding wiki): .gemini/x.md is inside .gemini/, a folder whose name "
                      "starts with a dot", self.report())

    def test_a_link_into_a_nested_tool_folder_is_dropped_and_never_written(self):
        self.sync()
        target = os.path.join(self.project, "docs", "sub", ".claude", "skills", "s")
        os.makedirs(target)
        made = []
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(target, os.path.join(self.project, "docs", "lnk"))
            made.append("docs/lnk")
        try:
            os.symlink(target, os.path.join(self.project, "docs", "sym"), target_is_directory=True)
            made.append("docs/sym")
        except (OSError, NotImplementedError):
            pass
        try:
            if not made:
                self.skipTest("cannot create a link here")
            raw = self.raw_state()
            for iid, link in zip(("20004", "20005"), made):
                raw["bindings"]["wiki"]["items"][iid].update({"path": link + "/SKILL.md", "content_sha256": None})
            self.write_state(raw)
            state = lib.load_state(self.project)
            self.assertEqual(len(state[lib.STATE_DROPPED]), len(made))
            self.later(days=2)
            final, _ = self.sync()
            self.assertEqual(final["status"], "done", final)
            self.assertEqual(os.listdir(target), [])
        finally:
            for link in made:
                path = os.path.join(self.project, *link.split("/"))
                os.unlink(path) if os.path.islink(path) else os.rmdir(path)   # the link, never the folder it names

    def test_a_script_path_under_a_txt_layout_is_dropped_and_never_written(self):
        lib.config_set(self.project, "layout.confluence", "docs/{area}/{slug}.txt")
        self.sync()
        self.assertTrue(all(i["path"].endswith(".txt") for i in self.items("wiki").values()))
        paths = ["x.sh", "Makefile", "setup.py", ".envrc", "docs/run.ps1"]
        raw = self.raw_state()
        for iid, path in zip(("20001", "20002", "20003", "20004", "20005"), paths):
            raw["bindings"]["wiki"]["items"][iid].update({"path": path, "content_sha256": None})
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(state["bindings"]["wiki"]["items"], {})
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assert_nowhere(paths)
        self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
        self.assertTrue(all(i["path"].endswith(".txt") for i in self.items("wiki").values()))

    def test_layouts_in_another_fixed_folder_sync_and_a_layout_change_drops_the_old_folder(self):
        lib.config_set(self.project, "layout.confluence", "notes/sources/{id}-{slug}.md")
        lib.config_set(self.project, "layout.jira", "notes/{key}/issue.md")
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        wiki, issues = self.items("wiki"), self.items("issues")
        self.assertTrue(all(i["path"].startswith("notes/sources/") for i in wiki.values()), wiki)
        self.assertEqual(issues["EX-101"]["path"], "notes/EX-101/issue.md")
        for item in list(wiki.values()) + list(issues.values()):
            self.assertTrue(os.path.isfile(os.path.join(self.project, *item["path"].split("/"))), item["path"])
        self.assertNotIn(lib.STATE_DROPPED, lib.load_state(self.project))
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertNotIn("WARN .docsync/state.json", self.report())
        # A new layout outside notes/: the old items under notes/sources are no longer under the fixed folder, so
        # they are dropped and mirrored again under the new layout. The old files stay for a person.
        old = sorted(i["path"] for i in self.items("wiki").values())
        lib.config_set(self.project, "layout.confluence", "docs/{area}/{slug}.md")
        state = lib.load_state(self.project)
        self.assertEqual(state["bindings"]["wiki"]["items"], {})
        self.assertEqual(sorted(state["bindings"]["issues"]["items"]), ["EX-101", "EX-102"])
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertTrue(all(i["path"].startswith("docs/") for i in self.items("wiki").values()))
        self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
        for path in old:
            self.assertTrue(os.path.isfile(os.path.join(self.project, *path.split("/"))), path)

    def test_a_path_with_a_control_character_or_a_device_name_is_dropped_and_the_sync_ends_done(self):
        self.sync()
        raw = self.raw_state()
        wiki = raw["bindings"]["wiki"]["items"]
        for iid, path in (("20002", "docs/a" + chr(0) + ".md"), ("20003", "docs/a" + chr(27) + "[31m.md"),
                          ("20004", "docs/con.md"), ("20005", "docs/a" + chr(0x202E) + "dm.md")):
            wiki[iid]["path"] = path
        self.write_state(raw)
        state = lib.load_state(self.project)
        self.assertEqual(sorted(state["bindings"]["wiki"]["items"]), ["20001"])
        self.assertEqual(sorted(i for _, i, _ in state[lib.STATE_DROPPED]), ["20002", "20003", "20004", "20005"])
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        report = self.report()
        for c in (chr(0), chr(27), chr(0x202E)):
            self.assertNotIn(c, report)
            self.assertNotIn(c, json.dumps(final, ensure_ascii=False))
        self.assertIn("docs/a" + chr(92) + "x1b[31m.md holds a control or format character", report)
        self.assertEqual(sorted(self.items("wiki")), ["20001", "20002", "20003", "20004", "20005"])
        if os.name != "nt":   # on Windows docs/con.md names the console, so only a POSIX disk can show the file
            self.assertFalse(os.path.exists(os.path.join(self.project, "docs", "con.md")))
        for iid, item in self.items("wiki").items():
            self.assertEqual(lib.resolve_inside(self.project, item["path"])[0], item["path"], iid)

    def test_a_state_file_of_the_wrong_shape_does_not_crash(self):
        for raw in ({"bindings": []}, {"bindings": {"wiki": None}}, {"bindings": {"wiki": {"items": [1]}}}, []):
            with open(self.state_file(), "w", encoding="utf-8") as fh:
                json.dump(raw, fh)
            state = lib.load_state(self.project)
            self.assertIsInstance(state["bindings"], dict)
            lib.binding_state(state, "wiki")

    def test_a_normal_state_file_round_trips_unchanged(self):
        self.sync()
        with open(self.state_file(), "rb") as fh:
            before = fh.read()
        state = lib.load_state(self.project)
        self.assertNotIn(lib.STATE_DROPPED, state)
        lib.save_state(self.project, state)
        with open(self.state_file(), "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.later(days=2)
        final, _ = self.sync()
        self.assertNotIn("WARN .docsync/state.json", self.report())
        self.assertTrue(os.path.isfile(os.path.join(self.project, *API.split("/"))))

    def test_a_page_titled_claude_is_mirrored_as_underscore_claude_md(self):
        self.fake.pages["20004"]["title"] = "CLAUDE"
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        path = self.items("wiki")["20004"]["path"]
        self.assertEqual(path, "docs/ex/design-notes-fixture-edition/_claude.md")
        self.assertTrue(os.path.isfile(os.path.join(self.project, *path.split("/"))))
        self.assertIn("- NEW " + path, self.report())
        self.assertNotIn("claude.md", [n.casefold() for n in os.listdir(os.path.dirname(os.path.join(self.project, path)))])
        self.assertEqual(self.agent_files(), [])

    def test_a_mirror_an_older_run_wrote_as_agents_md_is_mirrored_again_as_underscore_agents_md(self):
        self.fake.pages["20004"]["title"] = "Agents"
        self.sync()
        raw = self.raw_state()
        item = raw["bindings"]["wiki"]["items"]["20004"]
        self.assertEqual(item["path"], "docs/ex/design-notes-fixture-edition/_agents.md")
        old = "docs/ex/design-notes-fixture-edition/agents.md"     # where 176847d and older put it
        os.replace(os.path.join(self.project, *item["path"].split("/")), os.path.join(self.project, *old.split("/")))
        item["path"] = old
        self.write_state(raw)
        self.later(days=2)
        final, _ = self.sync()
        self.assertEqual(final["status"], "done", final)
        self.assertEqual(self.items("wiki")["20004"]["path"], "docs/ex/design-notes-fixture-edition/_agents.md")
        self.assertIn("- NEW docs/ex/design-notes-fixture-edition/_agents.md · confluence 20004", self.report())
        self.assertTrue(os.path.isfile(os.path.join(self.project, *old.split("/"))), "the old file stays for a person")

    def test_adopt_skips_a_file_in_a_tool_folder(self):
        folder = os.path.join(self.project, ".claude", "commands")
        os.makedirs(folder)
        with open(os.path.join(folder, "x.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write('---\npage_id: "20002"\n---\nBody.\n')
        code, text = fakes.cli(self.project, "adopt", self.project, "--binding", "wiki")
        self.assertIn("SKIP .claude/commands/x.md: .claude/commands/x.md is inside .claude/", text)
        self.assertNotIn("20002", lib.load_state(self.project)["bindings"].get("wiki", {}).get("items", {}))


if __name__ == "__main__":
    unittest.main()
