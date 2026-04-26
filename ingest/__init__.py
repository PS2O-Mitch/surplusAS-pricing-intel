"""Reference-price ingest (Phase 1).

Pulls raw price observations from Apify (restaurants), Open Food Facts
(grocery), and USDA FoodData Central (US bulk commodities) into the
`reference_prices` table. Source modules land raw payloads in GCS;
`normalize` rolls them up to (category, region, tier) p25/p50/p75 rows.
"""
