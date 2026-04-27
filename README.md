# surplusAS-pricing-intel

Reference-data + deterministic-formula + outcomes-feedback pricing engine.
Companion to [`SurplusAS-API-2.0`](../SurplusAS-API-2.0); replaces that
service's LLM-end-to-end pricing path with an auditable, self-correcting
formula anchored on real reference prices.

> **Source of truth:** `surplusAS-Intelligence-Reference.md` (architecture
> brief) and `CLAUDE.md` (working agreement, guardrails, phase plan). Read
> those before making design changes here.

## Architecture in one paragraph

LLM at the edges only — parses messy merchant input, renders rationale at
the end. A pure-Python deterministic formula in the middle applies layered
pressure curves (base / expiry / inventory / time-of-day / merchant-floor)
against an anchor price drawn from a `reference_prices` corpus (Apify
restaurant menus + Open Food Facts + USDA FoodData Central). A nightly
Cloud Run job reads the existing `outcomes` table, buckets sales by
time-to-sale, and appends a new versioned row to `pricing_coefficients`.
Coefficients are append-only — that table is the audit trail.

## Repo layout

```
ingest/             # Phase 1 — Apify, Open Food Facts, USDA → reference_prices
pricing_engine/     # Phase 2 — pure-Python formula, coefficients loader
jobs/               # Phase 3 — nightly feedback_loop Cloud Run job
rag/                # Phase 4 — vector index build (consumed by API-2.0)
evals/              # eval runner + jsonl sets
infra/terraform/    # GCS bucket, Cloud Run job, schedules
sql/                # versioned DDL for reference_prices, pricing_coefficients
tests/              # unit + smoke tests
```

## Phase plan

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Hand-grade 200 eval examples per mode | Human, parallel |
| 1 | Reference-price ingest pipeline + `reference_prices` table | **Current** |
| 2 | `pricing_engine` formula + rewire `services/pricing/` in API-2.0 | Future |
| 3 | Nightly feedback loop, shadow mode for 2 weeks before promoting | Future |
| 4 | RAG index build + retrieval injection into listing modes | Future |
| 5 | Decide whether any single mode justifies a LoRA (default: no) | Future |

## Quickstart (dry-run, no credentials)

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
copy .env.example .env
# Set DRY_RUN=true in .env — writes go to local SQLite + ./tmp/
python -m ingest.run --source apify --category bakery --region US-NY --dry-run
pytest
```

## Real ingest prerequisites

Before running an end-to-end ingest you need:

- `APIFY_TOKEN`
- GCP project id + service account with Cloud SQL Client + GCS write
- Cloud SQL connection name + DB credentials for the existing `surplusas`
  database (we add tables; we do not provision a new instance)
- `USDA_NASS_API_KEY` (free; sign-up link in `.env.example`).
  NASS gives producer/wholesale prices, not retail — see
  `ingest/usda_nass.py` for the unit-filter and follow-up notes.

## Guardrails

These are non-negotiable — see `CLAUDE.md` for the full list:

1. No fine-tuning in v1.
2. Every recommendation must be auditable (`applied_pressures` + `formula_version`).
3. Per-merchant coefficient differentiation is OFF by default.
4. `pricing_coefficients` is append-only.
5. Trimmed-mean coefficient adjustment, capped at ±5pp/night.
6. Phase 3 ships in shadow mode until ~1k outcomes per (category, region) cell.

## License

MIT. See `LICENSE`.
