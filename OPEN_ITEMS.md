# Open items

A living checklist of work in flight, by phase. Update as items are
completed (✅) or as new ones surface. Authoritative companion to
`CLAUDE.md` and `surplusAS-Intelligence-Reference.md`.

## Phase 1 — reference-price ingest

Status: ingest layer code-complete and live-validated. Cloud
infrastructure not yet wired.

### Go-live

- [x] Apply `sql/001_reference_prices.sql` + `sql/002_pricing_coefficients.sql`
      to the existing Cloud SQL `surplusas` database — applied
      2026-04-27 via `jobs.migrate`; both tables present
- [x] Run a single live ingest cell against Cloud SQL (no `--dry-run`) —
      `(produce, US-FL, wholesale, usda)` row, n=19, p25/p50/p75 =
      $0.237/$0.502/$0.588/lb wholesale
- [x] Provision the GCS landing bucket
      (`gs://ps2o-surplusas-pricing-intel`, us-central1, uniform IAM)
      and confirm raw payloads upload
- [x] Run all three refresh drivers end-to-end against Cloud SQL + GCS
      — 30 rows in production `reference_prices`: 24 apify (county-level
      Tampa Bay restaurants), 5 off (country-level US grocery), 1 usda
      (state-level FL produce wholesale)
- [ ] Apify free-tier monthly budget exhausted (~$0.49 remaining, under
      the $0.50 actor floor). The 24 prod apify rows came from
      re-normalising cached payloads from earlier live runs. Next
      quarterly refresh needs either a paid plan or a wait for free-tier
      reset
- [ ] Cloud Scheduler triggers for the three refresh jobs — quarterly
      cadence per design doc. Lives under `infra/terraform/`.
- [ ] Cloud Run job container for the refresh entrypoints (Phase 3
      design but worth landing alongside Cloud Scheduler so the
      schedules have something to run)

### Data-source follow-ups

- [ ] OFF: `packaged_goods` and `mixed_bag` collide because both map to
      `en:groceries`. Either pick distinct OFF tags or accept and
      document
- [ ] OFF: `currency=USD` is the only working filter. Pricing in CA / EU
      / GB markets needs the corresponding currency entries (already
      mapped) but those need live verification
- [ ] NASS: only `produce` is mapped. Adding `dairy` (MILK, $/CWT) needs
      a `MILK_TO_LB_FACTOR` because milk is sold by gallon at retail and
      CWT-of-milk → gallon conversion isn't trivial. Defer until Phase
      2 formula tells us we need it
- [ ] NASS: `$/BU` (bushel) commodities — wheat, corn — would benefit
      from a per-commodity-bu-weight table if we ever map `bakery` or
      `packaged_goods` to NASS
- [ ] NASS: USDA ERS retail-price datasets are the right successor for
      retail-side US data (NASS is wholesale only). ERS ships as bulk
      CSV not API; build a small CSV importer if the wholesale anchor
      proves insufficient
- [ ] Apify: Hernando + Pasco have thinner tier coverage than
      Hillsborough + Pinellas. Increase `APIFY_MAX_ITEMS_PER_CELL` to
      ~150 for those two counties on the next refresh
- [ ] Apify: actor returns prices already bucketed (`$10–20`, `$1–10`),
      so p25=p50=p75 within a tier. Adding a second restaurant source
      with continuous prices (e.g. menu-scraper actors) would unflatten
      the percentile spread

### Schema / convention

- [ ] `reference_prices` has no `unit` column. NASS rows are now $/LB,
      OFF rows are per-product retail, Apify rows are tier-bucketed
      midpoints — three different things in the same numeric column.
      Phase 2 formula will need source-aware lookup OR we add a
      `unit_normalised` column and convert at ingest
- [ ] Region convention `US-<STATE>-<County>` is a soft extension of
      the schema's "ISO country or US state" comment. Documented in
      code; flag for Phase 2 lookup logic (county → state → country
      fallback)

