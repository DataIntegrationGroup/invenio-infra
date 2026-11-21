#!/usr/bin/env bash
# Rebuild the JS/CSS bundles in the running web container after editing image/assets
# (the LESS theme) or image/static. Templates and nmbgmr_site Python need no rebuild.
#
# The first run installs the npm packages (several minutes); later runs reuse them while
# the container lives. The result lives in the container: `docker compose up` keeps it,
# but recreating the container (down/up, a compose file change) goes back to the bundle
# baked into the image, so run this again or rebuild the image.
set -euo pipefail
cd "$(dirname "$0")"

docker compose exec -T web bash -s <<'EOF'
set -euo pipefail
# The webpack project: WEBPACKEXT_PROJECT_BUILDDIR in dev/invenio.dev.cfg.
ASSETS=/opt/invenio/var/assets
cp -r /opt/invenio/src/static-dev/. "$INVENIO_INSTANCE_PATH/static/"
mkdir -p "$ASSETS"
cp -r /opt/invenio/src/assets-dev/. "$ASSETS/"
invenio collect
if [ -d "$ASSETS/node_modules" ]; then
  invenio webpack create && invenio webpack build
else
  invenio webpack buildall
fi
EOF
echo "Rebuilt. Reload the page (hard refresh)."
