"""Read the repository's .env file into os.environ, for the importers and maintenance scripts.

INVENIO_URL and INVENIO_TOKEN (and RS_USER/RS_KEY for the photo archive) can live in
<repo>/.env instead of being exported in every terminal. .env is gitignored; copy
.env.example to start one. A variable already set in the environment wins over the file.

Lines are KEY=VALUE, optionally prefixed with "export ", with optional single or double
quotes around the value; blank lines and # comments are skipped. No interpolation.

Standard library only. The in-cluster import job copies seed_geoinfo.py alone, without this
module, so scripts import it inside try/except and carry on without it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def parse(text):
    """{name: value} from .env text."""
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        name, value = m.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()  # trailing comment on an unquoted value
        out[name] = value
    return out


def load(path=ENV_FILE, environ=os.environ):
    """Set the file's variables that the environment doesn't already have. Returns their names."""
    path = Path(path)
    if not path.is_file():
        return []
    added = []
    for name, value in parse(path.read_text()).items():
        if name not in environ:
            environ[name] = value
            added.append(name)
    return added
