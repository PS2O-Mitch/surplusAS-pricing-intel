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
- [x] Apify budget — new key with $5 budget rotated in 2026-04-27.
      Targeted top-up refresh for the two thin counties (Hernando +
      Pasco × 4 categories = 8 cells) at the $0.50 actor floor spent
      ~$4, landed 11 fresh rows. Production `reference_prices` now at
      32 rows (26 apify / 5 off / 1 usda). Hernando + Pasco now have
      full tier coverage matching Hillsborough + Pinellas. Added
      `--regions` / `--categories` CLI flags to `jobs.refresh_apify`
      for future targeted top-ups
- [x] Cloud Scheduler triggers for the three refresh jobs — landed in
      `infra/terraform/scheduler.tf`, quarterly `0 6 1 */3 *` UTC,
      OAuth-token invocation against Cloud Run Admin API. **Pending
      operator `terraform apply`** (no terraform CLI in the dev
      sandbox)
- [x] Cloud Run job container for the refresh entrypoints — `Dockerfile`
      at repo root (one image, three entrypoints) plus three
      `google_cloud_run_v2_job` resources in
      `infra/terraform/cloud_run_jobs.tf`. Dedicated workload SA
      `pricing-intel-jobs@…` (Cloud SQL Client + GCS Object Admin +
      Secret Manager Accessor + per-job `run.invoker`). Three Secret
      Manager secrets created empty; operator populates versions
      out-of-band per `infra/terraform/README.md`. **Pending operator
      `terraform apply`**

### Data-source follow-ups

- [x] OFF: `packaged_goods` and `mixed_bag` collide because both map to
      `en:groceries`. Accepted and documented in
      `ingest/open_food_facts.py` — splitting `packaged_goods` into
      narrower tags doesn't disentangle them either, since narrow
      tags' parent chain still includes `en:groceries`. Phase 2
      `anchors.SOURCE_PREFERENCE` keeps them distinct at lookup time;
      Phase 3 outcomes will tell us whether real differentiation
      pays off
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
- [x] Region convention `US-<STATE>-<County>` is a soft extension of
      the schema's "ISO country or US state" comment. Formalised in
      `sql/001_reference_prices.sql` header comment; matches the
      Phase 2 fallback chain in
      `pricing_engine.anchors.region_fallback_chain`

## Phase 2 — pricing formula + API-2.0 rewire

Status: code-complete and live-verified end-to-end. Seed rows applied to
Cloud SQL; API-2.0 Pricing Service rewired and smoke-tested locally
against production Cloud SQL data. Awaiting deploy.

- [x] `pricing_engine/schemas.py` — `PiecewiseCurve`, `Coefficients`,
      `PricingInput`, `AppliedPressures`, `Recommendation`
- [x] `pricing_engine/formula.py` — pure-Python `recommend()` with
      layered pressures (base + expiry + inventory + time-of-day −
      merchant-floor), clamps to [floor, retail], quarter-dollar
      rounding to match the existing API-2.0 service
- [x] `pricing_engine/anchors.py` — `lookup_anchor()` with region
      fallback (`US-FL-Hillsborough` → `US-FL` → `US`) and per-category
      source preference (retail prefers OFF/Apify; USDA wholesale
      applied last with category-specific markup — produce 2.0×, dairy
      1.5×, default 1.75×)
- [x] `pricing_engine/coefficients.py` — `load_latest()` with 10-min
      in-process cache (negative results cached too), region fallback
- [x] `jobs/seed_coefficients.py` — idempotent
      `ON CONFLICT (category, region, version) DO NOTHING` seed for all
      9 categories at country level (`US`). Three perishability tiers
      for expiry curves (perishable / semi / shelf-stable); per-category
      time-of-day curves (bakery peaks 10-12, dinner 17-20, etc.)
- [x] Test coverage — 33 new tests across 5 test files (curve interp,
      formula golden cases + clamps, source preference, region
      fallback, wholesale markup, tier hint, cache TTL, negative cache,
      seed idempotency, end-to-end round-trip via loader)
- [x] Run `jobs.seed_coefficients` live against Cloud SQL — applied
      2026-04-27, 9 rows at `region='US'`, `version=1`, `source='seed'`,
      idempotent re-run confirmed (0 new / 9 skipped)
- [x] Rewire `SurplusAS-API-2.0/services/pricing/` — vendored
      `pricing_engine` under `services/pricing/engine/` (Postgres-only
      slice; upstream pricing-intel repo stays the source of truth for
      dialect-agnostic logic). Rewrote `agent.py` to: regex-parse the
      listing → `lookup_anchor` → `load_latest` → `recommend()` → compose
      response with `applied_pressures` audit trail. Deleted
      `services/pricing/grounding.py`. Live verify against Cloud SQL:
      Tampa Bay bakery (anchor=$15 apify US-FL-Hillsborough → $8.50) and
      US produce (anchor $3.08 off → $2.25) both succeed. LLM call
      removed from this service entirely
- [ ] **Deploy & smoke-validate the rewired Pricing Service.** The
      existing smoke test asserts `_grounding_used is True` for `bakery`
      with default `partner_context.regulatory_region='US'`. Country-
      level apify anchors don't exist (only county-level Tampa Bay), so
      either update the test fixture to `US-FL-Hillsborough` or seed
      country-level apify rows by aggregating from county data
- [ ] LLM-rendered rationale (Phase 2.5). The current `reasoning` field
      is a deterministic explainer built from `applied_pressures`. A
      future revision can swap in a Gemini call for natural-language
      output without touching the formula
- [ ] Eval against Phase 0 hand-graded set
      (`evals/pricing_optimize.jsonl`) — blocked on Phase 0 grading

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
