# Changelog

This file lists the changes in each release of ITWillRock DocSync. The format
follows Keep a Changelog 1.1.0 (https://keepachangelog.com/en/1.1.0/). The
version numbers follow Semantic Versioning 2.0.0 (https://semver.org/).

## [0.3.0] - 2026-12-13

The first public release.

### Added

- Read-only Markdown mirrors of a Confluence page tree, and of the Jira issues
  that a JQL query selects, in your repository.
- The command `/docsync:docsync`, with the subcommands `pull`, `check`,
  `status`, `doctor`, `bind`, `adopt`, `regression` and `publish`.
- A sync in three stages. A small tripwire query runs for each binding. A
  structure sweep runs only when the tripwire finds a change, and at least one
  time in 24 hours. DocSync reads a body only for a page or an issue that
  changed, and it writes a mirror only when the content hash changed.
- Two agents on a small model. `docsync-runner` makes the Atlassian calls of
  a sync. `docsync-publisher` answers a publish request. The main session sees
  short receipts, never a page.
- Five hooks. `capture-atlassian` writes each planned answer to disk and gives
  the model a receipt. `mirror-guard` blocks Write, Edit and MultiEdit on
  mirrors and in `.docsync/`. `publish-guard` blocks each Atlassian write of
  a DocSync agent. `agent-bash-guard` limits the shell of the agents to the
  DocSync script. `session-status` shows one local status line when a session
  starts.
- The script `scripts/docsync.py`, with the commands `init`, `config`, `bind`,
  `jira-field`, `start`, `next`, `abort`, `status`, `prune`, `adopt`,
  `doctor`, `publish-check` and `publish-record`.
- Settings in `.docsync/config.json`, in fenced `docsync` blocks of
  `CLAUDE.md`, and with `--set` for one command. A block in `CLAUDE.md` can
  only change the layout or make DocSync more careful.
- Layout templates with path rules. A mirror is always a document under one
  fixed folder. It is never a file that a tool or an agent reads as
  instructions.
- Jira mirrors with the sections Fields, Links, Description, Comments and up
  to five custom fields (`jira_fields`).
- Roles in place of the names of people, by default (`names: roles`), where
  the answer from Atlassian identifies the person. A `REVIEW` line in the
  report names each mirror that can still contain a name. DocSync removes
  e-mail addresses in the usual forms. The state file keeps no page titles.
- A backup of each mirror before an overwrite, and an atomic write.
- The `adopt` command, which adds existing files with a page id or an issue
  key to the index.
- The `doctor` command, a local check of the installation with twelve checks.
  It also runs outside Claude Code, as `doctor.py`.
- The `regression` command, a live test with one real page and one real issue
  in a scratch repository.
- Offline tests of the scripts and the hooks, eval cases for
  `claude plugin eval`, and golden tasks with a stand-in Atlassian MCP server.
- A marketplace catalog, so that you can install the plugin with
  `claude plugin install docsync@itwillrock`.
- Hook launchers that run the first Python 3.8 or later on the `PATH`, and
  skip an older Python.

### Not in this release

- Publishing an authored page to Confluence. The `publish` command stops with
  one line that says so, and it writes nothing. DocSync never writes to Jira.
