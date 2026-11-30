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
  description = "Public hostname for InvenioRDM, e.g. data.example.edu. Leave null to use <ingress-ip>.sslip.io (no DNS setup needed; for testing)."
  type        = string
  default     = null
}

variable "deletion_protection" {
  description = "Protect the GKE cluster and Cloud SQL instance from terraform destroy. Set false for throwaway test deployments."
  type        = bool
  default     = true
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

variable "gke_dns_endpoint" {
  description = "Turn on the GKE control plane's DNS endpoint. The deploy workflow needs it: GitHub-hosted runners have no fixed IP to put in master_authorized_networks."
  type        = bool
  default     = false
}
