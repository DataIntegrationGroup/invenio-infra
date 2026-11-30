output "state_bucket" {
  description = "Use this as the `bucket` in each stack's backend config."
  value       = google_storage_bucket.tfstate.name
}

# GitHub repository variables for the plan/deploy workflows (docs/software-factory.md).
output "github_actions_variables" {
  description = "Set these as GitHub Actions repository variables (Settings > Secrets and variables > Actions > Variables)."
  value = local.ci_enabled ? {
    GCP_WORKLOAD_IDENTITY_PROVIDER = google_iam_workload_identity_pool_provider.github[0].name
    GCP_PLAN_SERVICE_ACCOUNT       = google_service_account.ci["plan"].email
    GCP_DEPLOY_SERVICE_ACCOUNT     = google_service_account.ci["deploy"].email
    TF_STATE_BUCKET                = google_storage_bucket.tfstate.name
    GCP_PROJECT_ID                 = var.project_id
  } : null
}
