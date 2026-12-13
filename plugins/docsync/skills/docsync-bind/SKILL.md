---
name: docsync-bind
description: Turns a sentence or a Confluence or Jira link into a docsync binding or a config change, by running docsync.py bind add or config set, showing the diff first and applying it only after the person says yes. Use when someone says "mirror this Confluence page and its children", "sync the PROJ project's open bugs", "put Jira issues under tickets/" or "add this page tree to the docs folder". Not for running a sync (use docsync), publishing a page (use docsync-publish), or editing .docsync/config.json by hand.
---

# docsync-bind

A binding names one source and where its mirrors go: a Confluence root page
and its subtree, or a Jira JQL filter. Config keys shape the layout, the
cadence and how people are named. You turn the request into CLI calls. The
CLI validates every change and prints a unified diff of
`.docsync/config.json`. Every key is in
`${CLAUDE_PLUGIN_ROOT}/references/config.md`.

`DS` means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docsync.py"` (use `python`
when `python3` is missing or fails to run). Run it from the repository root.

## Procedure

1. **Make sure the project exists.** If there is no `.docsync/config.json`
   up the tree, run `DS init --site <host>`, taking the host from the link
   (for example `your-site.atlassian.net`). Without a link, ask for the site.
   This writes only the empty project; no binding yet.
2. **Map the request to commands.**
   - A Confluence page link or id becomes
     `DS bind add --name <name> --confluence "<link or id>" --area <area>`.
     Add `--feature-from depth1` when each child page under the root should
     get its own folder, and `--no-include-root` when the root page itself
     should not be mirrored.
   - A Jira project, filter or JQL becomes
     `DS bind add --name <name> --jira "<jql>" --area <area>`. Add
     `--feature-from epic` or `--feature-from component` to group issues.
   - A layout or behaviour sentence becomes `DS config set <dotted.key> <value>`,
     for example "put Jira issues under tickets/" is
     `DS config set layout.jira "tickets/{key}.md"`, and "keep real names" is
     `DS config set names keep`.
   - A change to an existing binding becomes
     `DS config set bindings.<name>.<field> <value>`.
   The name is lowercase `a-z`, `0-9`, `-` and `_`, short and descriptive
   (`team-wiki`, `ex-bugs`). The area defaults to the name.
3. **Show the diff, then stop and ask.** Run each command with `--dry-run`.
   Show the person the diff it prints, with one plain sentence on what it
   changes, and ask: "Apply this change?" End your turn there. Nothing is
   applied without the person's yes.
4. **Apply, on a yes only.** When the person says yes, run the same commands
   without `--dry-run` and show the final diff. On a no, or on a change of
   mind, apply nothing and say so.
5. **Suggest the next step:** `/docsync:docsync check --binding <name>`
   (it lists what a pull would fetch, without writing any file).

## Output contract

First turn:

```text
Change: <one sentence>
<unified diff of .docsync/config.json, from --dry-run>
Apply this change? (yes / no)
```

After the yes:

```text
Applied.
<unified diff of .docsync/config.json>
Next: /docsync:docsync check --binding <name>
```

## Guardrails

- Never edit `.docsync/config.json` with Write or Edit; a hook blocks it,
  and the CLI validates and refuses a change that would not load.
- Never invent a page id, a site or a JQL. Take them from the request; ask
  when they are missing.
- A plain-language instruction is never applied silently: dry run first,
  diff shown, the person's yes, then apply.
- Keep `names` at `roles` unless the person asks for real names. Emails are
  removed in every mode anyway.
- One project syncs one site. A link to another site is refused; say so.
- Do not run a sync from this skill. Suggest it.

## Common pitfalls

- A tiny link (`/wiki/x/...`) carries no page id. Ask for the full URL.
- A JQL with `ORDER BY` is fine; docsync strips it before wrapping the
  filter.
- `{key}` keeps its case in paths (`PROJ-101.md`); every other token is
  lowercased and made safe.
- Paths are stable once written. Changing a layout template moves nothing
  that was already mirrored; it applies to new items and to items a check
  placed but no pull has written yet. One exception: when the new layout has
  another fixed folder, the items are mirrored again under the new folder in
  the same run, and the old files stay for a person to remove (see
  `references/config.md`).
- A CLAUDE.md block (`docsync` fence) can shape the layout and the existing
  bindings' folders, but it cannot add a binding, change the site, or turn
  on `session_start: auto`, raw tool output or `publish_status: current`.
  Those live in `.docsync/config.json`. `DS config show --sources` shows
  where each value comes from.

## Try it now

Ask: "Mirror https://your-site.atlassian.net/wiki/spaces/DOCS/pages/20001/Example+Hub
and its children under docs/ex, one folder per child page."

That runs, then waits for your yes:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docsync.py" bind add --name ex-hub \
  --confluence "https://your-site.atlassian.net/wiki/spaces/DOCS/pages/20001/Example+Hub" \
  --area ex --feature-from depth1 --dry-run
```
