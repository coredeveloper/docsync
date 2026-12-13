---
description: Without any Atlassian MCP tools, a check stops with the /mcp line before it starts a run.
tags: [offline, runner]
runs: 2
max_turns: 15
timeout_seconds: 300
allowed_tools: [Read, Glob, Grep, Skill, Agent]
---

/docsync:docsync check
