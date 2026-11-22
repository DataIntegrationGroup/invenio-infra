"""Development server for dev/docker-compose.yml: `invenio run`, but with a polling reloader.

`invenio run` (flask run) reloads on file-change events (watchdog/inotify). Edits made on
a Mac don't raise those events inside the container (Colima and Docker Desktop bind
mounts), so the server kept running old Python while templates, which Flask re-reads by
mtime, were already new. The "stat" reloader polls modification times instead, which
works on every bind mount.
"""

import os

from invenio_app.factory import create_app
from werkzeug.serving import run_simple

instance = os.environ["INVENIO_INSTANCE_PATH"]

if __name__ == "__main__":
    run_simple(
        "0.0.0.0",
        5000,
        create_app(),  # UI with the REST API mounted at /api, as `invenio run` serves it
        use_reloader=True,
        reloader_type="stat",
        reloader_interval=1,
        # The config files aren't Python modules, so name them to restart on their change too.
        extra_files=[f"{instance}/invenio.base.cfg", f"{instance}/invenio.cfg"],
        use_debugger=True,
        threaded=True,
    )
