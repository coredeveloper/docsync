"""Config precedence, the instruction-file block parser, set and unset with diffs, init, bind."""
import json
import os
import tempfile
import unittest

import fakes
import docsync_lib as lib

BLOCK = """# Project notes

Some prose with `inline` code.

```docsync
# comments and blank lines are skipped

layout.jira: tickets/{key}.md
min_interval_minutes: 15
apply_moves: true
bindings.wiki.area: handbook
bindings.issues.feature: "tickets and bugs"
```

```python
layout.confluence: not/read/{slug}.md
```

~~~~ docsync
names: keep
~~~~
"""


NL = chr(10)
FENCE = "```docsync" + NL + "{}" + "```" + NL


class BlockParserTests(unittest.TestCase):
    def test_parse_blocks(self):
        entries = lib.parse_instruction_blocks(BLOCK)
        keys = [(k, v) for k, v, _ in entries]
        self.assertIn(("layout.jira", "tickets/{key}.md"), keys)
        self.assertIn(("min_interval_minutes", 15), keys)
        self.assertIn(("apply_moves", True), keys)
        self.assertIn(("bindings.issues.feature", "tickets and bugs"), keys)
        self.assertIn(("names", "keep"), keys)
        self.assertNotIn("layout.confluence", [k for k, _ in keys])

    def test_line_numbers(self):
        entries = {k: line for k, _, line in lib.parse_instruction_blocks(BLOCK)}
        self.assertEqual(BLOCK.split("\n")[entries["layout.jira"] - 1], "layout.jira: tickets/{key}.md")

    def test_bad_line_is_reported(self):
        entries = lib.parse_instruction_blocks("```docsync\nthis is not a key value line\n```\n")
        self.assertEqual(entries[0][0], None)


class PrecedenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = fakes.make_project(self.tmp.name, extra={"min_interval_minutes": 30})
        with open(os.path.join(self.project, "CLAUDE.md"), "w", encoding="utf-8") as fh:
            fh.write(BLOCK)

    def tearDown(self):
        self.tmp.cleanup()

    def test_order_cli_config_blocks_defaults(self):
        cfg, sources = lib.load_config(self.project, {"apply_moves": False})
        self.assertEqual(cfg["min_interval_minutes"], 30)           # config.json beats the block (15)
        self.assertEqual(sources["min_interval_minutes"], ".docsync/config.json")
        self.assertEqual(cfg["layout"]["jira"], "tickets/{key}.md")  # block beats the default
        self.assertTrue(sources["layout.jira"].startswith("CLAUDE.md:"))
        self.assertFalse(cfg["apply_moves"])                        # the command line beats the block (true)
        self.assertEqual(sources["apply_moves"], "command line")
        self.assertEqual(cfg["layout"]["confluence"], "docs/{area}/{feature}/{slug}.md")
        self.assertEqual(sources["layout.confluence"], "default")
        self.assertEqual(cfg["sweep_every_hours"], 24)

    def test_bindings_merge_by_name(self):
        cfg, sources = lib.load_config(self.project)
        names = [b["name"] for b in cfg["bindings"]]
        self.assertEqual(names, ["wiki", "issues"])                 # bindings come from config.json only
        wiki, issues = cfg["bindings"]
        self.assertEqual(wiki["area"], "ex")                        # config.json beats the block (handbook)
        self.assertEqual(issues["feature"], "tickets and bugs")     # a layout field from the block
        self.assertTrue(sources["bindings.issues.feature"].startswith("CLAUDE.md:"))
        self.assertEqual(issues["names"], "keep")                   # inherits the global names from the block
        self.assertEqual(issues["include_root"], True)

    def test_a_block_cannot_widen_what_is_read_or_weaken_a_safety_switch(self):
        # A contributor's CLAUDE.md or AGENTS.md block must not add a binding, change the site, or turn
        # on auto runs, raw tool output or live publishing. Each of these is refused with a pointer to config.
        refused = {
            "bindings.extra.source: jira": "cannot create the binding extra",
            "bindings.wiki.root: 20009": "cannot be set in an instruction file",
            "bindings.issues.jql: project = SECRET": "cannot be set in an instruction file",
            "site: elsewhere.example.invalid": "cannot be set in an instruction file",
            "cloud_id: 00000000-0000-4000-8000-000000000000": "cannot be set in an instruction file",
            "session_start: auto": "may not set session_start",
            "compact_tool_output: false": "may not set compact_tool_output",
            "publish_status: current": "may not set publish_status",
        }
        for line, message in refused.items():
            with open(os.path.join(self.project, "CLAUDE.md"), "w", encoding="utf-8") as fh:
                fh.write(FENCE.format(line + NL))
            with self.assertRaises(lib.ConfigError, msg=line) as ctx:
                lib.load_config(self.project)
            self.assertIn(message, ctx.exception.message, line)
            self.assertIn("CLAUDE.md:2", ctx.exception.message, line)
        allowed = NL.join(["session_start: off", "compact_tool_output: true", "publish_status: draft", "names: keep"])
        with open(os.path.join(self.project, "CLAUDE.md"), "w", encoding="utf-8") as fh:
            fh.write(FENCE.format(allowed + NL))
        cfg, sources = lib.load_config(self.project)
        self.assertEqual((cfg["session_start"], cfg["compact_tool_output"], cfg["publish_status"], cfg["names"]),
                         ("off", True, "draft", "keep"))
        # The same keys are fine in config.json and on the command line.
        lib.config_set(self.project, "session_start", "auto")
        cfg, _ = lib.load_config(self.project, {"publish_status": "current"})
        self.assertEqual((cfg["session_start"], cfg["publish_status"]), ("auto", "current"))

    def test_instruction_files_list(self):
        with open(os.path.join(self.project, "AGENTS.md"), "w", encoding="utf-8") as fh:
            fh.write("```docsync\nbackups_days: 3\n```\n")
        cfg, sources = lib.load_config(self.project, {"instruction_files": ["AGENTS.md"]})
        self.assertEqual(cfg["backups_days"], 3)
        self.assertEqual(cfg["layout"]["jira"], "docs/{area}/{feature}/jira/{key}.md")  # CLAUDE.md no longer read

    def test_unknown_key_refused(self):
        with self.assertRaises(lib.ConfigError) as ctx:
            lib.load_config(self.project, {"sesion_start": "off"})
        self.assertIn("sesion_start", ctx.exception.message)

    def test_bad_values_refused(self):
        for key, value in (("session_start", "sometimes"), ("max_bodies_per_run", 0), ("apply_moves", "maybe"),
                           ("layout.confluence", "../{slug}.md/{nope}"), ("names", "anonymous")):
            with self.assertRaises(lib.ConfigError, msg=key):
                lib.load_config(self.project, {key: value})

    def test_binding_needs_root_or_jql(self):
        raw = lib.load_raw_config(self.project)
        raw["bindings"].append({"name": "broken", "source": "confluence"})
        lib.write_json_atomic(lib.doc_path(self.project, lib.CONFIG_FILE), raw)
        with self.assertRaises(lib.ConfigError):
            lib.load_config(self.project)

    def test_feature_from_matches_source(self):
        with self.assertRaises(lib.ConfigError):
            lib.load_config(self.project, {"bindings.wiki.feature_from": "epic"})

    def test_cloud_id_defaults_to_site(self):
        cfg, sources = lib.load_config(self.project)
        self.assertEqual(cfg["cloud_id"], "https://example.atlassian.net")     # the URL form; every read tool takes it
        self.assertEqual(sources["cloud_id"], "from site")
        cfg, _ = lib.load_config(self.project, {"site": "https://Example.Atlassian.net/wiki"})
        self.assertEqual(cfg["site"], "example.atlassian.net")
        self.assertEqual(cfg["cloud_id"], "https://example.atlassian.net")

    def test_a_configured_cloud_id_overrides_the_site_form(self):
        uuid = "00000000-0000-4000-8000-000000000000"
        cfg, sources = lib.load_config(self.project, {"cloud_id": uuid})
        self.assertEqual((cfg["cloud_id"], sources["cloud_id"]), (uuid, "command line"))
        self.assertEqual(lib.Engine(self.project, cfg, {"bindings": {}}, {}).cloud, uuid)
        cfg, _ = lib.load_config(self.project)
        self.assertEqual(lib.Engine(self.project, cfg, {"bindings": {}}, {}).cloud, "https://example.atlassian.net")
        self.assertEqual(lib.Engine(self.project, {"site": "example.atlassian.net", "bindings": []}, {"bindings": {}}, {}).cloud,
                         "https://example.atlassian.net")


class SetUnsetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = fakes.make_project(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_prints_a_unified_diff(self):
        diff, raw = lib.config_set(self.project, "layout.jira", "tickets/{key}.md")
        self.assertIn("--- a/.docsync/config.json", diff)
        self.assertIn('+    "jira": "tickets/{key}.md"', diff)
        self.assertEqual(raw["layout"]["jira"], "tickets/{key}.md")

    def test_set_types(self):
        lib.config_set(self.project, "min_interval_minutes", "15")
        lib.config_set(self.project, "apply_moves", "true")
        lib.config_set(self.project, "bindings.wiki.root", "20009")
        raw = lib.load_raw_config(self.project)
        self.assertEqual(raw["min_interval_minutes"], 15)
        self.assertIs(raw["apply_moves"], True)
        self.assertEqual(raw["bindings"][0]["root"], "20009")

    def test_set_refuses_and_leaves_the_file(self):
        before = fakes.read(self.project, ".docsync/config.json")
        with self.assertRaises(lib.ConfigError):
            lib.config_set(self.project, "max_bodies_per_run", "-1")
        with self.assertRaises(lib.ConfigError):
            lib.config_set(self.project, "bindings.nope.area", "x")
        self.assertEqual(fakes.read(self.project, ".docsync/config.json"), before)

    def test_unset(self):
        lib.config_set(self.project, "backups_days", "3")
        diff, raw = lib.config_set(self.project, "backups_days", None, unset=True)
        self.assertIn('-  "backups_days": 3', diff)
        self.assertNotIn("backups_days", raw)
        with self.assertRaises(lib.ConfigError):
            lib.config_set(self.project, "bindings.wiki.root", None, unset=True)

    def test_dry_run_shows_the_diff_and_writes_nothing(self):
        before = fakes.read(self.project, ".docsync/config.json")
        code, text = fakes.cli(self.project, "config", "set", "layout.jira", "tickets/{key}.md", "--dry-run")
        self.assertEqual(code, 0, text)
        self.assertIn('+    "jira": "tickets/{key}.md"', text)
        self.assertIn("dry run: nothing was written", text)
        code, text = fakes.cli(self.project, "bind", "add", "--name", "more", "--jira", "project = EX", "--dry-run")
        self.assertIn('+      "name": "more"', text)
        code, text = fakes.cli(self.project, "bind", "remove", "wiki", "--dry-run")
        self.assertIn('-      "name": "wiki"', text)
        self.assertEqual(fakes.read(self.project, ".docsync/config.json"), before)
        code, text = fakes.cli(self.project, "config", "set", "max_bodies_per_run", "0", "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: max_bodies_per_run must be between 1 and 1000", text)

    def test_cli_config_show_sources(self):
        code, text = fakes.cli(self.project, "config", "show", "--sources")
        self.assertEqual(code, 0)
        self.assertIn('site = "example.atlassian.net"  (.docsync/config.json)', text)
        self.assertIn('session_start = "remind"  (default)', text)
        self.assertIn('bindings.wiki.root = "20001"  (.docsync/config.json)', text)


class InitBindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.project)

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_writes_config_and_gitignore(self):
        lines = lib.init_project(self.project, "https://example.atlassian.net/wiki/home")
        self.assertIn("created .docsync/config.json", lines)
        raw = lib.load_raw_config(self.project)
        self.assertEqual(raw, {"site": "example.atlassian.net", "bindings": []})
        ignore = fakes.read(self.project, ".docsync/.gitignore").split("\n")
        for line in ("staging/", "backups/", "active-run.json", "active-publish.json"):
            self.assertIn(line, ignore)
        self.assertEqual(lib.init_project(self.project), ["already initialized, nothing changed"])

    def test_bind_add_from_url_list_remove(self):
        lib.init_project(self.project)
        diff = lib.bind_add(self.project, "hub", "confluence",
                            "https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example+Hub",
                            area="ex", feature_from="depth1")
        self.assertIn('+      "root": "20001"', diff)
        self.assertIn('+  "site": "example.atlassian.net"', diff)
        lib.bind_add(self.project, "tickets", "jira", "project = EX")
        cfg, _ = lib.load_config(self.project)
        self.assertEqual([b["name"] for b in cfg["bindings"]], ["hub", "tickets"])
        with self.assertRaises(lib.ConfigError):
            lib.bind_add(self.project, "hub", "jira", "project = EX")
        with self.assertRaises(lib.ConfigError):
            lib.bind_add(self.project, "other", "confluence", "https://elsewhere.example.invalid/wiki/spaces/X/pages/1")
        with self.assertRaises(lib.ConfigError):
            lib.bind_add(self.project, "Bad Name", "jira", "project = EX")
        # Unicode digits pass str.isdigit(), but no page id holds them: they would reach the CQL and the call params.
        for digits in (chr(0x661) + chr(0x662), chr(0xFF11), chr(0xB2)):
            with self.assertRaises(lib.ConfigError, msg=ascii(digits)):
                lib.bind_add(self.project, "uni", "confluence", digits)
            with self.assertRaises(lib.ConfigError, msg=ascii(digits)):
                lib.config_set(self.project, "bindings.hub.root", digits)
        self.assertNotIn("uni", [b["name"] for b in lib.load_config(self.project)[0]["bindings"]])
        self.assertEqual(lib.load_config(self.project)[0]["bindings"][0]["root"], "20001")
        diff, kept = lib.bind_remove(self.project, "tickets")
        self.assertIn('-      "name": "tickets"', diff)
        cfg, _ = lib.load_config(self.project)
        self.assertEqual([b["name"] for b in cfg["bindings"]], ["hub"])

    def test_the_plugin_folder_is_refused_even_inside_a_synced_repo(self):
        import shutil
        import subprocess
        import sys
        lib.init_project(self.project, "example.atlassian.net")
        copy = os.path.join(self.project, "vendor", "docsync")
        os.makedirs(os.path.join(copy, "scripts"))
        for name in ("docsync.py", "docsync_lib.py"):
            shutil.copy(os.path.join(fakes.SCRIPTS, name), os.path.join(copy, "scripts", name))
        script = os.path.join(copy, "scripts", "docsync.py")
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        inside = subprocess.run([sys.executable, script, "status"], cwd=copy, env=env, capture_output=True,
                                encoding="utf-8")
        self.assertEqual(inside.returncode, 1)
        self.assertIn("this is the docsync plugin folder, not a project", inside.stderr)
        outside = subprocess.run([sys.executable, script, "status"], cwd=self.project, env=env, capture_output=True,
                                 encoding="utf-8")
        self.assertEqual(outside.returncode, 0, outside.stderr)
        self.assertIn("docsync status · 0 bindings", outside.stdout)

    def test_cli_bind_add_prints_diff_and_next_step(self):
        fakes.cli(self.project, "init", "--site", "example.atlassian.net")
        code, text = fakes.cli(self.project, "bind", "add", "--name", "hub", "--confluence", "20001", "--area", "ex")
        self.assertEqual(code, 0, text)
        self.assertIn("next: /docsync check --binding hub", text)
        code, text = fakes.cli(self.project, "bind", "list")
        self.assertIn("hub: confluence root 20001", text)


if __name__ == "__main__":
    unittest.main()
