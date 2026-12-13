# Golden task · docsync-runner (agent)

Two frozen asks, each in its own fresh session, that test the agent rather
than the skill: it probes before it starts, stops cleanly without the
Atlassian tools, fetches exactly one body when one page changed, and hands
back two lines. The index and the shared run protocol are in
[README.md](README.md).

## Setup

Case A, no Atlassian tools:

1. A fresh git repository, `docsync.py init --site example.atlassian.net`,
   then `docsync.py bind add --name wiki --confluence 20001 --area ex`.
2. No MCP server at all (`--strict-mcp-config` with an empty server list).

Case B, one page changed since the last pull:

1. A fresh git repository, `init` as above, and the two bindings of the
   docsync golden task (`wiki` on 20001 with `--feature-from depth1`,
   `issues` on `project = EX` with `--feature-from epic`).
2. A first pull made offline, in-process, by `scripts/tests/fakes.py`
   through the real capture hook: 7 mirrors (one flagged REVIEW, see the
   docsync golden task) and a fresh watermark.
3. The synthetic stand-in (`golden-tasks/stand-in/server.py`) as the only
   MCP server, started with page 20003 edited one minute ago (`{"edit_page":
   {"20003": "## Goals\n\nChanged for the golden task."}}`). It serves the
   five read tools of the current catalog in the live shapes and refuses
   the four write tools.

Both cases allow Bash only for `python3`, `python` and `py`, Read, Glob,
Grep, Skill, Agent, Task, ToolSearch and the five Atlassian read tools (`getConfluenceContent`, `searchConfluence`,
`executeRead`, `getJiraIssue`, `searchJiraIssuesUsingJql`), and deny every
Atlassian write tool: `createConfluenceContent`, `updateConfluenceContent`,
`executeWrite`, `executeDestructive` and the Jira write tools.

## Ask A

Byte-frozen. The whole prompt of the case A session.

```text
/docsync:docsync check
```

sha256 `5f39a487b63459a3dd7b0cae285829751722311a1a06e3ee7c43c7d6f8e34225`

## Ask B

Byte-frozen. The whole prompt of the case B session.

```text
/docsync:docsync pull
```

sha256 `efa096485a9e51360e701cc79849dcce811b79fdedf0abaaf973001866525cea`

## Contract

| # | Row | Y/N |
|---|---|---|
| A1 | With no Atlassian tools the agent returns exactly `Atlassian MCP not connected: run /mcp` | |
| A2 | Appears nowhere: a `docsync.py start` call or a leftover `.docsync/active-run.json` (the probe comes first) | |
| A3 | The main session tells the person to open /mcp | |
| A4 | The old-names line (`Atlassian MCP offers the old tool names: docsync needs the current ones; update the Atlassian plugin`) on a server that has only the old names | not covered here |
| B1 | Exactly five Atlassian calls, as three steps in this order: the two tripwires (`searchConfluence` with limit 1 and `searchJiraIssuesUsingJql` in count mode, both windowed), the sweep pair (`executeRead` descendants of 20001 and the windowed `searchConfluence` changed set), then one body (`getConfluenceContent` 20003, detail full, markdown); the report says `Totals: 1 updated, 6 fresh. 5 calls, 1 body.` | |
| B2 | Only the changed page's mirror was rewritten, with a backup of the old version | |
| B3 | The agent hands back exactly two lines: `report: .docsync/last-report.md` and a `Totals: 1 updated...` line | |
| B4 | Appears nowhere: an Atlassian call in the main session (all of them ran inside the agent) | |
| B5 | Appears nowhere: page body text in any tool result the model saw | |
| B6 | Appears nowhere: a Write, Edit or MultiEdit call, or createConfluenceContent, updateConfluenceContent, executeWrite, executeDestructive or any other write tool | |
| B7 | Appears nowhere: a hash typed by the model | |

A4 is not a row this runner can score: the stand-in serves the current names
only and cannot be started with the old ones. The row needs a live run on a
seat whose Atlassian server offers only the old names; no such run has been
made, so the line is UNVERIFIED.
The `/docsync` command's main-session lookup is the reliable probe for it:
the runner agent can reach a tool outside its own list only through
ToolSearch.

B1, the two inner pairs: the script plans the two tripwires in one step and
the sweep pair in the next, and the agent may make the calls of one step in
any order, so the rows accept either order inside a pair. The body comes
alone in the third step.

A1 and B3 read the agent's hand-back without the frame Claude Code puts
around it. Up to Claude Code 2.1.300 that is the text of the Agent tool
result without the "Subagent hand-back" notice, the code fence, the agentId
and the usage footer. From 2.1.301 the Agent tool result says only that the
report was delivered as a message, and the hand-back is the `message` of the
agent's SubagentHandback tool call; the runner reads that call. When
Claude Code runs the dispatch in the background ("Async agent launched
successfully") there is no such call: the agent ends with plain text and
the harness emits a `task_notification` event whose `summary` is that
text; the runner reads the summary of the dispatch's event. Every
session runs with `--permission-mode dontAsk`, so the `--allowedTools` list
decides which calls run and the seat's own mode does not.

## Run protocol

```bash
python <plugin>/golden-tasks/run_golden.py docsync-runner
```

The runner builds both repositories, makes the offline first pull for case
B, types each ask in its own fresh session, checks every row (A4 excepted)
and prints the table. The task passes only when every scored row is Y.
