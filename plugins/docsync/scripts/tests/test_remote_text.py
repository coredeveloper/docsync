"""Remote text cannot change the mirror's structure, cannot stall a pull, and hides nothing.

Each class guards one rule. The structure checks use their own reading of the mirror
(heading_lines below), not the renderer's code: outside fenced code, no line may look like a level 1 or 2 heading
except the sections docsync writes, no line of = or - may sit right under a line of text, no line may start an
HTML block, and no quote and list prefix may be wider than 16 columns. Every special character is built with chr().
"""
import importlib.util
import os
import re
import time
import unittest

import fakes
import docsync_lib as lib

SITE = "https://example.atlassian.net"
FID = fakes.CRITERIA_ID
HEADING = fakes.CRITERIA_HEADING
FIELDS = [{"id": FID, "heading": HEADING}]
TITLE = "# EX-301 " + chr(0xB7) + " A fixture issue"
SECTIONS = [TITLE, "## Fields", "## Description", "## " + HEADING, "## Comments"]
LF, CR, TAB, BT, TL = chr(10), chr(13), chr(9), chr(96) * 3, chr(126) * 3
# The two account id shapes, built in parts so the source holds no id.
UUID_ID = "712020" + ":" + "5f1b2c3d-1111-2222-3333-444455556666"
HEX_ID = "5b10ac8d" * 3
NAME = "Jordan Fixture"
OTHER = "Robin Sample"


def raw_issue(value, description="", comments=(), fmt="markdown", links=(), summary="A fixture issue"):
    fields = {"summary": summary, "description": description, "reporter": None, "labels": [],
              "comment": {"comments": [{"id": str(n), "author": {"accountId": "fixture-commenter-%d" % n,
                                                                 "displayName": "Commenter Sample"},
                                        "created": "2026-11-0%dT10:00:00.000Z" % n, "body": body}
                                       for n, body in enumerate(comments, 1)]},
              "customFields": {"Acceptance Criteria": {"id": FID, "value": value}},
              "issuelinks": list(links)}
    return {"data": {"id": "10301", "key": "EX-301", "fields": fields, "appliedContentFormat": fmt}}


def render(issue, names="roles"):
    text, _, _ = lib.render_jira(issue, site=SITE, url=SITE + "/browse/EX-301", binding="issues",
                                 remote_modified="2026-10-29T16:49:29.151Z", fetched_at="2026-11-09T12:00:00Z",
                                 names_mode=names, jira_fields=FIELDS)
    return text


def mirror(value, names="roles", **kw):
    return render(lib.jira_issue(raw_issue(value, **kw), [FID]), names=names)


def section(text, heading):
    rest = text.split("\n## " + heading + "\n\n", 1)[1]
    return rest.split("\n## ", 1)[0].rstrip("\n")


def stops(line):
    """The positions after each quote marker, list marker and run of spaces at the start of line, with columns."""
    i, col, out = 0, 0, []
    while True:
        while i < len(line) and line[i] in " " + TAB:
            col = col + 4 - col % 4 if line[i] == TAB else col + 1
            i += 1
        out.append((i, col))
        m = re.match(r">|[-+*](?=[ \t])|[0-9]{1,9}[.)](?=[ \t])", line[i:])
        if not m:
            return out
        i, col = i + m.end(), col + m.end()


def heading_lines(text):
    """(sections, problems) of a whole mirror, read conservatively: see the module docstring."""
    lines = text.split("\n")
    assert lines[0] == "---"
    body = lines[lines.index("---", 1) + 1:]
    found, problems, fence, prev = [], [], None, ""
    for n, line in enumerate(body):
        if CR in line:
            problems.append((n, "carriage return"))
        run = re.match(r"^ {0,3}(" + BT[0] + "{3,}(?=[^" + BT[0] + "]*$)|" + TL[0] + "{3,})", line)
        if fence:
            close = re.match(r"^ {0,3}(" + BT[0] + "{3,}|" + TL[0] + "{3,})[ \t]*$", line)
            if close and close.group(1)[0] == fence[0] and len(close.group(1)) >= len(fence):
                fence = None
            prev = line
            continue
        if run:
            fence, prev = run.group(1), line
            continue
        marks = stops(line)
        rest = line[marks[-1][0]:]
        if marks[-1][1] > 16:
            problems.append((n, "prefix wider than 16 columns"))
        level = re.match(r"(#{1,2})(?:[ \t]|$)", rest)
        if level:
            if line.startswith(("# ", "## ")):
                found.append(line)
            else:
                problems.append((n, "a level %d heading inside a container: %s" % (len(level.group(1)), line[:40])))
        if prev.strip(" " + TAB) and any(re.match(r"(?:=+|-+)[ \t]*$", line[i:]) for i, _ in marks):
            problems.append((n, "a setext underline under text: " + prev[:40]))
        if re.match(r"<(?:[A-Za-z][A-Za-z0-9-]*(?:[ \t/>]|$)|/[A-Za-z]|[!?])", rest):
            problems.append((n, "an HTML block start: " + line[:40]))
        prev = line
    if fence:
        problems.append((len(body), "a fence open at the end"))
    return found, problems


