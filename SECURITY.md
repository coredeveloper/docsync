# Security policy

## Report a security problem

Do not report a security problem in a public issue.

Use the contact form at https://itwillrock.com/contact. Start your message
with "ITWillRock DocSync security". Include this information:

- The version of DocSync. The version is in
  `plugins/docsync/.claude-plugin/plugin.json`, and on line 2 of the doctor
  output.
- The steps that show the problem.
- What occurred, and what you expected.

We tell you when we receive your report. We tell you again when a fix is
available.

## Supported versions

Security fixes go into the latest release only.

## What DocSync does with your data

- DocSync stores no token, no key and no password. It uses the Atlassian MCP
  server that you connect in Claude Code.
- The scripts and the hooks of DocSync open no network connection.
- DocSync writes nothing to Confluence or Jira in this release.
- The mirrors and the state of DocSync stay in your repository.
- DocSync removes e-mail addresses in the usual forms from the mirrors. Some
  forms stay in the text. The section "Names" of
  [plugins/docsync/references/format.md](plugins/docsync/references/format.md#names)
  lists them.
- By default, DocSync replaces the names of people with roles where the answer
  from Atlassian identifies the person. Other names can stay in the text. For
  each mirror that can contain such a name, the report has a `REVIEW` line.
  Read these lines after each pull.
- DocSync refuses mirror paths that agents or tools read as instructions,
  with some known limits. The section "The path design" of
  [plugins/docsync/references/config.md](plugins/docsync/references/config.md#the-path-design)
  lists them.
