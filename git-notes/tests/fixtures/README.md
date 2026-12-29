# Fixtures

Captured and sanitized from a real Beads show JSON response on Beads 1.4.2 and
Gas City 1.5.3-hybrid:

- `bead-closed.json`: a closed bead with `gc.work_commit` and
  `forgejo_pr_head_sha` metadata (identifiers preserved from the real bead;
  titles, descriptions, session and repository URLs sanitized).
- `bead-open.json`: an open bead shape from the same schema.
- `bead-missing-error.json`: the JSON body `gc bd show` returns for a missing record
  with exit status 1.

Tests rewrite IDs and commit SHAs to disposable repository objects; no live
bead store is required for fixture tests. The original bead's description and
repository paths were removed on purpose: the pack never exports bead
descriptions, titles, comments or transcripts.
