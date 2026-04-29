-- 001_reference_prices.sql
-- Anchor-price corpus populated by the Phase 1 ingest pipeline.
-- One row per (category, region, tier, source) cell, refreshed quarterly.
-- Schema is verbatim from surplusAS-Intelligence-Reference.md ("Reference price corpus").

-- region convention (extension of the design doc):
--   <ISO country>                    e.g. US, GB
--   <ISO country>-<subdivision>      e.g. US-FL  (state)
--   <ISO country>-<state>-<County>   e.g. US-FL-Hillsborough
-- Lookups walk the chain most-specific → country (Phase 2:
-- pricing_engine.anchors.region_fallback_chain). Apify rows land at
-- county granularity, OFF at country, NASS at state.
CREATE TABLE IF NOT EXISTS reference_prices (
    id            BIGSERIAL PRIMARY KEY,
    category      TEXT        NOT NULL,           -- one of the 9 SurplusAS categories
    region        TEXT        NOT NULL,           -- ISO country, US-<state>, or US-<state>-<County>
    tier          TEXT,                           -- cheap | mid | upscale (restaurants); 'wholesale' for NASS; single tier for OFF grocery
    source        TEXT        NOT NULL,           -- apify | off | usda
    p25           NUMERIC     NOT NULL,
    p50           NUMERIC     NOT NULL,
    p75           NUMERIC     NOT NULL,
    sample_count  INT         NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL
);

-- The pricing service looks up by (category, region) and prefers a tier match.
CREATE INDEX IF NOT EXISTS reference_prices_lookup_idx
    ON reference_prices (category, region, tier);

-- Quarterly ingest replaces rows for a given (category, region, tier, source)
-- cell rather than appending. Enforce uniqueness so an upsert is well-defined.
CREATE UNIQUE INDEX IF NOT EXISTS reference_prices_cell_uidx
    ON reference_prices (category, region, COALESCE(tier, ''), source);
