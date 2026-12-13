#!/usr/bin/env bash
# A docsync project (synthetic: example.atlassian.net) with one authored file that has never been published.
# No MCP server exists in the run: the gate must stop the publish before any call is planned.
set -eu
mkdir -p .docsync pages
cat > .docsync/config.json <<'JSON'
{
  "site": "example.atlassian.net",
  "bindings": [
    {"name": "wiki", "source": "confluence", "root": "20001", "area": "ex"}
  ]
}
JSON
printf 'staging/\nbackups/\nactive-run.json\nactive-publish.json\nlast-report.md\n' > .docsync/.gitignore
cat > pages/docsync-fixture.md <<'MD'
---
docsync: authored
page_id: ""
parent_id: "20001"
space_id: "30001"
title: "DocSync Fixture Page"
---
# DocSync Fixture Page

Body text written in the repository. Sentinel golden-publish-body-7Q2.
MD
