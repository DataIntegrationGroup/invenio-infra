variable "project_id" {
  description = "GCP project that hosts InvenioRDM."
  type        = string
}

variable "region" {
  description = "Default region."
  type        = string
  default     = "us-west3"
}

variable "state_bucket_name" {
  description = "Globally unique name for the Terraform state bucket. Defaults to <project_id>-tfstate."
  type        = string
  default     = null
}

variable "github_repository" {
  description = "owner/name of this repository on GitHub. Set it to create the Workload Identity Federation pool and CI service accounts the plan/deploy workflows use (bootstrap/github_ci.tf). Null leaves CI without GCP access."
  type        = string
  default     = null

  validation {
    condition     = var.github_repository == null || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like owner/name."
  }
}
