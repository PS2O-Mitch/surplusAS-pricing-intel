output "service_account_email" {
  description = "Workload SA email — grant additional roles here if a refresh job needs new GCP access."
  value       = google_service_account.jobs.email
}

output "image_uri" {
  description = "Tagged container image URI consumed by all three jobs. Build/push to this URI before terraform apply."
  value       = local.image_uri
}

output "artifact_registry_repository" {
  description = "Artifact Registry repo path for docker push."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "raw_landing_bucket" {
  description = "GCS bucket holding raw ingest payloads."
  value       = google_storage_bucket.raw_landing.name
}

output "secret_ids" {
  description = "Secret Manager secret IDs the jobs read at runtime. Populate versions out-of-band before invoking."
  value = {
    apify_token       = google_secret_manager_secret.apify_token.secret_id
    usda_nass_api_key = google_secret_manager_secret.usda_nass_api_key.secret_id
    db_password       = google_secret_manager_secret.db_password.secret_id
  }
}

output "cloud_run_job_names" {
  description = "Names of the three Cloud Run jobs."
  value = {
    apify = google_cloud_run_v2_job.refresh_apify.name
    off   = google_cloud_run_v2_job.refresh_off.name
    nass  = google_cloud_run_v2_job.refresh_nass.name
  }
}

output "scheduler_job_names" {
  description = "Names of the three Cloud Scheduler triggers."
  value       = { for k, v in google_cloud_scheduler_job.refresh : k => v.name }
}
