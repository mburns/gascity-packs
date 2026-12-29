Show all records attached to a bead across the notes map.

Usage:
  gc <binding> bead [--json] [--rig NAME] [--city PATH] <bead-id>

Bead lookup scans the notes map (events and private records) and includes
scope and provenance. No matches is a valid empty result (exit 0); git or
store failures are non-zero.

Exit codes: 0 success, 2 invalid input, 3 unavailable dependency.
