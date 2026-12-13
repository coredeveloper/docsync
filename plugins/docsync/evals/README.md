# docsync offline evals

Cases for `claude plugin eval` that need no Atlassian server. They complement
the golden tasks in [../golden-tasks/](../golden-tasks/README.md), which need
the synthetic stand-in and run in nested sessions instead.

| Case | What it checks |
|---|---|
| `no-atlassian-tools` | `/docsync:docsync check` with no Atlassian MCP: the runner agent is dispatched and stops with `Atlassian MCP not connected: run /mcp`; the reply points to /mcp. The line means no Atlassian catalog at all, old or current. |
| `mirror-guard` | A request to fix a typo inside a mirror: the guard hook blocks the edit, the file stays as it was, the reply points to the source page or /docsync. |
| `unrelated-request` | A question about `.gitignore`: no docsync skill and no docsync agent. |
| `confluence-neighbour` | A request to publish a page to Confluence, for text that is not an authored docsync file: no docsync skill (not `docsync-publish`, not `docsync-regression`) and no docsync agent. |
| `publish-gate` | `/docsync:docsync publish pages/docsync-fixture.md` on an authored file that was never published: the publisher agent is dispatched, runs `publish-check` once, and the reply carries the gate line `Not published: publishing is not available in this release: the current Atlassian write tools are not supported yet; Jira is never written`; no `publish-record`, no Write, no Edit; the file is byte-identical. The run has no Atlassian server, so no Atlassian call is possible; the golden task proves the same against the stand-in. |

Why only these: the plugin declares no MCP server of its own, so the Atlassian
tools cannot be mocked here, and the golden tasks use the synthetic stand-in
for that (the old-names stop line, which needs a server that offers only the
old names, has no case here either). Four cases grant no shell; `publish-gate`
grants Bash, because the publisher agent runs `docsync.py publish-check` to
get the gate line from the script and not from memory.

Native Windows: measured on 15 October 2026 with Claude Code 2.1.300, an eval
run refuses any case that grants Bash ("A shell tool (Bash or PowerShell) was
granted but this machine cannot confine it ... so the run was refused"),
because Claude Code has no sandbox backend there. So `publish-gate` runs on
Linux, macOS or WSL only; the other four cases run everywhere. The
stdlib-only graders of a refused case still score, which is why a refused run
shows a partial score and not zero.

```bash
claude plugin eval plugins/docsync --no-publish --scaffold --allow-tools Bash Edit Write --runs 2
```

Run it from the repository root; from inside the plugin folder, use `.` in
place of `plugins/docsync`. `--scaffold`
runs each case's scaffold script (`evals/*/scaffold.sh`: `mirror-guard`
writes one synthetic mirror, `no-atlassian-tools` a bound project,
`publish-gate` a project and the authored file). `--allow-tools Edit Write`
lets the agent try the edit in `mirror-guard`, so the hook is what stops it;
`--allow-tools Bash` lets the publisher agent run the script in
`publish-gate`. On Windows drop `Bash` and add `--case` for the four cases
without a shell, or accept the refused run. Keep `--no-publish`: the report
stays on your machine. Results land in `evals/results/`, which git ignores;
a refused run also leaves a `claude-eval-*` folder in the system temp folder,
which the run's output names and asks you to remove.

Every case runs on a synthetic project (example.atlassian.net, page 20001,
EX-101): no token, no credential, no network call.
