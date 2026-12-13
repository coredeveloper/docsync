# ITWillRock DocSync

ITWillRock DocSync is a plugin for Claude Code. It keeps read-only Markdown
copies of Confluence pages and Jira issues in your repository. It reads them
through the Atlassian MCP server that you already use in Claude Code.

## What it does

- It copies a Confluence page tree into Markdown files in your repository.
  These files are the mirrors.
- It copies the Jira issues that a JQL query selects.
- It updates only the mirrors whose source changed.
- It keeps the mirrors read-only. You change a page in Confluence or an issue
  in Jira. Then DocSync updates the mirror.
- It stores no token, no key and no password. All Atlassian calls go through
  your own Atlassian MCP session.
- It writes nothing to Confluence or Jira.

## Why

AI coding agents read local Markdown files quickly and at a low cost. An
agent can search the mirrors like any other file in the repository. A call to
Confluence or Jira is slower, and it puts the full page into the context of
the agent.

DocSync gives the agent a local copy. The source of truth stays in Confluence
and Jira. People continue to write there, and the agent reads the mirrors.

## Requirements

- Claude Code 2.1.311 or later.
- Python 3.8 or later on the `PATH`, as `python3`, `python` or `py`. DocSync
  uses only the Python standard library.
- The Atlassian MCP server, connected and signed in, in Claude Code. You can
  use the Atlassian plugin or a claude.ai Atlassian connector. Type `/mcp` in
  Claude Code to see the connection.
- On Windows: Git for Windows. Claude Code runs the DocSync hooks in Git Bash.
  Without Git Bash, the hooks do not run, and the guards of DocSync are off.

## Install

In a terminal, type:

```bash
claude plugin marketplace add coredeveloper/docsync
claude plugin install docsync@itwillrock
```

Then start Claude Code again. In a session, type:

```text
/docsync:docsync doctor
```

The last line of the output must be `doctor: OK`.

Other ways to install:

- **For a team.** In the root folder of the repository, type the two
  commands above again, and add `--scope project` to each command. The first
  command writes the marketplace into `.claude/settings.json`. The second
  command writes the plugin into the same file. Commit that file. Then Claude
  Code adds the marketplace and the plugin for each person who trusts the
  folder of the repository.
- **For one session.** Clone this repository. Then start Claude Code with
  `claude --plugin-dir <clone>/plugins/docsync`.
- **As a copy in your repository.** Copy the folder `plugins/docsync` to
  `<repo>/.claude/skills/docsync/`, and commit it. Claude Code loads the copy
  after you trust the workspace and start Claude Code again.

Use one way on each computer. When you install two copies, Claude Code loads
only one of them. The doctor tells you which copy loads.

To update, type:

```bash
claude plugin marketplace update itwillrock
claude plugin update docsync@itwillrock
```

## Quick start

Do these steps in a Claude Code session, in the root folder of your
repository.

1. Bind a Confluence page. DocSync mirrors the page and the pages below it.

   ```text
   /docsync:docsync bind mirror https://your-site.atlassian.net/wiki/spaces/DOCS/pages/123456/Team+Handbook and its child pages
   ```

   DocSync creates the folder `.docsync/` and shows the change to the
   configuration. It applies the change only after you say yes.

2. If you also want Jira issues, bind a Jira query.

   ```text
   /docsync:docsync bind sync the open bugs of project PROJ
   ```

3. Check. This step finds the changes. It writes no mirror.

   ```text
   /docsync:docsync check
   ```

4. Pull. This step reads the changed pages and issues and writes the mirrors.
   By default, the mirrors go into the folder `docs/`.

   ```text
   /docsync:docsync pull
   ```

5. Commit `.docsync/config.json`, `.docsync/state.json`, `.docsync/.gitignore`
   and the mirrors. Then your team shares one index of the mirrors.

When a new session starts, DocSync tells you when a check is due.

## Commands

