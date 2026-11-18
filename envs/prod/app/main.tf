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

# The built-in standard-rwx class creates Filestore instances on the VPC named
# "default". Ours is a custom VPC, so define a class that targets it.
resource "kubernetes_storage_class_v1" "filestore" {
  metadata {
    name = "filestore-rwx"
  }

  storage_provisioner    = "filestore.csi.storage.gke.io"
  reclaim_policy         = "Retain"
  volume_binding_mode    = "Immediate"
  allow_volume_expansion = true

  parameters = {
    tier    = "standard"
    network = local.platform.network_name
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

  values = [
    file("${path.module}/values.yaml"),
    yamlencode({
      image = var.image
      invenio = {
        hostname = local.platform.hostname
        init     = var.invenio_init
        extraConfig = {
          # The chart sets INVENIO_TRUSTED_HOSTS (InvenioRDM >= 13). The v12 image reads
          # APP_ALLOWED_HOSTS instead and otherwise rejects every request with HTTP 400.
          INVENIO_APP_ALLOWED_HOSTS = jsonencode([local.platform.hostname])
        }
      }
      persistence = {
        size          = var.files_volume_size
        storage_class = kubernetes_storage_class_v1.filestore.metadata[0].name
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
