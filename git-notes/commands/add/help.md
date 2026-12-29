Attach a bounded record to a registered bead/commit pair.

Usage:
  gc <binding> add --bead ID --kind KIND --key KEY [--text TEXT | stdin]
                   [--scope public|private] [--rig NAME] [--city PATH]
                   [--agent ID] [--session ID] [--formula ID] [--step ID]
                   [--convoy ID] [--supersedes ID]
                   [--check ID --result VALUE] [--tree OID] [--env REF] [--run REF]
                   [--json] <rev>

Kinds: decision, observation, handoff, review, verification.
Text comes from --text or stdin (max 8192 bytes). A stable caller key and a
registered pair are required. Reviews bind to the exact full commit; passing
results/verifications are never inherited by a rewritten commit. Use a new
key plus --supersedes ID to correct a record. Private scope is a local sync
convention, not encryption.

Exit codes: 0 success, 1 partial failure/conflict, 2 invalid input, 3 unavailable dependency.
