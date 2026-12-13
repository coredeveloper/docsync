#!/usr/bin/env python3
"""session-status · SessionStart hook. Local only: no network, no MCP (it is not connected yet at SessionStart).

Finds .docsync/ from CLAUDE_PROJECT_DIR, else the input cwd, walking up.
No .docsync/config.json means it prints nothing. It reads the effective
config (config.json, the docsync blocks of the instruction files, the
defaults) through ../scripts/docsync_lib.py, then state.json, and checks at
most 2,000 indexed files for hand edits, within about one second.

session_start:
  off     prints nothing.
  remind  when a check is due, or a mirror was edited by hand, one line:
          "docsync: 2 bindings, last check 26 h ago, 1 local edit. Run /docsync
          when the Atlassian tools are connected."
  auto    when a check is due, one line that asks the model to run the
          docsync-runner agent once the Atlassian tools are available.

The line goes out as hookSpecificOutput.additionalContext, the form that
reaches the model. Exit 0 always; any failure prints nothing.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN_LIMIT = 2000
TIME_BUDGET_SECONDS = 0.8


def build(data, env):
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
    import docsync_lib as lib

    started = time.monotonic()
    root = None
    for start in (env.get("CLAUDE_PROJECT_DIR"), (data or {}).get("cwd")):
        if start:
            root = lib.find_root(start)
            if root:
                break
    if root is None or not os.path.isfile(lib.doc_path(root, lib.CONFIG_FILE)):
        return None
    try:
        cfg, _ = lib.load_config(root)
    except lib.DocSyncError as exc:
        return f"docsync: the config does not load ({exc.message}). Run docsync.py config show to see why."
    mode = cfg.get("session_start", "remind")
    if mode == "off" or not cfg["bindings"]:
        return None
    state = lib.load_state(root)
    now = lib.now_utc()
    due, ages = [], []
    for b in cfg["bindings"]:
        bs = state["bindings"].get(b["name"], {})
        if lib.Engine.is_due(bs, cfg, now):
            due.append(b["name"])
        ages.append(lib.age_minutes(bs.get("last_check"), now))
    edits = []
    if time.monotonic() - started < TIME_BUDGET_SECONDS:
        edits = lib.local_edits(root, state, limit=SCAN_LIMIT)
    n = len(cfg["bindings"])
    oldest = None if any(a is None for a in ages) else max(ages)
    when = "never checked" if oldest is None else f"last check {lib.human_age(oldest)}"
    edit_words = f", {len(edits)} local edit{'s' if len(edits) != 1 else ''}" if edits else ""
    head = f"docsync: {n} binding{'s' if n != 1 else ''}, {when}{edit_words}."
    if mode == "auto":
        if not due:
            return None
        return (head + " A check is due. Once the Atlassian tools are available, run the docsync-runner agent "
                       "once with mode pull, then report only its totals line.")
    if due:
        return head + " Run /docsync when the Atlassian tools are connected."
    if edits:
        return head + " Run /docsync status to see which mirror was edited by hand."
    return None


def main():
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8", errors="replace")) if raw.strip() else {}
    except ValueError:
        data = {}
    line = build(data if isinstance(data, dict) else {}, os.environ)
    if line:
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                            "additionalContext": line}}))
        sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
