resource "kubernetes_namespace_v1" "invenio" {
  metadata {
    name = var.namespace
  }
}

# DB password: Secret Manager (written by the platform stack) -> Kubernetes Secret.
data "google_secret_manager_secret_version" "db_password" {
  secret = local.platform.db_password_secret_id
}

resource "kubernetes_secret_v1" "db" {
  metadata {
    name      = "invenio-db"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  data = {
    password = data.google_secret_manager_secret_version.db_password.secret_data
  }
}

# In-cluster RabbitMQ: the invenio chart and the Bitnami subchart both read the
# broker password from this secret (chart requires rabbitmq.auth.existingPasswordSecret).
resource "random_password" "rabbitmq" {
  length  = 32
  special = false
}

resource "random_password" "rabbitmq_erlang_cookie" {
  length  = 64
  special = false
}

resource "kubernetes_secret_v1" "rabbitmq" {
  metadata {
    name      = "invenio-rabbitmq"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  data = {
    rabbitmq-password      = random_password.rabbitmq.result
    rabbitmq-erlang-cookie = random_password.rabbitmq_erlang_cookie.result
  }
}

# Flower (Celery monitoring UI) basic-auth password; the chart default is "flower_password".
resource "random_password" "flower" {
  length  = 24
  special = false
}

# Record files live in Cloud Storage (platform stack: files bucket + HMAC key); InvenioRDM
# reaches it through the S3-compatible API (image/invenio.cfg). The key goes in as env vars.
resource "kubernetes_secret_v1" "s3" {
  metadata {
    name      = "invenio-s3"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  data = {
    INVENIO_S3_ACCESS_KEY_ID     = local.platform.files_hmac_access_id
    INVENIO_S3_SECRET_ACCESS_KEY = local.platform.files_hmac_secret
  }
}

resource "helm_release" "invenio" {
  name       = "invenio"
  namespace  = kubernetes_namespace_v1.invenio.metadata[0].name
  repository = "https://inveniosoftware.github.io/helm-invenio/"
  chart      = "invenio"
  version    = var.chart_version
  timeout    = 1200

  # If a release named "invenio" already exists (e.g. left by an interrupted or
  # failed apply), upgrade it instead of failing with "cannot re-use a name".
  upgrade_install = true

  lifecycle {
    precondition {
      condition     = local.image.tag != ""
      error_message = "Set image_tag in terraform.tfvars to the tag printed by scripts/build_image.sh (or override image)."
    }
  }

  values = [
    file("${path.module}/values.yaml"),
    yamlencode({
      # NMBGMR instance image (image/): config, theme, templates, map search baked in.
      image = local.image
      invenio = {
        hostname = local.platform.hostname
        init     = var.invenio_init
        extraEnvFrom = concat(
          [{ secretRef = { name = kubernetes_secret_v1.s3.metadata[0].name } }],
          # Authentik login client secret (authentik.tf).
          [for s in kubernetes_secret_v1.authentik : { secretRef = { name = s.metadata[0].name } }],
        )
        extraConfig = merge(
          {
            # Default files location, used by scripts/reinit_instance.sh.
            NMBGMR_FILES_LOCATION = "s3://${local.platform.files_bucket}"
          },
          # OAI-PMH contact (Invenio reads INVENIO_* env vars as Python literals: a list).
          var.contact_email == "" ? {} : {
            INVENIO_OAISERVER_ADMIN_EMAILS = jsonencode([var.contact_email])
          },
          # PostHog web analytics (image/templates/nmbgmr/analytics.html).
          var.posthog_api_key == "" ? {} : {
            INVENIO_POSTHOG_API_KEY = var.posthog_api_key
            INVENIO_POSTHOG_HOST    = var.posthog_host
          },
          # "Ask the library" settings (ask.tf).
          local.ask_config,
          # Bookstore admin page (lightspeed.tf).
          local.lightspeed_config,
          # Authentik login (authentik.tf).
          local.authentik_config,
        )
      }
      postgresqlExternal = {
        hostname                  = local.platform.db_host
        port                      = 5432
        username                  = local.platform.db_user
        database                  = local.platform.db_name
        existingSecret            = kubernetes_secret_v1.db.metadata[0].name
        existingSecretPasswordKey = "password"
      }
      redisExternal = {
        hostname = local.platform.redis_host
      }
      rabbitmq = {
        auth = {
          existingPasswordSecret    = kubernetes_secret_v1.rabbitmq.metadata[0].name
          existingSecretPasswordKey = "rabbitmq-password"
          existingErlangSecret      = kubernetes_secret_v1.rabbitmq.metadata[0].name
        }
      }
      flower = {
        default_password = random_password.flower.result
      }
    }),
  ]
}