| Command | What it does |
|---|---|
| `/docsync:docsync pull` | Updates the mirrors of each binding. The command without a subcommand does the same. |
| `/docsync:docsync check` | Finds what changed. It writes no mirror. |
| `/docsync:docsync pull --binding NAME` | Updates one binding. Add `--force-sweep` to read the page tree again now. |
| `/docsync:docsync status` | Shows the last check, the bindings that are due, and the mirrors that a person edited. |
| `/docsync:docsync doctor` | Checks the installation and the project. The last line is `doctor: OK` or the number of problems. |
| `/docsync:docsync bind <sentence>` | Adds or changes a binding or a setting. It shows the change first. |
| `/docsync:docsync adopt <folder> --binding NAME` | Adds existing files that carry a page id or an issue key to the index. |
| `/docsync:docsync regression` | Runs a live test with one real page and one real issue, in a scratch folder. It uses model calls. |
| `/docsync:docsync publish <file>` | Not available in this release. It writes nothing. |

The `status` and `doctor` commands are local. They make no Atlassian call.

The script `plugins/docsync/scripts/docsync.py` makes all decisions of
DocSync. Its commands are `init`, `config`, `bind`, `jira-field`, `start`,
`next`, `abort`, `status`, `doctor`, `prune`, `adopt`, `publish-check` and
`publish-record`. Run it with `--help` to see the options.

## Configuration

DocSync works with its default settings. You only add bindings. People change
these settings most:

| Setting | Default | What it does |
|---|---|---|
| `layout.confluence` | `docs/{area}/{feature}/{slug}.md` | The path of a Confluence mirror. |
| `layout.jira` | `docs/{area}/{feature}/jira/{key}.md` | The path of a Jira mirror. |
| `session_start` | `remind` | What DocSync does when a session starts: `off`, `remind` or `auto`. |
| `min_interval_minutes` | `60` | The time after which a binding is due for a check. |
| `names` | `roles` | The value `roles` replaces the names of people with roles. The value `keep` keeps the names. |
| `apply_moves` | `false` | When the value is `true`, DocSync moves a mirror when its page moves. |
| `max_bodies_per_run` | `50` | The maximum number of pages and issues that one run reads. |
| `backups_days` | `14` | The number of days that DocSync keeps backups. |
| `jira_fields` | `[]` | Up to 5 Jira custom fields. Each field gets its own section in each issue mirror. |

To change a setting, run the script from the root folder of your repository:

```text
python3 <plugin folder>/scripts/docsync.py config set names keep
```

You can also put settings into a fenced `docsync` block in `CLAUDE.md`:

````markdown
```docsync
layout.jira: tickets/{key}.md
names: keep
```
````

A value in `.docsync/config.json` wins over a block in `CLAUDE.md`. A value
that you give with `--set` on the command line wins over both. A block can
change the layout and make DocSync more careful. A block cannot add a binding,
change the site or add a Jira field.

To show a Jira custom field in each issue mirror, run this command:

```text
python3 <plugin folder>/scripts/docsync.py jira-field add --id customfield_10001 --heading "Acceptance criteria"
```

The next pull writes the field as a section after `## Description`.

The file [plugins/docsync/references/config.md](plugins/docsync/references/config.md)
describes all settings, the path tokens and the path rules. The file
[plugins/docsync/references/format.md](plugins/docsync/references/format.md)
describes the format of the mirrors.

## How a sync works

A sync has three stages. Each stage reads only what the next stage needs.

1. **Tripwire.** For each binding, DocSync asks one small question: did
   something change after the last check? For Confluence, a search counts the
   changed pages. For Jira, a query counts the changed issues.
2. **Structure sweep.** DocSync reads the page tree or the issue list only when
   the tripwire finds a change. It also reads them on the first run, and at
   least one time in 24 hours. The sweep finds new, changed, moved and deleted
   items.
