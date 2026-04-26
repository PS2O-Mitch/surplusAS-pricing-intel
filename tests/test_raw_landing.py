"""Dry-run path of raw_landing — landing payloads on the local filesystem.

The GCS path needs `google-cloud-storage` + a real bucket; covered by an
integration test (not yet wired). The dry-run path is what every CI run
hits, so it gets the unit-test love.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ingest.raw_landing import land


@pytest.fixture
def _dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.chdir(tmp_path)
    return tmp_path


async def test_land_writes_json_under_tmp_raw_source(_dry_run: Path) -> None:
    payload = {"category": "bakery", "items": [{"price": 4.0}]}
    path = await land(source="off", payload=payload)

    on_disk = Path(path)
    assert on_disk.is_file()
    assert on_disk.resolve().parent == (_dry_run / "tmp" / "raw" / "off").resolve()
    assert on_disk.suffix == ".json"
    assert json.loads(on_disk.read_text(encoding="utf-8")) == payload


async def test_land_run_id_collision_resistant(_dry_run: Path) -> None:
    """Two back-to-back lands should produce different filenames so a
    second call doesn't overwrite the first. The run-id includes a UUID
    suffix specifically to defend against same-second collisions."""
    a = await land(source="usda", payload={"a": 1})
    b = await land(source="usda", payload={"b": 2})
    assert a != b


async def test_land_requires_gcs_bucket_in_prod_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.delenv("GCS_BUCKET", raising=False)
    with pytest.raises(RuntimeError, match="GCS_BUCKET"):
        await land(source="off", payload={})
    # Sanity: env didn't leak from earlier tests.
    assert os.environ.get("GCS_BUCKET") is None
