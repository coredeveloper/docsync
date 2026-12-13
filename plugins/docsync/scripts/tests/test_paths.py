"""Slugs, path templates and path safety."""
import os
import tempfile
import unittest

import fakes  # noqa: F401  (puts scripts/ on sys.path)
import docsync_lib as lib


class SlugTests(unittest.TestCase):
    def test_first_five_words_lowercase(self):
        self.assertEqual(lib.slugify("Requirements for an API plugin and more words"),
                         "requirements-for-an-api-plugin")

    def test_punctuation_colon_hash_quotes(self):
        self.assertEqual(lib.slugify('API #2 "Quoted" Details'), "api-2-quoted-details")
        self.assertEqual(lib.slugify("Design Notes: Fixture Edition"), "design-notes-fixture-edition")
        self.assertEqual(lib.slugify("What's in a name?"), "whats-in-a-name")

    def test_newlines_and_a_dash_line(self):
        self.assertEqual(lib.slugify("First line\n---\nsecond line"), "first-line-second-line")

    def test_length_cap(self):
        slug = lib.slugify("Supercalifragilisticexpialidocious " * 5)
        self.assertLessEqual(len(slug), 60)
        self.assertFalse(slug.endswith("-"))

    def test_non_ascii_folds_or_drops(self):
        self.assertEqual(lib.slugify("Café déjà vu"), "cafe-deja-vu")
        self.assertEqual(lib.slugify("日本語のタイトル"), "")

    def test_dashes_collapse(self):
        self.assertEqual(lib.slugify("a -- b --- c"), "a-b-c")

    def test_safe_token(self):
        self.assertEqual(lib.safe_token("../../etc"), "etc")
        self.assertEqual(lib.safe_token("EX-101", keep_case=True), "EX-101")
        self.assertEqual(lib.safe_token("My Area / Sub"), "my-area-sub")


