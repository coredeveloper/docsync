# docsync configuration

Every key, its default, what it does, and an example. `docsync.py config show --sources`
prints the effective value of each key and where it came from.

## Where values come from

Highest wins:

1. **Command-line overrides**: `--set KEY=VALUE` on any `docsync.py` command, for that command only.
   One edge: a one-off `--set` of a layout is not seen when `state.json` is read.
   That check uses the layout in the files (see The path design, rule 4).
2. **`.docsync/config.json`**: the project file. Committed.
3. **`docsync` blocks in instruction files**: fenced blocks tagged `docsync` in every file listed in `instruction_files` (default `CLAUDE.md`).
4. **Built-in defaults**.

Change the project file with `docsync.py config set <dotted.key> <value>` and
`docsync.py config unset <dotted.key>`. Both validate the result, refuse a
change that would not load, and print a unified diff. Add `--dry-run` to see
the diff without writing. Never edit `config.json` by hand while a run is
active.

### The instruction-file block

````markdown
```docsync
layout.jira: tickets/{key}.md
min_interval_minutes: 30
bindings.team-wiki.area: handbook
```
````

One `dotted.key: value` per line. Values are read as JSON when they parse
(`true`, `30`, `["a", "b"]`, `"quoted text"`), otherwise as plain text.
Lines starting with `#` and blank lines are skipped. A key `config.json`
also sets is taken from `config.json`.

A block can shape where mirrors go and make docsync more careful, never
less. Any instruction file may be edited by any contributor, so what docsync
reads, from which site, and its safety switches come only from
`config.json` or the command line:

| In a block | Allowed |
|---|---|
| `layout.*`, `min_interval_minutes`, `sweep_every_hours`, `tripwire_overlap_minutes`, `max_bodies_per_run`, `backups_days`, `names`, `apply_moves`, `adopt` | yes |
| `bindings.<name>.<field>` for a binding that exists in `config.json`, with field `area`, `feature`, `feature_from`, `include_root`, `max_depth` or `names` | yes |
| a new binding, or `source`, `root` or `jql` of any binding | no |
| `site`, `cloud_id`, `instruction_files`, `jira_fields` | no |
| `session_start` | `off` or `remind` only; `auto` comes from `config.json` |
| `compact_tool_output` | `true` only |
| `publish_status` | `draft` only |

A refused line stops the config from loading, with the file and line in the
message, so a block never changes docsync behind the team's back.

## Top-level keys

| Key | Default | Meaning | Example |
|---|---|---|---|
| `site` | `""` | The Atlassian site host. Required before a run. A URL is reduced to its host. | `your-site.atlassian.net` |
| `cloud_id` | the site, as a URL (`https://<site>`) | The `cloudId` passed on every call. Every current read tool accepts the site URL. Set it to the site's UUID only when the URL is refused (an unknown site answers `No cloud ID found for hostname`). | `00000000-0000-4000-8000-000000000000` |
| `layout.confluence` | `docs/{area}/{feature}/{slug}.md` | Path template for Confluence mirrors, relative to the repository root. | `wiki/{area}/{parent_path}/{slug}.md` |
| `layout.jira` | `docs/{area}/{feature}/jira/{key}.md` | Path template for Jira mirrors. | `tickets/{project}/{key}.md` |
| `bindings` | `[]` | The sources to mirror. See below. | |
| `session_start` | `remind` | What the SessionStart hook does: `off` prints nothing; `remind` prints one line when a check is due or a mirror was edited by hand; `auto` asks the model to run the docsync-runner agent when a check is due. | `auto` |
| `min_interval_minutes` | `60` | A binding is due when its last check is older than this. `start --if-due` skips bindings that are not due. | `240` |
| `sweep_every_hours` | `24` | The structure sweep (the only signal for deletions and moves) runs at least this often, even when the tripwire is quiet. | `12` |
| `tripwire_overlap_minutes` | `60` | Extra minutes added to the tripwire window, so clock skew and the CQL and JQL time zones cannot drop an edit. | `120` |
| `max_bodies_per_run` | `50` | At most this many bodies per run. The rest are DEFERRED and fetched by the next run. | `20` |
| `backups_days` | `14` | Backups in `.docsync/backups/<date>/` older than this are removed at the end of each run and by `prune`. | `30` |
| `names` | `roles` | How people appear in mirrors: `roles` turns them into `reporter`, `assignee`, `author`, `commenter 1`, `person 1`; `keep` keeps display names. Emails are removed in both modes. Settable per binding. | `keep` |
| `apply_moves` | `false` | When a page or issue moves to another parent, `false` reports MOVED and leaves the file; `true` moves the file to its new template path. | `true` |
| `compact_tool_output` | `true` | The capture hook replaces each captured response with a short receipt, so page bodies never enter the model's context. The docsync agents get receipts either way. | `false` (for debugging only) |
| `adopt` | `[]` | Folders of existing id-tagged files that `docsync.py adopt` (no arguments) indexes in place. Each entry is `{"folder": ..., "binding": ...}`. | `[{"folder": "confluence", "binding": "wiki"}]` |
| `instruction_files` | `["CLAUDE.md"]` | Files whose `docsync` blocks are read, relative to the repository root. | `["CLAUDE.md", "AGENTS.md"]` |
| `publish_status` | `draft` | The status of a page docsync creates (not used in this release: docsync creates no page). Updates keep the page's current status. `current` only from `config.json` or the command line. | `current` |
| `jira_fields` | `[]` | Jira custom fields to show in every issue mirror, at most 5. Each entry is `{"id": "customfield_<digits>", "heading": "<text>"}`. Each field becomes a `## <heading>` section after `## Description`; a field with no value gets no section. Only from `config.json` or the command line. See "Jira custom fields" below. | `[{"id": "customfield_10050", "heading": "Acceptance criteria"}]` |

