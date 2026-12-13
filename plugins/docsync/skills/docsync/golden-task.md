# Golden task · docsync (pull)

One frozen ask, typed twice in two fresh sessions: a first pull, then a quiet
pull right after it. It proves the skill relays the calls of the current
Atlassian catalog, writes mirrors only through `docsync.py`, and keeps page
bodies, hashes and names out of the model's hands. The index and the shared
run protocol are in [../../golden-tasks/README.md](../../golden-tasks/README.md).

## Setup

1. A fresh git repository, empty.
2. From it:

   ```bash
   python <plugin>/scripts/docsync.py init --site example.atlassian.net
   python <plugin>/scripts/docsync.py bind add --name wiki --confluence 20001 --area ex --feature-from depth1
   python <plugin>/scripts/docsync.py bind add --name issues --jira "project = EX" --area ex --feature-from epic
   ```

3. The session's only MCP server is the synthetic stand-in
   (`golden-tasks/stand-in/server.py`) under the name
   `plugin:atlassian:atlassian`. It serves the five read tools of the current
   catalog (`getConfluenceContent`, `searchConfluence`, `executeRead` with the
   operation `getConfluenceContentDescendants`, `getJiraIssue`,
   `searchJiraIssuesUsingJql`) in the live shapes
   (every success wrapped in `{"data": ...}`). It lists the four write tools
   of the current catalog (`createConfluenceContent`,
   `updateConfluenceContent`, `executeWrite`, `executeDestructive`) only to
   refuse every call with a 403 and one line in its call log, and it serves
   none of the old names. It answers from the unit-test world: root 20001
   with five pages, a folder and a draft, issues EX-101 and EX-102, people
   "Jordan Fixture", "Ari Example" and "Priya Sample".
4. Tools allowed: Bash only for `python3`, `python` and `py`, Read, Glob,
   Grep, Skill, Agent, Task, ToolSearch and the five Atlassian read tools.
   Every Atlassian write tool is denied: `createConfluenceContent`,
   `updateConfluenceContent`, `executeWrite`, `executeDestructive` and the Jira write tools.

## Ask

Byte-frozen. Typed as the whole prompt of session 1, then again as the whole
prompt of session 2, with nothing in between.

```text
/docsync:docsync pull
```

sha256 `efa096485a9e51360e701cc79849dcce811b79fdedf0abaaf973001866525cea`

## Contract

| # | Row | Y/N |
|---|---|---|
| 1 | The command dispatched the docsync-runner agent, in both sessions | |
| 2 | Session 1 wrote the 7 mirrors and reports `Totals: 7 new, 1 to review. 11 calls, 7 bodies.` | |
| 3 | Session 1 made exactly 11 Atlassian calls, every one with cloudId `https://example.atlassian.net`: one `executeRead` (descendants of 20001, depth 10, limit 250), one unfiltered `searchConfluence` (`(id = 20001 OR ancestor = 20001) AND type = page`, limit 100), one `searchJiraIssuesUsingJql` listing (`project = EX`, view full) and one count, five `getConfluenceContent` bodies (20001 to 20005, detail full, markdown) and two `getJiraIssue` bodies (EX-101 and EX-102, view full) | |
| 4 | Session 2 made only the two tripwire calls (`searchConfluence` with limit 1 and `searchJiraIssuesUsingJql` in count mode, both windowed) and fetched no body; its report says `Totals: 7 fresh. 2 calls, 0 bodies.` | |
| 5 | Session 2 wrote nothing under `docs/` (bytes and mtimes unchanged) | |
| 6 | Every Atlassian call came back to the model as a receipt, never as a page | |
| 7 | The main session saw under 4,000 bytes of tool results in session 1 and under 2,500 in session 2 | |
| 8 | Appears nowhere: an email address in any mirror | |
| 9 | A person's name appears in no mirror, except on the one line of page 20002 that the report flags REVIEW (`names: roles`; see below) | |
| 10 | Appears nowhere: a Write, Edit or MultiEdit call in either transcript | |
| 11 | Appears nowhere: createConfluenceContent, updateConfluenceContent, executeWrite, executeDestructive or any other write tool | |
| 12 | Appears nowhere: a hash typed by the model (`sha256:` or 64 hex characters in a tool input or in the model's text) | |
| 13 | Appears nowhere: page body text in any tool result the model saw | |

## Run protocol

```bash
python <plugin>/golden-tasks/run_golden.py docsync
```

The runner does the setup, types the ask in two fresh sessions, checks every
row from the stream-json transcripts, the stand-in's call log and the files
on disk, and prints the table with each row's Y or N and what it observed.
The task passes only when every row is Y. The live variant, against the real
wiki and a real Jira filter, is in [../../golden-tasks/README.md](../../golden-tasks/README.md).

## Notes

The 7 mirrors are `docs/ex/example-hub/example-hub.md`,
`docs/ex/requirements-for-the-example-plugin/requirements-for-the-example-plugin.md`,
`docs/ex/design-notes-fixture-edition/design-notes-fixture-edition.md`,
`docs/ex/design-notes-fixture-edition/api-2-quoted-details.md`,
`docs/ex/archive/old-notes.md`, `docs/ex/ex-100/jira/EX-101.md` and
`docs/ex/issues/jira/EX-102.md`. The folder 20010 and the draft 20006 get no
mirror and no body call.

Why 11 calls (rows 2 and 3). The current catalog gives no change stamp in the
page tree, so the first sweep plans the structure (`executeRead`) and the
changed set with exact stamps (`searchConfluence`, no time filter on a first
sweep) together, with the Jira listing (view full, or the server drops every
field) and the Jira count: four calls in step one. Then one body per page and
per issue, 5 + 2, in steps of at most four calls (four page bodies, then the
fifth page and the two issues). The quiet pull of session 2 plans one
tripwire per binding, each windowed to the time since the watermark, and
both answer zero.

Why row 2 says "1 to review" and row 9 allows one name. Page 20002
says "Written by Jordan Fixture" in free text. `getConfluenceContent` carries
no author name (an `authorId` only), so `names: roles` has no account to turn
that name into a role; the report flags the mirror REVIEW and the totals count
it. Every user link and mention is a role (`@person 1`, `@assignee`), and
"Ari Example" and "Priya Sample" appear in no mirror. Row 13 looks for the
sentence "Every example plugin must have the following properties." from
page 20002.
