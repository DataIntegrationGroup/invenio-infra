variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = "us-west3"
}

variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "invenio-prod"
}

variable "hostname" {
  description = "Public hostname for InvenioRDM, e.g. data.example.edu."
  type        = string
}

variable "master_authorized_networks" {
  description = "CIDRs allowed to reach the GKE control plane."
  type = list(object({
    cidr_block   = string
    display_name = string
  }))
}

variable "db_tier" {
  type    = string
  default = "db-custom-2-7680"
}

variable "db_availability_type" {
  type    = string
  default = "ZONAL"
}

variable "redis_tier" {
  type    = string
  default = "BASIC"
}
