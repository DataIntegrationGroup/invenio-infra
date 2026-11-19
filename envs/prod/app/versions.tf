terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0, < 8.0"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = ">= 2.30"
    }
    helm = {
      source  = "hashicorp/helm"
      version = ">= 3.0, < 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6"
    }
  }

  backend "gcs" {
    prefix = "prod/app"
  }
}

data "terraform_remote_state" "platform" {
  backend = "gcs"
  config = {
    bucket = var.state_bucket
    prefix = "prod/platform"
  }
}

locals {
  platform = data.terraform_remote_state.platform.outputs

  # <region>-docker.pkg.dev/<project>/<repo> from the platform stack.
  image = var.image != null ? var.image : {
    registry   = local.platform.image_repository
    repository = "nmbgmr-inveniordm"
    tag        = var.image_tag
  }
}

data "google_client_config" "current" {}

provider "google" {
  project = local.platform.project_id
  region  = local.platform.region
}

provider "kubernetes" {
  host                   = "https://${local.platform.cluster_endpoint}"
  token                  = data.google_client_config.current.access_token
  cluster_ca_certificate = base64decode(local.platform.cluster_ca_certificate)
}

provider "helm" {
  kubernetes = {
    host                   = "https://${local.platform.cluster_endpoint}"
    token                  = data.google_client_config.current.access_token
    cluster_ca_certificate = base64decode(local.platform.cluster_ca_certificate)
  }
}
