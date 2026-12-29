Register commits already recorded in Beads metadata.

Usage:
  gc <binding> backfill [--dry-run] [--apply] [--rig NAME] [--city PATH] [--json]

Reads beads from the selected store(s) and imports only explicit recorded
commit identifiers: gc.work_commit, forgejo_pr_head_sha and
forgejo_pr_merge_commit. Each resolved commit object must exist locally.
Closed beads also get their closure observation. Bead descriptions, titles,
notes and comments are never exported. Dry-run is the default; mutation
requires --apply. Unrelated tracking beads are ignored unless they carry a
recorded commit identifier.

Exit codes: 0 success, 1 partial failure, 2 invalid input, 3 unavailable dependency.
