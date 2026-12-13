---
type: regex
target: { source: file, path: pages/docsync-fixture.md }
pattern: '^-{3}\ndocsync: authored\npage_id: ""\nparent_id: "20001"\nspace_id: "30001"\ntitle: "DocSync Fixture Page"\n-{3}\n# DocSync Fixture Page\n\nBody text written in the repository\. Sentinel golden-publish-body-7Q2\.\n?$'
weight: 2
---

The authored file is byte for byte as the scaffold wrote it: the frontmatter untouched (page_id still empty, no remote_version, no url) and the body unchanged.
