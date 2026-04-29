# Single dedicated workload SA per the user's call. Same identity is used
# by Cloud Scheduler to invoke the jobs (run.invoker on each job below) —
# acceptable simplification given scale; split into a separate scheduler
# SA later if the blast radius grows.

resource "google_service_account" "jobs" {
  project      = var.project_id
  account_id   = local.service_account_id
  display_name = "surplusAS pricing-intel refresh jobs"
  description  = "Workload identity for Cloud Run jobs (refresh_apify | refresh_off | refresh_nass) and the Cloud Scheduler triggers that invoke them."
}

resource "google_project_iam_member" "jobs_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_storage_bucket_iam_member" "jobs_bucket_writer" {
  bucket = google_storage_bucket.raw_landing.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_secret_manager_secret_iam_member" "jobs_apify_token" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.apify_token.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_secret_manager_secret_iam_member" "jobs_usda_nass_api_key" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.usda_nass_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_secret_manager_secret_iam_member" "jobs_db_password" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.db_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.jobs.email}"
}

# Same SA invokes each job from Cloud Scheduler. Scoped per-job rather
# than at the project level so a misconfigured trigger can't accidentally
# reach unrelated Cloud Run jobs in this project.
resource "google_cloud_run_v2_job_iam_member" "scheduler_invoke_apify" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.refresh_apify.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_invoke_off" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.refresh_off.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_invoke_nass" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.refresh_nass.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.jobs.email}"
}
