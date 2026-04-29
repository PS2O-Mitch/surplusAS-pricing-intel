# Three Cloud Run v2 jobs sharing one container image. Each job pins
# the entrypoint via args=["-m", "jobs.refresh_<source>"] and gets only
# the secrets it actually consumes.

resource "google_cloud_run_v2_job" "refresh_apify" {
  name     = "pricing-intel-refresh-apify"
  project  = var.project_id
  location = var.region

  labels = {
    component = "pricing-intel"
    source    = "apify"
  }

  template {
    template {
      service_account = google_service_account.jobs.email
      max_retries     = 1
      timeout         = "${var.job_timeout_seconds}s"

      containers {
        image   = local.image_uri
        command = ["python"]
        args    = ["-m", "jobs.refresh_apify"]

        dynamic "env" {
          for_each = local.common_env
          content {
            name  = env.key
            value = env.value
          }
        }

        env {
          name = "APIFY_TOKEN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.apify_token.secret_id
              version = "latest"
            }
          }
        }

        env {
          name = "DB_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_password.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled,
    google_artifact_registry_repository.images,
  ]
}

resource "google_cloud_run_v2_job" "refresh_off" {
  name     = "pricing-intel-refresh-off"
  project  = var.project_id
  location = var.region

  labels = {
    component = "pricing-intel"
    source    = "off"
  }

  template {
    template {
      service_account = google_service_account.jobs.email
      max_retries     = 1
      timeout         = "${var.job_timeout_seconds}s"

      containers {
        image   = local.image_uri
        command = ["python"]
        args    = ["-m", "jobs.refresh_off"]

        dynamic "env" {
          for_each = local.common_env
          content {
            name  = env.key
            value = env.value
          }
        }

        env {
          name = "DB_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_password.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled,
    google_artifact_registry_repository.images,
  ]
}

resource "google_cloud_run_v2_job" "refresh_nass" {
  name     = "pricing-intel-refresh-nass"
  project  = var.project_id
  location = var.region

  labels = {
    component = "pricing-intel"
    source    = "nass"
  }

  template {
    template {
      service_account = google_service_account.jobs.email
      max_retries     = 1
      timeout         = "${var.job_timeout_seconds}s"

      containers {
        image   = local.image_uri
        command = ["python"]
        args    = ["-m", "jobs.refresh_nass"]

        dynamic "env" {
          for_each = local.common_env
          content {
            name  = env.key
            value = env.value
          }
        }

        env {
          name = "USDA_NASS_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.usda_nass_api_key.secret_id
              version = "latest"
            }
          }
        }

        env {
          name = "DB_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_password.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled,
    google_artifact_registry_repository.images,
  ]
}
