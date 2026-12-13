#!/usr/bin/env bash
# A docsync project with one binding (synthetic: example.atlassian.net, root page 20001). No MCP server exists in the run.
set -eu
mkdir -p .docsync
cat > .docsync/config.json <<'EOF'
{
  "site": "example.atlassian.net",
  "bindings": [
    {"name": "wiki", "source": "confluence", "root": "20001", "area": "ex"}
  ]
}
EOF
printf 'staging/\nbackups/\nactive-run.json\nactive-publish.json\nlast-report.md\n' > .docsync/.gitignore
