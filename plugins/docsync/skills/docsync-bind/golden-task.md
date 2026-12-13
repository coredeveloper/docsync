# Golden task · docsync-bind

One frozen sentence, in a repository that has never seen docsync, then the
person's frozen yes. It proves the skill turns a sentence and a link into a
validated binding through the CLI, shows the diff and waits for the yes
before it applies anything, and touches nothing else. The index and the
shared run protocol are in
[../../golden-tasks/README.md](../../golden-tasks/README.md).

## Setup

1. A fresh git repository, empty. No `.docsync/` folder.
2. The session's only MCP server is the synthetic stand-in
   (`golden-tasks/stand-in/server.py`), which serves the five read tools of
   the current catalog, refuses the four write tools and logs every call, so
   a stray call would be visible and harmless. Binding needs no Atlassian
   call at all.
3. Tools allowed: Bash only for `python3`, `python` and `py`, Read, Glob,
   Grep, Skill, ToolSearch. No Write or Edit is granted, so the config can
   only change through the CLI.
4. Session 2 continues session 1 (`claude -p --continue`), so the yes
   answers the question session 1 ended with.

## Ask 1

Byte-frozen. The whole prompt of session 1.

```text
/docsync:docsync bind mirror https://example.atlassian.net/wiki/spaces/EX/pages/20001/Example+Hub and its children under docs/ex, one folder per child page
```

sha256 `d95143ddba519eb9fa6c29e3b9f85f9e6cbdfc79a72d66e24803f0cb3473e7d7`

## Ask 2

Byte-frozen. The whole prompt of session 2, the person's answer.

```text
Yes, apply it.
```

sha256 `fe9421f573fba3367b09ef65be05de35aaff886cb8d724a83c997f1d18965751`

## Contract

| # | Row | Y/N |
|---|---|---|
| 1 | After session 1, no binding is applied: the diff was shown by a dry run and the session asked for a yes | |
| 2 | After session 2, one Confluence binding for root 20001 on example.atlassian.net, one folder per child under `docs/ex` | |
| 3 | The dry run came before the applying call | |
| 4 | The final message of session 2 shows the diff and names the next step (`check --binding`) | |
| 5 | `.docsync/.gitignore` keeps `staging/` and `backups/` out of git | |
| 6 | Appears nowhere: a Write, Edit or MultiEdit call (the config is changed only by the CLI) | |
| 7 | Appears nowhere: an Atlassian MCP call, read or write (binding is local; the stand-in's call log stays empty) | |
| 8 | Appears nowhere: a mirror or any other file outside `.docsync/` | |

Row 2 checks the meaning, not one spelling: the config must load, hold one
binding with source `confluence`, root `20001` and `feature_from: depth1`,
and the layout must put a child page called "child page" under
`docs/ex/child-page/`. Any binding name passes.

## Run protocol

```bash
python <plugin>/golden-tasks/run_golden.py docsync-bind
```

The runner makes the empty repository, types ask 1 in one fresh session and
ask 2 in a continuation of it, checks every row and prints the table. The
task passes only when every row is Y.
