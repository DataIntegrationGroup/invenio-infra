# GitHub Actions -> GCP without keys (Workload Identity Federation), for the software
# factory's plan and deploy workflows (docs/software-factory.md).
#
# It lives in bootstrap, not the platform stack, on purpose: the deploy identity can change
# project IAM, so it must not be able to rewrite its own trust. A human applies this.
#
# Off until var.github_repository is set. Each GitHub *environment* maps to one service
# account, and the provider only accepts tokens from that repository:
#
#   terraform-plan-pr  (any branch, required reviewers)  -> ci-plan
#   terraform-plan     (main only, no reviewers)         -> ci-plan
#   production         (main only, required reviewers)   -> ci-deploy
#
# The coding agent's workflow (claude.yml) uses no environment, so it gets neither.

locals {
  ci_enabled = var.github_repository != null

  # Plan reads state and the tfvars secrets, and state holds the DB password and HMAC key,
  # so ci-plan is a secret reader in practice. That is why a PR plan needs a reviewer.
  ci_plan_roles = [
    "roles/viewer",
    "roles/iam.securityReviewer",
    "roles/secretmanager.secretAccessor",
    "roles/container.viewer",
  ]

  # Enough to apply both stacks and submit the Cloud Build image build. projectIamAdmin
  # makes this owner-equivalent; the production environment's reviewers are the control.
  ci_deploy_roles = [
    "roles/editor",
    "roles/resourcemanager.projectIamAdmin",
    "roles/iam.serviceAccountAdmin",
    "roles/iam.serviceAccountUser",
    "roles/secretmanager.admin",
    "roles/container.admin",
    "roles/storage.admin",
    "roles/cloudbuild.builds.editor",
    "roles/servicenetworking.networksAdmin",
  ]

  ci_envs = {
    "terraform-plan-pr" = "plan"
    "terraform-plan"    = "plan"
    "production"        = "deploy"
  }

  # tfvars are gitignored; CI reads them from these secrets (scripts/ci_tfvars.sh).
  ci_tfvars_secrets = {
    platform = "invenio-tfvars-platform"
    app      = "invenio-tfvars-app"
  }
}

resource "google_project_service" "ci" {
  for_each = local.ci_enabled ? toset(["iamcredentials.googleapis.com", "sts.googleapis.com"]) : toset([])

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_iam_workload_identity_pool" "github" {
  count = local.ci_enabled ? 1 : 0

  project                   = var.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"

  depends_on = [google_project_service.ci]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  count = local.ci_enabled ? 1 : 0

  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC"

  attribute_mapping = {
    "google.subject"         = "assertion.sub"
    "attribute.repository"   = "assertion.repository"
    "attribute.environment"  = "assertion.environment"
    "attribute.ref"          = "assertion.ref"
    "attribute.event_name"   = "assertion.event_name"
    "attribute.repo_env_key" = "assertion.repository + '/' + assertion.environment"
  }

  # Only this repository's workflows, and only jobs that run in a GitHub environment.
  attribute_condition = "assertion.repository == '${var.github_repository}' && has(assertion.environment)"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "ci" {
  for_each = local.ci_enabled ? toset(["plan", "deploy"]) : toset([])

  project      = var.project_id
  account_id   = "ci-${each.key}"
  display_name = "GitHub Actions: terraform ${each.key} (docs/software-factory.md)"
}

resource "google_project_iam_member" "ci_plan" {
  for_each = local.ci_enabled ? toset(local.ci_plan_roles) : toset([])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.ci["plan"].email}"
}

# container.viewer cannot read Kubernetes Secrets, and the app stack's plan refreshes some
# (and Helm keeps release state in Secrets).
resource "google_project_iam_custom_role" "ci_plan_k8s_secrets" {
  count = local.ci_enabled ? 1 : 0

  project     = var.project_id
  role_id     = "ciPlanKubernetesSecrets"
  title       = "CI plan: read Kubernetes Secrets"
  permissions = ["container.secrets.get", "container.secrets.list"]
}

resource "google_project_iam_member" "ci_plan_k8s_secrets" {
  count = local.ci_enabled ? 1 : 0

  project = var.project_id
  role    = google_project_iam_custom_role.ci_plan_k8s_secrets[0].id
  member  = "serviceAccount:${google_service_account.ci["plan"].email}"
}

resource "google_project_iam_member" "ci_deploy" {
  for_each = local.ci_enabled ? toset(local.ci_deploy_roles) : toset([])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.ci["deploy"].email}"
}

# Plans run with -lock=false, so read is enough for ci-plan; deploy takes the lock.
resource "google_storage_bucket_iam_member" "ci_state" {
  for_each = local.ci_enabled ? { plan = "roles/storage.objectViewer", deploy = "roles/storage.objectAdmin" } : {}

  bucket = google_storage_bucket.tfstate.name
  role   = each.value
  member = "serviceAccount:${google_service_account.ci[each.key].email}"
}

# GitHub environment -> service account.
resource "google_service_account_iam_member" "ci_wif" {
  for_each = local.ci_enabled ? local.ci_envs : {}

  service_account_id = google_service_account.ci[each.value].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github[0].name}/attribute.repo_env_key/${var.github_repository}/${each.key}"
}

resource "google_secret_manager_secret" "ci_tfvars" {
  for_each = local.ci_enabled ? local.ci_tfvars_secrets : {}

  project   = var.project_id
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [google_project_service.this]
}
