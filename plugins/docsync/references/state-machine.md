# The run state machine

The model never interprets remote data. It relays calls. `docsync.py` plans
each call, the capture hook stages each response, and `docsync.py` reads the
staged files and decides.

## The contract

```text
start [--binding NAME]... [--mode pull|check] [--force-sweep] [--if-due] [--force]
next
abort
```

Each prints one compact JSON line.

`start` creates `.docsync/active-run.json` (run id, start time, mode, and
per binding its stage and expected calls) and prints the first step, in the
same shape as `next`. A run whose last step is younger than 30 minutes blocks
a new start unless `--force`; an older one is stale and replaced. A run that
issued calls, never received a single capture, and saw no step for two
minutes was abandoned (the model stopped without `abort`) and is replaced as
well.
`--if-due` prints `{"status":"skip",...}` when no selected binding is due
(`min_interval_minutes`).

`next` prints one of:

```json
{"run":"r20261001T120000Z-1a2b3c","status":"calls","calls":[{"n":1,"tool":"searchConfluence","params":{"cloudId":"https://your-site.atlassian.net","cql":"(id = 20001 OR ancestor = 20001) AND type = page AND lastmodified >= now(\"-180m\")","limit":1}}],"note":"make every call with these exact params, then run next"}
{"run":"r20261001T120000Z-1a2b3c","status":"done","summary":"Totals: 1 updated, 6 fresh. 5 calls, 1 body.","report":".docsync/last-report.md","items":1}
{"run":"r20261001T120000Z-1a2b3c","status":"error","error":"capture hook inactive","hint":"..."}
```

Params are complete and verbatim, `cloudId` included, and a nested object
(`inputs` of an `executeRead` call) is part of them. At most four calls per
step. Exit code 0, or 1 on an error.

`abort` removes `active-run.json` and that run's staging files.

## Stages per binding

```mermaid
flowchart LR
  T["tripwire"] -->|hit| S["sweep"]
  T -->|no hit| B["bodies"]
  T -->|no watermark, sweep due, or --force-sweep| S
  S --> B
  B --> R["render"]
  R --> D["done"]
```

| Stage | Confluence | Jira |
|---|---|---|
| tripwire | `searchConfluence` with `(id = <root> OR ancestor = <root>) AND type = page AND lastmodified >= now("-<N>m")`; the script reads only the count (`totalSize`) | `searchJiraIssuesUsingJql` with `(<jql>) AND updated >= -<N>m`, `searchResultMode` count |
| sweep | two listings, described below: the structure (`executeRead`) and the changed set (`searchConfluence`) | After a tripwire hit: `(<jql>) AND updated >= -<N>m` with `fields` updated, summary, parent, components. On the sweep schedule: the whole `<jql>` with `fields` updated only, plus a count, then `(<jql>) AND key in (...)` with the path fields for the keys that are new or changed (on a first sweep the path fields come with the listing). `maxResults` 100, following `nextPageToken`. Every issues call carries `view` full |
| bodies | `getConfluenceContent`, `detail` full, `content_format` markdown | `getJiraIssue`, `responseContentFormat` markdown, a fixed field list including `comment` and `issuelinks`, then the ids of `jira_fields`, `view` full |
| render | files are written as each body arrives | the same |

`N` is the minutes since the binding's watermark, rounded up, plus
`tripwire_overlap_minutes`. With no watermark the tripwire is skipped and the
sweep runs. The tripwire is also skipped when the structure sweep is due
anyway (`sweep_every_hours`) or `--force-sweep` is set.

### The Confluence sweep: two listings

The current catalog gives the page tree without any change stamp, and gives
exact stamps only through the search. So the sweep asks two questions, and
the two calls of a round go out together (at most four calls per step):

1. **Structure.** `executeRead` with the operation
   `getConfluenceContentDescendants`: `contentId` the root, `depth`
   `max_depth`, `limit` 250, and the cursor of `_links.next` for the next
   page. Each node gives `id`, `type`, `title`, `status`, `parentId`,
   `childPosition` and `depth`, and no stamp. It tells what is NEW (an id
   not in state), MOVED (another parent) and, once every page of the listing
   was read, GONE. Only nodes of type `page` count. A page of the listing
   may split a parent from its children, so nothing is GONE before the last
   page arrived.
