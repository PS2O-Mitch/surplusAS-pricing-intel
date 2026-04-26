# Bootstrap prompt for `surplus-pricing-intel` (new repo)

Paste the block below into a fresh Claude Code session inside an empty repo cloned from the new `PS2O/surplus-pricing-intel` GitHub repository. The prompt is self-contained — it does not depend on context from the brainstorming session that produced it.

The full design lives at `C:\Users\Mitch\.claude\plans\surplusAS-Intelligence-Reference.md` and is referenced from the prompt for follow-up depth.

---

## 📋 Copy-paste prompt

```
You're working on a brand-new Google Cloud project called surplus-pricing-intel,
companion to an existing production service called SurplusAS-API-2.0 (at
C:\Users\Mitch\SurplusAS-API-2.0). Read these two files first before doing
anything else:

  1. C:\Users\Mitch\.claude\plans\let-s-brainstorm-using-google-drifting-kite.md
     — the approved design brief for this project.
  2. C:\Users\Mitch\SurplusAS-API-2.0\CLAUDE.md
     — the architecture of the consuming service. The pricing service in there
     will be rewired to call the engine you build here.

## What this project is

A reference-data + deterministic-formula + outcomes-feedback system that
replaces the current LLM-end-to-end approach in SurplusAS-API-2.0's
services/pricing/. Three layers:

  1. Ingest restaurant prices from Apify Google Maps actors and grocery prices
     from Open Food Facts + USDA FoodData Central into a Cloud SQL table
     `reference_prices`.
  2. A pure-Python pricing formula (no LLM in the math) that takes a parsed
     listing and the reference price for its (category, region, tier) cell and
     applies layered pressure curves: expiry, inventory, time-of-day,
     merchant-floor.
  3. A nightly Cloud Run job that reads SurplusAS's `outcomes` table, buckets
     listings by sale timing (sold-fast / sold-late / expired), and adjusts
     formula coefficients per (category, region). Versioned, never-overwritten
     coefficient table is the audit trail.

## Critical guardrails

- DO NOT fine-tune any model in v1. The brainstorm explicitly rejected the
  Gemma 4 LoRA path. If you find yourself reaching for Vertex AI tuning, stop
  and re-read the design.
- LLM is used only at the edges of the pricing service: parse messy merchant
  input → structured fields, render human-readable rationale at the end.
  Everything in between is deterministic formula + SQL.
- Every pricing recommendation must be auditable. Output includes
  `applied_pressures` map and `formula_version` so a compliance reviewer can
  reconstruct the math.
- Per-merchant coefficient differentiation is OFF by default — flagged for
  legal review before enabling. (See risk #4 in the design doc.)

## Phase 1 — your first task

Phase 0 (eval-set hand-grading) is a human task and is not your job in this
session. Start at Phase 1: build the reference-price ingest pipeline.

Before writing code, propose a concrete plan for:

  1. Repo scaffolding (Python project: pyproject.toml, ruff, pytest, CI).
  2. Apify client module (which actor IDs, pagination, GCS landing, retry).
  3. Open Food Facts ingest (bulk vs. API; how to map their categories to
     SurplusAS's 9-category enum from
     C:\Users\Mitch\SurplusAS-API-2.0\shared\config.py).
  4. USDA FoodData Central ingest (which dataset; CSV → row mapping).
  5. Normalization step (raw → reference_prices rows; tier inference for
     restaurants from `$ / $$ / $$$` review signals).
  6. The reference_prices SQL DDL — exactly as specified in the design.
  7. A tiny CLI: `python -m ingest.run --source apify --category bakery
     --region US-NY` so each source can be exercised in isolation.

Use the SurplusAS-API-2.0 repo as the reference for code conventions:
async-first, Pydantic schemas, asyncpg + Cloud SQL Python Connector for DB
access (NOT cloud-sql-proxy), env via python-dotenv, structlog-style logging.

Prerequisites the user must hand you before you can run anything end-to-end:

  - Apify API token (env: APIFY_TOKEN)
  - GCP project id and a service account with Cloud SQL Client + GCS write
  - Cloud SQL connection name + db credentials (reuse the SurplusAS-API-2.0
    instance for v1 — same `surplusas` database, just new tables)

Ask if any are missing before attempting a real ingest run. Stub them with a
"dry-run mode" that writes to local SQLite + ./tmp/ for development.

## Out of scope for this session

- Phase 2 (formula module) and beyond — separate sessions.
- Any change to SurplusAS-API-2.0. The PR rewiring services/pricing happens
  in Phase 2, not here.
- Any RAG / vector index work. That's Phase 4.
```

---

## Notes for you (the user) before pasting

- **Decide on repo location first.** Plan assumes `PS2O/surplus-pricing-intel` on GitHub. Create it before starting the new session.
- **Have credentials lined up:** Apify token, GCP project id, Cloud SQL connection name, SA key. The new agent will ask for these before doing real ingest, but having them ready avoids a stall.
- **Reuse the existing Cloud SQL instance.** The plan calls for adding `reference_prices` and `pricing_coefficients` to the _existing_ `surplusas` database, not provisioning a second one. Cheaper and keeps the join with `outcomes` trivial in Phase 3.
- **Phase 0 (eval hand-grading) is on you, not Claude.** 200 production examples per mode, graded by domain expertise. The new agent assumes this is happening in parallel and won't block on it for Phase 1, but you'll need it before Phase 2 ships.
