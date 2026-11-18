# invenio-infra

Infrastructure as code for running [InvenioRDM](https://inveniordm.docs.cern.ch/) on Google Cloud.

Terraform provisions the GCP platform, then installs InvenioRDM with the upstream
[helm-invenio](https://github.com/inveniosoftware/helm-invenio) chart.

## Architecture

| Component | Runs on |
|---|---|
| Web (uWSGI + nginx), Celery workers, beat | GKE Autopilot (regional, private nodes) |
| PostgreSQL | Cloud SQL for PostgreSQL 16, private IP, PITR backups |
| Redis (cache, sessions) | Memorystore for Redis, private service access |
| OpenSearch | In-cluster (Bitnami subchart) |
| RabbitMQ | In-cluster (Bitnami subchart) |
| Uploaded files | Filestore via the GKE CSI driver (`standard-rwx`, ReadWriteMany) |
| HTTPS | GKE Gateway → global external Application LB, Certificate Manager managed cert, static IP |
| Secrets | Secret Manager (DB password) → Kubernetes Secret |
| Images | Artifact Registry (`<region>-docker.pkg.dev/<project>/invenio`) |
| Egress | Cloud NAT |

## Layout

```
bootstrap/            One-time: enable APIs, create the Terraform state bucket (local state)
modules/
  network/            VPC, subnet with pod/service ranges, Cloud NAT, private service access
  gke/                GKE Autopilot cluster (Gateway API, Filestore CSI)
  cloudsql/           Cloud SQL Postgres, database, user, password in Secret Manager
  memorystore/        Memorystore Redis
envs/prod/
  platform/           GCP resources (state prefix: prod/platform)
  app/                Kubernetes resources and the Helm release (state prefix: prod/app)
```

The platform and app layers are separate stacks on purpose: the Kubernetes and Helm
providers need a running cluster, so they shouldn't share a plan with the resources that
create it. The app stack reads platform outputs through `terraform_remote_state`.

To add another environment later, copy `envs/prod` to `envs/<name>` and change the
state prefixes and tfvars.

## Prerequisites

- Terraform (version in `.terraform-version`)
- `gcloud` authenticated with rights to the project (`gcloud auth application-default login`)
- A GCP project with billing enabled
- DNS control for the hostname you'll serve Invenio on

## Deploy

1. **Bootstrap** (once per project)

   ```bash
   cd bootstrap
   cp terraform.tfvars.example terraform.tfvars   # edit
   terraform init && terraform apply
   ```

2. **Platform**

   ```bash
   cd envs/prod
   cp backend.hcl.example backend.hcl            # set bucket from bootstrap output
   cd platform
   cp terraform.tfvars.example terraform.tfvars  # edit
   terraform init -backend-config=../backend.hcl
   terraform apply
   ```

   Create a DNS A record for your hostname pointing at the `ingress_ip` output.
   The managed certificate won't provision until it resolves.

3. **App**

   ```bash
   cd ../app
   cp terraform.tfvars.example terraform.tfvars  # invenio_init = true for the first install
   terraform init -backend-config=../backend.hcl
   terraform apply
   ```

   After the first successful install, set `invenio_init = false` and apply again.

## Using your own Invenio instance image

The default image is the upstream demo (`ghcr.io/inveniosoftware/demo-inveniordm`). For a real
instance, build your `invenio-cli` project and push it to the Artifact Registry repo from the
`image_repository` output, then set `image` in `envs/prod/app/terraform.tfvars`.

## Known caveats

- **Filestore cost.** `standard-rwx` (Filestore Basic HDD) has a 1 TiB minimum, roughly
  $200/month. Storing files in GCS through `invenio-s3` (GCS's S3-compatible API with HMAC keys)
  is cheaper but needs a custom image and config.
- **OpenSearch on Autopilot.** Autopilot blocks privileged init containers, so the values
  disable mmap instead of setting `vm.max_map_count`. That's fine at small scale. Elastic
  Cloud or Aiven OpenSearch are the managed alternatives.
- **Redis has no AUTH/TLS.** The chart only accepts a hostname for external Redis. It's
  reachable only inside the VPC.
- **Secrets in state.** The DB password ends up in both stacks' state. The state bucket must
  stay private.
- **Bitnami images.** The chart pins `bitnamilegacy/*` images for its subcharts. Upstream
  plans to move off Bitnami, so check chart release notes when upgrading.

## Development

```bash
pre-commit install
terraform fmt -recursive
```

CI runs `fmt`, `validate`, and `tflint` on every PR.
