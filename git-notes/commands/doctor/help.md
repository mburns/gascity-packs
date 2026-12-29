Diagnose git-notes setup without mutating anything.

Usage:
  gc <binding> doctor [--rig NAME] [--city PATH] [--json]

Checks dependencies, stable identity config, git identity, repository and
bead-store selection, notes refs, invalid/conflicting records, missing commit
objects, stale summaries, preserved conflict records and order readiness.

Exit codes: 0 clean, 1 findings, 2 invalid input, 3 unavailable dependency.
