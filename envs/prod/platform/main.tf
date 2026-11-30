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
  dns_endpoint               = var.gke_dns_endpoint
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

# ---------------------------------------------------------------------------- record files
# InvenioRDM stores record files here through GCS's S3-compatible XML API (invenio-s3,
# see image/invenio.cfg), authenticated with an HMAC key of a dedicated service account.
resource "google_storage_bucket" "files" {
  project                     = var.project_id
  name                        = "${var.project_id}-invenio-files"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  # Downloads redirect browsers to signed URLs; the PDF previewer fetches them with JS.
  cors {
    origin          = ["https://${local.hostname}"]
    method          = ["GET", "HEAD"]
    response_header = ["Content-Type", "Content-Length", "Content-Range", "Content-Disposition", "Accept-Ranges", "ETag"]
    max_age_seconds = 3600
  }
}

resource "google_service_account" "files" {
  project      = var.project_id
  account_id   = "${var.name}-files"
  display_name = "InvenioRDM record files (GCS via S3 API)"
}

resource "google_storage_bucket_iam_member" "files_rw" {
  bucket = google_storage_bucket.files.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.files.email}"
}

resource "google_storage_hmac_key" "files" {
  project               = var.project_id
  service_account_email = google_service_account.files.email
}

data "google_project" "this" {
  project_id = var.project_id
}

# Builds the instance image (image/, via scripts/build_image.sh -> Cloud Build).
resource "google_service_account" "image_builder" {
  project      = var.project_id
  account_id   = "${var.name}-image-builder"
  display_name = "Builds the InvenioRDM instance image (Cloud Build)"
}

resource "google_artifact_registry_repository_iam_member" "builder_push" {
  project    = var.project_id
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.image_builder.email}"
}

resource "google_project_iam_member" "builder_logs" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.image_builder.email}"
}

# Build context uploads (scripts/build_image.sh uses --gcs-source-staging-dir here), instead
# of gcloud's shared default gs://<project>_cloudbuild bucket. The builder can read only this.
resource "google_storage_bucket" "build_source" {
  project                     = var.project_id
  name                        = "${var.project_id}-invenio-build-source"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true

  lifecycle_rule {
    condition {
      age = 7
    }
    action {
      type = "Delete"
    }
  }
}

resource "google_storage_bucket_iam_member" "builder_source" {
  bucket = google_storage_bucket.build_source.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.image_builder.email}"
}

# GKE Autopilot nodes run as the Compute Engine default service account; let them pull.
resource "google_artifact_registry_repository_iam_member" "nodes_pull" {
  project    = var.project_id
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${data.google_project.this.number}-compute@developer.gserviceaccount.com"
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
