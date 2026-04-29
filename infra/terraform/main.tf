provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  service_account_id = "pricing-intel-jobs"

  # Image URI used by all three Cloud Run jobs.
  image_uri = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}/pricing-intel:${var.image_tag}"

  # Common env block applied to every job. Per-job env adds the secret refs.
  common_env = {
    GOOGLE_CLOUD_PROJECT  = var.project_id
    GOOGLE_CLOUD_LOCATION = var.region
    CLOUD_SQL_INSTANCE    = var.cloud_sql_instance
    DB_NAME               = var.db_name
    DB_USER               = var.db_user
    DB_PRIVATE_IP         = "false"
    GCS_BUCKET            = var.raw_landing_bucket_name
    DRY_RUN               = "false"
  }

  required_services = [
    "run.googleapis.com",
    "cloudscheduler.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com",
    "iamcredentials.googleapis.com",
  ]
}

resource "google_project_service" "enabled" {
  for_each           = toset(local.required_services)
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}