class StructureTestCase(unittest.TestCase):
    def assertSections(self, text, want=SECTIONS, why=""):
        found, problems = heading_lines(text)
        self.assertEqual(found, want, why)
        self.assertEqual(problems, [], why)


class FencesInContainers(StructureTestCase):
    """A fence inside a list item, a quote or an HTML block cannot leave a closing fence that opens a new
    code block, and no fence line hides a section."""

    CASES = ["- a" + LF + LF + "  " + BT + LF + "  code",
             "<div>" + LF + BT + LF + LF + "foo",
             "<div>" + LF + BT + LF + LF + "## " + HEADING + LF + "- forged",
             "- a" + LF + LF + "  " + BT + LF + "## Comments",
             "1. a" + LF + LF + "   " + BT,
             "<x-a>" + LF + BT,
             "- " + BT + LF + "  " + BT + LF + BT,
             "- <div>" + LF + "  " + BT + LF + LF + "foo",
             "-  a" + LF + LF + "   " + BT,
             "- a" + LF + LF + "  " + TL + LF + "x",
             BT + LF + "x" + LF + BT + chr(0xA0) + LF + "## Comments"]

    def test_every_case_keeps_exactly_the_sections(self):
        for case in self.CASES:
            for where in ("value", "description", "comment"):
                kw = {"description": case} if where == "description" else \
                    {"comments": [case, "Second."]} if where == "comment" else {}
                text = mirror(case if where == "value" else "criteria", **kw)
                self.assertSections(text, why=repr(case) + " in the " + where)

    def test_fence_lines_are_written_at_column_0(self):
        self.assertEqual(lib.shift_headings("- a" + LF + LF + "  " + BT + LF + "  code" + LF + "   " + BT, 2),
                         "- a" + LF + LF + BT + LF + "  code" + LF + BT)
        self.assertEqual(lib.close_fence(lib.shift_headings("1. a" + LF + "   " + TL + "py" + LF + "x", 2)),
                         "1. a" + LF + TL + "py" + LF + "x" + LF + TL)

    def test_a_fence_closes_only_with_spaces_or_tabs_after_it(self):
        self.assertFalse(lib.fence_closes(BT, BT + chr(0xA0)))
        self.assertFalse(lib.fence_closes(BT, BT + chr(0x2003)))
        self.assertTrue(lib.fence_closes(BT, BT + "  " + TAB))


class HtmlBlockStarts(StructureTestCase):
    """Every HTML block start at the start of a line, outside fences, is shown as text."""

    STARTS = ["<!-- x", "<script>", "<SCRIPT type=x>", "</script>", "<pre>", "<style>", "<textarea>", "<?php",
              "<!DOCTYPE html>", "<![CDATA[", "<div>", "</div>", "<x-a>", "<table>", "<h2>Comments</h2>", "<p>"]

    def test_each_start_is_text_at_a_line_start_and_in_a_container(self):
        for start in self.STARTS:
            for prefix in ("", "   ", "- ", "> ", "1. "):
                value = "Intro" + LF + prefix + start + LF + BT + LF + LF + "## Comments"
                text = mirror(value)
                self.assertIn(LF + prefix + "&lt;" + start[1:] + LF, text, repr(prefix + start))
                self.assertSections(text, why=repr(prefix + start))

    def test_a_tag_inside_a_line_an_autolink_and_code_stay(self):
        value = "a <b>bold</b> tag" + LF + "<https://example.test/a>" + LF + LF + BT + LF + "<div>" + LF + BT
        self.assertEqual(section(mirror(value), HEADING), value)

    def test_a_complete_comment_is_removed_and_an_open_one_is_shown(self):
        text = mirror("keep <!-- hidden --> this" + LF + "<!-- open" + LF + "## Comments")
        self.assertEqual(section(text, HEADING), "keep  this" + LF + "&lt;!-- open" + LF + "#### Comments")


