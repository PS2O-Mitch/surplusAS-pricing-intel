# SurplusAS Pricing Intelligence — Reference Data + Formula + Feedback Loop

**Status:** Brainstorm output, ready to seed a new project under the PS2O org. Companion to (but separate from) `SurplusAS-API-2.0`.

## Context

SurplusAS-API-2.0 currently calls `gemini-2.5-flash` for `pricing_optimize` with a small grounding step that reads recent rows from `historical_sales`. The model reasons about price end-to-end, which produces three problems:

1. Accuracy is bounded by what the foundation model can guess about restaurant/grocery prices in arbitrary regions and categories — it has no real anchor.
2. Pricing decisions are not auditable: there is no way to defend "we recommended $4.50" beyond "the model said so."
3. There is no learning loop. Listings that expire unsold or sell instantly produce signal that today goes nowhere.

The original idea was to scrape restaurant data with Apify and fine-tune a Gemma 4 LoRA adapter per agent mode. Brainstorming pressure-tested that and found the higher-leverage architecture is **separation of concerns**:

- LLM does what LLMs are good at — parsing messy merchant input and rendering rationale.
- A deterministic **formula** does the math.
- A real **reference-price corpus** (Apify restaurant menus + public grocery datasets) anchors the math.
- A nightly **feedback loop** on the existing `outcomes` table refines the formula's coefficients over time.

Net: zero GPU cost, no fine-tuning, ships in weeks, and produces auditable + self-correcting pricing. The Apify investment is preserved; it just becomes a RAG/reference corpus rather than training data.

## Architecture

```
                ┌─────────────────────────────────────────────────────┐
                │  Reference price corpus  (refreshed quarterly)      │
                │  - Apify Google Maps menus → restaurant prices      │
                │  - Open Food Facts API   → grocery prices           │
                │  - USDA FoodData Central → US bulk commodity prices │
                │  → Cloud SQL: reference_prices                      │
                └─────────────────────────────────────────────────────┘
                                      ▼
┌───────────────────────────────────────────────────────────────────────┐
│  Pricing service (replaces / extends services/pricing in API-2.0)     │
│                                                                       │
│  1. LLM parse  → {category, region, units, retail, expiry_hours, …}  │
│  2. SQL lookup → reference_prices p25/p50/p75 for the cell           │
│  3. FORMULA    (deterministic):                                       │
│       discount = base[category]                                       │
│                + expiry_pressure(hours_left, category)                │
│                + inventory_pressure(units, normalized_demand)         │
│                + time_of_day_pressure(now, peak_hours[category])      │
│                − merchant_floor_pct                                   │
│       price = clamp( anchor × (1 − discount), merchant_floor, retail)│
│  4. LLM render → rationale + anomaly flags (e.g. retail seems high)  │
└───────────────────────────────────────────────────────────────────────┘
                                      ▼
┌───────────────────────────────────────────────────────────────────────┐
│  Feedback loop  (nightly Cloud Run job)                               │
│  Reads outcomes joined to listings:                                   │
│    sold_in_first_quarter_of_window   → price was too low              │
│    sold_in_last_quarter / expired    → price was too high             │
│    sold_in_middle                    → price was about right          │
│  Aggregates by (category, region) with outlier trimming.              │
│  Updates pricing_coefficients table read by the formula.              │
└───────────────────────────────────────────────────────────────────────┘
```

The same Apify corpus is also indexed for RAG into `listing_create` / `listing_enhance` / `listing_batch`: at inference, retrieve 3–5 similar menu items as few-shot anchors. That's a separate code path from pricing — same data, different consumer.

## Components

### 1. Reference price corpus

| Source                                                  | Coverage                                                    | License       | Mechanism                                            |
| ------------------------------------------------------- | ----------------------------------------------------------- | ------------- | ---------------------------------------------------- |
| Apify `compass/Google-Maps-Reviews-Scraper` and friends | Restaurants (prepared_meal, bakery, beverage, deli)         | Apify ToS     | Scheduled actor runs → GCS `raw/apify/<run-id>.json` |
| Open Food Facts API                                     | Grocery (produce, dairy, packaged_goods, frozen, mixed_bag) | ODbL          | Bulk download or per-product API                     |
| USDA FoodData Central                                   | US bulk commodity reference prices                          | Public domain | Bulk CSV download                                    |

