#!/usr/bin/env bash
# The repository's one verification command. CI (.github/workflows/ci.yml) and the coding
# agent (.github/workflows/claude.yml, CLAUDE.md) both run it, so "green here" means the
# same thing everywhere. Needs no GCP credentials and touches no Terraform state.
#
# Usage:  scripts/check.sh            Python tests, then Terraform fmt/validate/tflint
#         scripts/check.sh python     Python tests only
#         scripts/check.sh terraform  Terraform checks only
#
# Needs: uv. Terraform checks need terraform (version in .terraform-version); tflint is
# run when installed and skipped with a notice otherwise.
set -euo pipefail
cd "$(dirname "$0")/.."

what=${1:-all}
case "$what" in all|python|terraform) ;; *) echo "usage: $0 [python|terraform]" >&2; exit 2 ;; esac

# Same interpreter as the image (image/pyproject.toml: ~=3.14.0).
PYTHON=${CHECK_PYTHON:-3.14}
STACKS=(bootstrap envs/prod/platform envs/prod/app)

python_checks() {
  echo "== Python tests (image/site/tests, scripts/tests) on Python $PYTHON"
  # nmbgmr_site runs inside the Invenio image; its tests stub Invenio and need only these.
  PYTHONPATH=image/site uv run --quiet --no-project --python "$PYTHON" \
    --with pytest --with opensearch-dsl \
    pytest -q image/site/tests scripts/tests
}

terraform_checks() {
  command -v terraform >/dev/null || { echo "terraform not found (want $(cat .terraform-version))" >&2; exit 1; }
  echo "== terraform fmt"
  terraform fmt -check -recursive -diff
  for stack in "${STACKS[@]}"; do
    echo "== terraform validate: $stack"
    (cd "$stack" && terraform init -backend=false -input=false >/dev/null && terraform validate)
  done
  if command -v tflint >/dev/null; then
    echo "== tflint"
    tflint --init >/dev/null
    tflint --recursive --config "$PWD/.tflint.hcl"
  else
    echo "== tflint not installed; skipped (CI runs it)"
  fi
}

[ "$what" = terraform ] || python_checks
[ "$what" = python ] || terraform_checks
echo "== all checks passed"
