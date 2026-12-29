Preview or explicitly exchange the shareable events ref with a remote.

Usage:
  gc <binding> sync --dry-run [--remote NAME] [--rig NAME] [--city PATH] [--json]
  gc <binding> sync --apply   [--remote NAME] [--rig NAME] [--city PATH] [--json]

Sync is disabled until a remote is allowlisted with `init --remote NAME`, and
mutation requires --apply. Only refs/notes/gascity-events is fetched (into a
pack-owned temporary ref) and pushed (ordinary fast-forward, never forced).
Private notes and summaries are never transferred. Divergent histories are
merged with both parents; same-ID conflicts, malformed/unknown records,
foreign project/store identities, missing commit objects and dropped records
abort without replacing local data. --dry-run contacts the remote (ls-remote
and a temporary fetch) but never updates durable local refs or pushes.

Exit codes: 0 success, 1 partial failure/conflict, 2 invalid input, 3 remote/dependency unavailable.
