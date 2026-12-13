# docsync cadence recipes

docsync has no daemon and no scheduler of its own. A sync runs when someone
or something types `/docsync`. These are the ways to make that happen, from
quietest to most automatic. Every recipe uses the Atlassian MCP session the
person already has; none needs a token.

## 1 · SessionStart: off, remind or auto

The SessionStart hook runs before MCP servers connect, so it never calls
Atlassian. It reads `.docsync/state.json` and the effective config, checks
the indexed files for hand edits, and prints at most one line.

| `session_start` | What the model sees at session start |
|---|---|
| `off` | Nothing. |
| `remind` (default) | When a check is due or a mirror was edited by hand: `docsync: 2 bindings, last check 26 h ago, 1 local edit. Run /docsync when the Atlassian tools are connected.` |
| `auto` | When a check is due: a line asking the model to run the docsync-runner agent once the Atlassian tools are available, and to report only its totals line. |

"Due" means the last check is older than `min_interval_minutes` (default 60).

```bash
python3 "<plugin>/scripts/docsync.py" config set session_start auto
```

`auto` is set in `.docsync/config.json` only, never in a CLAUDE.md block:
any contributor can edit an instruction file, and `auto` makes every
teammate's session start a pull. A block may set `off` or `remind` and the
cadence:

````markdown
```docsync
session_start: remind
min_interval_minutes: 240
```
````

`auto` does not run anything by itself. The model acts on the line at its
next turn. Use it in repositories where every session should start from fresh
mirrors.

## 2 · Manual: `/docsync`

```text
/docsync                      pull every binding
/docsync check                report what changed, write nothing
/docsync pull --binding wiki  one binding
/docsync pull --force-sweep   rescan the structure now (deletions, moves)
/docsync status               local only: last check, due, local edits
```

In `claude -p` and in scripts use the namespaced form, `/docsync:docsync check`.
The short form is not expanded in print mode.

A quiet run costs two small calls (a CQL yes or no and a JQL count) and no
body. The structure sweep runs at least every `sweep_every_hours` (default
24), because it is the only signal for deletions and moves.

## 3 · Inside a long session: `/loop`

```text
/loop 2h /docsync:docsync pull --if-due
```

Each round dispatches the docsync-runner agent, so the main session sees one
totals line per round. `--if-due` makes a round that falls inside
`min_interval_minutes` of the last check stop at once with a `skip` line,
without a single Atlassian call. The loop ends with the session; nothing
keeps running after it.

## 4 · Headless on your own machine (optional)

A scheduled job on the same machine (cron, Task Scheduler) can run a
headless session that uses Claude Code's own stored sign-in, not a new
credential:

```bash
cd /path/to/repo && claude -p "/docsync:docsync pull" \
  --allowedTools "Bash,Read,Glob,Grep,Agent,Task,mcp__plugin_atlassian_atlassian__getConfluenceContent,mcp__plugin_atlassian_atlassian__searchConfluence,mcp__plugin_atlassian_atlassian__executeRead,mcp__plugin_atlassian_atlassian__getJiraIssue,mcp__plugin_atlassian_atlassian__searchJiraIssuesUsingJql" \
  --disallowedTools "mcp__plugin_atlassian_atlassian__createConfluenceContent,mcp__plugin_atlassian_atlassian__updateConfluenceContent,mcp__plugin_atlassian_atlassian__executeWrite,mcp__plugin_atlassian_atlassian__executeDestructive"
```

The allowed list holds the five read tools; the disallowed
list holds all four write tools, so the job can never write, whatever a page
says. The job needs the current Atlassian tool names; on a seat that has only
the old ones the output holds `Atlassian MCP offers the old tool names`.

What to know about print mode, so the job does not fail silently:

- In `-p` mode Claude Code drops a plugin Atlassian server that duplicates a
  claude.ai Atlassian connector. When the job sees no Atlassian tools, set
  `ENABLE_CLAUDEAI_MCP_SERVERS=false` for the job.
- A failed sign-in check is cached by server name for up to four hours and
  hides the server in every project. Open /mcp interactively to clear it.
- Hooks, the agent and the plugin's slash command all work in `-p` mode.

Check the job's output for `Atlassian MCP not connected: run /mcp`; that line
means a person has to sign in once, interactively. The line `Atlassian MCP
offers the old tool names` means the Atlassian plugin has to be updated.

## Not offered: cloud sessions and Routines

Cloud sessions (`/schedule`, Routines, claude.ai/code) run on cloud
infrastructure with their own environment. Nothing documented says they can
use your Atlassian MCP connection, and setting one up there would mean a
second place that holds Atlassian access. docsync does not offer a cloud
recipe until a cloud session is shown to reach the user's own Atlassian
connector without a stored token.