Quarterly ingest job normalizes everything into:

```sql
reference_prices(
  id            bigserial primary key,
  category      text   not null,    -- one of the 9 SurplusAS categories
  region        text   not null,    -- ISO country or US state code
  tier          text,                -- cheap / mid / upscale (restaurants); single tier for grocery
  source        text   not null,    -- apify | off | usda
  p25           numeric not null,
  p50           numeric not null,
  p75           numeric not null,
  sample_count  int    not null,
  updated_at    timestamptz not null
)
```

Restaurant tier inferred from review price-level signals (`$`, `$$`, `$$$`). Grocery rolls up to a single tier per region.

### 2. Pricing formula

Implemented as a pure Python module so it's unit-testable without LLM or DB:

```python
# pricing_engine/formula.py
def recommend(
    *, category: str, region: str, units: int,
    retail_value: float, hours_until_expiry: float,
    now_hour: int, coeffs: Coefficients
) -> Recommendation:
    ...
```

Initial coefficients seeded from industry rules of thumb:

- `base[bakery] = 0.40`, `base[prepared_meal] = 0.35`, `base[produce] = 0.25`, etc.
- `expiry_pressure`: piecewise linear, ~0% at full window, +25–40% in last 2 hours (steeper for perishables).
- `inventory_pressure`: log curve in units; 1 unit = 0%, 50 units = +10%.
- `time_of_day_pressure`: derived from category peak hours; bakery is positive late morning, dinner is positive 6–8pm.
- `merchant_floor_pct`: read from partner_context, default 10%.

Output is `{recommended_price, recommended_discount_pct, anchor_p50, applied_pressures: {...}, formula_version}`. The `applied_pressures` map is the audit trail.

### 3. Feedback loop

Nightly Cloud Run job (`jobs/feedback_loop`) processing the prior 7 days:

1. Join `outcomes` to `listings` on `listing_id` to recover (category, region, recommended_price, retail_value, pickup_window).
2. Compute `time_to_sale_pct` = elapsed / window_total for `sale_completed`.
3. Bucket outcomes per (category, region):
   - sold in first 25% of window → "too cheap" (lift discount down)
   - sold in last 25% / expired → "too expensive" (push discount up)
   - middle 50% → "right"
4. Trimmed-mean adjustment per coefficient, capped at ±5 percentage-points per night to prevent thrash.
5. Writes new row to `pricing_coefficients` (versioned, never UPDATE in place — full audit trail).

```sql
pricing_coefficients(
  id            bigserial primary key,
  category      text   not null,
  region        text   not null,
  version       int    not null,
  base_discount numeric not null,
  expiry_curve  jsonb   not null,
  inventory_curve jsonb not null,
  time_of_day_curve jsonb not null,
  effective_at  timestamptz not null,
  source        text   not null    -- 'seed' | 'nightly_v1' | 'manual'
)
```

The pricing service reads the latest version per (category, region) at process start and on a 10-minute refresh.

### 4. RAG into write-side modes

Same Apify corpus, indexed into Vertex AI Vector Search (or pgvector on the existing Cloud SQL — start simple). At inference, `listing_create` retrieves the 3–5 nearest menu items by embedding similarity and injects them as few-shot examples in the prompt. No formula — these modes stay LLM-driven.

This is a small extension, not a separate service. Lives in `services/listing/rag.py` in API-2.0.

### 5. Eval sets

Before any of this ships, build hand-graded eval sets per mode:

- `evals/pricing_optimize.jsonl` — 200 production examples, with the "right" recommended price as judged by domain expert (or post-hoc from outcomes).
- `evals/listing_create.jsonl` — 200 production examples graded for schema correctness and listing quality.
- Run nightly against the deployed services. Track regression in the same Cloud Trace project as runtime.

This is the gate. Nothing ships without an eval delta.

## Repo structure (new project)

