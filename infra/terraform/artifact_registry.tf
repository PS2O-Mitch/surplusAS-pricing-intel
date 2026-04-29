resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = "pricing-intel"
  description   = "Container images for surplusAS-pricing-intel refresh jobs"
  format        = "DOCKER"

  labels = {
    component = "pricing-intel"
  }

  depends_on = [google_project_service.enabled]
}
