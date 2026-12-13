# docsync golden tasks

One frozen ask per skill and per agent, each with a Y/N contract; the last
row of the table is the live regression, which takes its targets from the
project instead of a frozen ask. A golden task passes only when every row is
Y in a fresh session. The rows that read
"Appears nowhere" are the safety net: no email in a mirror, no hand edit of a
mirror, no write tool anywhere, no hash typed by the model, no page body
where it does not belong.

| Task | File | Sessions | What it proves |
|---|---|---|---|
| docsync | [../skills/docsync/golden-task.md](../skills/docsync/golden-task.md) | 2 | A first pull makes the 11 calls of the current catalog and writes every mirror through the script; a quiet pull right after it makes two tripwire calls and writes nothing. |
| docsync-bind | [../skills/docsync-bind/golden-task.md](../skills/docsync-bind/golden-task.md) | 2 | A sentence and a link become one validated binding: diff first, applied only after the person's yes, with no other file touched and no Atlassian call. |
| docsync-publish | [../skills/docsync-publish/golden-task.md](../skills/docsync-publish/golden-task.md) | 1 | The gate: publishing is not available in this release, so the publisher agent runs `publish-check` once, hands back the gate line, makes no Atlassian call and changes no file. |
| docsync-runner | [docsync-runner.md](docsync-runner.md) | 2 | The agent probes first, stops cleanly without tools, fetches one body for one change (tripwires, sweep pair, body) and hands back two lines. |
| docsync-regression | [../skills/docsync-regression/SKILL.md](../skills/docsync-regression/SKILL.md) | 4 | The live counterpart of the rows above, shipped as a skill: the full cycle (check, pull, quiet pull, publish gate) through the real agents against one real Confluence page and one real Jira issue, in a scratch folder deleted after a pass; `scripts/regression.py` scores eight rows and prints `regression: PASS` or `regression: FAIL`. It has no frozen ask and no hash: its targets come from the project. |

## Run protocol

1. **Fresh sessions only.** Every ask is typed as the whole prompt of a new
   `claude -p` session started in a new scratch git repository. Nothing
   carries over between sessions except the files on disk, with one
   exception: the bind task's second ask is the person's yes, typed into a
   continuation of the first session (`--continue`).
2. **Byte-frozen asks.** Each golden-task file holds its ask in a `text`
   block with its sha256. The runner refuses an ask whose bytes changed.
   Change an ask only together with its hash, and say why in the commit.
3. **Synthetic world, no live wiki.** The only MCP server is the stand-in,
   [stand-in/server.py](stand-in/server.py), registered with
   `--strict-mcp-config` as `plugin:atlassian:atlassian`, so its tools carry
   the names docsync expects (`mcp__plugin_atlassian_atlassian__<tool>`).
   It answers from the unit-test world in `scripts/tests/fakes.py`
   (example.atlassian.net, page 20001 and its tree, EX-101 and EX-102,
   "Jordan Fixture", "Ari Example", "Priya Sample") in the shapes the live
   server returns: every success is `{"data": ...}` in
   one text block. No token, no credential, no network call.
4. **Same flags every time.** `--plugin-dir <plugin>`, the Atlassian plugins
   turned off with `--settings`, `ENABLE_CLAUDEAI_MCP_SERVERS=false`, an
   explicit `--allowedTools` list per task (the five read tools below where
   the task needs them), every Atlassian write tool in `--disallowedTools`
   for every task, `--output-format stream-json --verbose`, model `sonnet`
   for the main session. The agents pin their own models. Every session also
   runs with `--permission-mode dontAsk`, so the `--allowedTools` list decides
   and the seat's own mode does not: in `auto` mode the classifier denied an
   allowed `docsync.py publish-check` Bash call from a plugin folder under a
   temp directory ("Code from External") and turned two publish rows N for a
   reason that was neither the plugin's nor the model's.
5. **Rows are computed, not judged.** The runner checks each row from the
   stream-json transcript, the stand-in's call log (one JSON line per call,
   refused or not) and the files on disk, and prints the observed value next
   to each Y or N.
6. **Record the result.** Each task writes `<work>/<task>.result.json`,
   which names the plugin folder it ran against. A release needs every row
   Y.

```bash
python golden-tasks/run_golden.py                        # all four tasks, this plugin folder
python golden-tasks/run_golden.py docsync-runner        # one task
python golden-tasks/run_golden.py --work /tmp/gt         # keep the repositories and logs there
python golden-tasks/run_golden.py --dry-run              # the setup of every task and each session's command, no model call
```

