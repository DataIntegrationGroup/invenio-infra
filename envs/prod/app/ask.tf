# "Ask the library" (image/site/nmbgmr_site/ask.py): the Invenio pods call Gemini on
# Vertex AI with their own identity. The chart's pods run as the namespace's "default"
# Kubernetes service account; GKE Workload Identity (always on in Autopilot) lets IAM
# grant that account a role directly, with no Google service account or key.

data "google_project" "this" {}

resource "google_project_service" "aiplatform" {
  count              = var.ask_enabled ? 1 : 0
  service            = "aiplatform.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_iam_member" "ask_vertex_user" {
  count   = var.ask_enabled ? 1 : 0
  project = data.google_project.this.project_id
  role    = "roles/aiplatform.user"
  member  = join("/", [
    "principal://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global",
    "workloadIdentityPools/${data.google_project.this.project_id}.svc.id.goog",
    "subject/ns/${var.namespace}/sa/default",
  ])

  depends_on = [google_project_service.aiplatform]
}

locals {
  ask_config = var.ask_enabled ? merge(
    {
      # Invenio reads INVENIO_* env vars as Python literals.
      INVENIO_NMBGMR_ASK_ENABLED     = "True"
      INVENIO_NMBGMR_ASK_DAILY_LIMIT = tostring(var.ask_daily_limit)
    },
    length(var.ask_models) == 0 ? {} : { INVENIO_NMBGMR_ASK_MODELS = jsonencode(var.ask_models) },
  ) : {}
}