```
surplus-pricing-intel/                     # PS2O org, new repo
├── ingest/
│   ├── apify_client.py        # actor runs, paginated pulls, GCS upload
│   ├── open_food_facts.py
│   ├── usda_fdc.py
│   └── normalize.py           # raw → reference_prices rows
├── pricing_engine/
│   ├── formula.py             # pure Python, unit-tested
│   ├── coefficients.py        # load/cache from DB
│   └── schemas.py             # Pydantic
├── jobs/
│   └── feedback_loop.py       # nightly Cloud Run job
├── rag/
│   └── index.py               # build vector index from Apify corpus
├── evals/
│   ├── runner.py
│   ├── pricing_optimize.jsonl
│   └── listing_create.jsonl
├── infra/
│   └── terraform/             # GCS bucket, Cloud Run job, schedule
└── README.md
```

The pricing service in `SurplusAS-API-2.0` (`services/pricing/`) is updated to call into `pricing_engine.formula` and `coefficients` rather than running its current LLM-end-to-end approach. That update is a small PR against API-2.0; the bulk of work is in the new repo.

## Phases

1. **Phase 0 — Eval sets.** Hand-grade 200 production examples each for `pricing_optimize` and `listing_create`. No code changes yet.
2. **Phase 1 — Reference corpus.** Apify + Open Food Facts + USDA ingest, `reference_prices` table populated, quarterly refresh job scheduled.
3. **Phase 2 — Formula + seed coefficients.** `pricing_engine` module landed with industry-default coefficients. API-2.0 pricing service rewired to use it. Eval against Phase 0 set.
4. **Phase 3 — Feedback loop.** Nightly job writes new `pricing_coefficients` rows. Run shadow (read but don't apply) for 2 weeks before promoting.
5. **Phase 4 — RAG into listing_create.** Vector index built from Apify corpus, retrieval injected into listing prompts. Eval against Phase 0 set.
6. **Phase 5 — Decide on fine-tuning.** With real eval numbers in hand, pick at most one mode where the gap justifies a LoRA. Default expectation: no fine-tunes ship.

## Risks

1. **Cold-start outcomes data** — feedback loop has nothing to learn from until ~1k outcomes per (category, region) cell. Phase 3 starts in shadow mode; seed coefficients dominate for months.
2. **Survivor bias** — every listing must produce an outcome record. Audit current capture in API-2.0 before Phase 3; fix any silent drops.
3. **Outlier merchants** — one big merchant's promo can skew aggregates. Trimmed-mean at the aggregation step, plus per-merchant capping.
4. **Per-merchant pricing fairness** — defer per-merchant coefficients until legal review for relevant regulatory_regions.
5. **Formula brittleness on edge cases** — catering trays, mixed bags, restaurant-grade vs consumer-grade. Anomaly flags route those back to LLM-driven fallback.
6. **Apify ToS / cost** — sanctioned source but per-result pricing. Budget caps in the ingest job; alerting on spend.

## Verification

- **Unit tests** on `pricing_engine.formula` covering each pressure curve + boundary cases (retail = $0, expiry < 0, units > 1000).
- **Integration test**: synthetic listing → formula → expected price within tolerance.
- **Eval harness**: `evals/runner.py` runs all eval cases against deployed `services/pricing` and compares to the graded recommendation. CI fails on regression > 5%.
- **Shadow-mode comparison** for the feedback loop: log proposed coefficient deltas for 2 weeks before applying, review by human.
- **End-to-end smoke**: existing `tests/smoke_test_modes.py::test_pricing_optimize_via_a2a` continues to pass against the rewired service.

## Critical files to modify or create

**New repo (`surplus-pricing-intel`):** all files under the structure above.

**Existing API-2.0 repo:**

- `services/pricing/agent.py` — replace LLM-end-to-end with: parse → call `pricing_engine.formula.recommend()` → render rationale.
- `services/pricing/grounding.py` — superseded by `reference_prices` query; deprecate after migration.
- `shared/db_schema.sql` — add `reference_prices`, `pricing_coefficients` (or migrate to dedicated migrations dir).
- `services/listing/rag.py` (new) — Phase 4 retrieval layer.

## Open decisions for the new project's first session

- Vector store choice: pgvector on existing Cloud SQL vs. Vertex AI Vector Search. (Start with pgvector — one less moving piece.)
- Coefficient adjustment algorithm: trimmed-mean nightly vs. Bayesian online. (Start trimmed-mean; migrate later only if needed.)
- Restaurant tier inference: review-derived `$/$$/$$$` heuristic vs. price-percentile-within-region. (Start with the heuristic; revisit if tier signal is weak.)
