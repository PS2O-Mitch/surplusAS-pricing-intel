# Quarterly triggers for the three refresh jobs. Cloud Scheduler hits
# the Cloud Run Admin API `:run` endpoint with an OAuth token from the
# workload SA (which has run.invoker on each job, scoped per-job in
# iam.tf). The API returns immediately once the execution is queued;
# the actual job runs async with timeout = var.job_timeout_seconds.

locals {
  scheduler_jobs = {
    apify = {
      job_resource = google_cloud_run_v2_job.refresh_apify
      description  = "Quarterly Apify Google Maps restaurant pull"
    }
    off = {
      job_resource = google_cloud_run_v2_job.refresh_off
      description  = "Quarterly Open Food Facts grocery pull"
    }
    nass = {
      job_resource = google_cloud_run_v2_job.refresh_nass
      description  = "Quarterly USDA NASS wholesale pull"
    }
  }
}

resource "google_cloud_scheduler_job" "refresh" {
  for_each = local.scheduler_jobs

  name             = "${each.value.job_resource.name}-quarterly"
  project          = var.project_id
  region           = var.region
  schedule         = var.quarterly_schedule
  time_zone        = var.scheduler_time_zone
  description      = each.value.description
  attempt_deadline = "320s"

  retry_config {
    retry_count          = 1
    min_backoff_duration = "60s"
    max_backoff_duration = "300s"
  }

  http_target {
    http_method = "POST"
    uri         = "https://${var.region}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${var.project_id}/jobs/${each.value.job_resource.name}:run"

    oauth_token {
      service_account_email = google_service_account.jobs.email
    }
  }

  depends_on = [google_project_service.enabled]
}
