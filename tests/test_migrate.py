"""Migration CLI exercises the schema init path against an in-memory SQLite.

Live Cloud SQL is covered by manual smoke; here we just confirm the
script wires init_schema correctly and exits 0 when both tables land.
"""

from __future__ import annotations

import pytest

from jobs import migrate


def test_migrate_main_returns_zero_in_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DRY_RUN_SQLITE_PATH", ":memory:")
    rc = migrate.main()
    assert rc == 0
