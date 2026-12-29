Configure a repository's stable git-notes identity.

Usage:
  gc <binding> init [--rig NAME] [--city PATH] [--project ID] [--store ID]
                    [--remote NAME] [--force] [--json]

The config lives under the Git common directory (not tracked, shared across
linked worktrees) and stores stable project/store identifiers plus an optional
allowlisted sync remote. --project and --store default to the selected rig
name; pass them explicitly outside a rig.

Options:
  --project ID   Stable project identifier (not a path, URL or bare number)
  --store ID     Stable bead-store identifier (not a path, URL or bare number)
  --remote NAME  Allowlist a named git remote for `sync`
  --force        Replace an existing config with different values
  --json         Emit stable JSON

Exit codes: 0 success, 2 invalid input, 3 unavailable dependency.
