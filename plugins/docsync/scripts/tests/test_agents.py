"""Agents first: the sync runs in docsync-runner, and only bind, which needs the person's yes on
a config diff, stays in the main session. This release reads through the current Atlassian catalog; publishing is
not available, so the publisher agent holds no Atlassian tool and the runner holds only read tools."""
import os
import re
import unittest

import fakes

PREFIXES = (
    "mcp__plugin_atlassian_atlassian__",
    "mcp__claude_ai_Atlassian__",
    "mcp__claude_ai_Atlassian_MCP__",
    "mcp__claude_ai_Atlassian_Rovo__",
    "mcp__atlassian__",
)
READ_TOOLS = ("getConfluenceContent", "searchConfluence", "executeRead", "getJiraIssue", "searchJiraIssuesUsingJql")
RUNNER_ATLASSIAN_TOOLS = READ_TOOLS
WRITE_TOOLS = (
    "createConfluenceContent", "updateConfluenceContent", "executeWrite", "executeDestructive",
    "createConfluencePage", "updateConfluencePage",
    "createJiraIssue", "editJiraIssue", "transitionJiraIssue", "addOrEditJiraIssueComment",
)
OLD_TOOLS = ("getConfluencePage", "getConfluencePageDescendants", "searchConfluenceUsingCql",
             "createConfluencePage", "updateConfluencePage")
# No procedure of either agent uses Glob, Grep or the Skill tool: each agent reads its skill file with Read.
BASE_TOOLS = {"Bash", "Read", "ToolSearch"}
GATE_LINE = ("publishing is not available in this release: the current Atlassian write tools are not supported yet; "
             "Jira is never written")
OLD_NAMES_LINE = ("Atlassian MCP offers the old tool names: docsync needs the current ones; "
                  "update the Atlassian plugin")
NOT_CONNECTED_LINE = "Atlassian MCP not connected: run /mcp"


def read(*parts):
    with open(os.path.join(fakes.PLUGIN, *parts), encoding="utf-8") as fh:
        return fh.read()


REPOSITORY = os.path.dirname(os.path.dirname(fakes.PLUGIN))     # the plugin folder is plugins/docsync


