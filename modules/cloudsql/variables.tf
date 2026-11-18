variable "project_id" {
  type = string
}

variable "region" {
  type = string
}

variable "name" {
  type = string
}

variable "network_self_link" {
  type = string
}

variable "psa_connection" {
  description = "Private Service Access connection ID; forces ordering."
  type        = string
}

variable "database_version" {
  type    = string
  default = "POSTGRES_16"
}

variable "tier" {
  type    = string
  default = "db-custom-2-7680"
}

variable "availability_type" {
  description = "ZONAL or REGIONAL (HA)."
  type        = string
  default     = "ZONAL"
}

variable "disk_size_gb" {
  type    = number
  default = 20
}

variable "database_name" {
  type    = string
  default = "invenio"
}

variable "user_name" {
  type    = string
  default = "invenio"
}

variable "deletion_protection" {
  type    = bool
  default = true
}
