# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository status

Greenfield. As of writing, the repo contains only two design documents:

- `surplusAS-Intelligence-Reference.md` — the approved architecture brief (read this first; it is the source of truth for the system design).
- `surplus-pricing-intel-bootstrap-prompt.md` — the Phase 1 kickoff prompt and credential checklist.

No source code, `pyproject.toml`, tests, or CI exist yet. Don't fabricate build/test commands — scaffold them as part of Phase 1 per the design doc's "Repo structure" section.

## What this project is

A reference-data + deterministic-formula + outcomes-feedback pricing system. It replaces the LLM-end-to-end pricing approach currently in the consuming service `SurplusAS-API-2.0` (at `C:\Users\Mitch\SurplusAS-API-2.0`). The split:

- **LLM at the edges only** — parses messy merchant input into structured fields, then renders rationale at the end.
- **Pure-Python deterministic formula in the middle** — applies layered pressure curves (base discount per category, expiry, inventory, time-of-day, merchant-floor) against an anchor price from the reference corpus.
- **Reference corpus** in Cloud SQL `reference_prices` (p25/p50/p75 per category × region × tier), refreshed quarterly from Apify Google Maps actors, Open Food Facts, and USDA FoodData Central.
- **Nightly feedback loop** (Cloud Run job) reads `outcomes` joined to `listings` from the existing SurplusAS database, buckets sales by `time_to_sale_pct` (sold-fast / sold-late / expired), and writes a new versioned row to `pricing_coefficients`. Coefficient table is **append-only** — the audit trail depends on it.

The same Apify corpus is later (Phase 4) indexed for RAG into the write-side modes (`listing_create` / `listing_enhance` / `listing_batch`) inside SurplusAS-API-2.0. That is a separate code path; the pricing engine here does not consume embeddings.

## Critical guardrails (non-negotiable)

These are repeated from the bootstrap prompt because they constrain design choices, not just implementation details:

1. **No fine-tuning in v1.** The brainstorm explicitly rejected the Gemma LoRA path. If you reach for Vertex AI tuning, stop and re-read the design doc.
2. **Every recommendation must be auditable.** The pricing output must include an `applied_pressures` map and `formula_version`. A compliance reviewer must be able to reconstruct the math from those fields alone.
3. **Per-merchant coefficient differentiation is OFF by default.** Gated on legal review for relevant `regulatory_regions` (risk #4 in the design). Don't add merchant-level coefficient lookups without explicit approval.
4. **Coefficient table is append-only.** Never `UPDATE` a `pricing_coefficients` row in place — write a new versioned row. The pricing service reads the latest version per `(category, region)` at process start with a 10-minute refresh.
5. **Trimmed-mean coefficient adjustment, capped at ±5pp per night.** Prevents thrash from outlier days. Don't replace with an unbounded online algorithm without a fresh design pass.
6. **Cold-start protection.** Phase 3 ships in shadow mode (log proposed deltas, don't apply) until the feedback loop has ~1k outcomes per `(category, region)` cell.

## Architecture map

Target repo layout (from the design doc — create as Phase 1 progresses):

```
ingest/             # Phase 1 — Apify, Open Food Facts, USDA → reference_prices
pricing_engine/     # Phase 2 — pure-Python formula, coefficients loader, schemas
jobs/               # Phase 3 — nightly feedback_loop Cloud Run job
rag/                # Phase 4 — vector index build (consumed by SurplusAS-API-2.0)
evals/              # runner + jsonl eval sets (Phase 0 is a human task)
infra/terraform/    # GCS bucket, Cloud Run job, schedules
```

Two SQL tables live in the existing `surplusas` Cloud SQL database (reused, not a new instance):

- `reference_prices` — anchor prices. Schema in the design doc, section "Reference price corpus."
- `pricing_coefficients` — append-only versioned coefficients. Schema in section "Feedback loop."

The 9-category enum the formula keys on lives in `C:\Users\Mitch\SurplusAS-API-2.0\shared\config.py` — treat that as the source of truth, don't redefine here.

## Code conventions (from the consuming service)

Follow `SurplusAS-API-2.0` conventions so the eventual rewire PR is small:

- Async-first Python.
- Pydantic for schemas.
- `asyncpg` + Cloud SQL Python Connector for DB access (not cloud-sql-proxy).
- `python-dotenv` for env loading.
- structlog-style logging.

## Phase plan and current position

| Phase | Scope | Owner |
| --- | --- | --- |
| 0 | Hand-grade 200 eval examples per mode | Human (in parallel; not blocking) |
| 1 | Reference-price ingest pipeline + `reference_prices` table | **Current** |
| 2 | `pricing_engine` formula + rewire `services/pricing/` in API-2.0 | Future session |
| 3 | Nightly feedback loop, shadow mode for 2 weeks before promoting | Future session |
| 4 | RAG index build + retrieval injection into listing modes | Future session |
| 5 | Decide whether any single mode justifies a LoRA (default: no) | Future session |

Out of scope for the current Phase 1 session: any change to `SurplusAS-API-2.0`, the formula module itself, and any RAG/vector work.

## Prerequisites for end-to-end runs (Phase 1)

Required before running a real ingest:

- `APIFY_TOKEN`
- GCP project id + service account with Cloud SQL Client + GCS write
- Cloud SQL connection name + creds for the existing `surplusas` database

Ingest modules should support a **dry-run mode** that writes to local SQLite + `./tmp/` so development doesn't block on credentials.

## Companion repo

`C:\Users\Mitch\SurplusAS-API-2.0` — the consuming service. Its `CLAUDE.md` is the canonical reference for shared conventions, the category enum, and the existing pricing service that will be rewired in Phase 2. Read it before making interface decisions that cross the repo boundary.
