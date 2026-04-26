# Terraform

Infra-as-code for surplusAS-pricing-intel. Empty until Phase 1 ingest is
running and Phase 3 needs the nightly Cloud Run job scheduled. Targets:

- GCS bucket `$GCS_BUCKET` for raw ingest payloads (Phase 1).
- Cloud Run job `feedback_loop` + Cloud Scheduler trigger (Phase 3).
- Quarterly Cloud Scheduler trigger for the ingest CLI (Phase 1, after
  initial seed).

Cloud SQL is reused from the existing SurplusAS-API-2.0 instance; not
provisioned here.
