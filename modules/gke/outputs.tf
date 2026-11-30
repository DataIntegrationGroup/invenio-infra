output "name" {
  value = google_container_cluster.this.name
}

output "location" {
  value = google_container_cluster.this.location
}

output "endpoint" {
  value     = google_container_cluster.this.endpoint
  sensitive = true
}

output "ca_certificate" {
  value     = google_container_cluster.this.master_auth[0].cluster_ca_certificate
  sensitive = true
}

output "dns_endpoint" {
  description = "DNS-based control plane endpoint, or \"\" when var.dns_endpoint is false."
  value       = var.dns_endpoint ? try(google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].endpoint, "") : ""
}
