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
