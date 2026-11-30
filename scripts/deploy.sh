#!/usr/bin/env bash
# Build the instance image and deploy it: scripts/build_image.sh, then set image_tag in
# envs/prod/app/terraform.tfvars and terraform apply. Stops at the first failure, so a
# failed build never touches terraform.tfvars.
#
# Merges to main deploy through .github/workflows/deploy.yml, which writes the image_tag
# it rolls out back to Secret Manager. Before deploying from here, refresh your tfvars
# (scripts/ci_tfvars.sh pull app) so a stale image_tag can't roll the site back.
#
# Usage:  scripts/deploy.sh            (terraform asks for confirmation)
#         scripts/deploy.sh -auto-approve
set -euo pipefail
cd "$(dirname "$0")/.."

TFVARS=envs/prod/app/terraform.tfvars
LOG=$(mktemp -t nmbgmr-build.XXXXXX)

scripts/build_image.sh 2>&1 | tee "$LOG"   # pipefail: a failed build stops here
TAG=$(sed -n 's/^  image_tag = "\(.*\)"$/\1/p' "$LOG" | tail -1)
[ -n "$TAG" ] || { echo "No image tag in the build output ($LOG); not deploying." >&2; exit 1; }

if grep -q '^image_tag *=' "$TFVARS"; then
  sed -i.bak "s/^image_tag *=.*/image_tag = \"${TAG}\"/" "$TFVARS" && rm -f "$TFVARS.bak"
else
  printf 'image_tag = "%s"\n' "$TAG" >> "$TFVARS"
fi
echo "image_tag = \"${TAG}\" -> $TFVARS"

cd envs/prod/app && terraform apply "$@"
