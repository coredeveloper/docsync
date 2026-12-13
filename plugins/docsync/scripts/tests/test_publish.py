"""Publish is gated off in this release, and the authored file is still read and rewritten as before.

The current Atlassian write tools (createConfluenceContent, updateConfluenceContent) are not supported yet, so
publish-check and publish-record stop with one line, exit 1, and plan no call, touch no file and read no
config. What stays testable without any Atlassian call: the authored file's frontmatter (read_authored, which
refuses a mirror and an id that could reach a query) and rewrite_authored (which keeps the file's bytes: CRLF,
a BOM, the body). Tests of a real publish (create, update, conflict, merge, the authored index) come with
the release that supports the current write tools.
"""
import json
import os
import re
import tempfile
import unittest

import fakes
import docsync_lib as lib

LINE = ("publishing is not available in this release: the current Atlassian write tools are not supported yet; "
        "Jira is never written")

AUTHORED = """---
docsync: authored
page_id: ""
parent_id: "20001"
space_id: "30001"
title: "DocSync Fixture Page"
# a comment line the rewrite keeps
---
# DocSync Fixture Page

Body text written in the repository.
"""


class PublishCase(unittest.TestCase):
    def setUp(self):
        self.clock = fakes.Clock()
        self.tmp = tempfile.TemporaryDirectory()
        self.project = fakes.make_project(self.tmp.name)
        self.rel = "pages/docsync.md"
        self.path = os.path.join(self.project, "pages", "docsync.md")
        os.makedirs(os.path.dirname(self.path))
        self.put(AUTHORED)

    def tearDown(self):
        self.clock.close()
        self.tmp.cleanup()

    def put(self, text, crlf=False):
        data = text.replace("\n", "\r\n") if crlf else text
        with open(self.path, "wb") as fh:
            fh.write(data.encode("utf-8"))

    def raw(self):
        with open(self.path, "rb") as fh:
            return fh.read()

    def doc_files(self):
        found = []
        for dirpath, _, names in os.walk(os.path.join(self.project, ".docsync")):
            found += [os.path.relpath(os.path.join(dirpath, n), self.project) for n in names]
        return sorted(found)


class Gate(PublishCase):
    def check(self, *flags, project=None):
        return fakes.cli(project or self.project, "publish-check", self.path, *flags)

    def test_publish_check_stops_with_the_one_line_and_exit_1(self):
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertEqual(text.strip().splitlines(), [json.dumps({"status": "error", "error": LINE},
                                                                separators=(",", ":"))])
        self.assertEqual(lib.PUBLISH_UNAVAILABLE, LINE)

    def test_publish_record_stops_with_the_same_line(self):
        code, text = fakes.cli(self.project, "publish-record", self.path)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(text), {"status": "error", "error": LINE})

    def test_every_flag_gives_the_same_line(self):
        for flags in ((), ("--continue",), ("--save-remote",), ("--accept-remote",), ("--force",), ("--claim",),
                      ("--force", "--claim")):
            code, text = self.check(*flags)
            self.assertEqual((code, json.loads(text)), (1, {"status": "error", "error": LINE}), flags)

    def test_no_call_is_planned_and_nothing_is_written(self):
        before = {rel: fakes.read(self.project, rel) for rel in (self.rel, ".docsync/config.json")}
        files = self.doc_files()
        for args in (("publish-check", self.path), ("publish-check", self.path, "--claim"),
                     ("publish-record", self.path)):
            code, text = fakes.cli(self.project, *args)
            self.assertNotIn("calls", json.loads(text))
            self.assertNotIn("publish", json.loads(text))
        self.assertEqual(self.doc_files(), files)                       # no active-publish.json, no staging, no body
        self.assertEqual({rel: fakes.read(self.project, rel) for rel in before}, before)
        self.assertFalse(os.path.exists(os.path.join(self.project, ".docsync", "active-publish.json")))
        self.assertFalse(os.path.exists(os.path.join(self.project, ".docsync", "state.json")))

    def test_the_gate_comes_before_everything_else(self):
        # No project, a missing file, a mirror, a file that is not authored: always the same line.
        bare = os.path.join(self.tmp.name, "bare")
        os.makedirs(bare)
        mirror = os.path.join(self.project, "m.md")
        with open(mirror, "w", encoding="utf-8") as fh:
            fh.write("---\nmirror: v2\norigin: confluence\npage_id: \"20002\"\n---\n# x\n")
        plain = os.path.join(self.project, "plain.md")
        with open(plain, "w", encoding="utf-8") as fh:
            fh.write("# plain\n")
        for project, file in ((bare, self.path), (self.project, os.path.join(self.project, "missing.md")),
                              (self.project, mirror), (self.project, plain)):
            code, text = fakes.cli(project, "publish-check", file)
            self.assertEqual((code, json.loads(text)), (1, {"status": "error", "error": LINE}), file)
            code, text = fakes.cli(project, "publish-record", file)
            self.assertEqual((code, json.loads(text)), (1, {"status": "error", "error": LINE}), file)

    def test_the_library_functions_raise_the_same_message(self):
        for call in (lambda: lib.publish_check(self.project, {}, self.path),
                     lambda: lib.publish_check(self.project, {}, self.path, mode="continue", force=True, claim=True),
                     lambda: lib.publish_record(self.project, {}, self.path)):
            with self.assertRaises(lib.DocSyncError) as ctx:
                call()
            self.assertEqual((ctx.exception.message, ctx.exception.hint), (LINE, ""))

    def test_no_write_tool_and_no_old_tool_is_planned(self):
        # The publish planner is gone. Every call the library plans is a read of the current catalog.
        with open(os.path.join(fakes.SCRIPTS, "docsync_lib.py"), encoding="utf-8") as fh:
            source = fh.read()
        planned = set(re.findall(r'add_call\(b, "([A-Za-z]+)"', source)) | set(re.findall(r'_call\("([A-Za-z]+)"', source))
        self.assertEqual(planned, {"searchConfluence", "executeRead", "getConfluenceContent", "getJiraIssue",
                                   "searchJiraIssuesUsingJql"})
        self.assertNotIn("def _publish_start", source)
        self.assertEqual(sorted(lib.KEY_PARAMS), ["createConfluenceContent", "executeRead", "getConfluenceContent",
                                                  "getJiraIssue", "searchConfluence", "searchJiraIssuesUsingJql",
                                                  "updateConfluenceContent"])   # the two write names: the guard only


