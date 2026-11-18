terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0, < 8.0"
    }
  }

  # Bootstrap creates the remote-state bucket, so it keeps its own state
  # locally. Commit nothing from here except code; back up terraform.tfstate
  # out of band, or migrate it into the bucket after the first apply.
}

provider "google" {
  project = var.project_id
  region  = var.region
}
