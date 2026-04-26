# Evals

Phase 0 deliverable: 200 hand-graded production examples per agent mode.

- `pricing_optimize.jsonl` — 200 examples with the "right" recommended
  price as judged by domain expertise (or post-hoc from outcomes).
- `listing_create.jsonl` — 200 examples graded for schema correctness
  and listing quality.

Phase 0 is human-driven and runs in parallel with Phase 1; this directory
exists so the runner can land here when Phase 2 ships. CI will fail on
regressions > 5% against the deployed services once eval sets are in
place.