class AuthoredFile(PublishCase):
    """The authored file is read and rewritten as before; none of this calls Atlassian."""

    def read(self):
        return lib.read_authored(self.project, self.path)

    def test_a_valid_authored_file_reads(self):
        norm, absolute, front, fm, body = self.read()
        self.assertEqual((norm, fm["title"], fm["parent_id"], fm["space_id"], fm["page_id"]),
                         ("pages/docsync.md", "DocSync Fixture Page", "20001", "30001", ""))
        self.assertTrue(body.startswith("# DocSync Fixture Page"))

    def test_a_mirror_is_never_published(self):
        mirror = os.path.join(self.project, "m.md")
        with open(mirror, "w", encoding="utf-8") as fh:
            fh.write("---\nmirror: v2\norigin: confluence\npage_id: \"20002\"\n---\n# x\n")
        with self.assertRaises(lib.DocSyncError) as ctx:
            lib.read_authored(self.project, mirror)
        self.assertIn("never published", ctx.exception.message)

    def test_a_file_without_the_authored_line_is_refused(self):
        self.put("---\ntitle: X\n---\nbody\n")
        with self.assertRaises(lib.DocSyncError) as ctx:
            self.read()
        self.assertIn("no 'docsync: authored' line", ctx.exception.message)

    def test_ids_that_could_reach_a_query_are_refused(self):
        for key, value in (("page_id", "20002 OR id = 1"), ("parent_id", "20001) OR (x"), ("space_id", "EX AND 1=1")):
            self.put(AUTHORED.replace('space_id: "30001"', f'space_id: "30001"\n{key}: "{value}"')
                     if key != "space_id" else AUTHORED.replace('"30001"', f'"{value}"'))
            with self.assertRaises(lib.DocSyncError) as ctx:
                self.read()
            self.assertIn(f"{key} must be", ctx.exception.message, key)


class Rewrite(PublishCase):
    UPDATES = {"page_id": "20020", "url": "https://example.atlassian.net/wiki/spaces/EX/pages/20020",
               "remote_version": 1, "remote_modified": "2026-10-01T12:00:00.000Z"}

    def test_rewrite_keeps_crlf_line_endings_and_the_body_bytes(self):
        # A Windows repository that keeps CRLF in Markdown gets no whole-file line-ending diff.
        self.put(AUTHORED, crlf=True)
        before = self.raw()
        lib.rewrite_authored(self.path, self.UPDATES)
        after = self.raw()
        self.assertEqual(after.count(b"\n"), after.count(b"\r\n"))                  # CRLF throughout
        self.assertTrue(after.endswith(before.split(b"---\r\n", 2)[2]))              # the body bytes, as they were
        self.assertIn(b'page_id: "20020"\r\n', after)
        self.assertIn(b"remote_version: 1\r\n", after)
        self.assertIn(b"# a comment line the rewrite keeps\r\n", after)

    def test_rewrite_keeps_a_bom_and_lf(self):
        self.put("\ufeff" + AUTHORED)
        lib.rewrite_authored(self.path, self.UPDATES)
        after = self.raw()
        self.assertTrue(after.startswith("\ufeff---\n".encode("utf-8")))
        self.assertNotIn(b"\r", after)

    def test_rewrite_changes_only_the_frontmatter_lines_it_is_given(self):
        lib.rewrite_authored(self.path, {"remote_modified": "2026-10-01T12:00:00.000Z"})
        text = fakes.read(self.project, self.rel)
        self.assertIn('remote_modified: "2026-10-01T12:00:00.000Z"\n', text)
        self.assertIn('parent_id: "20001"\n', text)
        self.assertTrue(text.endswith("# DocSync Fixture Page\n\nBody text written in the repository.\n"))



class AuthoredLine(unittest.TestCase):
    def test_a_remote_version_of_unicode_digits_is_written_as_text(self):
        # str.isdigit() is True for a superscript two, but int() refuses it: the line must not raise, and an
        # Arabic-Indic one must not turn into 1.
        self.assertEqual(lib._authored_line("remote_version", "3"), "remote_version: 3")
        self.assertEqual(lib._authored_line("remote_version", 7), "remote_version: 7")
        for value in (chr(0xB2), chr(0x661)):
            line = lib._authored_line("remote_version", value)
            self.assertTrue(line.startswith("remote_version: "), ascii(line))
            self.assertNotEqual(line, "remote_version: 1")


if __name__ == "__main__":
    unittest.main()
