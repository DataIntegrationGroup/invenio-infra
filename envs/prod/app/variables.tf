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
  description = "InvenioRDM instance image. Defaults to the upstream demo image; replace with your invenio-cli build in Artifact Registry."
  type = object({
    registry   = string
    repository = string
    tag        = string
  })
  default = {
    registry   = "ghcr.io/inveniosoftware"
    repository = "demo-inveniordm/demo-inveniordm"
    tag        = ""
  }
}

variable "invenio_init" {
  description = "Run the chart's one-time init job (creates DB tables, indices, fixtures). Set true for the first install only."
  type        = bool
  default     = false
}

variable "files_volume_size" {
  description = "Size of the shared RWX volume for uploaded files. Filestore basic HDD minimum is 1Ti."
  type        = string
  default     = "1Ti"
}
