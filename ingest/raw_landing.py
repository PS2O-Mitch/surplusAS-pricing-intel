"""Land a raw ingest payload to durable storage.

Production: writes to `gs://$GCS_BUCKET/raw/<source>/<run_id>.json`. The
raw payload is the audit trail — if a downstream normalize bug is found,
re-running normalize against the landed JSON must reproduce the issue
without re-hitting the upstream API.

Dry-run (`DRY_RUN=true`): writes to `./tmp/raw/<source>/<run_id>.json`
so the same write path can be exercised without GCP creds.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger("pricing_intel.ingest.raw_landing")


def _new_run_id(source: str) -> str:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}-{source}-{uuid.uuid4().hex[:8]}"


def _is_dry_run() -> bool:
    return os.environ.get("DRY_RUN", "").lower() == "true"


async def land(*, source: str, payload: Any, run_id: str | None = None) -> str:
    """Write a JSON-serialisable payload. Returns the storage path.

    Path semantics:
      - dry-run: filesystem path under ./tmp/raw/<source>/
      - prod:    gs:// URI under gs://$GCS_BUCKET/raw/<source>/
    """
    rid = run_id or _new_run_id(source)
    blob = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")

    if _is_dry_run():
        local = Path("./tmp/raw") / source / f"{rid}.json"
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(blob)
        log.info("raw_landing.write", mode="dry_run", path=str(local), bytes=len(blob))
        return str(local)

    bucket = os.environ.get("GCS_BUCKET")
    if not bucket:
        raise RuntimeError("GCS_BUCKET must be set when DRY_RUN is not 'true'")

    # Import lazily so the dry-run path doesn't require the GCS SDK.
    from google.cloud import storage  # type: ignore[attr-defined]

    client = storage.Client()
    object_name = f"raw/{source}/{rid}.json"
    blob_ref = client.bucket(bucket).blob(object_name)
    blob_ref.upload_from_string(blob, content_type="application/json")
    uri = f"gs://{bucket}/{object_name}"
    log.info("raw_landing.write", mode="gcs", uri=uri, bytes=len(blob))
    return uri
