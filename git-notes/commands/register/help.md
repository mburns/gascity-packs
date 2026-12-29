Register one or more commits against a bead.

Usage:
  gc <binding> register --bead ID [--scope public|private] [--supersedes ID]
                        [--rig NAME] [--city PATH] [--json] <rev>...

Every revision is resolved to a full commit ID in the selected worktree and
the bead is validated in the selected store before any note is written.
Retrying a partially applied batch is safe: unchanged events are no-ops and
the first timestamp is preserved. Use bindings from git log/show or `gc notes
show`; this command never touches HEAD, the index or the working tree.

Options:
  --bead ID         Bead ID validated in the selected store (required)
  --scope SCOPE     public (default, shareable) or private (local only)
  --supersedes ID   Optional event ID or commit for an explicit successor
  --rig NAME        Select a city rig (required when ambiguous)
  --json            Emit stable JSON

Exit codes: 0 success, 1 partial failure/conflict, 2 invalid input, 3 unavailable dependency.
