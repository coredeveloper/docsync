---
description: Keeps local Markdown mirrors of Confluence pages and Jira issues in step with the source, through the Atlassian MCP session. Use when someone types /docsync, or asks to pull, check or refresh the doc mirrors, bind a page tree or a Jira filter, adopt existing captures, or run the docsync regression test. Publishing an authored page is not available in this release. Not for editing a mirror by hand or writing to Jira or Confluence.
argument-hint: "[pull|check|status|doctor|regression|bind <sentence>|publish <file>|adopt <folder>] [--binding NAME] [--force-sweep]"
---

# /docsync

Arguments: `$ARGUMENTS`

`DS` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docsync.py"`. Run
one command with one interpreter, never joined with `&&`, `||` or a
subshell. If it fails because `python3` is missing or is the Microsoft Store
alias, run the same command again with `python`. Run it from the repository root, the folder that holds `.docsync/`.

Read the first word of the arguments and do exactly one of these:

- **Nothing, `pull` or `check`.** First, in this session, look for the old
  tool names. This is a tool lookup, not an Atlassian call: one ToolSearch
  call, `select:` followed by the three old names getConfluencePage,
  getConfluencePageDescendants and searchConfluenceUsingCql and the five
  current names (`getConfluenceContent`, `searchConfluence`, `executeRead`,
  `getJiraIssue`, `searchJiraIssuesUsingJql`), each with the prefix
  `mcp__plugin_atlassian_atlassian__` (try `mcp__claude_ai_Atlassian__` when
  that loads nothing). If it loads the old names and none of the current
  ones, print exactly the old-names line below and add the one line below
  for it; do not dispatch the agent. This session can see every tool, which
  the runner agent cannot, so this is where the old-names case is found
  reliably. Otherwise dispatch the `docsync-runner` agent
  (Agent tool, also listed as Task; subagent type `docsync:docsync-runner`)
  with this prompt, filled in: `Probe first: if the five Atlassian read
  tools (getConfluenceContent, searchConfluence, executeRead, getJiraIssue,
  searchJiraIssuesUsingJql) are neither in your tool list nor loadable with
  ToolSearch, return exactly: Atlassian MCP not connected: run /mcp. If
  instead only the old tool names exist (getConfluencePage,
  getConfluencePageDescendants, searchConfluenceUsingCql), return exactly:
  Atlassian MCP offers the old tool names: docsync needs the current ones;
  update the Atlassian plugin. Then: mode <pull|check> <remaining flags>`,
  for example `... Then: mode check
  --binding wiki`. Do not make the Atlassian calls in this session. When the
  agent returns, print its lines verbatim, as the first lines of your reply.
  - If it returned `Atlassian MCP not connected: run /mcp`, add one line:
    open /mcp, connect the Atlassian server, then run `/docsync` again.
    Stop there; no report was written.
  - If it returned `Atlassian MCP offers the old tool names: ...`, add one
    line: update the Atlassian plugin to the current tool names. Stop
    there; no report was written.
  - Otherwise read `.docsync/last-report.md` with the Read tool and a
    limit of 40 lines. Its third line ends with `N item lines`. When N is
    under 30, show the report as read; otherwise show only the agent's
    lines and the report path. Never read the whole of a longer report.
- **`status`.** Run `DS status` and show its output as it is. No network.
  It prints at most 20 hand-edited mirrors; the full list is in
  `.docsync/last-status.md`.
- **`doctor`.** Run `DS doctor` and show its output as it is. No network. It
  checks this copy of docsync (files, Python, hooks) and the project; its
  last line is `doctor: OK` or the number of problems.
- **`regression`.** Follow the `docsync-regression` skill in this session.
  It makes no Atlassian write call; the nested sessions read one real page and one real issue. It writes nothing into the project.
- **`bind <sentence>`.** Follow the `docsync-bind` skill in this session
  with the sentence. It shows the config diff and waits for the person's
  yes before it applies anything.
- **`publish <file>`.** Publishing is not available in this release: the
  current Atlassian write tools are not supported yet, and Jira is never
  written. Dispatch the `docsync-publisher` agent (subagent type
  `docsync:docsync-publisher`) with the prompt `publish <file>`. Do not make any Atlassian call here
  and do not read the file. Print the one line the agent returns, verbatim,
  as the first line of your reply. It starts with `Not published:` and
  nothing was written.
- **`adopt <folder>`.** Run `DS adopt <folder> --binding <NAME> --dry-run`
  and show the result. When it lists files to adopt, run the same command
  without `--dry-run` and show the totals. Without `--binding`, use the only
  binding whose source fits the files; when there are several, ask which.
- **Anything else.** Show the argument hint above and stop.

Mirrors are read-only: never edit one to "fix" the sync. If the agent
reports `Atlassian MCP not connected: run /mcp`, tell the person to open
/mcp and connect the Atlassian server, then run `/docsync` again. If it
reports the old tool names, tell the person to update the Atlassian plugin.
