variable "state_bucket" {
  description = "Terraform state bucket (same one passed via backend.hcl)."
  type        = string
}

variable "namespace" {
  type    = string
  default = "invenio"
}

variable "chart_version" {
  description = "helm-invenio chart version (https://github.com/inveniosoftware/helm-invenio)."
  type        = string
  default     = "0.15.0"
}

variable "image" {
  description = "InvenioRDM instance image. Defaults to the upstream demo image (InvenioRDM v14); replace with your invenio-cli build in Artifact Registry."
  type = object({
    registry   = string
    repository = string
    tag        = string
  })
  default = {
    registry   = "ghcr.io/inveniosoftware"
    repository = "demo-inveniordm/demo-inveniordm"
    # Pin explicitly: the chart's default (appVersion) is the old v12.0.10 demo image.
    tag = "14.1.0"
  }
}

variable "invenio_init" {
  description = "Run the chart's init job (DB tables, indices, files location, admin role). It is a Helm post-install hook, so it only runs on a fresh install of the release, never on upgrades."
  type        = bool
  default     = false
}

variable "files_volume_size" {
  description = "Size of the shared RWX volume for uploaded files. Filestore basic HDD minimum is 1Ti."
  type        = string
  default     = "1Ti"
}

variable "site_name" {
  description = "Site name (browser titles, emails, logo alt text)."
  type        = string
  default     = "NMBGMR Data Repository"
}

variable "frontpage_title" {
  description = "Headline on the front page hero."
  type        = string
  default     = "Data & Publications Repository"
}

variable "api_docs_path" {
  description = "Path on inveniordm.docs.cern.ch that the bare /api URL redirects to."
  type        = string
  default     = "/reference/rest_api_index/"
}