2. **Changed set.** `searchConfluence` with the scope CQL (the tripwire's
   CQL), `limit` 100, and the cursor of `_links.next` for the next page. Each
   hit gives the page's `id` and `lastModified`, an ISO stamp to the second.
   Only a sweep that a tripwire hit started keeps the time filter
   (`lastmodified >= now("-<N>m")`). The query has no time filter on a first
   run (no watermark), on a scheduled sweep (`sweep_every_hours`), with
   `--force-sweep`, and when the root page title is needed for the
   `{feature}` part of a path. Then every page's stamp arrives
   (the page count divided by 100, rounded up, calls for `n` pages). The cursor in `_links.next` is
   percent-encoded; the script decodes it before it passes it back, because
   the server refuses the encoded form.

The script then classifies each page of the structure. A page whose id is in
the changed set takes the stamp of the hit and is STALE when that stamp
differs from the stored one (the two are compared at the coarser precision:
the search's seconds against a stored millisecond stamp). A page that is not
in the changed set is unchanged, with one exception: an item that has no
exact stamp recorded (a root mirrored by an older release, a file adopted
without a date) is read once, and the content hash decides whether the file is
rewritten. Titles come from the structure and from the body, never from the
search hit (the hit's `title` is HTML-escaped).

### The root page: an ordinary search hit

The structure listing holds the pages under the root, not the root itself.
The changed-set query, `id = <root> OR ancestor = <root>`, returns the root
as one more hit, with an ISO `lastModified` to the second, like every other
page. So the root is classified like any page: its stamp is compared with the
stored one and its body is fetched when it changed, or on the first sweep.
With `include_root` off the query is `ancestor = <root>`. The content hash
still decides every write: same hash, no write (UNCHANGED-STAMP).

An older release decided the root by content hash alone, because the old
catalog gave the root only a friendly stamp. `root_fetched_at` can stay in
an older `state.json` and loads unchanged, but docsync does not use it. An
adopted capture of the root that was never converted keeps the adopted date
rule, because fetching it rewrites it as a mirror.

A stored `remote_modified` is an exact stamp only: the search hit's
`lastModified` (to the second) or the body read's `metadata.version.createdAt`
(to the millisecond), or empty. No friendly string is ever stored. The body
read also gives the version number (`metadata.version.number`).

### Response envelopes

Every success of the current catalog is wrapped: `{"data": ...}` (a page
read, a search, an `executeRead` listing, a Jira search or issue). Every
failure is `{"error": true, "message": "...", "statusCode": N}`, sometimes
with `field` and `repairHint`; two cases are plain text, not JSON (an
unknown site, `No cloud ID found for hostname: ...`, and a tool-schema check
such as a `limit` above 100). The parsers read the `data` wrapper first.

They also read two older forms: the flat object of the old catalog (a page
with `id`, `title`, `version` and `body`; CQL with
`results` and an ISO `lastModified`; descendants with `results`), and
`{"content": {"totalCount": N, "nodes": [...]}}` with a friendly
`lastModified` and no `version` (seen after a new sign-in).
Jira also answered with node sets (`{"issues": {"nodes": [...]}}`). The legacy
branches go in the release after the first live month shows none of them.
`scripts/tests/fixtures/` holds one fixture per shape. The tripwire reads
only the count (`totalSize`, `totalCount` or the number of nodes), never a
stamp.

A friendly string ("yesterday at 1:37 PM", "Aug 27, 2026") is never stored
and never compared as a stamp. Adopted captures carry a date in their
frontmatter instead of an exact stamp: that date counts as a change when its
day is not more than a day before the binding's last sweep, and the content
hash then decides the write.

A sweep moves `last_sweep` only when its stamp comparison was complete. For
Confluence that is a sweep whose changed-set search had no time filter (see
above); a sweep that a tripwire hit started reads the whole tree but asks a
windowed search, so it does not move `last_sweep`. For Jira it is the
whole-JQL listing. A Jira listing filtered by `updated` does not, so a busy
filter still gets its whole-JQL listing, and GONE detection, every
`sweep_every_hours`.

The diff is code: a listed id not in state is NEW; a page in the changed set
whose stamp differs is STALE; a changed parent is MOVED (the file moves only
with `apply_moves`); an id in state that a COMPLETE structure listing no
longer holds is GONE. A partial or failed listing never produces GONE, and
its binding keeps its watermark.

The bodies stage first checks every indexed file locally. A hand-edited
mirror is LOCAL-EDITED and not fetched. A mirror from an older renderer, or
written with the other `names` mode, becomes STALE once. Then every STALE
item is fetched, sorted by id, and after them the TRUNCATED and UNREACHABLE
retries, at most 10 per run, all up to `max_bodies_per_run`; the rest are
DEFERRED. An EMPTY item is fetched again only when its stamp moves. In check
mode nothing is fetched: STALE items are reported, each with its reason.

## Matching captures

Each planned call has a match key: the short tool name plus its key
parameters, whitespace collapsed. A key parameter may be a dotted path into a
nested object; a missing level gives the empty string.

| Tool | Key parameters |
|---|---|
| `getConfluenceContent` | `content_id` |
| `searchConfluence` | `cql`, `cursor` |
| `executeRead` | `name`, `inputs.contentId`, `inputs.cursor` |
| `getJiraIssue` | `issueIdOrKey` |
| `searchJiraIssuesUsingJql` | `jql`, `searchResultMode`, `nextPageToken` |
| `createConfluenceContent` | `title`, `parent.parentContentId` (guard only) |
| `updateConfluenceContent` | `contentId` (guard only) |

 `active-run.json` lists the keys of the calls in flight as
`expect`. The capture hook stages a response only when its key is expected,
so other Atlassian calls during a run pass through untouched. An
`executeRead` with another operation name is not expected: for a person it
passes through. For a docsync agent the write guard blocks it before the
call is sent, and it also blocks a planned operation with a top-level key
other than `name`, `cloudId`, `inputs`, `responseFields` and `view`; if one
still runs, it gets the withheld receipt.

On `next`, every call in flight takes the newest capture with its key that
was made with exactly the planned params: a depth, a limit or a content
format the relaying model changed or dropped does not count, so a shallower
listing can never mark live pages GONE. A capture counts only with the
`tool_use_id` Claude Code gave the call, once per id: a file typed into
staging by hand is ignored (and a hook blocks Write and Edit in `.docsync/`).
A call with no capture is asked for once more; a second miss marks it failed.
A failed body makes its item UNREACHABLE. A failed first listing or tripwire
fails the binding (ERROR, watermark kept); a failed later page of a listing
makes the listing partial. An error capture with status 429 or 5xx is retried
once; 404 on a body is GONE. A 401 or 403 is never GONE: on a body it is
UNREACHABLE, on a listing or a tripwire the binding fails, and both carry
the hint "re-authenticate the Atlassian MCP in /mcp" (a 403 such as "The app
is not installed on this instance" means the session lost access to the
site). A response that is not complete JSON is TRUNCATED for a body, an
ERROR for a listing. A file that cannot be written is WRITE-FAILED: the run
goes on and the next run tries again.

A failed call reaches the capture hook as PostToolUseFailure, not
PostToolUse, so the hook is registered on both. It records the
error's `statusCode`, or, when the error has none, the status its text names
("401 Unauthorized", "403 Forbidden", "The app is not installed on this
instance" is a 403). A short plain-text answer that names a status is
recorded as an error too.

The `note` field rides on the first step and on a retry only.

If calls were issued and not a single capture of this run exists, the first
`next` hands back the same calls with the note "no response arrived for the
last calls" (the model ran `next` before making them). When the second round
also leaves no capture, `next` aborts the run and returns `capture hook
inactive`: the plugin's hooks are not running, or the calls were never made.

## Finishing

When every binding is done, `next`:

1. sets `watermark`, `last_check` and, after a sweep, `last_sweep` to the
   run's start time for every binding that finished without an error;
2. writes `.docsync/last-report.md`: a header whose third line ends with
   `N item lines`, one line per changed or problem item, then a totals line
   (FRESH, UNCHANGED-STAMP and kept EMPTY items are only counted). The done
   line carries the same count as `items`, and a 401 or 403 adds
   "A call answered 401 or 403: re-authenticate the Atlassian MCP in /mcp."
   to its `summary`;
3. deletes the run's staging files and removes backups older than
   `backups_days`;
4. removes `active-run.json` and prints `status: done`.

`state.json` is saved after every step, so a run that dies keeps what it
rendered; its watermarks stay where they were, and the next run covers the
same window again.

## Publish

Publishing is not available in this release: the current Atlassian write
tools (`createConfluenceContent`, `updateConfluenceContent`) are not
supported yet, and the live shapes of their answers are not recorded. Jira is
never written. `publish-check <file>` stops at once, plans no call, and
prints one line:

```text
publishing is not available in this release: the current Atlassian write tools are not supported yet; Jira is never written
```

The docsync-publisher agent (Haiku, like the runner) runs that one command
and returns `Not published:` and the line. It holds no Atlassian tool.
Authored files keep their frontmatter (see `references/format.md`); a later release
publishes them again.

A PreToolUse hook blocks every write that a docsync agent makes: no write
is planned in this release, so no write is ever allowed to a docsync agent
(the guard's `PLANNED_WRITES` switch is off). The guard matches the four
write names:
`createConfluenceContent`, `updateConfluenceContent`, `executeWrite` and
`executeDestructive`. A person's own write to another page passes through.

## Errors and fixes

| Line | What to do |
|---|---|
| `Atlassian MCP offers the old tool names: docsync needs the current ones; ...` | The server offers `getConfluencePage` and the other old names only. Update the Atlassian plugin to the current catalog. docsync never calls an old tool. Different from `Atlassian MCP not connected: run /mcp`, which means no Atlassian tool at all. |
| `Unknown operation "getConfluenceContentDescendants"` | The `executeRead` operation is not known to the server. The run reports the error on the binding and reads no structure: the catalog renamed the operation and docsync needs a new release. The runner does not look for another operation. |
| `No cloud ID found for hostname: ...` (plain text) | The site is unknown to the session. Check `site` in the config, or set `cloud_id` to the site UUID (`getAccessibleAtlassianResources` lists it). |
| `INVALID_REQUEST_PARAMETER ... Expected type is Cursor.`, or a `400` on a search cursor | The page cursor was not valid. The listing is partial (no GONE) and the next run starts it again. |
| `publishing is not available in this release: ...` | `/docsync publish` in this release. Nothing was written. A later release publishes again. |
| `capture hook inactive` | Two rounds of calls and no response reached staging: the hooks are not running (check /hooks, and that Python 3.8 or later runs: a Microsoft Store `python3` alias is skipped by the launchers), or the calls were not made. The run was aborted; do not start again until fixed. Never paste page content to the script. |
| `403 ... The app is not installed on this instance`, or any 401 or 403 | The MCP session has no access to the site. Re-authenticate the Atlassian MCP in /mcp; nothing in docsync can fix it. Items stay as they were (UNREACHABLE, never GONE) and the next run retries. |
| `run ... is active` | A run younger than 30 minutes exists. Wait, or run `abort` if it died, then start again. |
| a call `made with other params than planned, twice` | The relaying model changed a param. Make each call with the params exactly as given. |
| `TRUNCATED` | The body was cut, or an over-cap response's saved file could not be read. The file is untouched and the next pull retries; if it stays, raise `MAX_MCP_OUTPUT_TOKENS`. |
| `WRITE-FAILED` | A mirror could not be written (open in another program, read-only, a path too long). Close it or fix the path; the next run retries. |
| `{"docsync":"withheld",...}` | A docsync agent called a tool no run expects; the response was not shown. Run `next`, or `abort`. |
