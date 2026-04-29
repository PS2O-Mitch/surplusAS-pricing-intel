# Terraform — surplusAS-pricing-intel

Infra-as-code for the Phase 1 reference-data refresh stack:

- Dedicated workload SA `pricing-intel-jobs@…` (Cloud SQL Client, GCS
  object admin on the landing bucket, Secret Manager accessor on the
  three secrets, `run.invoker` per Cloud Run job).
- Artifact Registry Docker repo `pricing-intel`.
- GCS landing bucket `ps2o-surplusas-pricing-intel` (already exists —
  imported on first apply).
- Three Secret Manager secrets: `apify-token`, `usda-nass-api-key`,
  `pricing-intel-db-password` (terraform creates empty; operator
  populates versions out-of-band).
- Three Cloud Run v2 jobs (`refresh_apify`, `refresh_off`,
  `refresh_nass`) sharing one container image.
- Three Cloud Scheduler triggers firing the jobs quarterly (06:00 UTC
  on the 1st of Jan/Apr/Jul/Oct).

Cloud SQL is reused from `SurplusAS-API-2.0`; not provisioned here.

## First-time apply

```bash
cd infra/terraform

terraform init

# The GCS bucket already exists; bring it under terraform management.
terraform import google_storage_bucket.raw_landing ps2o-surplusas-pricing-intel

# Build + push the image before plan, since the jobs reference a tagged URI.
gcloud auth configure-docker us-central1-docker.pkg.dev
docker build -t us-central1-docker.pkg.dev/ps2o-surplusas-api/pricing-intel/pricing-intel:v1 ../..
docker push   us-central1-docker.pkg.dev/ps2o-surplusas-api/pricing-intel/pricing-intel:v1

terraform plan
terraform apply
```

After apply, populate the three secret versions:

```bash
PROJECT=ps2o-surplusas-api
echo -n "$APIFY_TOKEN"        | gcloud secrets versions add apify-token              --data-file=- --project=$PROJECT
echo -n "$USDA_NASS_API_KEY"  | gcloud secrets versions add usda-nass-api-key        --data-file=- --project=$PROJECT
echo -n "$DB_PASSWORD"        | gcloud secrets versions add pricing-intel-db-password --data-file=- --project=$PROJECT
```

Smoke-test by triggering a job manually:

```bash
gcloud run jobs execute pricing-intel-refresh-off --region=us-central1 --wait
```

## Subsequent releases

1. Build + push a new image tag (e.g. `v2`).
2. Bump `image_tag` in `terraform.tfvars` (or pass `-var image_tag=v2`).
3. `terraform apply` — Cloud Run picks up the new image; next scheduler
   tick runs the new code.

## Notes

- Single SA covers both workload identity and scheduler invocation.
  Acceptable simplification at this scale; split if blast radius grows.
- `image_tag` is intentionally not `:latest` — pinned tags make
  rollbacks explicit.
- Apify free-tier budget can stall a quarterly run (see OPEN_ITEMS).
  Failed jobs surface in Cloud Run job execution history; no separate
  alerting yet.
