# Instance configuration mounted over the image's copies (subPath file mounts):
#
#   instance/invenio.cfg          -> /opt/invenio/var/instance/invenio.cfg
#   instance/app_data/users.yaml  -> /opt/invenio/var/instance/app_data/users.yaml
#
# invenio.cfg holds what can't be expressed as INVENIO_* environment variables (custom
# fields are Python objects). Environment variables still win for anything set both ways.
# subPath mounts don't update in place, so every Invenio pod rolls when these change.

locals {
  instance_dir = "${path.module}/instance"

  instance_files = {
    "invenio.cfg" = file("${local.instance_dir}/invenio.cfg")
    "users.yaml"  = file("${local.instance_dir}/app_data/users.yaml")
  }

  instance_mounts = [
    { key = "invenio.cfg", path = "/opt/invenio/var/instance/invenio.cfg" },
    { key = "users.yaml", path = "/opt/invenio/var/instance/app_data/users.yaml" },
  ]

  config_checksum = sha256(jsonencode([local.instance_files, local.branding_files]))
}

resource "kubernetes_config_map_v1" "instance" {
  metadata {
    name      = "invenio-instance-config"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  data = local.instance_files
}
