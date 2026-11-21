#!/usr/bin/env bash
# Initialize the local dev instance: tables, indices, files location, custom fields,
# vocabularies, static pages, an admin user and a personal access token for the API.
#
# Usage:  dev/setup.sh [admin-email] [password]     (defaults: admin@example.org / changeme123)
#         dev/setup.sh --reset [...]                wipe the database and indices first
#
# Safe to re-run without --reset: steps that already happened report and move on.
set -euo pipefail
cd "$(dirname "$0")"

RESET=
if [ "${1:-}" = "--reset" ]; then RESET=1; shift; fi
ADMIN_EMAIL=${1:-admin@example.org}
ADMIN_PASSWORD=${2:-changeme123}

docker compose up -d --wait web worker

docker compose exec -T -e RESET="$RESET" -e ADMIN_EMAIL="$ADMIN_EMAIL" -e ADMIN_PASSWORD="$ADMIN_PASSWORD" \
  web bash -s <<'EOF'
set -u
# Run a step quietly; on failure (usually "already exists" on a re-run) show its last line.
step() {
  echo ">>> $*"
  local out
  if ! out=$("$@" 2>&1); then
    echo "    skipped: $(grep -v '^\s*$' <<<"$out" | tail -n 1)"
  fi
}
if [ -n "$RESET" ]; then
  step invenio db destroy --yes-i-know
  step invenio db init
  step invenio index destroy --force --yes-i-know
fi
step invenio db create
step invenio index init
step invenio index queue init purge
step invenio files location create --default default-location "$INVENIO_INSTANCE_PATH/data"
step invenio rdm-records custom-fields init
step invenio communities custom-fields init
# Vocabularies (languages, licenses, resource types, ...): queued for the worker.
step invenio rdm-records fixtures
step invenio rdm fixtures
step invenio rdm pages create --force
step invenio roles create admin
step invenio access allow superuser-access role admin
step invenio users create "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" --active --confirm
step invenio roles add "$ADMIN_EMAIL" admin
# The fixtures queue one Celery task per vocabulary entry (thousands); communities and
# records can't be created until the community types and funders are in.
echo ">>> waiting for the worker to load vocabularies"
left=-1
for _ in $(seq 1 360); do
  left=$(curl -s -u guest:guest http://mq:15672/api/queues/%2F/celery \
         | python -c 'import json,sys; print(json.load(sys.stdin)["messages"])' 2>/dev/null || echo -1)
  [ "$left" = 0 ] && break
  printf '\r    %s tasks left ' "$left"
  sleep 5
done
echo
[ "$left" = 0 ] || echo "    still loading: watch 'docker compose logs -f worker'"
echo
echo "Personal access token for $ADMIN_EMAIL (INVENIO_TOKEN for scripts/seed_geoinfo.py):"
invenio tokens create --name "dev-$(date +%s)" --user "$ADMIN_EMAIL" --internal 2>/dev/null | tail -n 1
EOF

# Their pooled database connections point at the database --reset dropped.
[ -z "$RESET" ] || docker compose restart web worker >/dev/null

cat <<MSG

Ready: http://localhost:5000   (log in as $ADMIN_EMAIL / $ADMIN_PASSWORD)

Add sample publications from GeoInfo with the token above, e.g.:
  INVENIO_URL=http://localhost:5000 INVENIO_TOKEN=<token> python3 scripts/seed_geoinfo.py --count 3
MSG
