#!/usr/bin/env bash
# terraform.tfvars for the platform and app stacks is gitignored. The plan/deploy workflows
# read it from Secret Manager (secrets created by bootstrap/github_ci.tf); this script moves
# it between your checkout and those secrets.
#
# Usage:  scripts/ci_tfvars.sh push platform|app   upload envs/prod/<stack>/terraform.tfvars
#         scripts/ci_tfvars.sh pull platform|app   download it (do this before a local apply:
#                                                  the deploy workflow updates image_tag there)
#
# PROJECT defaults to gcloud's configured project.
set -euo pipefail
cd "$(dirname "$0")/.."

action=${1:-}; stack=${2:-}
case "$action/$stack" in push/platform|push/app|pull/platform|pull/app) ;;
  *) sed -n '2,11p' "$0" >&2; exit 2 ;;
esac
PROJECT=${PROJECT:-$(gcloud config get-value project 2>/dev/null)}
[ -n "$PROJECT" ] || { echo "Set PROJECT or gcloud config set project." >&2; exit 1; }
secret="invenio-tfvars-$stack"
file="envs/prod/$stack/terraform.tfvars"

if [ "$action" = push ]; then
  [ -f "$file" ] || { echo "No $file" >&2; exit 1; }
  gcloud secrets versions add "$secret" --project "$PROJECT" --data-file "$file"
else
  tmp=$(mktemp)
  gcloud secrets versions access latest --secret "$secret" --project "$PROJECT" > "$tmp"
  if [ -f "$file" ] && ! cmp -s "$tmp" "$file"; then
    cp "$file" "$file.bak"
    diff -u "$file.bak" "$tmp" || true
    echo "Previous copy kept in $file.bak"
  fi
  mv "$tmp" "$file"
  echo "Wrote $file"
fi