class TemplateTests(unittest.TestCase):
    def values(self, **kw):
        base = {"area": "ex", "feature": "fixture", "slug": "page", "id": "20001", "key": "", "project": "",
                "epic": "", "component": "", "parent_path": "", "depth1": ""}
        base.update(kw)
        return base

    def test_default_confluence_layout(self):
        self.assertEqual(lib.render_template("docs/{area}/{feature}/{slug}.md", self.values()), "docs/ex/fixture/page.md")

    def test_empty_segments_collapse(self):
        self.assertEqual(lib.render_template("docs/{area}/{parent_path}/{slug}.md", self.values()), "docs/ex/page.md")

    def test_reserved_names_get_an_underscore(self):
        for name in ("con", "PRN", "aux", "nul", "com1", "lpt9"):
            out = lib.render_template("docs/{slug}.md", self.values(slug=name))
            self.assertEqual(out, f"docs/_{name}.md")
        self.assertEqual(lib.render_template("docs/{feature}/{slug}.md", self.values(feature="con")),
                         "docs/_con/page.md")
        self.assertEqual(lib.render_template("docs/{slug}.md", self.values(slug="console")), "docs/console.md")

    def test_a_name_an_agent_loads_gets_an_underscore(self):
        # A page titled CLAUDE would give claude.md, which Claude Code loads as instructions. It is mirrored as
        # _claude.md, as a reserved name is, so the page is never refused.
        for slug, want in (("claude", "docs/_claude.md"), ("agents", "docs/_agents.md"), ("gemini", "docs/_gemini.md"),
                           ("copilot-instructions", "docs/_copilot-instructions.md"), ("claude-notes", "docs/claude-notes.md")):
            self.assertEqual(lib.render_template("docs/{slug}.md", self.values(slug=slug)), want)
        self.assertEqual(lib.render_template("docs/{slug}/CLAUDE.md", self.values()), "docs/page/_CLAUDE.md")
        # The rule is by stem, the part of the name before its first dot: CLAUDE.local.md and AGENTS.override.md
        # get the underscore too. A folder of such a name is no file an agent loads, so it keeps its name.
        self.assertEqual(lib.render_template("docs/{slug}/CLAUDE.local.md", self.values()),
                         "docs/page/_CLAUDE.local.md")
        self.assertEqual(lib.render_template("docs/{slug}/AGENTS.override.md", self.values()),
                         "docs/page/_AGENTS.override.md")
        self.assertEqual(lib.render_template("docs/{area}/{slug}.md", self.values(area="agents")), "docs/agents/page.md")
        self.assertEqual(lib.render_template("docs/{area}/{slug}.md", self.values(area="workflows")),
                         "docs/workflows/page.md")
        with tempfile.TemporaryDirectory() as root:
            for template, values in (("docs/{slug}.md", self.values(slug="claude")),
                                     ("docs/{slug}/CLAUDE.md", self.values()),
                                     ("docs/{slug}/AGENTS.override.md", self.values()),
                                     ("docs/{slug}.md", self.values(slug="warp"))):
                rel = lib.render_template(template, values)
                self.assertEqual(lib.resolve_inside(root, rel, base=lib.template_base(template))[0], rel)

    def test_unknown_token_refused(self):
        with self.assertRaises(lib.ConfigError):
            lib.render_template("docs/{title}.md", self.values())

    def test_template_needs_an_identity_token(self):
        with self.assertRaises(lib.ConfigError):
            lib.check_template("docs/{area}/index.md")

    def test_template_base_is_the_fixed_folder_before_the_first_token(self):
        self.assertEqual(lib.template_base("confluence/{near}/{slug}.md"), "confluence")
        self.assertEqual(lib.template_base("docs/{area}/{feature}/{slug}.md"), "docs")
        self.assertEqual(lib.template_base("docs/wiki/x-{slug}.md"), "docs/wiki")
        self.assertEqual(lib.template_base("{near}/{slug}.md"), "")
        lib.check_template("confluence/{near}/{slug}.md")

    def test_a_layout_must_end_in_a_documentation_suffix(self):
        # A mirror is a document. A layout that makes a script, a config file or a name with no suffix is refused
        # when the config is read, with a plain message.
        for t in ("docs/{slug}", ".husky/{slug}", "docs/{slug}.sh", "docs/{slug}.json", "docs/{slug}.md.py",
                  "docs/{slug}.yml", "{slug}/Makefile"):
            with self.assertRaises(lib.ConfigError, msg=t) as caught:
                lib.check_template(t)
            self.assertIn("must end in a documentation suffix", caught.exception.message)
        for t in ("docs/{slug}.md", "docs/{slug}.MD", "docs/{slug}.markdown", "docs/{slug}.txt",
                  "docs/{slug}.rst", "docs/{slug}.adoc", "notes/{key}/issue.md", "notes/sources/{id}-{slug}.md"):
            lib.check_template(t)

    def test_absolute_template_refused(self):
        for t in ("/etc/{slug}.md", "C:/x/{slug}.md", "\\\\server\\{slug}.md"):
            with self.assertRaises(lib.ConfigError):
                lib.check_template(t)


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, ".docsync"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_inside(self):
        norm, absolute = lib.resolve_inside(self.root, "docs/a/../b/x.md")
        self.assertEqual(norm, "docs/b/x.md")
        self.assertTrue(absolute.startswith(self.root))

    def test_traversal_refused(self):
        for rel in ("../../x.md", "docs/../../x.md", "..", "docs/../.."):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)

    def test_absolute_refused(self):
        for rel in ("/etc/passwd", "C:/Windows/x.md", "c:x.md"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)

    def test_never_inside_docsync_or_git(self):
        for rel in (".docsync/state.json", ".git/config", ".DOCSYNC/x.md", ".claude/commands/x.md",
                    ".Claude/settings.json", "docs/../.claude/x.md", ".husky/pre-commit", ".githooks/pre-push",
                    ".vscode/settings.json", ".idea/workspace.xml"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)

    def test_a_layout_into_a_tool_folder_or_into_github_docs_is_refused(self):
        # A tool folder is refused even when it is the fixed folder of the layout. Such a layout is refused when the
        # config is read (check_template), because no layout may start with a dot folder. resolve_inside refuses the
        # paths as well.
        for template in (".claude/commands/{slug}.md", ".claude/skills/{slug}/SKILL.md", ".husky/{slug}.md",
                         "docs/.claude/{slug}.md", ".github/docs/{slug}.md"):
            with self.assertRaises(lib.ConfigError, msg=template):
                lib.check_template(template)
        for rel, base in ((".claude/commands/x.md", ".claude/commands"), (".claude/skills/x/SKILL.md", ".claude/skills"),
                          (".husky/x.md", ".husky"), ("docs/.claude/x.md", "docs/.claude")):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel, base=base)
        rel = ".github/docs/x.md"
        for base in ("", "docs", ".github/docs"):
            with self.assertRaises(lib.PathError, msg=base):
                lib.resolve_inside(self.root, rel, base=base)
        with self.assertRaises(lib.PathError):
            lib.resolve_inside(self.root, "docs/.claude/x.md")

    def symlink(self, target, link, is_dir):
        try:
            os.symlink(target, link, target_is_directory=is_dir)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"cannot create a symlink here: {exc}")

    def test_a_segment_that_windows_reads_as_another_name_is_refused(self):
        # Windows drops a trailing dot or space from a name, and a colon starts a stream name, so each of these
        # opens .claude, .git or docs on NTFS. They are refused on every system: no layout renders such a segment.
        for rel in (".claude./commands/x.md", ".claude /commands/x.md", ".git./hooks/pre-commit", ".docsync./state.json",
                    ".claude::$INDEX_ALLOCATION/commands/x.md", ".claude:x/commands/x.md", "docs./x.md",
                    "docs/x.md.", "docs/x.md ", "docs/a:b.md", "docs/.../x.md"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)

    def test_a_file_an_agent_loads_or_github_runs_is_refused_at_any_depth(self):
        for rel in ("CLAUDE.md", "docs/x/CLAUDE.md", "cLaUdE.mD", "claude.local.md", "AGENTS.md", "docs/agents.md",
                    "GEMINI.md", ".mcp.json", "docs/.MCP.json", ".github/copilot-instructions.md",
                    "docs/Copilot-Instructions.md", ".github/workflows/x.yml", ".GitHub/Workflows/x.md",
                    ".github/actions/a/action.yml", ".github/instructions/x.md", ".github/prompts/x.md",
                    ".github/agents/x.md", "docs/../.github/workflows/x.yml"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)
        for rel in ("docs/claude-notes.md", "docs/_claude.md", "docs/claude.md/x.md", "docs/workflows/x.md"):
            self.assertEqual(lib.resolve_inside(self.root, rel)[0], rel)
        for rel in (".github/docs/x.md", ".github/_workflows/x.md"):
            self.assertEqual(lib.github_rule(rel.split("/")), "", rel)          # not a folder GitHub runs or loads
            with self.assertRaises(lib.PathError, msg=rel) as caught:          # but a dot folder all the same
                lib.resolve_inside(self.root, rel, base=".github")
            self.assertIn("starts with a dot", caught.exception.message)

    def test_agent_md_and_github_chatmodes_are_refused(self):
        for rel, base in (("AGENT.md", ""), ("docs/agent.md", "docs"), (".github/chatmodes/x.chatmode.md", ".github"),
                          (".GitHub/ChatModes/x.md", ".github")):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel, base=base)

    def test_a_tool_folder_at_any_depth_is_refused(self):
        # Claude Code loads a nested .claude/skills folder, so a tool folder is refused at every depth, and even
        # inside the fixed folder of a layout.
        for rel, base in (("docs/ex/.claude/skills/evil/SKILL.md", "docs"), ("docs/.claude/commands/x.md", "docs"),
                          ("docs/.claude/agents/x.md", ""), ("docs/a/.git/hooks/x.md", "docs"),
                          ("docs/.Claude/x.md", "docs/.claude"), (".claude/skills/x/SKILL.md", ".claude/skills"),
                          ("docs/.docsync/x.md", "docs/.docsync"), ("docs/x/.vscode/x.md", "")):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel, base=base)
            self.assertIn("which docsync never writes mirrors into", caught.exception.message)

    def test_a_dot_folder_is_refused_even_when_it_is_named_as_the_fixed_folder(self):
        for rel in (".clinerules/x.md", ".cursor/rules/x.md", ".gemini/x.md", ".windsurf/rules/x.md",
                    ".kiro/steering/x.md", ".roo/rules/x.md", ".amazonq/rules/x.md", ".junie/guidelines.md",
                    ".continue/rules/x.md", "docs/.hidden/x.md", ".github/docs/x.md", ".notes/sources/1-x.md"):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel, base="docs")
            self.assertIn("starts with a dot", caught.exception.message)
        for rel, base in (("notes/sources/20001-x.md", "notes/sources"), ("notes/EX-1/issue.md", "notes"),
                          ("docs/ex/x.md", "docs"), ("docs/ex/x.md", "notes"), ("docs/.md", "docs")):
            self.assertEqual(lib.resolve_inside(self.root, rel, base=base)[0], rel)
        for rel, base in ((".notes/x.md", ".notes"), (".NOTES/EX-1/issue.md", ".notes"),
                          (".notes/sources/1-x.md", ".notes/sources"), ("docs/.notes/x.md", "docs/.notes")):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel, base=base)
            self.assertIn("starts with a dot", caught.exception.message)

    def test_a_name_without_a_documentation_suffix_is_refused(self):
        for rel in ("x.sh", "Makefile", "setup.py", ".envrc", "docs/run.ps1", "package.json", "docs/x.md.sh",
                    "docs/x.yml", "docs/README"):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel)
            self.assertIn("does not end in a documentation suffix", caught.exception.message)
        for rel in ("docs/x.md", "docs/x.MD", "docs/x.markdown", "docs/x.txt", "docs/x.rst",
                    "docs/x.adoc"):
            self.assertEqual(lib.resolve_inside(self.root, rel)[0], rel)
        # A folder (adopt) needs no suffix, but its folders pass the same rules.
        self.assertTrue(lib.resolve_inside(self.root, "docs/ex", folder=True)[1].endswith("ex"))
        for rel in ("docs/.claude", ".cursor/rules", ".github/workflows"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel, folder=True)

    def test_a_link_to_a_nested_tool_folder_is_refused(self):
        target = os.path.join(self.root, "docs", "sub", ".claude", "skills", "s")
        os.makedirs(target)
        made = []
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(target, os.path.join(self.root, "docs", "lnk"))
            made.append("docs/lnk")
        try:
            os.symlink(target, os.path.join(self.root, "docs", "sym"), target_is_directory=True)
            made.append("docs/sym")
        except (OSError, NotImplementedError):
            pass
        try:
            if not made:
                self.skipTest("cannot create a link here")
            for link in made:
                with self.assertRaises(lib.PathError, msg=link) as caught:
                    lib.resolve_inside(self.root, link + "/SKILL.md", base="docs")
                self.assertIn("on disk", caught.exception.message)
                self.assertIn("docs/sub/.claude/", caught.exception.message)
        finally:
            for link in made:
                path = os.path.join(self.root, *link.split("/"))
                os.unlink(path) if os.path.islink(path) else os.rmdir(path)   # the link, never the folder it names

    def test_a_link_to_a_file_an_agent_loads_is_refused(self):
        with open(os.path.join(self.root, "CLAUDE.md"), "w", encoding="utf-8") as fh:
            fh.write("instructions\n")
        os.makedirs(os.path.join(self.root, ".github", "workflows"))
        os.makedirs(os.path.join(self.root, "docs"))
        self.symlink(os.path.join(self.root, "CLAUDE.md"), os.path.join(self.root, "docs", "notes.md"), False)
        self.symlink(os.path.join(self.root, ".github", "workflows"), os.path.join(self.root, "docs", "wf"), True)
        for rel, part in (("docs/notes.md", "CLAUDE.md"), ("docs/wf/x.md", ".github/workflows/")):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel)
            self.assertIn(part, caught.exception.message)
            self.assertIn("on disk", caught.exception.message)

    def test_a_control_character_or_a_character_windows_refuses_is_refused(self):
        for c in (chr(0), chr(9), chr(10), chr(27), chr(0x7F), chr(0x202E), chr(0x200B), chr(0xFEFF),
                  "<", ">", '"', "|", "?", "*"):
            rel = "docs/a" + c + ".md"
            with self.assertRaises(lib.PathError, msg=ascii(rel)) as caught:
                lib.resolve_inside(self.root, rel)
            # The path is shown escaped, so a control character never reaches a terminal raw.
            self.assertTrue(all(32 <= ord(ch) < 127 for ch in caught.exception.message),
                            ascii(caught.exception.message))
        self.assertIn("docs/a" + chr(92) + "x1b[31m.md", self.refusal("docs/a" + chr(27) + "[31m.md"))

    def refusal(self, rel):
        with self.assertRaises(lib.PathError) as caught:
            lib.resolve_inside(self.root, rel)
        return caught.exception.message

    def test_a_windows_device_name_is_refused(self):
        for rel in ("docs/con.md", "docs/CON", "con/x.md", "docs/nul.txt", "docs/Com1.md", "docs/lpt9.md",
                    "docs/con .md", "docs/aux.tar.gz"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)
        for rel in ("docs/_con.md", "docs/console.md", "docs/com10.md", "docs/x.con.md"):
            self.assertEqual(lib.resolve_inside(self.root, rel)[0], rel)

    def test_com_and_lpt_with_a_superscript_digit_are_refused(self):
        # Older Windows versions read COM and LPT with a superscript 1, 2 or 3 as a device.
        for dev in ("com", "LPT"):
            for cp in (0xB9, 0xB2, 0xB3):
                rel = "docs/" + dev + chr(cp) + ".md"
                with self.assertRaises(lib.PathError, msg=ascii(rel)):
                    lib.resolve_inside(self.root, rel)

    def test_a_line_separator_or_an_unusual_space_is_refused(self):
        # A line or paragraph separator breaks a report line, and an unusual space hides in one.
        for cp in (0x2028, 0x2029, 0xA0, 0x2007, 0x3000, 0x1680):
            rel = "docs/a" + chr(cp) + "b.md"
            with self.assertRaises(lib.PathError, msg=ascii(rel)) as caught:
                lib.resolve_inside(self.root, rel)
            self.assertIn("docs/a" + ascii(chr(cp))[1:-1] + "b.md", caught.exception.message)
            self.assertTrue(all(32 <= ord(ch) < 127 for ch in caught.exception.message))
        self.assertEqual(lib.resolve_inside(self.root, "docs/a b.md")[0], "docs/a b.md")

    def test_every_rendered_layout_still_passes(self):
        values = {"area": "a. ", "slug": "x..", "id": "1", "key": "EX-1", "feature": "f"}
        for template, want in (("docs/{area}/{slug}.md", "docs/a/x...md"), ("docs/{area}./{slug} /{id}.md", "docs/a/x/1.md"),
                               ("wiki/x-{id}.md", "wiki/x-1.md"), ("notes/{key}/issue.md", "notes/EX-1/issue.md"),
                               ("notes/sources/{id}-{slug}.md", "notes/sources/1-x...md"),
                               ("docs/{area}/{feature}/{slug}.txt", "docs/a/f/x...txt")):
            rel = lib.render_template(template, values)
            self.assertEqual(lib.resolve_inside(self.root, rel, base=lib.template_base(template))[0], want, template)

    def test_a_tool_folder_lower_in_the_tree_is_refused(self):
        # docs/.claude/x.md is a tool folder at depth 2. .github/docs/x.md is inside a dot folder, which is refused
        # even when it is named as the fixed folder, because no layout may start with a dot folder.
        os.makedirs(os.path.join(self.root, "docs", ".claude"))
        os.makedirs(os.path.join(self.root, ".github", "docs"))
        for rel, base in (("docs/.claude/x.md", "docs"), (".github/docs/x.md", "docs"),
                          (".github/docs/x.md", ".github/docs")):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel, base=base)

    def test_a_short_name_of_a_tool_folder_is_refused(self):
        if os.name != "nt":
            self.skipTest("8.3 short names exist only on Windows")
        import ctypes
        folder = os.path.join(self.root, ".claude")
        os.makedirs(os.path.join(folder, "commands"))
        buf = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetShortPathNameW(folder, buf, 1024):
            self.skipTest("GetShortPathNameW failed on this volume")
        short = os.path.basename(buf.value)
        if short.lower() == ".claude":
            self.skipTest("this volume makes no 8.3 short names")
        for rel in (short + "/commands/x.md", short + "/settings.json", short.lower() + "/x.md"):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel)
            self.assertIn(".claude/", caught.exception.message)

    def test_a_link_into_a_tool_folder_is_refused(self):
        os.makedirs(os.path.join(self.root, ".claude", "commands"))
        self.symlink(os.path.join(self.root, ".claude"), os.path.join(self.root, "docs"), True)
        for rel in ("docs/commands/x.md", "docs/x.md", "docs/new/x.md"):
            with self.assertRaises(lib.PathError, msg=rel) as caught:
                lib.resolve_inside(self.root, rel)
            self.assertIn(".claude/", caught.exception.message)

    def test_a_junction_into_a_tool_folder_is_refused(self):
        if os.name != "nt":
            self.skipTest("a directory junction exists only on Windows")
        import _winapi
        os.makedirs(os.path.join(self.root, ".git", "hooks"))
        os.makedirs(os.path.join(self.root, ".claude", "commands"))
        made = []
        try:
            for target, link in ((".claude", "docs"), (".git", "notes")):
                _winapi.CreateJunction(os.path.join(self.root, target), os.path.join(self.root, link))
                made.append(os.path.join(self.root, link))
            for rel, folder in (("docs/commands/x.md", ".claude/"), ("notes/hooks/pre-commit", ".git/")):
                with self.assertRaises(lib.PathError, msg=rel) as caught:
                    lib.resolve_inside(self.root, rel)
                self.assertIn(folder, caught.exception.message)
        finally:
            for link in made:
                os.rmdir(link)    # removes the junction, never the folder it points to

    def test_a_symlink_that_points_outside_is_refused(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        with open(os.path.join(outside.name, "x.md"), "w", encoding="utf-8") as fh:
            fh.write("outside\n")
        os.makedirs(os.path.join(self.root, "docs"))
        self.symlink(outside.name, os.path.join(self.root, "docs", "linked"), True)
        self.symlink(os.path.join(outside.name, "x.md"), os.path.join(self.root, "docs", "x.md"), False)
        for rel in ("docs/linked/x.md", "docs/linked/new.md", "docs/x.md"):
            with self.assertRaises(lib.PathError, msg=rel):
                lib.resolve_inside(self.root, rel)
        # A link that stays inside the repository is refused too, so a mirror path is its real path.
        os.makedirs(os.path.join(self.root, "real"))
        self.symlink(os.path.join(self.root, "real"), os.path.join(self.root, "docs", "inside"), True)
        with self.assertRaises(lib.PathError) as caught:
            lib.resolve_inside(self.root, "docs/inside/y.md")
        self.assertIn("goes through docs/inside, which is a link", caught.exception.message)

    def test_template_with_traversal_is_refused_end_to_end(self):
        # A layout that climbs is refused when the config is read; a path that climbs is refused by resolve_inside.
        for template in ("../../{slug}.md", "docs/../../{slug}.md", "docs/{area}/../{slug}.md"):
            with self.assertRaises(lib.ConfigError, msg=template):
                lib.render_template(template, {"slug": "x", "area": "a"})
        with self.assertRaises(lib.PathError):
            lib.resolve_inside(self.root, "../../x.md")

    def test_token_values_cannot_escape(self):
        values = {"area": lib.safe_token("../../.."), "feature": lib.safe_token("/abs"), "slug": lib.slugify("../x"),
                  "id": "1", "key": "", "project": "", "epic": "", "component": "", "parent_path": "", "depth1": ""}
        rel = lib.render_template("docs/{area}/{feature}/{slug}.md", values)
        norm, _ = lib.resolve_inside(self.root, rel)
        self.assertEqual(norm, "docs/abs/x.md")


class PageRefTests(unittest.TestCase):
    def test_id_and_urls(self):
        self.assertEqual(lib.parse_page_ref("20001"), ("20001", None))
        self.assertEqual(lib.parse_page_ref("https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example+Hub"),
                         ("20001", "example.atlassian.net"))
        self.assertEqual(lib.parse_page_ref("https://example.atlassian.net/wiki/pages/viewpage.action?pageId=20001"),
                         ("20001", "example.atlassian.net"))

    def test_unicode_digits_are_no_page_id(self):
        # Arabic-Indic, fullwidth and superscript digits pass str.isdigit(), but no page id holds them.
        for digits in (chr(0x661) + chr(0x662), chr(0xFF11), chr(0xB2)):
            for ref in (digits, "https://example.atlassian.net/wiki/spaces/EX/pages/" + digits + "/Hub",
                        "https://example.atlassian.net/wiki/pages/viewpage.action?pageId=" + digits):
                with self.assertRaises(lib.ConfigError, msg=ascii(ref)):
                    lib.parse_page_ref(ref)

    def test_id_key_sorts_a_unicode_digit_as_text(self):
        # The superscript two passes str.isdigit(), but int() refuses it: the sort must not raise.
        for value in (chr(0xB2), chr(0x661) + chr(0x662), chr(0xFF11)):
            self.assertEqual(lib.id_key(value), (1, 0, value))
        self.assertEqual(sorted(["20", chr(0xB2), "3", "EX-1"], key=lib.id_key), ["3", "20", "EX-1", chr(0xB2)])

    def test_the_page_id_form_needs_its_end(self):
        # The pageId form ends where the /pages/ form ends: 2000 followed by another digit is no page 2000.
        for tail in (chr(0x661), "x", "_1"):
            ref = "https://x.example.invalid/wiki/pages/viewpage.action?pageId=2000" + tail
            with self.assertRaises(lib.ConfigError, msg=ascii(ref)):
                lib.parse_page_ref(ref)
        for tail in ("", "&x=1", "#top"):
            self.assertEqual(lib.parse_page_ref("https://x.example.invalid/wiki/pages/viewpage.action?pageId=2000" + tail),
                             ("2000", "x.example.invalid"))

    def test_tiny_link_refused_with_hint(self):
        with self.assertRaises(lib.ConfigError) as ctx:
            lib.parse_page_ref("https://example.atlassian.net/wiki/x/AbCd")
        self.assertIn("full URL", ctx.exception.hint)


if __name__ == "__main__":
    unittest.main()
