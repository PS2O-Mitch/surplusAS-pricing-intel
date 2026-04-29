# Secret Manager entries. Terraform creates the empty Secret resource;
# operator populates versions out-of-band so values never land in tfstate:
#
#   echo -n "$APIFY_TOKEN" | gcloud secrets versions add apify-token \
#     --data-file=- --project=$PROJECT_ID
#
# (Same pattern for the other two.)

resource "google_secret_manager_secret" "apify_token" {
  project   = var.project_id
  secret_id = "apify-token"

  labels = {
    component = "pricing-intel"
    consumer  = "refresh-apify"
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret" "usda_nass_api_key" {
  project   = var.project_id
  secret_id = "usda-nass-api-key"

  labels = {
    component = "pricing-intel"
    consumer  = "refresh-nass"
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret" "db_password" {
  project   = var.project_id
  secret_id = "pricing-intel-db-password"

  labels = {
    component = "pricing-intel"
    consumer  = "all-jobs"
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled]
}
