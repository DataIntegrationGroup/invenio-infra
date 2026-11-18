# The Invenio chart connects to external Redis by hostname only (no AUTH, no TLS),
# so AUTH and in-transit encryption stay off. Access is limited to the VPC.
resource "google_redis_instance" "this" {
  project        = var.project_id
  name           = "${var.name}-redis"
  region         = var.region
  tier           = var.tier
  memory_size_gb = var.memory_size_gb
  redis_version  = var.redis_version

  authorized_network = var.network_id
  connect_mode       = "PRIVATE_SERVICE_ACCESS"

  maintenance_policy {
    weekly_maintenance_window {
      day = "SUNDAY"
      start_time {
        hours   = 9
        minutes = 0
      }
    }
  }

  lifecycle {
    precondition {
      condition     = var.psa_connection != ""
      error_message = "Private Service Access must exist before Memorystore."
    }
  }
}