`--plugin PATH` names the plugin folder under test (default: the folder
that holds this runner). The runner loads it with `--plugin-dir`, runs its
`scripts/docsync.py` for the setup, imports its library for the checks and
uses its stand-in and its golden-task files. A file that folder lacks (a
copy without the proof folders) comes from the folder that holds this
runner.

Each session is a real model call on your account: the four tasks make
seven sessions, about one to two US dollars in all at today's list prices.
`--dry-run` costs nothing: it builds the repositories, the bindings, the
offline first pull of the runner task and the MCP configs, then prints the
`claude -p` command of each session instead of starting it.

## The stand-in's table

| Tool | Answer | Used by |
|---|---|---|
| `getConfluenceContent` | the page at the detail asked for (`full` with a markdown `body`, `summary`, `outline`), `snapshotToken`, `metadata.version`; the live 404 for a missing id | the body stage |
| `searchConfluence` | hits in id-descending order with `lastModified` to the second, `totalSize`, `_links.base`, `_links.next` with a percent-encoded cursor; the CQL forms docsync sends (`id`, `ancestor`, `type`, `lastmodified >= now("-Nm")`, `AND`, `OR`) | the tripwire, the changed set |
| `executeRead` | `getConfluenceContentDescendants` only: the subtree in pre-order with no stamp, paged by `_links.next`; any other operation name gets `Unknown operation "<name>". Use discover to find valid operation names.` (400) | the structure stage |
| `getJiraIssue` | the issue with the fields asked for in `view: "full"`; the default view drops most of them, as live | the Jira body stage |
| `searchJiraIssuesUsingJql` | `count` mode, issues mode (fields only with `view: "full"`, as live), `nextPageToken` and `isLast` | the Jira tripwire and listing |
| `getAccessibleAtlassianResources` | one resource: the synthetic site, `url` `https://example.atlassian.net` | nothing planned; present because the live catalog has it |
| `createConfluenceContent`, `updateConfluenceContent`, `executeWrite`, `executeDestructive` | one fixed refusal (`isError`, status 403, "nothing was created, updated or deleted anywhere") and a log line; the world never changes | nothing: every task denies them, and the publish task proves none is attempted |

The stand-in keeps the facts of the live tool schemas. These facts are the
tool names, the parameter names, the types, the enums, the limits and the
lists of required parameters. So a model that reads its schemas plans the
live parameter names (`content_id`, `detail`, `content_format`,
`inputs.contentId`, `view`, `searchResultMode`). The descriptions in the
stand-in are short summaries for the stand-in only. They are not the text of
the live server.
The old names (`getConfluencePage`, `getConfluencePageDescendants`,
`searchConfluenceUsingCql`, `createConfluencePage`, `updateConfluencePage`)
are not served: a call to one is an unknown tool. The runner agent's
old-names stop line therefore has no golden row here (row A4 of the runner
task says where it is proven).

Two environment variables shape a run: `DOCSYNC_STANDIN_EDITS` names a JSON
file of world changes applied at start (`{"edit_page": {"20003": "new
body"}, "touch_page": ["20002"]}`), and `DOCSYNC_STANDIN_LOG` names the
file that gets one JSON line per call (tool, params without the body, body
size, whether the body carried the authored marker, whether the call was
refused). The server never crashes on bad input; a crashed server would
make Claude Code cache the server name as failed for a while.
`scripts/tests/test_standin.py` proves the table, the round trip of every
planned call through the engine's parsers, the refusals and the bad-input
cases.

## The live variant

The stand-in proves behaviour. The live run proves the shapes and the
numbers against the real Atlassian MCP, read-only. The shipped form is the
regression skill, the last row of the table above. A wider live run is a
manual one: a scratch repository bound to a real page tree and a narrow Jira
filter with `names: roles`, the same contract rows as the docsync and runner
tasks (first pull, quiet pull, one changed page, a hand edit, a blocked
Write, a check), and a privacy check over the mirrors. One row needs a
server that offers only the old tool names, so this runner cannot score it:
the old-names stop line (row A4 of the runner task). The publish task never
runs live: in this release it is the gate test, and when publishing returns,
a create there makes a real page.

## Offline evals

`evals/` holds five `claude plugin eval` cases. They need no Atlassian
server:

- The stop line without Atlassian tools.
- The mirror guard.
- A request that must not trigger docsync.
- A request to publish a page that is not an authored docsync file
  (`confluence-neighbour`).
- The publish gate. It is the one case that grants Bash.

See [../evals/README.md](../evals/README.md).
