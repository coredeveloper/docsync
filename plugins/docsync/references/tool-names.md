# Atlassian MCP tool names

`docsync.py` names tools by their short name, for example `searchConfluence`.
The tool you call is a prefix plus that name. Which prefix you have depends
on how the Atlassian MCP reached this session. This page describes the
current catalog, which docsync uses. The old names are at the end.

## The prefixes

A prefix names the MCP server the tools came from. docsync knows five:

| Prefix | Where it comes from |
|---|---|
| `mcp__plugin_atlassian_atlassian__` | the `atlassian` Claude Code plugin |
| `mcp__claude_ai_Atlassian__` | the claude.ai Atlassian connector |
| `mcp__claude_ai_Atlassian_MCP__` | the claude.ai connector named "Atlassian MCP" |
| `mcp__claude_ai_Atlassian_Rovo__` | the claude.ai connector named "Atlassian Rovo" |
| `mcp__atlassian__` | a server added by hand, for example `claude mcp add ... atlassian ...` |

## The five read tools docsync uses

docsync reads through five tools. With the plugin server, for example,
`searchConfluence` is `mcp__plugin_atlassian_atlassian__searchConfluence`.

| Tool | What docsync uses it for |
|---|---|
| `getConfluenceContent` | A page body, as Markdown: `content_id`, `detail` `full`, `content_format` `markdown`. The answer carries the page's version number and exact change stamp (`metadata.version`). It has no web link and no author name. |
| `searchConfluence` | The tripwire, the changed set and the root page: a CQL query, `limit` 1 to 100, and a `cursor` to page. Every hit carries `lastModified` as an ISO stamp to the second. |
| `executeRead` | The page tree (the structure listing). It runs one named operation, `getConfluenceContentDescendants`, with `contentId`, `depth`, `limit` (up to 250) and `cursor` in `inputs`. It carries no change stamp per page. |
| `getJiraIssue` | One issue body, as Markdown, with a fixed field list including `comment` and `issuelinks`, plus the ids of `jira_fields`. |
| `searchJiraIssuesUsingJql` | The Jira tripwire (a count), the issue listing, and its pages. |

docsync does not call `discover`, and no docsync agent holds it: the one
`executeRead` operation is fixed in the script (see below), so there is
nothing to look up. A server that does not know the operation answers an
error, and the run reports it.

### `executeRead` and its operation name

`executeRead` is a generic door: it can run many read operations. docsync
uses exactly one, and the script plans it:

```json
{"tool":"executeRead","params":{"cloudId":"https://your-site.atlassian.net","name":"getConfluenceContentDescendants","inputs":{"contentId":"20001","depth":10,"limit":250}}}
```

`name` and `inputs` are both part of the planned params: copy them whole.
`cloudId` is a sibling of `name`, never inside `inputs`. A docsync agent
that calls `executeRead` with any other operation, or with no name, is
blocked by the write guard (`hooks/publish-guard.py`) before the call is
sent. So is a call with a top-level key other than `name`, `cloudId`,
`inputs`, `responseFields` and `view`. A person's own `executeRead` call during a run passes through
untouched.

On a live server, the first `executeRead` call worked
without a `discover` call before it. A name the server does not know answers
`Unknown operation "<name>". Use discover to find valid operation names.`
(HTTP 400).

### The `cloudId`

The `cloudId` is the site in URL form, `https://your-site.atlassian.net`. Every
current read tool accepts it. The bare host (`your-site.atlassian.net`) and the
site UUID were also accepted in the live check, except that the UUID was not
tried on `getJiraIssue`. Set `cloud_id` in the config only to override the
default (see `references/config.md`). An unknown site answers in plain text, `No cloud
ID found for hostname: <host>`; that is not JSON, and docsync treats it as an
error, not as a missing page. `getAccessibleAtlassianResources` lists the
site UUID when the URL is refused.

### Jira calls need `view: "full"`

With the default view the server drops fields the call asks for: a listing
with `fields` `updated` comes back with empty `fields`. Both Jira calls that
return issues (`searchJiraIssuesUsingJql` in issues mode and `getJiraIssue`)
therefore carry `view` `full`. The count call does not need it.

## The write tools: not supported in this release