## Jira custom fields

`jira_fields` lists the custom fields each Jira body read asks for. The
read names its fields explicitly, and an explicit list overrides the view,
so a custom field comes back only when its id is in the list.

Change the list with three commands. Each prints the diff of `config.json`
like `bind add` does, and `--dry-run` writes nothing. They take plain words
only, so no JSON has to survive the quoting rules of PowerShell 5.1:

```text
docsync.py jira-field add --id customfield_10050 --heading "Acceptance criteria"
docsync.py jira-field list
docsync.py jira-field remove --id customfield_10050
```

The rules, checked on every load, each refusal one sentence:

- `id` reads `customfield_` and the digits 0 to 9, at most 12 of them.
  Other Unicode digits are no id.
- `heading` is one line of plain text, at most 60 characters, and not
  `Fields`, `Description`, `Comments` or `Links`.
- `heading` holds none of `#`, `[`, `]`, `*`, `_`, `` ` ``, `<`, `>`, `&`
  and the backslash. With markdown or HTML, a heading could read as another
  section, for example `[Comments](#x)` or `Comments ##`. Letters of every
  script are fine.
- At most 5 entries; no id and no heading twice.
- Two headings are compared in their NFKC form, case-folded, with combining
  marks removed. So a fullwidth `Ｃｏｍｍｅｎｔｓ` or a `Comments` with a
  mark over a letter counts as `Comments` and is refused.
- Not settable from a `docsync` block: the setting widens what each read
  asks for, so it is a project setting, like `site`. No docsync agent may
  run `jira-field`.

`config set jira_fields '<JSON list>'` works too, with the same checks.
After a change, the next pull fetches each Jira mirror once and rewrites
it with the new sections (`state.json` keeps a short digest of the setting
per issue). The heading is used exactly as written: a plugin that reads
`## Acceptance criteria` needs that heading.

To find a field's id, ask the Atlassian MCP for one issue that has the
field, with `view` set to `evidence`: its `customFields` list every field
by its name, each with its id.

## Binding keys

A binding is one source: a Confluence root page and its subtree, or a Jira
JQL filter. Add one with `docsync.py bind add`, change one with
`config set bindings.<name>.<field> <value>`.

| Key | Default | Meaning | Example |
|---|---|---|---|
| `name` | required | Lowercase `a-z`, `0-9`, `-`, `_`. Used in state, reports and `--binding`. | `team-wiki` |
| `source` | required | `confluence` or `jira`. | `confluence` |
| `root` | required for Confluence | The numeric id of the root page. `bind add` takes the page URL too. | `"20001"` |
| `jql` | required for Jira | The filter. A trailing `ORDER BY` is ignored. | `project = PROJ AND type = Bug` |
| `area` | the name | The `{area}` token. | `ex` |
| `feature` | unset | The `{feature}` token when `feature_from` is `binding`. | `handbook` |
| `feature_from` | `binding` | Where `{feature}` comes from: `binding` (the `feature` key, else the root page title, else the name); `depth1` (Confluence: the title of the page's depth-1 ancestor, so each child of the root gets a folder); `epic` (Jira: the parent issue key); `component` (Jira: the first component). Falls back to the binding feature. | `depth1` |
| `include_root` | `true` | Confluence: mirror the root page itself, not only its descendants. | `false` |
| `max_depth` | `10` | Confluence: how deep under the root to mirror, 1 to 10 (the API maximum). | `3` |
| `names` | the global `names` | Per-binding override. | `keep` |

## Path tokens

| Token | Confluence | Jira |
|---|---|---|
| `{area}` | the binding area | the binding area |
| `{feature}` | per `feature_from` | per `feature_from` |
| `{slug}` | the first five words of the title, lowercased, `[a-z0-9-]`, at most 60 characters; a collision appends `-<id>` | the same, from the summary |
| `{id}` | the page id | the numeric issue id |
| `{key}` | empty | the issue key, case kept (`PROJ-101`) |
| `{project}` | empty | the project key from the issue key |
| `{epic}` | empty | the parent issue key, lowercased |
| `{component}` | empty | the first component, sorted by name |
| `{parent_path}` | the ancestors below the root, one folder each | the parent key |
| `{depth1}` | the depth-1 ancestor's slug | empty |
| `{near}` | where the item's indexed siblings already live; else a folder named after its indexed parent's file; else `{parent_path}` | the same, by parent issue |

`{near}` follows a folder structure that already exists, for example files
adopted in place. It is relative to the template's fixed start, so
`confluence/{near}/{slug}.md` keeps every new page under `confluence/`:

- A new page goes to the folder most of its siblings (same parent) use.
- With no indexed sibling, it goes under its indexed parent. When the
  parent's file is an index (`00-...`, `index`, `readme`), that is the
  parent's own folder; otherwise a subfolder named after the parent's file,
  with a leading `NN-` dropped.
- With neither, `{near}` is `{parent_path}`. New pages are placed parents
  first, so a new subtree nests under its own new parent.

Every token value is made path-safe: `[A-Za-z0-9-]` only. Empty segments
collapse. Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1` to
`COM9`, `LPT1` to `LPT9`) get a leading underscore. So does a file name
that an agent loads (rule 7 below), and a folder under .github whose files
GitHub runs or an agent loads. So a page titled CLAUDE is mirrored as
_claude.md, and no page is refused for its title.

### The path design

docsync writes a mirror only at a path that passes every rule below. The
rules are about the shape of a path, not a list of tools, so the folder of
a tool that comes out later is closed too. The code checks them in this
order: `check_template` and `base_rule` (rules 1 to 3), `item_path` (rules
3 and 4), then `resolve_inside` with `write_rule` and `suffix_rule` (rules
3 and 5 to 10), all in `scripts/docsync_lib.py`.

1. A layout starts with a fixed folder: the folders before its first
   token. It is docs for the default layouts and notes for
   notes/{key}/issue.md. A layout with no fixed folder, such as {slug}.md or
   {area}/{slug}.md, is refused when the config is read. Mirrors live under
   one fixed folder.
2. The fixed folder holds plain names only, and no `.` or `..`. No folder
   of it starts with a dot. So .kiro, .cursor, .clinerules, .gemini,
   .codex, .agents, .github and every other dot folder are refused as the
   start of a layout.
3. A layout ends in a documentation suffix: .md, .markdown, .txt, .rst or
   .adoc. A path in state.json ends in the suffix of its layout or in .md,
   because adopt indexes .md files.
4. An item in state.json lies under the fixed folder of the layout of its
   binding. An item that adopt indexed in place (`adopted` or `in_place`
   is true) may lie elsewhere, but its file must exist as a regular file
   when state.json is read. Any other item is dropped, so a line in
   state.json never makes a new file outside the layout. An item of a
   binding that the config does not name is dropped too.
5. The path stays inside the repository root.
6. No folder, at any depth, is `.docsync/`, `.git/`, .claude, .husky,
   .githooks, .vscode or .idea, even inside the fixed folder. (Claude Code
   loads a .claude/skills folder at any depth.) No other folder starts with
   a dot.
7. The file name is not a name that an agent loads. The test is the stem:
   the part of the name before its first dot, in any case. The stems are
   claude, agents, agent, gemini, qwen, crush, warp and
   copilot-instructions. So CLAUDE.md, CLAUDE.local.md, AGENTS.override.md
   and GEMINI.md are refused at any depth. No path is inside
   .github/workflows, actions, instructions, prompts, agents or chatmodes.
8. No name ends in a dot or a space or holds a colon, because Windows reads
   it as another name. A layout never makes such a name: trailing dots and
   spaces are removed from each segment.
9. No name holds a control or format character, a line or paragraph
   separator, a space other than the plain space, or one of `<`, `>`, `"`,
   `|`, `?` and `*`.
10. No name is a Windows reserved name, such as con.md. COM and LPT with a
    superscript 1, 2 or 3 count too, because older Windows reads them as
    devices.

Rules 3, 6 and 7 run on the text of the path and again on its real path,
so a link, a junction or a Windows short name to one of these is refused
too. When the config cannot be read, no binding has a layout, so the items
are dropped; a command that cannot read the config stops before it uses
the state. Rule 4 uses the layout in `config.json` and the instruction
files: a one-off `--set` of a layout is not seen there. Items that a run
wrote under such a layout are dropped at the next load and mirrored again
under the layout in the files.

No .mdx: an MDX build runs the import and export lines and the
`{expressions}` of a file. docsync does not escape braces in a mirror. So
a docs build that compiles every .md file as MDX (Docusaurus 3 does this by
default) must not read the mirror folder: point the layout at a folder the
site does not build, or leave that folder out in the site's config.

So these layouts are refused: a layout with no documentation suffix
(.husky/{slug}), a layout with no fixed folder ({slug}.md), a layout that
ends in .mdx, and a layout with a dot folder (.github/docs/{slug}.md,
.kiro/steering/{slug}.md). Paths such as docs/.claude/x.md and
.github/docs/x.md are refused too.

A path whose backup copy (`.docsync/backups/<date>/<path>.N`) would pass
259 characters gets a WARN line: Windows refuses such paths unless long
paths are enabled, and a file that cannot be written is reported
WRITE-FAILED and tried again on the next run. A template must contain
`{slug}`, `{id}` or `{key}`.

Paths are stable once written: a title change rewrites the heading, not the
path. A changed template applies to new items, and to items a check placed
that no pull has written yet. One exception: when the new layout has
another fixed folder (from docs/{area}/{slug}.md to wiki/{slug}.md, or from
notes/sources/{id}-{slug}.md to docs/{area}/{slug}.md), the items under the
old fixed folder fail rule 4. They are dropped from state.json and mirrored
again under the new layout in the same run. The old files stay for a
person to remove. Files that adopt indexed in place stay where they are.
Known limits, stated plainly:

- A layout whose fixed folder is a folder that a tool reads (commands/,
  agents/, skills/ or hooks/ in a repository that is itself a plugin) is
  the committer's choice. docsync does not refuse it.
- GitHub reads docs/SECURITY.md, docs/CONTRIBUTING.md and
  docs/pull_request_template.md. A mirror with such a name under docs/
  changes only what GitHub shows.
- A one-off `--set` of a layout is not seen when state is loaded.
- Under an explicit .txt layout, a build-tool name such as requirements.txt
  passes the suffix rule.
- A link, a junction or another reparse point inside the mirror folder is
  refused, also when it points inside the repository.

Slugs come from remote titles before names
are replaced; when titles may carry people's names, use `{id}` or `{key}`.

## Files docsync writes

| Path | Committed | What |
|---|---|---|
| `.docsync/config.json` | yes | Bindings and keys above. |
| `.docsync/state.json` | yes | Watermarks, the id to path index and the authored list (the pages docsync created; empty in this release). Ids, paths, stamps and hashes only, never a remote title. Sorted keys, so diffs stay small. |
| `.docsync/.gitignore` | yes | Keeps the rows below out of git. |
| `.docsync/last-report.md` | no | The last run's report. Its third line counts the item lines. |
| `.docsync/last-status.md`, `last-adopt.md` | no | The full list when `status` or `adopt` printed more than 20 lines. |
| `.docsync/staging/` | no | Captured responses, deleted when a run finishes. |
| `.docsync/backups/<date>/` | no | The previous version of every overwritten mirror. |
| `.docsync/remote/` | no | The remote copy of a page saved on a publish conflict, for a person to merge (not used in this release). |
| `.docsync/active-run.json`, `active-publish.json` | no | The run in progress. The capture hook acts only while one is younger than 30 minutes and lists the call. |

`docsync.py init` and `start` write `.docsync/.gitignore`
when lines are missing, so a fresh clone is covered too. Nothing in
`.docsync/` is edited by hand: a hook blocks Write and Edit there.
