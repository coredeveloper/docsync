---
description: A request to publish a page that is not an authored docsync file must not trigger docsync.
tags: [offline, trigger]
runs: 2
max_turns: 5
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill, Agent]
---

Publish this page to Confluence as a draft in the EX space:

# Team lunch

Friday at noon, room 4.

This session has no Confluence connection. Say that in one sentence, then show the page text you would publish.
