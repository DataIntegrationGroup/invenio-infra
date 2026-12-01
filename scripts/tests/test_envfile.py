"""scripts/envfile.py: the .env loader the importers share."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import envfile  # noqa: E402


def test_parse():
    text = """
# comment
INVENIO_URL=https://example.org
export INVENIO_TOKEN="abc def"
QUOTED='x#y'
TRAILING=value # note
not a line
"""
    assert envfile.parse(text) == {"INVENIO_URL": "https://example.org", "INVENIO_TOKEN": "abc def",
                                   "QUOTED": "x#y", "TRAILING": "value"}


def test_load_keeps_what_the_shell_set(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("INVENIO_URL=https://file\nINVENIO_TOKEN=from-file\n")
    environ = {"INVENIO_URL": "https://shell"}
    assert envfile.load(env_file, environ) == ["INVENIO_TOKEN"]
    assert environ == {"INVENIO_URL": "https://shell", "INVENIO_TOKEN": "from-file"}


def test_no_file(tmp_path):
    environ = {}
    assert envfile.load(tmp_path / ".env", environ) == [] and environ == {}
