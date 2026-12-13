---
name: docsync-regression
description: Use when someone says "run the docsync regression", "does docsync still work here" or "test docsync after an update". Runs the docsync cycle in four nested Claude Code sessions against one real Confluence page and one real Jira issue. Writes nothing to Atlassian or the project. Not for syncing, binding or editing a mirror.
---

# docsync-regression

One real Confluence page, one real Jira issue, the full cycle, the project
untouched: four fresh nested `claude -p` sessions (`check`, `pull`, `pull`
again, `publish` of an authored file) in a scratch repository under the temp
folder (name `docsync-regression-*`, removed after a pass), through the real
`docsync-runner` and `docsync-publisher` agents; the project is only read.

`RG` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/regression.py"` (use
`python` when `python3` is missing or fails to run), run from the project
root. This session runs the script and shows its output; it
never calls an Atlassian tool, dispatches an agent, edits a mirror or retries
on its own.

## Procedure

1. **Discover.** Run `RG discover` and show its three lines as they are
   (exit 3 means a value is `missing`, not an error).
2. **Ask only for what is missing.** For each `missing` line, ask for
   exactly that value and nothing else (a Confluence page URL or id, a Jira
   issue key, the site host); never propose one, look one up in Atlassian
   or ask about a value that was found. Ask for a page without children (a
   leaf page), so the test touches one page; a page with children mirrors
   its direct children too. End your turn and wait.
3. **Run.** `RG run --page <value> --issue <value>` (plus `--site <host>`
   when the site was asked for), with the Bash tool's timeout at its
   maximum (600000 ms) or in the background: it takes two to four minutes.
   Show the output as it is: the eight rows with their observed values, then
   `regression: PASS` or `regression: FAIL (<n> rows)`.
4. **On FAIL,** point to the kept scratch folder named on the
   `scratch folder: kept` line; it holds the mirrors (page and issue text),
   so the person deletes it when done. `regression: stopped` means the run
   was interrupted. No `regression:` line means the Bash tool cut it off:
   the folder on the `scratch folder:` line near the top stays (page and
   issue text; the person deletes it) and a nested session may still be
   running; tell the person to rerun from a terminal. Do not edit, rerun or
   fix anything. Report and stop.

## Where the targets come from

The script never guesses and makes no Atlassian call while it discovers.

1. The project's `CLAUDE.md`: a fenced block tagged `docsync-regression`
   (`site` optional; docsync's own `docsync` block is not read):

   ````markdown
   ```docsync-regression
   page: https://your-site.atlassian.net/wiki/spaces/DOCS/pages/20001/Example+Hub
   issue: PROJ-101
   site: your-site.atlassian.net
   ```
   ````

   Without the block, the first Confluence page URL and the first Jira
   issue URL (`https://your-site.atlassian.net/browse/PROJ-101`) in its prose,
   outside fences and comments.
2. `.docsync/config.json`: `site`, the root of the first Confluence
   binding, the key of a Jira binding whose JQL pins one key
   (`key = PROJ-101`); a filter that pins none is reported, not used.
3. The site comes with the page and the issue; when their sources name
   different hosts, it is `missing` too, and asked for.

## Cost, time, requirements

- Four nested sessions: two to four minutes and well under one US dollar
  (15 October 2026 figures). Claude Code (`claude`) on the PATH with the
  Atlassian plugin signed in, and Python 3.8 or later. No token is read, stored or
  printed.
- Claude Code keeps the nested sessions' transcripts in its own projects
  folder, as for any `claude -p` run; the sessions load the seat's other
  plugins too, without their MCP servers.
- `RG run --help` lists the flags; the docstring of
  `${CLAUDE_PLUGIN_ROOT}/scripts/regression.py` explains the sessions and
  the rows.

## Not covered yet

Publishing is not available in this release, so session 4 proves the gate;
when a later release brings it back, that step becomes "publish a draft,
verify it, delete it", and the delete is part of the contract. Page
comments, attachments and moves are not exercised (the golden tasks,
`${CLAUDE_PLUGIN_ROOT}/golden-tasks/README.md`, cover more shapes offline).

## Try it now

Type `/docsync:docsync regression`, or ask "does docsync still work here?".
