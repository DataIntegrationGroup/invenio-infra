locals {
  hostname = coalesce(var.hostname, "${replace(google_compute_global_address.ingress.address, ".", "-")}.sslip.io")
}

module "network" {
  source = "../../../modules/network"

  project_id = var.project_id
  region     = var.region
  name       = var.name
}

module "gke" {
  source = "../../../modules/gke"

  project_id                 = var.project_id
  region                     = var.region
  name                       = var.name
  network_id                 = module.network.network_id
  subnet_id                  = module.network.subnet_id
  pods_range_name            = module.network.pods_range_name
  services_range_name        = module.network.services_range_name
  master_authorized_networks = var.master_authorized_networks
  deletion_protection        = var.deletion_protection
}

module "cloudsql" {
  source = "../../../modules/cloudsql"

  project_id          = var.project_id
  region              = var.region
  name                = var.name
  network_self_link   = module.network.network_self_link
  psa_connection      = module.network.psa_connection
  tier                = var.db_tier
  availability_type   = var.db_availability_type
  deletion_protection = var.deletion_protection
}

module "memorystore" {
  source = "../../../modules/memorystore"

  project_id     = var.project_id
  region         = var.region
  name           = var.name
  network_id     = module.network.network_id
  psa_connection = module.network.psa_connection
  tier           = var.redis_tier
}

# Custom InvenioRDM instance images (invenio-cli build) get pushed here.
resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = "invenio"
  format        = "DOCKER"

  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 20
    }
  }
}

# Static IP + Google-managed certificate for the Gateway.
# Point the hostname's A record at `ingress_ip` before the cert can provision.
resource "google_compute_global_address" "ingress" {
  project = var.project_id
  name    = "${var.name}-ingress"
}

resource "google_certificate_manager_certificate" "invenio" {
  project = var.project_id
  name    = "${var.name}-cert"
  scope   = "DEFAULT"

  managed {
    domains = [local.hostname]
  }
}

resource "google_certificate_manager_certificate_map" "invenio" {
  project = var.project_id
  name    = "${var.name}-certmap"
}

resource "google_certificate_manager_certificate_map_entry" "invenio" {
  project      = var.project_id
  name         = "${var.name}-certmap-entry"
  map          = google_certificate_manager_certificate_map.invenio.name
  certificates = [google_certificate_manager_certificate.invenio.id]
  hostname     = local.hostname
}
