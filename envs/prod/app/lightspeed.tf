# Bookstore admin page (image/site/nmbgmr_site/lightspeed.py): administrators register
# publications for sale as Lightspeed Retail (R-Series) items. Two Secret Manager secrets:
#
#   lightspeed-client-secret   the API client's secret. Terraform creates the secret only;
#                              add its value yourself (it never goes through Terraform state):
#                                printf %s 'SECRET' | gcloud secrets versions add \
#                                  lightspeed-client-secret --data-file=-
#   lightspeed-refresh-token   written by the app when an administrator connects Lightspeed
#                              (/nmbgmr/lightspeed > Connect), and again whenever Lightspeed
#                              replaces the token; the app destroys the version it replaces.
#
# The pods reach both with their own identity (Workload Identity, as for Vertex AI in ask.tf).
#
# lightspeed_demo = true runs the same pages against a stand-in Lightspeed inside the site: no
# Lightspeed account, no client ID and no secrets (none are created).

locals {
  lightspeed_live = var.lightspeed_enabled && !var.lightspeed_demo

  # The Invenio pods' Kubernetes service account as an IAM principal (also used by ask.tf).
  pods_principal = join("/", [
    "principal://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global",
    "workloadIdentityPools/${data.google_project.this.project_id}.svc.id.goog",
    "subject/ns/${var.namespace}/sa/default",
  ])
}

resource "google_secret_manager_secret" "lightspeed_client_secret" {
  count     = local.lightspeed_live ? 1 : 0
  secret_id = "lightspeed-client-secret"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "lightspeed_refresh_token" {
  count     = local.lightspeed_live ? 1 : 0
  secret_id = "lightspeed-refresh-token"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "lightspeed_client_secret_access" {
  count     = local.lightspeed_live ? 1 : 0
  secret_id = google_secret_manager_secret.lightspeed_client_secret[0].id
  role      = "roles/secretmanager.secretAccessor"
  member    = local.pods_principal
}

resource "google_secret_manager_secret_iam_member" "lightspeed_refresh_token_access" {
  for_each  = local.lightspeed_live ? toset(["roles/secretmanager.secretAccessor", "roles/secretmanager.secretVersionManager"]) : toset([])
  secret_id = google_secret_manager_secret.lightspeed_refresh_token[0].id
  role      = each.value
  member    = local.pods_principal
}

locals {
  lightspeed_config = !var.lightspeed_enabled ? {} : var.lightspeed_demo ? {
    INVENIO_NMBGMR_LIGHTSPEED_ENABLED = "True"
    INVENIO_NMBGMR_LIGHTSPEED_DEMO    = "True"
    } : merge(
    {
      INVENIO_NMBGMR_LIGHTSPEED_ENABLED              = "True"
      INVENIO_NMBGMR_LIGHTSPEED_CLIENT_ID            = var.lightspeed_client_id
      INVENIO_NMBGMR_LIGHTSPEED_CLIENT_SECRET_SECRET = google_secret_manager_secret.lightspeed_client_secret[0].secret_id
      INVENIO_NMBGMR_LIGHTSPEED_REFRESH_TOKEN_SECRET = google_secret_manager_secret.lightspeed_refresh_token[0].secret_id
    },
    var.lightspeed_account_id == "" ? {} : { INVENIO_NMBGMR_LIGHTSPEED_ACCOUNT_ID = var.lightspeed_account_id },
    var.lightspeed_category_id == "" ? {} : { INVENIO_NMBGMR_LIGHTSPEED_CATEGORY_ID = var.lightspeed_category_id },
    var.lightspeed_item_url == "" ? {} : { INVENIO_NMBGMR_LIGHTSPEED_ITEM_URL = var.lightspeed_item_url },
  )
}

check "lightspeed_client_id" {
  assert {
    condition     = !local.lightspeed_live || var.lightspeed_client_id != ""
    error_message = "lightspeed_enabled needs lightspeed_client_id (the Lightspeed API client's ID), or lightspeed_demo = true."
  }
}
