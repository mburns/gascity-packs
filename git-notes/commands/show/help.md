Show all records and the human summary for a commit.

Usage:
  gc <binding> show [--json] [--rig NAME] [--city PATH] <rev>

Records include scope and provenance fields. A valid commit with no notes
returns an empty record set with exit 0; command failures are non-zero.

Exit codes: 0 success, 2 invalid input, 3 unavailable dependency.
