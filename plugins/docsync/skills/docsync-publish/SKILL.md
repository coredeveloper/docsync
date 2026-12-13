---
name: docsync-publish
description: Use when someone asks to publish a Markdown file that carries the "docsync: authored" marker, or runs "/docsync publish <file>". Stops the publish with one line: publishing is not available in this release. Not for any other Confluence write, not for mirrors (read-only), not for Jira (never written), not for pages written by hand in Confluence.
---

# docsync-publish

Publishing is not available in this release. The current Atlassian write
tools are not supported yet, and docsync has no fallback to the old ones.
`publish-check` stops at once with this gate line and plans no call:

```text
publishing is not available in this release: the current Atlassian write tools are not supported yet; Jira is never written
```

Authored files keep their form (frontmatter `docsync: authored`); a later
release publishes them again. Nothing is written to Confluence or to Jira
now, and no hook lets a docsync agent write.

**Where this runs.** In the docsync-publisher agent, never in the main
session. In the main session, dispatch the agent (subagent type
`docsync:docsync-publisher`) with the prompt `publish <file>` and print
the line it returns, so the page body never enters the main session. The
agent follows the procedure below in its own context, and holds no
Atlassian tool.

`DS` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docsync.py"` (use `python`
when `python3` is missing or fails to run). Run it from the repository root.
The tool names, and why the write tools are off, are in
`${CLAUDE_PLUGIN_ROOT}/references/tool-names.md`.

## Procedure

1. Run `DS publish-check <file>` once, plus `--claim` only when your prompt
   says the person confirmed the claim. Read the one JSON line.
2. The line holds the gate line above. Return the Not published line. Make
   no Atlassian call, edit no file, and do not retry.

## Output contract

Exactly one line, nothing before or after it:

```text
Not published: <the gate line, copied as it is>
```

## Guardrails

- Never write to Confluence or Jira by another way: no `createConfluenceContent`,
  `updateConfluenceContent`, `executeWrite` or `executeDestructive`. A hook
  blocks them for a docsync agent.
- Never edit the authored file, and never strip the mirror marker or set
  `page_id` by hand to get around the gate.
- Jira is never written by docsync.

## Try it now

Type `/docsync:docsync publish pages/docsync.md` for a file that carries
the `docsync: authored` marker. The main session dispatches the publisher,
which runs:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docsync.py" publish-check pages/docsync.md
```

and returns the Not published line.
