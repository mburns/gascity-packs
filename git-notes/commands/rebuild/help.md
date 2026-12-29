Regenerate summaries and disposable state from validated events.

Usage:
  gc <binding> rebuild [--dry-run] [--apply] [--rig NAME] [--city PATH] [--json]

Rebuilds refs/notes/gascity from validated public events in
refs/notes/gascity-events and clears disposable cursor/index state on apply.
It never invents missing associations and never edits events. Mutation
requires --apply; --dry-run (or no flag) previews. A truncated or
interrupted event write can be repaired without changing source history.

Exit codes: 0 success, 1 partial failure (invalid records), 2 invalid input, 3 unavailable dependency.
