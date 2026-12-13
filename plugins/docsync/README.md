# ITWillRock DocSync

This folder is the ITWillRock DocSync plugin for Claude Code. DocSync keeps
read-only Markdown copies of Confluence pages and Jira issues in your
repository. It reads them through the Atlassian MCP server that you use in
Claude Code. It stores no credentials, and it writes nothing to Atlassian.

The full guide is in the README of the repository:
https://github.com/coredeveloper/docsync

## Install

In a terminal, type:

```bash
claude plugin marketplace add coredeveloper/docsync
claude plugin install docsync@itwillrock
```

In a Claude Code session, you can type the same two commands with `/plugin`
in place of `claude plugin`.

Then start Claude Code again, and type `/docsync:docsync doctor`.

## Requirements

- Claude Code 2.1.311 or later.
- Python 3.8 or later.
- The Atlassian MCP server, connected and signed in, in Claude Code.
- On Windows: Git for Windows.

## Use

- `/docsync:docsync bind <sentence or link>` adds a Confluence page tree or a
  Jira query.
- `/docsync:docsync check` finds the changes. It writes no mirror.
- `/docsync:docsync pull` updates the mirrors.
- `/docsync:docsync status` shows the state of the mirrors.
- `/docsync:docsync doctor` checks the installation.

## Files in this folder

- `commands/`, `skills/`, `agents/` and `hooks/` hold the parts that Claude
  Code loads.
- `scripts/docsync.py` is the script that makes all decisions.
- `references/` describes the settings, the file formats, the sync protocol
  and the Atlassian tool names.
- `doctor.py` checks the installation.
- `evals/`, `golden-tasks/`, `scripts/tests/` and `hooks/tests/` hold the
  tests.

## Licence

You can use DocSync under the Apache License 2.0. Read [LICENSE](LICENSE) and
[NOTICE](NOTICE).

Made by ITWillRock (ITWILLROCK Sp. z o.o., https://itwillrock.com). Author: Artem Panfilov.