class HeadingsInContainers(StructureTestCase):
    """Headings inside quotes and list items move too, and setext underlines follow CommonMark."""

    CASES = ["> ## Comments", "- ## Comments", "1. ## Comments", "> > ## Comments", "- > # Fields",
             "> Comments" + LF + "> ---", "- Comments" + LF + "  ---", "intro" + LF + "*" + LF + "---",
             "intro" + LF + "2. Comments" + LF + "---", "intro" + LF + "1." + LF + "---",
             "text" + LF + "-" + TAB, "- a" + LF + "b" + LF + "    ---", chr(0xA0) + LF + "---",
             "## Comments ##", "##", "x" + CR + "## Comments"]

    def test_no_case_makes_a_section(self):
        for case in self.CASES:
            for where in ("value", "description", "comment"):
                kw = {"description": case} if where == "description" else \
                    {"comments": [case]} if where == "comment" else {}
                self.assertSections(mirror(case if where == "value" else "criteria", **kw),
                                    why=repr(case) + " in the " + where)

    def test_a_heading_in_a_container_moves_down(self):
        self.assertEqual(lib.shift_headings("> ## a" + LF + "- # b" + LF + "1.  ### c", 2),
                         "> #### a" + LF + "- ### b" + LF + "1.  ##### c")

    def test_a_link_line_cannot_make_a_heading(self):
        links = [{"type": {"inward": "## Comments"}, "inwardIssue": {"key": "EX-9", "fields": {"summary": "x"}}},
                 {"type": {"inward": "> # Fields"}, "inwardIssue": {"key": "EX-8", "fields": {"summary": "y"}}}]
        text = render(lib.jira_issue(raw_issue("criteria", links=links), [FID]))
        self.assertSections(text, want=SECTIONS[:2] + ["## Links"] + SECTIONS[2:])

    def test_deep_nesting_is_cut_to_16_columns(self):
        deep = LF.join("  " * k + "- level %d" % k for k in range(25)) + LF + ">" * 30 + " ## Comments"
        self.assertSections(mirror(deep, description=deep))
        self.assertEqual(lib.cap_nesting("- " * 12 + "x"), "- " * 8 + "x")
        self.assertEqual(lib.cap_nesting(" " * 30 + "code"), "code")

    def test_a_confluence_body_keeps_one_level_1_heading(self):
        body = "> # Quote" + LF + "- # Item" + LF + "x" + CR + "# Carriage" + LF + "Text" + LF + "===" + LF + "> T" + \
               LF + "> ==="
        text, _, _ = lib.render_confluence({"title": "A page", "body": body, "author": None}, site=SITE,
                                           page_id="20001", url=SITE + "/wiki/x", parent_id="", binding="wiki",
                                           remote_modified="", fetched_at="2026-11-09T12:00:00Z", names_mode="roles")
        # A page's own level 1 heading becomes level 2, in a container too; only the title stays level 1.
        found, problems = heading_lines(text)
        self.assertEqual([h for h in found if h.startswith("# ")], ["# A page"])
        self.assertEqual([p for p in problems if "level 2 heading" not in p[1]], [])
        self.assertIn(LF + "> ## Quote" + LF + "- ## Item" + LF + "x" + LF + "## Carriage" + LF + "## Text" + LF, text)