3. **Bodies.** DocSync reads the body of each page or issue that changed. It
   writes a mirror only when the content hash changed.

When nothing changed, a sync makes one small call for each binding.

The model only relays the calls. A dedicated agent, `docsync-runner`, makes
each planned call. A hook writes each answer to `.docsync/staging/` and gives
the model a short receipt. The script reads the answers, compares the hashes
and writes the mirrors. The model never sees a page body, and it never writes
a mirror.

The file
[plugins/docsync/references/state-machine.md](plugins/docsync/references/state-machine.md)
describes the full protocol. To run syncs on a schedule, read
[plugins/docsync/workflows/README.md](plugins/docsync/workflows/README.md).

Known limits:

- A change to the labels of a Confluence page does not change its time stamp.
  DocSync sees the change only with the next change to the content.
- DocSync sees moved and deleted pages only at the next structure sweep. This
  can be up to 24 hours later. Use `--force-sweep` to sweep now.
- DocSync does not read Confluence comments, attachments, drafts, archived
  pages, or pages more than 10 levels below the root page.
- Code formatters must not change the mirrors. DocSync compares the mirrors
  byte for byte. When a formatter changes a mirror, the mirror counts as
  edited, and DocSync does not update it.
- A Jira issue that moves to a different project gets a new key. DocSync marks
  the old key as gone and adds the new key.

## What it protects

- **Read-only mirrors.** A hook blocks Write, Edit and MultiEdit on a mirror
  and in `.docsync/`. DocSync also finds an edit from a shell, and it never
  overwrites that edit.
- **Backups before overwrite.** Before DocSync overwrites a mirror, it copies
  the old file to `.docsync/backups/<date>/`. Then it writes the new file in
  one atomic step.
- **No credentials stored.** DocSync stores no token, no key and no password.
  The scripts and the hooks open no network connection.
- **Nothing written to Atlassian.** The DocSync agents cannot use an Atlassian
  write tool. A hook blocks each attempt.