def read_repository(*parts):
    """A file of the repository that holds this plugin (README.md, CHANGELOG.md, the marketplace catalog), or None
    when the plugin folder sits outside that repository, as an installed copy does."""
    path = os.path.join(REPOSITORY, *parts)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def frontmatter(text):
    head = text.split("\n---", 1)[0]
    out = {}
    for line in head.split("\n")[1:]:
        m = re.match(r"^([a-z-]+):\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


class RunnerAgent(unittest.TestCase):
    def setUp(self):
        self.text = read("agents", "docsync-runner.md")
        self.front = frontmatter(self.text)
        self.tools = {t.strip() for t in self.front["tools"].split(",")}

    def test_name_description_and_model(self):
        self.assertEqual(self.front["name"], "docsync-runner")
        self.assertIn("Use when", self.front["description"])
        self.assertIn("Not for", self.front["description"])
        self.assertEqual(self.front["model"], "haiku")

    def test_the_six_read_tools_are_listed_under_every_prefix(self):
        for prefix in PREFIXES:
            for tool in RUNNER_ATLASSIAN_TOOLS:
                self.assertIn(prefix + tool, self.tools)
        atlassian = {t for t in self.tools if t.startswith("mcp__")}
        self.assertEqual(len(atlassian), len(PREFIXES) * len(RUNNER_ATLASSIAN_TOOLS))
        self.assertEqual(self.tools - atlassian, BASE_TOOLS)

    def test_no_write_tool_and_no_old_name_is_listed(self):
        for tool in self.tools:
            for name in WRITE_TOOLS + OLD_TOOLS:
                self.assertFalse(tool.endswith("__" + name), tool)
        self.assertFalse(self.tools & {"Write", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "Agent", "Task"})

    def test_the_probe_names_the_five_read_tools_and_both_stop_lines(self):
        probe = self.text.split("2. Read `", 1)[0]
        for tool in READ_TOOLS:
            self.assertIn("`" + tool + "`", probe)
        for prefix in PREFIXES:
            self.assertIn(prefix, probe)
        self.assertIn("`" + OLD_NAMES_LINE + "`", probe)
        self.assertIn("`" + NOT_CONNECTED_LINE + "`", probe)
        self.assertNotEqual(OLD_NAMES_LINE, NOT_CONNECTED_LINE)
        for old in ("getConfluencePage", "getConfluencePageDescendants", "searchConfluenceUsingCql"):
            self.assertIn(old, probe)

    def test_old_names_stop_line_is_the_same_in_the_command_and_the_skill(self):
        for rel in (("commands", "docsync.md"), ("skills", "docsync", "SKILL.md")):
            flat = " ".join(read(*rel).split())
            self.assertIn(OLD_NAMES_LINE, flat, rel)
            self.assertIn(NOT_CONNECTED_LINE, flat, rel)

    def test_execute_read_rule_and_no_discover(self):
        flat = " ".join(self.text.split())
        self.assertIn("Use `executeRead` only with the operation the script planned", flat)
        self.assertIn("do not repeat it and do not look for another operation", flat)
        self.assertNotIn("discover", self.text)
        self.assertNotIn("discover", read("skills", "docsync", "SKILL.md"))
        self.assertIn("`executeWrite` or `executeDestructive`", flat)

    def test_final_message_stays_two_lines_and_follows_the_skill(self):
        self.assertIn("report: .docsync/last-report.md", self.text)
        self.assertIn("Totals: ...", self.text)
        self.assertIn("skills/docsync/SKILL.md", self.text)
        self.assertIn("never call a write tool", self.text)


class PublisherAgent(unittest.TestCase):
    def setUp(self):
        self.text = read("agents", "docsync-publisher.md")
        self.front = frontmatter(self.text)
        self.tools = {t.strip() for t in self.front["tools"].split(",")}

    def test_name_description_and_model(self):
        self.assertEqual(self.front["name"], "docsync-publisher")
        self.assertIn("Use when", self.front["description"])
        self.assertIn("Not for", self.front["description"])
        self.assertIn("publishing is not available in this release", self.front["description"])
        self.assertEqual(self.front["model"], frontmatter(read("agents", "docsync-runner.md"))["model"])

    def test_no_write_tool_and_no_atlassian_tool_at_all(self):
        self.assertEqual(self.tools, {"Bash", "Read"})
        self.assertFalse([t for t in self.tools if t.startswith("mcp__")])
        self.assertFalse([t for t in self.tools if "Jira" in t])
        for name in WRITE_TOOLS + OLD_TOOLS:
            self.assertFalse([t for t in self.tools if t.endswith(name)], name)
        self.assertFalse(self.tools & {"Write", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "Agent", "Task"})

    def test_body_follows_the_skill_ends_with_the_gate_line_and_returns_one_line(self):
        self.assertIn("skills/docsync-publish/SKILL.md", self.text)
        self.assertIn("publish-check", self.text)
        self.assertIn(GATE_LINE, " ".join(self.text.split()))
        self.assertIn("`Not published:`", self.text)
        skill = read("skills", "docsync-publish", "SKILL.md")
        self.assertIn("Exactly one line", skill)
        self.assertIn("docsync:docsync-publisher", skill)
        self.assertIn(GATE_LINE, skill)
        self.assertIn("Publishing is not available in this release", skill)


class NarrowTriggers(unittest.TestCase):
    """The publish skill, the publisher agent and the regression skill trigger only on a request that names docsync
    or its marker, so a Confluence or Jira request for another tool is not routed to them."""
    MARKER = '"docsync: authored"'
    COMMAND = '"/docsync publish <file>"'
    OLD_PHRASES = ("publish this page to Confluence", "push my edits to the wiki page",
                   "create the Confluence draft from this file", "update the page we created",
                   "check the plugin after an update")

    def description(self, *parts):
        return frontmatter(read(*parts))["description"]

    def check_form(self, text):
        self.assertTrue(text.startswith("Use when "), text)
        self.assertLessEqual(len(text), 350, text)
        for old in self.OLD_PHRASES:
            self.assertNotIn(old, text)

    def test_the_publish_skill_needs_the_marker_or_the_command(self):
        text = self.description("skills", "docsync-publish", "SKILL.md")
        self.check_form(text)
        use_when = text.split(". ", 1)[0]
        self.assertIn(self.MARKER, use_when)
        self.assertIn(self.COMMAND, use_when)
        self.assertIn("publishing is not available in this release", text)
        for not_for in ("Not for any other Confluence write", "not for mirrors", "not for Jira (never written)",
                        "not for pages written by hand in Confluence"):
            self.assertIn(not_for, text)

    def test_the_publisher_agent_needs_the_marker_and_the_command(self):
        text = self.description("agents", "docsync-publisher.md")
        self.check_form(text)
        use_when = text.split(". ", 1)[0]
        self.assertIn(self.MARKER, use_when)
        self.assertIn(self.COMMAND, use_when)
        self.assertIn("Not for any other Confluence write", text)

    def test_every_regression_trigger_names_docsync(self):
        text = self.description("skills", "docsync-regression", "SKILL.md")
        self.check_form(text)
        phrases = re.findall(r'"([^"]+)"', text.split(". ", 1)[0])
        self.assertGreaterEqual(len(phrases), 3, text)
        for phrase in phrases:
            self.assertIn("docsync", phrase)
        self.assertIn("Writes nothing to Atlassian", text)


class SkillsUsePluginRoot(unittest.TestCase):
    SKILLS = ("docsync", "docsync-bind", "docsync-publish", "docsync-regression")
    SCRIPTS = {"docsync-regression": "regression.py"}            # every other skill runs docsync.py

    def test_no_relative_hint_is_left(self):
        for name in self.SKILLS:
            text = read("skills", name, "SKILL.md")
            self.assertNotIn("../../", text, name)
            self.assertNotIn("base directory", text, name)

    def test_the_seven_hints_became_plugin_root_paths(self):
        counts = {name: read("skills", name, "SKILL.md").count("${CLAUDE_PLUGIN_ROOT}/references/")
                  for name in self.SKILLS}
        self.assertEqual(counts, {"docsync": 2, "docsync-bind": 1, "docsync-publish": 1, "docsync-regression": 0})
        for name in self.SKILLS:
            text = read("skills", name, "SKILL.md")
            script = self.SCRIPTS.get(name, "docsync.py")
            self.assertIn('`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/%s"`' % script, text, name)

    def test_the_main_skill_names_the_current_tools(self):
        text = " ".join(read("skills", "docsync", "SKILL.md").split())
        for tool in READ_TOOLS:
            self.assertIn("`" + tool + "`", text)
        self.assertIn("`executeRead` call carries `name` and `inputs`", text)
        self.assertIn("never `executeWrite` or `executeDestructive`", text)

    def test_every_path_a_skill_names_exists(self):
        for name in self.SKILLS:
            text = read("skills", name, "SKILL.md")
            for rel in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_./-]+\.[a-z]+)", text):
                self.assertTrue(os.path.isfile(os.path.join(fakes.PLUGIN, rel)), (name, rel))


