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

# Filestore (NFS) volumes ignore fsGroup, and kubelet creates the chart's subPath
# directories (data/, profiler/) as root, so Invenio (uid 1000) can't write uploads.
# This one-shot job hands them to uid/gid 1000. Safe to re-run.
resource "kubernetes_job_v1" "shared_volume_permissions" {
  metadata {
    name      = "shared-volume-permissions"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  spec {
    backoff_limit = 3

    template {
      metadata {}
      spec {
        restart_policy = "OnFailure"

        container {
          name    = "chown"
          image   = "busybox:1.36"
          command = ["sh", "-c", "mkdir -p /shared/data /shared/profiler && chown -R 1000:1000 /shared && chmod 775 /shared/data /shared/profiler && ls -ld /shared/*"]

          security_context {
            run_as_user                = 0
            allow_privilege_escalation = false
          }

          resources {
            requests = {
              cpu    = "250m"
              memory = "256Mi"
            }
            limits = {
              cpu    = "250m"
              memory = "256Mi"
            }
          }

          volume_mount {
            name       = "shared"
            mount_path = "/shared"
          }
        }

        volume {
          name = "shared"
          persistent_volume_claim {
            claim_name = "shared-volume" # created by the helm chart (persistence.name)
          }
        }
      }
    }
  }

  wait_for_completion = true

  timeouts {
    create = "10m"
  }

  depends_on = [helm_release.invenio]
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
        hostname    = local.platform.hostname
        init        = var.invenio_init
        extraConfig = local.branding_config
        # Branding templates (branding.tf) and instance config (instance.tf), mounted into
        # every Invenio container.
        extraVolumes = [
          {
            name      = "branding"
            configMap = { name = kubernetes_config_map_v1.branding.metadata[0].name }
          },
          {
            name      = "instance-config"
            configMap = { name = kubernetes_config_map_v1.instance.metadata[0].name }
          },
        ]
        extraVolumeMounts = concat(
          [{
            name      = "branding"
            mountPath = "/opt/invenio/var/instance/templates/nmbgmr"
            readOnly  = true
          }],
          [for m in local.instance_mounts : {
            name      = "instance-config"
            mountPath = m.path
            subPath   = m.key
            readOnly  = true
          }],
        )
      }
      # Roll pods when branding or instance config changes (templates are cached, and
      # subPath mounts never update in place).
      web             = { podAnnotations = { "checksum/config" = local.config_checksum } }
      worker          = { podAnnotations = { "checksum/config" = local.config_checksum } }
      workerBeat      = { podAnnotations = { "checksum/config" = local.config_checksum } }
      workerScheduler = { podAnnotations = { "checksum/config" = local.config_checksum } }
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
