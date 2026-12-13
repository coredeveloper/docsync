#!/usr/bin/env python3
"""docsync PreToolUse hook for Write, Edit and MultiEdit: mirrors and .docsync/ change only through docsync.py.

Claude Code gives the tool call on stdin as JSON. The hook blocks the call (exit 2, with one line on stderr that
names the file and what to do instead) when:
- the file is inside a folder named .docsync, at any depth. The check ignores case and dots and spaces at the end
  of a folder name, and it is made on the path as given and again on its real path (symbolic links, junctions and
  Windows short names resolved);
- the file is a mirror now;
- the text that the call would leave in the file is a mirror: the content of a Write, or the file after the
  replacements of an Edit or a MultiEdit, done the way those tools do them (an empty old_string on a new file
  makes the file).

A mirror: its first line is ---, its second line is "mirror: v1" or "mirror: v2", and no line of its frontmatter
(up to the next --- line, or to the end when there is none) is "docsync: authored". A CR at the end of a line and a
byte-order mark before the first line are ignored. An authored file is never a mirror, so it is never blocked.

The hook fails open: input that is not a tool call, another tool, and a file that cannot be read are allowed
(exit 0). It sees only these three tools: a shell command can still change a mirror, and the next docsync run
reports that file as LOCAL-EDITED.
"""
import json
import os
import re
import sys

STATE_FOLDER = ".docsync"
TOOLS = ("Write", "Edit", "MultiEdit")
OPENING = "---"
MARKERS = ("mirror: v1", "mirror: v2")
AUTHORED = "docsync: authored"
BYTE_ORDER_MARK = "\ufeff"
LARGEST_READ = 64 * 1024 * 1024          # a bigger file is not read; the call is allowed
SEPARATORS = re.compile(r"[\\/]+")
SAFE_TOKEN = re.compile(r"[^A-Za-z0-9._-]")


def printable(text):
    """text on one line: a character that does not print (a control or format character, a line break) is escaped."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def under_state_folder(path):
    """True when a folder of path (not its last part) is named .docsync, in any case and with any dots or spaces at
    its end; on Windows a stream suffix after a colon does not hide the name."""
    folders = [part for part in SEPARATORS.split(path) if part][:-1]
    for folder in folders:
        for name in (folder, folder.split(":", 1)[0]):
            if name.rstrip(". ").casefold() == STATE_FOLDER:
                return True
    return False


def real_path(path):
    try:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return path


def head_block(text):
    """The first line of text and, when it is ---, the frontmatter lines after it, each without a CR."""
    if text.startswith(BYTE_ORDER_MARK):
        text = text[1:]
    block = []
    for line in text.split("\n"):
        line = line[:-1] if line.endswith("\r") else line
        if block and block[0] == OPENING and line == OPENING:
            break
        block.append(line)
        if block[0] != OPENING:
            break
    return block


def mirror_of(text):
    """None when text is no mirror; else a short "origin id" description of what it mirrors."""
    block = head_block(text)
    if len(block) < 2 or block[0] != OPENING or block[1].rstrip() not in MARKERS:
        return None
    if any(line.rstrip() == AUTHORED for line in block[1:]):
        return None
    seen = {}
    for line in block[2:]:
        key, colon, value = line.partition(":")
        if colon and key in ("origin", "page_id", "key"):
            seen.setdefault(key, SAFE_TOKEN.sub("", value)[:40])
    what = " ".join(v for v in (seen.get("origin"), seen.get("page_id") or seen.get("key")) if v)
    return what or "a Confluence page or a Jira issue"


def current_text(path):
    """(exists, text): text is None when the file is missing, or exists but cannot be read."""
    if not os.path.lexists(path):
        return False, None
    try:
        with open(path, "rb") as fh:
            data = fh.read(LARGEST_READ + 1)
    except OSError:
        return True, None
    if len(data) > LARGEST_READ:
        return True, None
    return True, data.decode("utf-8", errors="replace")


def replaced(text, old, new, every):
    """text after one Edit replacement, or None when the Edit tool would refuse it."""
    if not isinstance(old, str) or not isinstance(new, str):
        return None
    if text is None:
        return new if old == "" else None
    if old == "":
        return new + text
    if old not in text:
        return None
    return text.replace(old, new) if every else text.replace(old, new, 1)


def after_call(tool, args, exists, text):
    """The text the call would leave in the file, or None when it cannot be known or the call would fail."""
    if tool == "Write":
        content = args.get("content")
        return content if isinstance(content, str) else None
    if exists and text is None:
        return None                                   # an existing file that cannot be read: fail open
    if tool == "Edit":
        return replaced(text, args.get("old_string"), args.get("new_string"), bool(args.get("replace_all")))
    edits = args.get("edits")
    if not isinstance(edits, list):
        return None
    for edit in edits:
        if not isinstance(edit, dict):
            return None
        text = replaced(text, edit.get("old_string"), edit.get("new_string"), bool(edit.get("replace_all")))
        if text is None:
            return None
    return text


def verdict(call):
    """The line that blocks call, or None when the call may go ahead."""
    if not isinstance(call, dict) or call.get("tool_name") not in TOOLS:
        return None
    tool, args = call["tool_name"], call.get("tool_input")
    if not isinstance(args, dict):
        return None
    given = args.get("file_path")
    if not isinstance(given, str) or not given.strip():
        return None
    cwd = call.get("cwd")
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    path = os.path.normpath(os.path.join(base, given))
    name = printable(given)
    if under_state_folder(path) or under_state_folder(real_path(path)):
        return (f"docsync: blocked: {name} is inside .docsync/, which only docsync.py writes. Change the setup with "
                "/docsync bind or the docsync.py config commands, and let /docsync runs write the rest.")
    exists, text = current_text(path)
    source = mirror_of(text) if text is not None else None
    if source:
        return (f"docsync: blocked: {name} is a read-only mirror of {source}. Make the change in Confluence or Jira, "
                "then run /docsync to refresh the mirror.")
    result = after_call(tool, args, exists, text)
    if result is not None and mirror_of(result):
        return (f"docsync: blocked: this call would write a mirror by hand in {name}. Only /docsync writes "
                "mirrors; to keep notes of your own, write a file without the mirror marker on its second line.")
    return None


def main():
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        line = verdict(json.loads(raw)) if raw.strip() else None
    except Exception:            # fail open: a guard that breaks must not stop the session
        return 0
    if line is None:
        return 0
    sys.stderr.buffer.write((line + "\n").encode("utf-8"))
    sys.stderr.buffer.flush()
    return 2


if __name__ == "__main__":
    sys.exit(main())