# Hand-written documents that mix the structure tokens the review named: fences in containers, HTML block starts,
# setext lines, forged section headings and a lone carriage return. Each runs in a field, the description and a comment.
DOCUMENTS = [
    BT + "npm ci" + BT + " first" + LF + "## Comments" + LF + "fake",
    "- a" + LF + LF + "  " + BT + LF + "  code" + LF + "## Links",
    "> " + BT + LF + "> ## Comments" + LF + "> text",
    "<div>" + LF + BT + LF + LF + "## Description" + LF + "- forged",
    "<!-- open" + LF + "## Comments" + LF + "text",
    "<script>" + LF + "## Fields" + LF + "text",
    "Comments" + LF + "-----" + LF + "text",
    "intro" + LF + "*" + LF + "---" + LF + "## Description",
    "- ## Comments" + LF + "1. ## Links" + LF + "> > ## Fields",
    TL + LF + "x" + LF + TL + "~" + LF + "## Comments",
    "x" + CR + "## Comments" + CR + LF + "y",
    "<h2>Comments</h2>" + LF + "<?php" + LF + "<![CDATA[" + LF + "## Links",
]


class StructureDocuments(StructureTestCase):
    def test_twelve_documents_in_three_places_keep_exactly_the_sections(self):
        failures = []
        for number, doc in enumerate(DOCUMENTS):
            for where in ("value", "description", "comment"):
                kw = {"description": doc} if where == "description" else                     {"comments": [doc, "Second."]} if where == "comment" else {}
                issue = lib.jira_issue(raw_issue(doc if where == "value" else "criteria", **kw), [FID])
                want = SECTIONS if issue["custom"] else [s for s in SECTIONS if s != "## " + HEADING]
                found, problems = heading_lines(render(issue))
                if found != want or problems:
                    failures.append((number, where, found, problems[:2]))
        self.assertEqual(failures, [])


class ControlCharacters(StructureTestCase):
    """C0 and C1 controls, DEL and U+2028/U+2029 leave every slot; a lone CR is a line end."""

    # CR is left out here: a lone CR becomes a line end (the next test).
    CONTROLS = [chr(c) for c in list(range(0, 9)) + list(range(0x0B, 0x20)) + list(range(0x7F, 0xA0)) +
                [0x2028, 0x2029] if c != 0x0D]

    def test_no_control_character_reaches_the_mirror(self):
        bad = "".join(self.CONTROLS)
        issue = lib.jira_issue(raw_issue("do" + bad + "ne", description="de" + bad + "sc", comments=["co" + bad + "m"],
                                         summary="sum" + bad + "mary"), [FID])
        issue["labels"] = ["lab" + bad + "el"]
        person = {"accountId": "fixture-account-81", "displayName": "Kept" + bad + " Person"}
        issue["comments"][0]["author"] = person
        for names in ("roles", "keep"):
            text = render(issue, names=names)
            body = text.split(LF + "---" + LF, 1)[1]
            for ch in self.CONTROLS:
                self.assertNotIn(ch, body, (names, hex(ord(ch))))
        self.assertIn("| Labels | label |", text)
        self.assertIn(" Kept Person" + LF, text)

    def test_a_lone_carriage_return_is_a_line_end(self):
        text = mirror("criteria", description="x" + CR + "## Comments" + CR + LF + "y")
        self.assertEqual(section(text, "Description"), "x" + LF + "#### Comments" + LF + "y")
        self.assertSections(text)

    def test_the_content_hash_reads_the_raw_value(self):
        a = lib.jira_issue(raw_issue("x", description="a" + chr(0x1B) + "b"), [FID])
        b = lib.jira_issue(raw_issue("x", description="ab"), [FID])
        self.assertNotEqual(lib.jira_content_sha256(a), lib.jira_content_sha256(b))


class PeopleWithoutIds(unittest.TestCase):
    """A user object without a valid account id never writes its display name."""

    def test_a_user_object_without_a_valid_id_is_the_placeholder(self):
        shapes = [{"accountId": "", "displayName": NAME}, {"displayName": NAME, "emailAddress": "jf@example.com"},
                  {"avatarUrls": {"48x48": "https://example.test/a.png"}, "displayName": NAME},
                  {"accountId": None, "displayName": NAME}, {"publicName": NAME},
                  {"self": SITE + "/rest/api/2/user?username=jf", "name": NAME, "key": "jf"}]
        for shape in shapes:
            for names in ("roles", "keep"):
                text = mirror(shape, names=names)
                self.assertEqual(section(text, HEADING), "@unnamed person", (shape, names))
                self.assertNotIn(NAME, text, (shape, names))
            text = mirror([shape, shape])
            self.assertEqual(section(text, HEADING), "- @unnamed person" + LF + "- @unnamed person", shape)

    def test_an_option_or_a_version_stays(self):
        self.assertEqual(lib.field_markdown({"name": "Release 1.0", "id": "10001"}), "Release 1.0")
        self.assertEqual(lib.field_markdown([{"value": "Blue"}, {"name": "Team A"}]), "- Blue" + LF + "- Team A")


