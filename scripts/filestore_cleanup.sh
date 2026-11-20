#!/usr/bin/env bash
# Remove the Filestore volume left from before record files moved to Cloud Storage.
#
# The chart's "shared-volume" PersistentVolumeClaim was provisioned by the GKE Filestore CSI
# driver (no Terraform resource owns it). With persistence disabled in values.yaml nothing
# mounts it, but the claim and its Filestore instance (~$200/month) are still there.
#
# Usage:  scripts/filestore_cleanup.sh            # checks only; changes nothing
#         scripts/filestore_cleanup.sh --delete   # checks, then deletes the claim + instance
set -euo pipefail
cd "$(dirname "$0")/.."

NS=${NS:-invenio}
PVC=${PVC:-shared-volume}
PROJECT=${PROJECT:-$(sed -n 's/^project_id *= *"\(.*\)"/\1/p' envs/prod/platform/terraform.tfvars 2>/dev/null)}
DELETE=${1:-}

echo "== Claim"
if ! kubectl -n "$NS" get pvc "$PVC" >/dev/null 2>&1; then
  echo "No PVC $NS/$PVC: nothing to delete in the cluster."
else
  kubectl -n "$NS" get pvc "$PVC"
  PV=$(kubectl -n "$NS" get pvc "$PVC" -o jsonpath='{.spec.volumeName}')
  kubectl get pv "$PV" -o custom-columns=PV:.metadata.name,RECLAIM:.spec.persistentVolumeReclaimPolicy,HANDLE:.spec.csi.volumeHandle

  echo; echo "== Pods using the claim (must be none)"
  USERS=$(kubectl -n "$NS" get pods -o jsonpath='{range .items[*]}{.metadata.name}{" "}{range .spec.volumes[*]}{.persistentVolumeClaim.claimName}{" "}{end}{"\n"}{end}' \
          | awk -v c="$PVC" '{for (i = 2; i <= NF; i++) if ($i == c) print $1}')
  if [ -n "$USERS" ]; then echo "$USERS"; echo "Still mounted; not deleting." >&2; exit 1; fi
  echo "none"
fi

echo; echo "== Files in the database not in Cloud Storage (must be 0)"
LOCAL=$(kubectl -n "$NS" exec deploy/invenio-worker -- python -c '
from invenio_app.factory import create_api
app = create_api()
with app.app_context():
    from invenio_files_rest.models import FileInstance, Location
    print("locations:", [(l.name, l.uri, l.default) for l in Location.query.all()], flush=True)
    print(FileInstance.query.filter(~FileInstance.uri.like("s3://%")).count())
' 2>/dev/null | tail -2)
echo "$LOCAL"
COUNT=$(echo "$LOCAL" | tail -1)
if [ "$COUNT" != "0" ]; then echo "Some files are not in Cloud Storage; not deleting." >&2; exit 1; fi

if [ -n "$PROJECT" ]; then
  echo; echo "== Filestore instances in $PROJECT"
  gcloud filestore instances list --project "$PROJECT" --format="table(name,location,tier,fileShares[0].capacityGb)"
fi

if [ "$DELETE" != "--delete" ]; then
  echo; echo "Checks passed. Re-run with --delete to remove the claim and its Filestore instance."
  exit 0
fi

if kubectl -n "$NS" get pvc "$PVC" >/dev/null 2>&1; then
  echo; echo "== Deleting"
  # Retain would keep the Filestore instance after the claim goes; Delete removes it too.
  kubectl patch pv "$PV" -p '{"spec":{"persistentVolumeReclaimPolicy":"Delete"}}'
  kubectl -n "$NS" delete pvc "$PVC" --wait=true
  echo "Waiting for the volume (and its Filestore instance) to be released..."
  kubectl wait --for=delete "pv/$PV" --timeout=10m || true
fi

if [ -n "$PROJECT" ]; then
  echo; echo "== Filestore instances left in $PROJECT (should be none from this cluster)"
  gcloud filestore instances list --project "$PROJECT" --format="table(name,location,tier,fileShares[0].capacityGb)"
fi