class CommandRouting(unittest.TestCase):
    def setUp(self):
        self.text = read("commands", "docsync.md")

    def bullet(self, word):
        m = re.search(r"^- \*\*`" + re.escape(word) + r"[^\n]*\n(?:  [^\n]*\n|\n(?=  ))*", self.text, re.M)
        self.assertIsNotNone(m, word)
        return m.group(0)

    def test_publish_runs_in_the_publisher_agent_and_says_it_is_not_available(self):
        publish = self.bullet("publish <file>`.")
        self.assertIn("docsync:docsync-publisher", publish)
        self.assertIn("do not read the file", publish)
        self.assertIn("not available in this release", publish)
        self.assertIn("Not published:", publish)

    def test_bind_stays_in_the_session(self):
        bind = self.bullet("bind <sentence>`.")
        self.assertIn("docsync-bind", bind)
        self.assertIn("in this session", bind)
        self.assertNotIn("subagent", bind)

    def test_doctor_runs_the_script_without_network(self):
        doctor = self.bullet("doctor`.")
        self.assertIn("DS doctor", doctor)
        self.assertIn("No network", doctor)
        self.assertIn("doctor: OK", doctor)

    def test_regression_says_the_nested_sessions_read_but_never_write(self):
        regression = " ".join(self.bullet("regression`.").split())
        self.assertIn("makes no Atlassian write call; the nested sessions read one real page and one real issue",
                      regression)
        self.assertNotIn("makes no Atlassian call", regression)

    def test_pull_and_check_run_in_the_runner_agent(self):
        self.assertIn("docsync:docsync-runner", self.text)

    def test_probe_sentence_names_the_current_tools_and_both_stop_lines(self):
        flat = " ".join(self.text.split())
        for tool in READ_TOOLS:
            self.assertIn(tool, flat)
        self.assertIn(NOT_CONNECTED_LINE, flat)
        self.assertIn(OLD_NAMES_LINE, flat)

    def test_no_old_tool_name_is_left(self):
        for old in OLD_TOOLS:
            self.assertNotIn(old + "`", self.text)
        # only inside the two old-names probes: the lookup in this session and the sentence for the agent
        self.assertEqual(self.text.count("getConfluencePage"), 4)


