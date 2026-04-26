-- 002_pricing_coefficients.sql
-- Versioned, append-only coefficient table that the Phase 2 formula reads
-- and the Phase 3 nightly feedback loop writes new rows into. NEVER UPDATE
-- a row in place — that would break the audit trail (guardrail #4 in
-- CLAUDE.md). Schema is verbatim from surplusAS-Intelligence-Reference.md
-- ("Feedback loop").

CREATE TABLE IF NOT EXISTS pricing_coefficients (
    id                BIGSERIAL PRIMARY KEY,
    category          TEXT        NOT NULL,
    region            TEXT        NOT NULL,
    version           INT         NOT NULL,
    base_discount     NUMERIC     NOT NULL,
    expiry_curve      JSONB       NOT NULL,
    inventory_curve   JSONB       NOT NULL,
    time_of_day_curve JSONB       NOT NULL,
    effective_at      TIMESTAMPTZ NOT NULL,
    source            TEXT        NOT NULL          -- 'seed' | 'nightly_v1' | 'manual'
);

-- The pricing service reads "the latest version per (category, region)" at
-- process start and on a 10-minute refresh, so the lookup index orders by
-- effective_at DESC.
CREATE INDEX IF NOT EXISTS pricing_coefficients_latest_idx
    ON pricing_coefficients (category, region, effective_at DESC);

-- One version-number space per (category, region). The feedback-loop job
-- selects MAX(version)+1 when appending.
CREATE UNIQUE INDEX IF NOT EXISTS pricing_coefficients_version_uidx
    ON pricing_coefficients (category, region, version);