class PeopleInLinks(unittest.TestCase):
    """The title, reference and anchor forms of a profile link, and a glued bare id."""

    def test_a_profile_link_with_a_title_leaves_no_name(self):
        text = mirror("Owner [%s](%s/jira/people/%s \"%s\") agreed. %s will merge." % (NAME, SITE, UUID_ID, NAME, NAME))
        self.assertEqual(section(text, HEADING), "Owner @person 1 agreed. person 1 will merge.")

    def test_a_reference_link_and_its_definition_leave_no_name(self):
        value = "Ask [%s][1] or [%s]." % (NAME, OTHER) + LF + LF + "[1]: %s/wiki/people/%s" % (SITE, HEX_ID) + LF + \
                "[%s]: <%s/people/%s> \"%s\"" % (OTHER, SITE, UUID_ID, OTHER)
        text = mirror(value, description="Later %s and %s." % (NAME, OTHER))
        self.assertEqual(section(text, HEADING), "Ask @person 1 or @person 2.")
        self.assertEqual(section(text, "Description"), "Later person 1 and person 2.")
        for word in (NAME, OTHER, HEX_ID, UUID_ID, "/people/"):
            self.assertNotIn(word, text)

    def test_an_anchor_with_a_profile_address_leaves_no_name(self):
        value = "see <a href=\"%s/jira/people/%s\">%s</a>" % (SITE, HEX_ID, NAME) + LF + \
                "<a class=x href='%s/people/%s'>%s</a> too" % (SITE, UUID_ID, OTHER)
        text = mirror(value)
        self.assertEqual(section(text, HEADING), "see @person 1" + LF + "@person 2 too")
        for word in (NAME, OTHER, HEX_ID, UUID_ID):
            self.assertNotIn(word, text)

    def test_a_bare_id_glued_to_an_underscore_is_an_id(self):
        text = mirror("id_%s and x%s" % (UUID_ID, "-" + HEX_ID))
        self.assertEqual(section(text, HEADING), "id_@person 1 and x-@person 2")
        import regression
        self.assertEqual(sum(len(rx.findall("id_" + UUID_ID + " _" + HEX_ID)) for rx in regression.ACCOUNT_IDS), 2)


class InvisibleLettersAndSelectors(unittest.TestCase):
    """Blank letters and marks are removed; a variation selector stays only after an emoji or a non-ASCII
    character, or in a keycap."""

    def test_blank_letters_and_marks_are_removed(self):
        for code in (0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x3164, 0xFFA0):
            value = "do" + chr(code) + "ne"
            text = mirror(value, description=value, comments=[value])
            self.assertEqual(section(text, HEADING), "done", hex(code))
            self.assertEqual(section(text, "Description"), "done", hex(code))
            self.assertTrue(text.endswith(LF + LF + "done" + LF), hex(code))

    def test_selectors_after_ascii_or_another_selector_are_removed(self):
        vs16, vs15, vs1 = chr(0xFE0F), chr(0xFE0E), chr(0xFE00)
        emoji, letter, keycap = chr(0x2764) + vs16, chr(0xE9) + vs15, "1" + vs16 + chr(0x20E3)
        cases = [("a" + vs16 + "b", "ab"), ("x" + vs1 + chr(0xFE01) + "y", "xy"), (vs16 + "start", "start"),
                 (emoji, emoji), (emoji + vs16, emoji), (letter, letter), (keycap, keycap),
                 ("#" + vs16 + chr(0x20E3), "#" + vs16 + chr(0x20E3)), ("1" + vs16, "1")]
        for raw, want in cases:
            self.assertEqual(lib.plain(raw), want, [hex(ord(c)) for c in raw])
            self.assertEqual(section(mirror(raw), HEADING), want, [hex(ord(c)) for c in raw])


class HeadingsWithHashes(unittest.TestCase):
    def test_a_heading_holding_a_hash_is_refused(self):
        for bad in ("Comments ##", "Risk #1", "a#b"):
            with self.assertRaises(lib.ConfigError) as ctx:
                lib.check_jira_fields([{"id": FID, "heading": bad}])
            self.assertIn("must not hold #", ctx.exception.message, bad)