class ReleaseMetadata(unittest.TestCase):
    def repository_file(self, *parts):
        text = read_repository(*parts)
        if text is None:
            self.skipTest("this plugin folder is not inside its repository (an installed copy)")
        return text

    def test_version_and_changelog_agree(self):
        import json
        plugin = json.loads(read(".claude-plugin", "plugin.json"))
        self.assertEqual(plugin["version"], "0.3.0")
        changelog = self.repository_file("CHANGELOG.md")
        self.assertIn("## [0.3.0] - 2026-12-13", changelog)
        self.assertEqual(re.findall(r"(?m)^## \[", changelog), ["## ["], "the first public release is the only entry")

    def test_the_marketplace_entry_installs_this_folder_under_the_manifest_name(self):
        import json
        plugin = json.loads(read(".claude-plugin", "plugin.json"))
        catalog = json.loads(self.repository_file(".claude-plugin", "marketplace.json"))
        self.assertEqual(catalog["name"], "itwillrock")
        entries = [e for e in catalog["plugins"] if e["name"] == plugin["name"]]
        self.assertEqual(len(entries), 1, catalog["plugins"])
        source = os.path.normpath(os.path.join(REPOSITORY, entries[0]["source"]))
        self.assertEqual(os.path.normcase(source), os.path.normcase(os.path.normpath(fakes.PLUGIN)))
        self.assertNotIn("version", entries[0])                  # the version lives in plugin.json only

    def test_readme_command_table_and_script_list_name_doctor(self):
        readme = self.repository_file("README.md")
        self.assertIn("| `/docsync:docsync doctor` |", readme)
        self.assertIn("`status`, `doctor`, `prune`", readme.replace("\n", " "))
        self.assertIn("no Python 3.8 or later on PATH", " ".join(readme.split()))
        self.assertIn("claude plugin marketplace add coredeveloper/docsync", readme)
        self.assertIn("claude plugin install docsync@itwillrock", readme)

    def test_headless_job_lists_use_the_current_names(self):
        text = read("workflows", "README.md")
        allowed = re.search(r'--allowedTools "([^"]+)"', text).group(1).split(",")
        disallowed = re.search(r'--disallowedTools "([^"]+)"', text).group(1).split(",")
        prefix = "mcp__plugin_atlassian_atlassian__"
        for tool in READ_TOOLS:
            self.assertIn(prefix + tool, allowed)
        self.assertEqual(sorted(disallowed), sorted(
            prefix + n for n in ("createConfluenceContent", "updateConfluenceContent", "executeWrite",
                                 "executeDestructive")))
        self.assertFalse(set(allowed) & set(disallowed))


if __name__ == "__main__":
    unittest.main()
