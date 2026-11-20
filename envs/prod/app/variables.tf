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

variable "image_tag" {
  description = "Tag of the NMBGMR instance image in Artifact Registry, as printed by scripts/build_image.sh."
  type        = string
  default     = ""
}

variable "image" {
  description = <<-EOT
    Override the instance image entirely (e.g. the upstream demo image:
    { registry = "ghcr.io/inveniosoftware", repository = "demo-inveniordm/demo-inveniordm", tag = "14.1.0" }).
    Leave null to use the NMBGMR image from Artifact Registry with image_tag.
  EOT
  type = object({
    registry   = string
    repository = string
    tag        = string
  })
  default = null
}

variable "invenio_init" {
  description = "Run the chart's init job (DB tables, indices, files location, admin role). It is a Helm post-install hook, so it only runs on a fresh install of the release, never on upgrades."
  type        = bool
  default     = false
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
  description = "Path on this site that the bare /api URL redirects to."
  type        = string
  default     = "/help/api"
}

variable "contact_email" {
  description = "Repository contact address shown to OAI-PMH harvesters (Identify/adminEmail). Empty keeps Invenio's placeholder."
  type        = string
  default     = "data-services-nmbg@nmt.edu"
}
