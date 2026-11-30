resource "google_container_cluster" "this" {
  project  = var.project_id
  name     = var.name
  location = var.region

  enable_autopilot    = true
  deletion_protection = var.deletion_protection

  network    = var.network_id
  subnetwork = var.subnet_id

  ip_allocation_policy {
    cluster_secondary_range_name  = var.pods_range_name
    services_secondary_range_name = var.services_range_name
  }

  # Nodes have no public IPs; egress goes through Cloud NAT.
  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
  }

  master_authorized_networks_config {
    dynamic "cidr_blocks" {
      for_each = var.master_authorized_networks
      content {
        cidr_block   = cidr_blocks.value.cidr_block
        display_name = cidr_blocks.value.display_name
      }
    }
  }

  # IAM-authorized DNS name for the control plane, reachable from anywhere (GitHub-hosted
  # runners have no fixed IPs for master_authorized_networks). Requests still need a
  # Google identity with container.clusters.connect plus Kubernetes RBAC/IAM.
  dynamic "control_plane_endpoints_config" {
    for_each = var.dns_endpoint ? [1] : []
    content {
      dns_endpoint_config {
        allow_external_traffic = true
      }
    }
  }

  # GKE Gateway controller fronts Invenio with a global external Application Load Balancer.
  gateway_api_config {
    channel = "CHANNEL_STANDARD"
  }

  release_channel {
    channel = var.release_channel
  }

  # Filestore CSI backs the ReadWriteMany volume the Invenio chart uses for uploads.
  addons_config {
    gcp_filestore_csi_driver_config {
      enabled = true
    }
  }

  maintenance_policy {
    recurring_window {
      start_time = "2024-01-06T09:00:00Z"
      end_time   = "2024-01-06T15:00:00Z"
      recurrence = "FREQ=WEEKLY;BYDAY=SA,SU"
    }
  }
}
