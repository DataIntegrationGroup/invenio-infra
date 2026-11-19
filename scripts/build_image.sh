#!/usr/bin/env bash
# Build the NMBGMR InvenioRDM instance image (image/) with Cloud Build and push it to
# Artifact Registry. Prints the tag to put in envs/prod/app/terraform.tfvars (image_tag).
#
# Usage:  scripts/build_image.sh            # tag = <UTC date>-<git sha>[-dirty]
#         TAG=my-tag scripts/build_image.sh
#
# Needs: gcloud (logged in), terraform, and an applied platform stack (it reads the project,
# Artifact Registry repo and build service account from its outputs).
set -euo pipefail
cd "$(dirname "$0")/.."

outputs=$(cd envs/prod/platform && terraform output -json)
out() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]]["value"])' "$1" <<<"$outputs"; }
PROJECT=$(out project_id)
REPO=$(out image_repository)
SA=$(out image_builder_service_account)
SOURCE_BUCKET=$(out build_source_bucket 2>/dev/null) || {
  echo "Platform stack is missing the build_source_bucket output: run terraform apply in envs/prod/platform." >&2
  exit 1
}

if [ -z "${TAG:-}" ]; then
  TAG="$(date -u +%Y%m%d-%H%M)-$(git rev-parse --short HEAD)"
  git diff --quiet HEAD -- image || TAG="${TAG}-dirty"
fi
IMAGE="${REPO}/nmbgmr-inveniordm"

echo "Building ${IMAGE}:${TAG} in project ${PROJECT} (takes ~15-25 minutes)..."
gcloud builds submit image \
  --project "$PROJECT" \
  --config image/cloudbuild.yaml \
  --gcs-source-staging-dir "gs://${SOURCE_BUCKET}/source" \
  --service-account "projects/${PROJECT}/serviceAccounts/${SA}" \
  --substitutions "_IMAGE=${IMAGE},_TAG=${TAG}"

echo
echo "Built ${IMAGE}:${TAG}"
echo "Set this in envs/prod/app/terraform.tfvars, then terraform apply:"
echo "  image_tag = \"${TAG}\""
