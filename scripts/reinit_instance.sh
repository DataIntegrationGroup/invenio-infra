#!/usr/bin/env bash
# Wipe and re-initialize InvenioRDM's database and search indices, then recreate an admin.
#
# For test instances, e.g. after jumping major versions (v12 -> v14) where running each
# version's migration isn't worth it. DESTROYS all records, users, communities and requests.
# Files already in storage (bucket or volume) are left in place (orphaned).
#
# Usage:  scripts/reinit_instance.sh you@example.edu
#         (prompts for the admin password; NS=<namespace> to override "invenio")
set -euo pipefail

NS=${NS:-invenio}
ADMIN_EMAIL=${1:?usage: scripts/reinit_instance.sh admin-email}

read -r -p "This DELETES all records, users and communities in namespace '$NS'. Type 'wipe' to continue: " ok
[ "$ok" = "wipe" ] || { echo "aborted"; exit 1; }
read -r -s -p "Password for $ADMIN_EMAIL: " ADMIN_PASSWORD; echo

kubectl -n "$NS" rollout status deploy/invenio-worker --timeout=10m

# Runs inside the worker pod. Passed as an argument (not stdin) so stdin can carry the
# password, which keeps it out of process lists.
REMOTE='
read -r ADMIN_PASSWORD
step() { echo ">>> $*"; "$@" || echo "    (failed: $*)"; }
# Default files location: the Cloud Storage bucket Terraform sets on the pods
# (NMBGMR_FILES_LOCATION=s3://<bucket>), falling back to local disk.
DATA_DIR="${NMBGMR_FILES_LOCATION:-${INVENIO_INSTANCE_PATH:-/opt/invenio/var/instance}/data}"

# "db destroy" drops the whole database (not just tables); "db init" recreates it
# (same name, owned by the app user) before "db create" builds the tables.
step invenio db destroy --yes-i-know
step invenio db init
step invenio index destroy --force --yes-i-know
step invenio index queue init purge
step invenio db create
step invenio index init
invenio files location create --default default-location "$DATA_DIR" 2>/dev/null \
  || step invenio files location --default default-location "$DATA_DIR"
step invenio rdm-records custom-fields init
step invenio communities custom-fields init
step invenio rdm-records fixtures
step invenio rdm fixtures
step invenio roles create admin
step invenio access allow superuser-access role admin
step invenio users create "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" --active --confirm
step invenio roles add "$ADMIN_EMAIL" admin
echo "done"
'

printf '%s\n' "$ADMIN_PASSWORD" \
  | kubectl -n "$NS" exec -i deploy/invenio-worker -- env ADMIN_EMAIL="$ADMIN_EMAIL" bash -c "$REMOTE"