The current write tools are `createConfluenceContent` and
`updateConfluenceContent`, and the generic doors `executeWrite` and
`executeDestructive`. docsync calls none of them. Publishing is not
available in this release: the current write tools are not supported yet (the
live shapes of their answers are not recorded). `publish-check` stops with
one line that says so, and the docsync-publisher agent holds no Atlassian
tool at all.

The write guard (`hooks/publish-guard.py`) still matches all four names, and
`executeRead` too. It lets a write through only when it is not docsync's at
all (a person's own write to another page); a docsync agent never writes.

docsync never calls any other Atlassian tool: no Jira write, no comment, no
transition, no worklog, no `search` (Rovo search costs credits and is not a
change signal), and no operation of `executeRead` other than the one above.

The capture hook matches every prefix that contains "atlassian" with the
five read tools. The runner agent lists the same five read tools under all
five prefixes; a name that does not exist in a session is simply absent. A server registered under any other name is not in its tool list:
register it as `atlassian`.

## How to probe

1. Look at the tools you have. If the Atlassian tools are deferred, load the
   five read tools in one call: ToolSearch with
   `select:mcp__plugin_atlassian_atlassian__getConfluenceContent,mcp__plugin_atlassian_atlassian__searchConfluence,mcp__plugin_atlassian_atlassian__executeRead,mcp__plugin_atlassian_atlassian__getJiraIssue,mcp__plugin_atlassian_atlassian__searchJiraIssuesUsingJql`
   (or the same names with another prefix from the table).
2. Use the first prefix that has all five. Do not mix prefixes in one run.
3. When no prefix has them, look for the old names (next section). When they
   exist, stop with the old-names line. When they do not, stop with
   `Atlassian MCP not connected: run /mcp`. Who can see the old names: the
   `/docsync` command looks in the main session, which sees every tool, and
   that is the reliable probe. The runner agent can reach a tool outside its
   own tool list only through ToolSearch, and no live run has shown that it
   can (UNVERIFIED), so a runner that cannot load the old names answers
   `Atlassian MCP not connected: run /mcp`, which is the wrong line for that
   seat. The SessionStart path, which dispatches the runner directly, has
   only the runner's look.
   Two signed-in Atlassian servers can hide each other: in `-p` mode Claude
   Code drops a plugin server that duplicates a claude.ai connector, and a
   failed sign-in check is cached for hours. /mcp shows what is connected.
4. When a call fails with `403 ... The app is not installed on this
   instance`, the session is connected but has no access to that site. Sign
   in again through /mcp, choosing the right site. docsync reports any 401
   or 403 as UNREACHABLE or a binding ERROR, never GONE, with the hint to
   re-authenticate the Atlassian MCP in /mcp.
5. Every current answer is wrapped in `{"data": ...}`; docsync also reads
   the older envelopes (`references/state-machine.md`, Response envelopes).

## The old names

The Atlassian MCP used to offer a v1 catalog. Atlassian retires the v1 names
on 1 March 2027 and moves every v1 connection to the current catalog (v2).
The current Claude Code Atlassian plugin already offers only the v2 names.
docsync plans the current names and has no fallback to the old ones.

| Old name | Current name | Note |
|---|---|---|
| `getConfluencePage` | `getConfluenceContent` | takes `content_id`, `content_format`, `detail`; the answer is wrapped in `data` |
| `searchConfluenceUsingCql` | `searchConfluence` | pages with a `cursor`; `limit` 1 to 100 |
| `getConfluencePageDescendants` | `executeRead`, operation `getConfluenceContentDescendants` | no change stamp per page |
| `createConfluencePage` | `createConfluenceContent` | not supported in this release |
| `updateConfluencePage` | `updateConfluenceContent` | needs a `snapshotToken` from a read; not supported in this release |
| `getJiraIssue` | `getJiraIssue` | same name; the call adds `view` `full` |
| `searchJiraIssuesUsingJql` | `searchJiraIssuesUsingJql` | same name; the issues call adds `view` `full` |

On a seat that has only the old names, the runner stops with this line,
which is different from the "not connected" line, and makes no call:

```text
Atlassian MCP offers the old tool names: docsync needs the current ones; update the Atlassian plugin
```
