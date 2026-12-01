#!/usr/bin/env bash
# Run scripts/seed_geoinfo.py inside the cluster as a Kubernetes Job, so the full catalog
# (~1,300 publications, many GB of PDFs) moves at datacenter speed instead of through a
# laptop's uplink. Uses the deployed instance image (it has Python; the script is stdlib-only).
#
# Usage:  INVENIO_TOKEN=... scripts/run_import_job.sh [seed_geoinfo.py args]
#         e.g. scripts/run_import_job.sh --count 10000            # everything
#              scripts/run_import_job.sh --series ofgm,gm --count 10000
#              scripts/run_import_job.sh --update --fulltext --count 10000   # backfill regions + PDF text
#
# The token goes into a Kubernetes Secret (not the Job spec). Re-running is safe: the
# importer skips publications already imported. Follow progress with:
#   kubectl -n invenio logs -f job/geoinfo-import
set -euo pipefail
cd "$(dirname "$0")/.."

# INVENIO_TOKEN from the repo's .env when not exported (scripts/envfile.py, .env.example).
if [ -z "${INVENIO_TOKEN:-}" ] && [ -f .env ]; then
  INVENIO_TOKEN=$(sed -nE 's/^[[:space:]]*(export[[:space:]]+)?INVENIO_TOKEN[[:space:]]*=[[:space:]]*["'"'"']?([^"'"'"']*)["'"'"']?[[:space:]]*$/\2/p' .env | tail -n1)
fi

NS=${NS:-invenio}
JOB=geoinfo-import
: "${INVENIO_TOKEN:?export INVENIO_TOKEN or put it in .env (Invenio: user menu > Applications > Personal access tokens)}"
ARGS=("$@")
[ ${#ARGS[@]} -eq 0 ] && ARGS=(--count 10000)

URL=$(cd envs/prod/app && terraform output -raw url)
IMAGE=$(kubectl -n "$NS" get deploy invenio-worker -o jsonpath='{.spec.template.spec.containers[0].image}')
echo "Importer image: $IMAGE"
echo "Invenio:        $URL"
echo "Arguments:      ${ARGS[*]}"

# Script and community logos as ConfigMaps; token as a Secret.
kubectl -n "$NS" create configmap geoinfo-import-script --from-file=scripts/seed_geoinfo.py \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create configmap geoinfo-import-logos --from-file=scripts/community_logos/ \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic geoinfo-import-token --from-literal=INVENIO_TOKEN="$INVENIO_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f -

kubectl -n "$NS" delete job "$JOB" --ignore-not-found --wait=true

args_json=$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${ARGS[@]}")
kubectl -n "$NS" apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: ${JOB}
  labels: {app: geoinfo-import}
spec:
  # Re-running is safe (done records are skipped), so an interrupted pod just starts over.
  backoffLimit: 4
  ttlSecondsAfterFinished: 604800
  template:
    metadata:
      labels: {app: geoinfo-import}
      annotations:
        # Autopilot otherwise moves pods off nodes it scales down or upgrades, which
        # deletes this pod mid-import (no logs, no error).
        cluster-autoscaler.kubernetes.io/safe-to-evict: "false"
    spec:
      restartPolicy: Never
      containers:
        - name: import
          image: ${IMAGE}
          # The image's virtualenv python has pypdf (PDF text for full-text search).
          command:
            - bash
            - -c
            - |
              for py in "\${VIRTUAL_ENV:-/nonexistent}/bin/python" /opt/invenio/src/.venv/bin/python python3; do
                command -v "\$py" >/dev/null 2>&1 && exec "\$py" -u /seed-script/seed_geoinfo.py "\$@"
              done
              echo "no python found" >&2; exit 1
            - seed
          args: ${args_json}
          env:
            - name: INVENIO_URL
              value: "${URL}"
            - name: INVENIO_TOKEN
              valueFrom: {secretKeyRef: {name: geoinfo-import-token, key: INVENIO_TOKEN}}
            - name: NMBGMR_LOGO_DIR
              value: /seed-logos
          resources:
            # files (up to --max-file-mb, default 250) are held in memory while uploading,
            # plus their text extraction
            requests: {cpu: "1", memory: "3Gi", ephemeral-storage: "1Gi"}
            limits: {cpu: "1", memory: "3Gi", ephemeral-storage: "1Gi"}
          volumeMounts:
            - {name: script, mountPath: /seed-script}
            - {name: logos, mountPath: /seed-logos}
      volumes:
        - name: script
          configMap: {name: geoinfo-import-script}
        - name: logos
          configMap: {name: geoinfo-import-logos}
EOF

echo
echo "Started. Follow with:  kubectl -n $NS logs -f job/$JOB"
echo "(Ctrl-C stops following, not the job.)"
