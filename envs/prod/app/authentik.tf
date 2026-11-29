# "Log in with Authentik" (image/site/nmbgmr_site/authentik.py, docs/authentik-login.md).
#
# Off until authentik_issuer is set. The client secret lives in Secret Manager. Create it
# yourself before the apply that turns the login on (its value never goes in tfvars):
#
#   printf %s 'CLIENT-SECRET' | gcloud secrets create authentik-client-secret \
#     --replication-policy=automatic --data-file=-
#
# and to rotate it later:
#
#   printf %s 'NEW-SECRET' | gcloud secrets versions add authentik-client-secret --data-file=-
#
# Terraform copies the latest version into a Kubernetes Secret (as for the DB password in
# main.tf), so a rotated secret reaches the pods on the next apply.

locals {
  authentik_enabled = var.authentik_issuer != ""

  authentik_config = !local.authentik_enabled ? {} : {
    INVENIO_NMBGMR_AUTHENTIK_ISSUER        = var.authentik_issuer
    NMBGMR_AUTHENTIK_CLIENT_ID             = var.authentik_client_id
    INVENIO_NMBGMR_AUTHENTIK_SINGLE_LOGOUT = var.authentik_single_logout ? "True" : "False"
    INVENIO_NMBGMR_AUTHENTIK_LOCAL_LOGIN   = var.authentik_local_login ? "True" : "False"
    # Invenio reads INVENIO_* env vars as Python literals: a dict.
    INVENIO_NMBGMR_AUTHENTIK_ROLE_GROUPS = jsonencode(var.authentik_role_groups)
  }
}

data "google_secret_manager_secret_version" "authentik_client_secret" {
  count  = local.authentik_enabled ? 1 : 0
  secret = var.authentik_client_secret_id
}

resource "kubernetes_secret_v1" "authentik" {
  count = local.authentik_enabled ? 1 : 0

  metadata {
    name      = "invenio-authentik"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  data = {
    NMBGMR_AUTHENTIK_CLIENT_SECRET = data.google_secret_manager_secret_version.authentik_client_secret[0].secret_data
  }
}

check "authentik_client_id" {
  assert {
    condition     = !local.authentik_enabled || var.authentik_client_id != ""
    error_message = "authentik_issuer needs authentik_client_id (the Authentik provider's client ID)."
  }
}

check "authentik_issuer" {
  assert {
    condition     = !local.authentik_enabled || can(regex("^https://[^/]+(/.*)?/application/o/[^/]+/?$", var.authentik_issuer))
    error_message = "authentik_issuer is the provider's OpenID Configuration Issuer: https://<host>/application/o/<slug>/."
  }
}
