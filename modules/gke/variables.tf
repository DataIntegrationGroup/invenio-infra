variable "project_id" {
  type = string
}

variable "region" {
  type = string
}

variable "name" {
  type = string
}

variable "network_id" {
  type = string
}

variable "subnet_id" {
  type = string
}

variable "pods_range_name" {
  type = string
}

variable "services_range_name" {
  type = string
}

variable "release_channel" {
  type    = string
  default = "REGULAR"
}

variable "master_authorized_networks" {
  description = "CIDRs allowed to reach the public control-plane endpoint (office, VPN, CI runners)."
  type = list(object({
    cidr_block   = string
    display_name = string
  }))
  default = []
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "dns_endpoint" {
  description = "Expose the control plane's DNS-based endpoint (IAM-authorized, no IP allowlist) so CI runners can reach it."
  type        = bool
  default     = false
}
