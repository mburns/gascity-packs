Show bounded public annotations for recent commits touching a literal path.

Usage:
  gc <binding> context [--limit N] [--max-bytes N] [--json]
                       [--include-private] [--rig NAME] [--city PATH] -- <path>

Inspects recent commits touching <path> (literal pathspec, no shell
evaluation), newest relevant commits first, then stable event ID. Duplicate
events are removed, output is truncated to --limit records and always fits
--max-bytes, and control characters in note text are sanitized. Private notes
are excluded by default.

Options:
  --limit N         Maximum records (1-1000, default 10)
  --max-bytes N     Output byte budget (>=128, default 8192)
  --include-private Opt in to local-only private records
  --json            Emit stable JSON with truncation indicator

Exit codes: 0 success, 2 invalid input, 3 unavailable dependency.