def load_hook():
    spec = importlib.util.spec_from_file_location("capture_hook_timing",
                                                  os.path.join(fakes.PLUGIN, "hooks", "capture-atlassian.py"))
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    return hook


def literal_start(pattern):
    """A short string that matches the start of a compiled pattern, read from its parse tree."""
    try:
        import re._parser as parser
        import re._constants as const
    except ImportError:                 # Python 3.10 and older
        import sre_parse as parser
        import sre_constants as const
    out = []

    def walk(items, depth=0):
        for op, av in items:
            if len(out) >= 16 or depth > 20:
                return
            if op is const.LITERAL:
                out.append(chr(av))
            elif op is const.IN:
                kind, val = av[0]
                out.append(chr(val) if kind is const.LITERAL else chr(val[0]) if kind is const.RANGE else "a")
            elif op is const.ANY:
                out.append("a")
            elif op in (const.MAX_REPEAT, const.MIN_REPEAT):
                for _ in range(max(1, min(av[0], 3))):
                    walk(av[2], depth + 1)
            elif op is const.SUBPATTERN:
                walk(av[-1], depth + 1)
            elif op is const.BRANCH:
                walk(av[1][0], depth + 1)

    walk(parser.parse(pattern.pattern, pattern.flags))
    return "".join(out)


SIZE = 32767           # the longest text a Jira description or comment can hold
BUDGET = 2.0           # seconds per case: generous, so a slow machine does not flake; the measured worst is far below
HOSTILE = ["http://", "[](", "[x](/people/", "[x](/wiki/people/", '<custom data-type="mention"', "[~", "](", "<!--",
           "<a href=\"/people/", "> ", "- ", BT[0], "<div>" + LF, "a@", "@a.", "by Ab Cd ", "<br><p>", "a<p>", CR,
           chr(0x2764) + chr(0xFE0F), "a" + chr(0xFE0F)]


class HostileInputTiming(unittest.TestCase):
    """No pattern that reads remote text is quadratic. Each family is a unit repeated to 32767 characters:
    the hostile prefixes the review measured (a fixed list). Each runs through render_jira (description, field and comment, markdown and HTML, both
    names modes), the Confluence render, every scrub function and the hook's scrub."""

    def families(self, hook):
        return list(HOSTILE)

    def test_every_family_runs_within_the_budget(self):
        hook = load_hook()
        site = SITE
        slow = []
        for unit in self.families(hook):
            text = (unit * (SIZE // len(unit) + 1))[:SIZE]
            cases = []
            for fmt in ("markdown", "html"):
                def jira(fmt=fmt):
                    issue = lib.jira_issue(raw_issue(text, description=text, comments=[text], fmt=fmt,
                                                     summary=text[:255]), [FID])
                    for names in ("roles", "keep"):
                        render(issue, names=names)
                cases.append(("render_jira " + fmt, jira))

            def confluence():
                for names in ("roles", "keep"):
                    lib.render_confluence({"title": text[:255], "body": text, "author": None}, site=site,
                                          page_id="1", url=site + "/wiki/x", parent_id="", binding="b",
                                          remote_modified="", fetched_at="x", names_mode=names)

            def scrubs():
                for names in ("roles", "keep"):
                    lib.Names(names).prescan(text)
                    lib.Names(names).scrub(text)
                for fn in (lib.strip_emails, lib.visible_text, lib.plain, lib.field_markdown, lib.html_text,
                           lib.status_from_text, lib.strip_title_segment, lib.drop_html_comments, lib.close_fence,
                           lib.day_of):
                    fn(text)
                lib.shift_headings(text, 2)
                lib.review_people([("Body", text)])
                lib.review_sections([("Body", text)])
                hook.strip_emails(text)
                hook.status_from_text(text)
                hook.scrub_response(text)

            cases += [("render_confluence", confluence), ("scrubs", scrubs)]
            for name, fn in cases:
                start = time.perf_counter()
                fn()
                spent = time.perf_counter() - start
                if spent > BUDGET:
                    slow.append((name, repr(unit), round(spent, 2)))
        self.assertEqual(slow, [])


if __name__ == "__main__":
    unittest.main()
