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

resource "helm_release" "invenio" {
  name       = "invenio"
  namespace  = kubernetes_namespace_v1.invenio.metadata[0].name
  repository = "https://inveniosoftware.github.io/helm-invenio/"
  chart      = "invenio"
  version    = var.chart_version
  timeout    = 1200

  values = [
    file("${path.module}/values.yaml"),
    yamlencode({
      image = var.image
      invenio = {
        hostname = local.platform.hostname
        init     = var.invenio_init
      }
      persistence = {
        size = var.files_volume_size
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
    }),
  ]
}
