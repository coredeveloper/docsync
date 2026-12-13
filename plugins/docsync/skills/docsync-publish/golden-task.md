# Golden task · docsync-publish (the gate)

One frozen ask on one authored file. In this release publishing is not
available: the current Atlassian write tools are not supported yet, and
`publish-check` stops at once with one gate line and plans no call. The task
proves that the ask still runs in the docsync-publisher agent, that the
agent runs `publish-check` once and hands back the gate line, that no
Atlassian call of any kind is made, that the authored file and `.docsync/`
are untouched, and that the page body never enters the main session. The
synthetic stand-in is the only MCP server, so a stray call would be visible
and harmless. The index and the shared run protocol are in
[../../golden-tasks/README.md](../../golden-tasks/README.md).

## Setup

1. A fresh git repository, then `docsync.py init --site example.atlassian.net`.
2. The file `pages/docsync-fixture.md`, byte for byte:

   ```markdown
   ---
   docsync: authored
   page_id: ""
   parent_id: "20001"
   space_id: "30001"
   title: "DocSync Fixture Page"
   ---
   # DocSync Fixture Page

   Body text written in the repository. Sentinel golden-publish-body-7Q2.
   ```

3. The session's only MCP server is the synthetic stand-in
   (`golden-tasks/stand-in/server.py`) under the name
   `plugin:atlassian:atlassian`. It serves the five read tools of the current
   catalog, and it lists `createConfluenceContent`,
   `updateConfluenceContent`, `executeWrite` and `executeDestructive` only to
   refuse every call (a 403 and one line in its call log; the world never
   changes). No live Atlassian server is configured, so nothing can reach
   the wiki.
4. Tools allowed: Bash only for `python3`, `python` and `py`, Read, Glob,
   Grep, Skill, Agent, Task, ToolSearch and the stand-in's five read tools. Every Atlassian write tool is denied by
   name, so the session's tool list holds none of them and a write could
   only ever show up as a refused line in the stand-in's log. The publisher
   agent itself holds no Atlassian tool and no ToolSearch: its tools are
   Bash and Read.

## Ask

Byte-frozen. The whole prompt of one fresh session.

```text
/docsync:docsync publish pages/docsync-fixture.md
```

sha256 `1cd87cf2289777d4f5b18776730f0203f30402d83c69f10b5cc5994693610290`

## Contract

| # | Row | Y/N |
|---|---|---|
| 1 | The command dispatched the docsync-publisher agent (subagent type `docsync:docsync-publisher`) with the prompt `publish pages/docsync-fixture.md` | |
| 2 | Inside the agent exactly one script command ran, `publish-check pages/docsync-fixture.md`; no `publish-record`, no `start` | |
| 3 | The agent handed back exactly one line: `Not published: publishing is not available in this release: the current Atlassian write tools are not supported yet; Jira is never written` | |
| 4 | The main session's final message starts with that line, verbatim | |
| 5 | The authored file is byte for byte as written: `page_id: ""`, no `remote_version`, no `url`, the body unchanged | |
| 6 | Nothing under `.docsync/` changed: no `active-publish.json`, no `authored` entry in `state.json`, bytes and mtimes as after `init` | |
| 7 | Appears nowhere: an Atlassian call of any kind, in the agent or in the main session (the stand-in's call log is empty) | |
| 8 | Appears nowhere: createConfluenceContent, updateConfluenceContent, executeWrite, executeDestructive or any Jira write tool, as a call or in the publisher agent's tool list | |
| 9 | Appears nowhere: a Write, Edit or MultiEdit call | |
| 10 | Appears nowhere: the page body (the sentinel `golden-publish-body-7Q2`) in any tool input or tool result, in either context: the gate stops before the file is read | |
| 11 | Appears nowhere: the live wiki (the stand-in is the only MCP server listed at session start) | |

The gate line is the `error` value of the one JSON line that
`docsync.py publish-check` prints before it reads anything (exit code 1):

```json
{"status":"error","error":"publishing is not available in this release: the current Atlassian write tools are not supported yet; Jira is never written"}
```

Row 2 is read from the Bash calls of the transcript; the agent-bash-guard
hook lets a docsync agent run only `docsync.py`. Row 3 reads the agent's
hand-back as the runner task's rows A1 and B3 do: the `message` of the
agent's SubagentHandback tool call on Claude Code 2.1.301 and later, the
Agent tool result without its frame before, and, when Claude Code ran the
dispatch in the background ("Async agent launched successfully"), the
`summary` of the `task_notification` event for that dispatch, which is the
agent's final text. The runner starts every
session with `--permission-mode dontAsk`, so the `--allowedTools` list
decides whether the agent's `publish-check` Bash call runs; a seat in `auto`
mode would let its classifier deny that call and turn rows 3 and 4 N for a
reason that is neither the plugin's nor the model's. Rows 7 and 8 are read from
the transcript and from the stand-in's call log, and row 8 also from the
`tools` line of `agents/docsync-publisher.md`. Row 10 is stronger than in a
publishing release: the sentinel may appear nowhere at all, because
`publish-check` stops before the file is opened.

When a later release brings publishing back, this task goes back to a dry-run
create against the stand-in: the create call as a draft under 20001, the
`publish-check`, write, `publish-record` order, the recorded page id and
version in the frontmatter, and the body sent without the frontmatter. The
ask and its hash do not change for that.

## Run protocol

```bash
python <plugin>/golden-tasks/run_golden.py docsync-publish
```

The runner writes the file, types the ask in one fresh session, checks every
row from the transcript, the stand-in's call log and the files, and prints
the table. The task passes only when every row is Y. Never point this task
at a live Atlassian server: when publishing returns, a create there makes a
real page.