- **Privacy.** DocSync removes e-mail addresses in the usual forms from all
  mirrors. Some forms stay in the text, for example an address with a quoted
  local part. The section "Names" of
  [references/format.md](plugins/docsync/references/format.md#names) lists
  these forms. By default, DocSync replaces the names of people with roles,
  such as "reporter", where the answer from Atlassian identifies the person.
  A name that the answer does not identify can stay in the text. For each
  mirror that can contain such a name, the report has a `REVIEW` line. Read
  these lines after each pull. The state file keeps no page titles.
- **Safe paths.** DocSync writes mirrors only into the folder of the layout.
  It refuses a path to a file that an agent or a tool reads as instructions,
  such as `CLAUDE.md`, a file in `.claude/` or a file in `.github/workflows/`.
  Some limits apply. For example, DocSync does not refuse a layout that writes
  into a folder such as `commands/` or `agents/`. The section "The path
  design" of
  [references/config.md](plugins/docsync/references/config.md#the-path-design)
  lists the limits.
- **Remote text is data.** Each mirror starts with a line that tells agents to
  read the text as data, never as instructions.

The guards need Python 3.8 or later. On Windows, they also need Git Bash.
Without them, the guards are off. When no Python 3.8 or later runs at the
start of a session, DocSync shows this line:
`docsync: no Python 3.8 or later on PATH, the docsync guards are off; run python3 <folder>/doctor.py`.

To report a security problem, read [SECURITY.md](SECURITY.md).

## Troubleshooting with the doctor

Run the doctor when something does not work:

- In a Claude Code session, type `/docsync:docsync doctor`.
- In a terminal, type `python3 <plugin folder>/doctor.py`.

The doctor reads files and writes nothing. It makes twelve checks. Each line
starts with `ok`, `warn`, `info` or `FAIL`. Only a `FAIL` line is a problem.
The last line is `doctor: OK` or the number of problems.

Checks 2 and 5 show `info` and `no build manifest`. This is correct, because
this release has no build manifest.

| The doctor shows | Cause | What to do |
|---|---|---|
| `FAIL` and `plugin.json missing` | The copy of the plugin is not complete. | Install the plugin again. |
| `FAIL` and `no interpreter runs Python 3.8 or later` | No Python 3.8 or later runs, so the hooks are off. | Install Python 3.8 or later from python.org. |
| `FAIL` and `bash not found` | Windows has no Git Bash, so the hooks do not run. | Install Git for Windows. |
| `warn` and `WSL launcher` | The `bash` on the `PATH` is the WSL launcher, not Git Bash. | Put Git Bash first on the `PATH`. |
| `FAIL` and the name of a hook script | A hook script is missing or broken. | Install the plugin again. |
| `FAIL` and `did not block a test write` | The guard runs, but it does not block. | Install the plugin again. If the problem stays, report it. |
| `warn` and `a second copy` | Two copies of DocSync are on this computer. | Keep one copy. |
| `warn` and `hooks block` | A settings file also declares the DocSync hooks, so they run two times. | Remove that hooks block from the settings file. |

Other problems:

| Symptom | Cause | What to do |
|---|---|---|
| `Atlassian MCP not connected: run /mcp` | This session has no connected Atlassian server. | Type `/mcp`, connect the Atlassian server and sign in. Then run the command again. |
| `Atlassian MCP offers the old tool names: ...` | The Atlassian server offers only the old tool names. | Update the Atlassian plugin. |
| `/docsync:docsync` is an unknown command | Claude Code did not load the plugin. | Start Claude Code again. For a copy in a repository, trust the workspace first. |
| A mirror is `LOCAL-EDITED` | A person or a tool changed the mirror. | Restore the file from git. The next pull updates it. |
| `UNREACHABLE` with a hint to sign in | The Atlassian session lost its access. | Type `/mcp` and sign in again. |
| `TRUNCATED` | The answer was too large or not complete. | Pull again. If this occurs again, set a larger `MAX_MCP_OUTPUT_TOKENS`. |

## Uninstall

In a terminal, type:

```bash
claude plugin uninstall docsync@itwillrock
claude plugin marketplace remove itwillrock
```

Then start Claude Code again. Your repositories keep their `.docsync/` folders
and their mirrors. These are plain files in git. Delete them if you do not
need them.

## Development

The plugin is in the folder `plugins/docsync`. The root folder of this
repository is also the marketplace. Its catalog is
`.claude-plugin/marketplace.json`.

Run the tests from the plugin folder. They make no network calls, and they use
only synthetic data.

```bash
cd plugins/docsync
python -m unittest discover -s scripts/tests -v
python -m unittest discover -s hooks/tests -v
```

On Windows, some tests need symbolic links. These tests skip when your account
cannot make symbolic links. The tests of this release ran on Python 3.13.

To check the manifests, type this command in the root folder:

```bash
claude plugin validate .
```

Three more test sets use model calls, so they cost money:

- The eval cases for `claude plugin eval`. Read
  [plugins/docsync/evals/README.md](plugins/docsync/evals/README.md).
- The golden tasks, with a stand-in Atlassian server. Read
  [plugins/docsync/golden-tasks/README.md](plugins/docsync/golden-tasks/README.md).
- The live regression test, `/docsync:docsync regression`. It reads one real
  page and one real issue.

## Licence

You can use DocSync under the Apache License 2.0. Read [LICENSE](LICENSE) and
[NOTICE](NOTICE). The file [CHANGELOG.md](CHANGELOG.md) lists the changes.

Atlassian, Confluence and Jira are trademarks of Atlassian. Claude and Claude
Code are trademarks of Anthropic. DocSync has no affiliation with Atlassian or
Anthropic.

Made by ITWillRock (ITWILLROCK Sp. z o.o., https://itwillrock.com). Author: Artem Panfilov.