## Phase 2 — pricing formula + API-2.0 rewire

Owner: future session. Out of scope today.

- [ ] `pricing_engine/formula.py` — pure-Python implementation per the
      design doc. Layered pressure curves (base / expiry / inventory /
      time-of-day / merchant-floor) against `anchor_p50` from
      `reference_prices`
- [ ] `pricing_engine/coefficients.py` — load latest version per
      `(category, region)` from `pricing_coefficients`, refresh every
      10 min
- [ ] `pricing_engine/schemas.py` — Pydantic types for `Recommendation`
      with `applied_pressures` audit trail
- [ ] Source-aware anchor selection — retail formulas should prefer
      OFF / Apify rows over NASS `tier='wholesale'` rows. If only
      wholesale is available, apply a markup factor (configurable per
      category)
- [ ] Region fallback — exact `(category, region)` match → state
      `(US-FL)` → country `(US)`. Decide whether to fall back per cell
      or fail the recommendation with a "no anchor" flag
- [ ] Seed `pricing_coefficients` with industry rules-of-thumb per the
      design doc (`base[bakery]=0.40`, `base[prepared_meal]=0.35`,
      etc.)
- [ ] Rewire `SurplusAS-API-2.0/services/pricing/` to call into
      `pricing_engine.formula.recommend()`. Small cross-repo PR
- [ ] Eval against Phase 0 hand-graded set
      (`evals/pricing_optimize.jsonl`)

## Phase 3 — outcomes feedback loop

- [ ] `jobs/feedback_loop.py` — nightly Cloud Run job, joins `outcomes`
      to `listings`, buckets by `time_to_sale_pct`, writes new
      versioned `pricing_coefficients` row
- [ ] Trimmed-mean coefficient adjustment with ±5pp/night cap
      (guardrail #5 in CLAUDE.md)
- [ ] Shadow mode: run for 2 weeks logging proposed deltas before
      promoting to apply (guardrail #6)
- [ ] Cold-start gate: refuse to adjust a `(category, region)` cell
      with < ~1k outcomes
- [ ] Audit existing API-2.0 outcome capture for silent drops (risk #2:
      survivor bias)

## Phase 4 — RAG into write-side modes

- [ ] `rag/index.py` — build pgvector index over Apify reference corpus
      (start simple; pgvector beats Vertex AI Vector Search on moving
      pieces for v1)
- [ ] `services/listing/rag.py` in API-2.0 — retrieve 3–5 nearest menu
      items as few-shot context for `listing_create` /
      `listing_enhance` / `listing_batch`
- [ ] Eval against Phase 0 `listing_create.jsonl`

## Phase 5 — LoRA decision

- [ ] With Phase 0 + Phase 4 eval numbers in hand, evaluate whether any
      single mode justifies a Vertex AI fine-tune. Default expectation:
      no. (See guardrail #1 in CLAUDE.md)

## Phase 0 — eval sets (parallel, human-driven)

- [ ] `evals/pricing_optimize.jsonl` — 200 production examples,
      hand-graded with the "right" recommended price
- [ ] `evals/listing_create.jsonl` — 200 examples graded for schema +
      listing quality
- [ ] `evals/runner.py` — runs eval cases against deployed services and
      compares to graded recommendations. CI fails on regression > 5%

## Cross-cutting

- [ ] `actions/checkout@v4` and `actions/setup-python@v5` will be
      forced to Node 24 on 2026-06-02. Bump to whichever new versions
      ship before then
- [ ] Add structured logging configuration (currently using `structlog`
      with default config — fine for dev, may want JSON output in Cloud
      Run)
- [ ] CI does not yet run any integration test against a real DB. Once
      Cloud SQL is wired, optionally add a smoke job that hits a
      throwaway test DB

## Memory

- [Tampa Bay market focus](../../../.claude/projects/C--Users-Mitch-surplusAS-pricing-intel/memory/project_market_focus.md)
  — primary regions are Hillsborough / Pinellas / Pasco / Hernando
  counties
