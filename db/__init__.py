"""Database access for surplusAS-pricing-intel.

Two modes, picked by the `DRY_RUN` env var (or an explicit constructor arg):

    DRY_RUN=false  → Cloud SQL Postgres via cloud-sql-python-connector + asyncpg
                     (mirrors SurplusAS-API-2.0/shared/db.py)
    DRY_RUN=true   → local SQLite via aiosqlite, file at $DRY_RUN_SQLITE_PATH

Source modules in `ingest/` write through `db.reference_prices.upsert_many`,
which dispatches on dialect. Keeping the dialect branch inside the data
module (not at every call site) is the whole point of this package.
"""

from .connection import Dialect, acquire, close_pool, get_dialect

__all__ = ["Dialect", "acquire", "close_pool", "get_dialect"]
