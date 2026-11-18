terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0, < 8.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6"
    }
  }

  backend "gcs" {
    # bucket is supplied at init time: terraform init -backend-config=../backend.hcl
    prefix = "prod/platform"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
