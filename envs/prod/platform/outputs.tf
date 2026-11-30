output "project_id" {
  value = var.project_id
}

output "region" {
  value = var.region
}

output "hostname" {
  value = local.hostname
}

output "cluster_name" {
  value = module.gke.name
}

output "cluster_location" {
  value = module.gke.location
}

output "cluster_endpoint" {
  value     = module.gke.endpoint
  sensitive = true
}

output "cluster_dns_endpoint" {
  description = "DNS-based control plane endpoint (\"\" unless gke_dns_endpoint); the app stack prefers it."
  value       = module.gke.dns_endpoint
}

output "cluster_ca_certificate" {
  value     = module.gke.ca_certificate
  sensitive = true
}

output "network_name" {
  description = "VPC the cluster runs in; Filestore instances must be created on it."
  value       = module.network.network_name
}

output "db_host" {
  value = module.cloudsql.private_ip
}

output "db_name" {
  value = module.cloudsql.database_name
}

output "db_user" {
  value = module.cloudsql.user_name
}

output "db_password_secret_id" {
  value = module.cloudsql.password_secret_id
}

output "redis_host" {
  value = module.memorystore.host
}

output "ingress_ip_name" {
  value = google_compute_global_address.ingress.name
}

output "ingress_ip" {
  description = "Create an A record for the hostname pointing here."
  value       = google_compute_global_address.ingress.address
}

output "certificate_map_name" {
  value = google_certificate_manager_certificate_map.invenio.name
}

output "image_repository" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "image_builder_service_account" {
  description = "Service account Cloud Build runs as (scripts/build_image.sh)."
  value       = google_service_account.image_builder.email
}

output "build_source_bucket" {
  description = "Bucket for Cloud Build source uploads (scripts/build_image.sh)."
  value       = google_storage_bucket.build_source.name
}

output "files_bucket" {
  description = "Bucket holding record files (InvenioRDM files location s3://<bucket>)."
  value       = google_storage_bucket.files.name
}

output "files_hmac_access_id" {
  value = google_storage_hmac_key.files.access_id
}

output "files_hmac_secret" {
  value     = google_storage_hmac_key.files.secret
  sensitive = true
}
