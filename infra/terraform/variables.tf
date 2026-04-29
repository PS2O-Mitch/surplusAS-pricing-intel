variable "project_id" {
  description = "GCP project hosting the pricing-intel resources. Reuses the SurplusAS-API-2.0 project per the design doc."
  type        = string
  default     = "ps2o-surplusas-api"
}

variable "region" {
  description = "Region for Cloud Run jobs, Artifact Registry, and Cloud Scheduler."
  type        = string
  default     = "us-central1"
}

variable "raw_landing_bucket_name" {
  description = "Name of the GCS bucket holding raw ingest payloads. Already exists; terraform expects an `import` before plan/apply."
  type        = string
  default     = "ps2o-surplusas-pricing-intel"
}

variable "cloud_sql_instance" {
  description = "Cloud SQL connection name (project:region:instance). Workload connects via cloud-sql-python-connector — no socket attach needed."
  type        = string
  default     = "ps2o-surplusas-api:us-central1:surplusas-db"
}

variable "db_name" {
  description = "Postgres database name on the shared Cloud SQL instance."
  type        = string
  default     = "surplusas"
}

variable "db_user" {
  description = "Database role used by the refresh jobs."
  type        = string
  default     = "surplusas_app"
}

variable "image_tag" {
  description = "Container image tag deployed to all three jobs. Bump on each release; pinned tag (not :latest) so rollbacks are explicit."
  type        = string
  default     = "v1"
}

variable "quarterly_schedule" {
  description = "Cron schedule for the quarterly refresh jobs. Default: 06:00 UTC on the 1st of Jan/Apr/Jul/Oct."
  type        = string
  default     = "0 6 1 */3 *"
}

variable "scheduler_time_zone" {
  description = "IANA time zone for the Cloud Scheduler triggers."
  type        = string
  default     = "Etc/UTC"
}

variable "job_timeout_seconds" {
  description = "Per-execution timeout for each Cloud Run job. 1h covers a worst-case Apify pull; OFF and NASS finish in minutes."
  type        = number
  default     = 3600
}
