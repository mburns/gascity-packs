Compare registered pairs with observed Beads state and record closures.

Usage:
  gc <binding> reconcile [--dry-run] [--rig NAME] [--bead ID]
                         [--limit N] [--city PATH] [--json]

Reconciliation only reads Beads (never mutates it) and only writes closure
observations for already registered bead/commit pairs whose project/store
identities match the local configuration. Missing/deleted beads and
mismatched mappings are reported separately from command failures. One
broken rig does not block the others. Passes are bounded (--limit, default
200) with a disposable fair-iteration cursor; --limit 0 examines all pairs.

Exit codes: 0 success (unresolved diagnostics allowed), 1 partial failure,
2 invalid input, 3 unavailable dependency.
