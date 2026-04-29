# GCS landing bucket for raw ingest payloads.
#
# This bucket already exists (provisioned 2026-04-27 via gcloud per
# OPEN_ITEMS Phase 1 go-live). Terraform manages it from this point
# forward; on first run, import it before applying:
#
#   terraform import google_storage_bucket.raw_landing \
#     ps2o-surplusas-pricing-intel
#
# After import the plan should show no destructive diffs against the
# settings below — uniform IAM, US-CENTRAL1, no lifecycle rules.

resource "google_storage_bucket" "raw_landing" {
  name                        = var.raw_landing_bucket_name
  project                     = var.project_id
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  force_destroy               = false

  labels = {
    component = "pricing-intel"
    purpose   = "raw-ingest-landing"
  }

  versioning {
    enabled = false
  }
}
