"""Covers rendered from a publication's title page, for publications without a cover image.

Many older publications have no cover image on GeoInfo, so series pages, search results and
the front page would show a placeholder. The importer renders page 1 of the main PDF
(pypdfium2) and sends it to ``PUT /api/nmbgmr/cover/<record id>`` (admins). It is stored as a
sidecar next to the record files (``<default files location>/nmbgmr-covers/<id>.jpg``), not as
a record file, so publications keep exactly their published files and covers can be
regenerated or removed freely. ``GET /api/nmbgmr/cover/<id>.jpg`` serves it (public records).
"""

import time

from flask import Response, abort, current_app, g, jsonify, request
from invenio_access import Permission
from invenio_access.permissions import superuser_access
from invenio_files_rest.models import Location

PREFIX = "nmbgmr-covers"
MAX_BYTES = 2 * 1024 * 1024
_INDEX = {"at": 0.0, "ids": set()}
_INDEX_TTL = 600  # seconds


def _base():
    location = Location.get_default()
    if location is None:
        raise RuntimeError("no default files location")
    return location.uri.rstrip("/")


def _storage(url):
    if url.startswith("s3://"):
        from invenio_s3 import S3FSFileStorage

        return S3FSFileStorage(url)
    from invenio_files_rest.storage import PyFSFileStorage

    return PyFSFileStorage(url)


def _url(recid):
    return f"{_base()}/{PREFIX}/{recid}.jpg"


def available():
    """Record ids that have a rendered cover (listing cached for a few minutes)."""
    if time.time() - _INDEX["at"] < _INDEX_TTL:
        return _INDEX["ids"]
    ids = set()
    try:
        base = f"{_base()}/{PREFIX}"
        if base.startswith("s3://"):
            fs, _ = _storage(base + "/x.jpg")._get_fs()
            names = fs.ls(base[len("s3://"):], detail=False)
        else:
            import os

            path = base[len("file://"):] if base.startswith("file://") else base
            names = os.listdir(path) if os.path.isdir(path) else []
        ids = {n.rsplit("/", 1)[-1][:-4] for n in names if n.endswith(".jpg")}
    except Exception:  # noqa: BLE001 - no covers yet, or storage hiccup: fall back to placeholders
        current_app.logger.info("nmbgmr covers: listing failed", exc_info=True)
    _INDEX.update(at=time.time(), ids=ids)
    return ids


def read_cover(recid):
    """The rendered cover's JPEG bytes, or None."""
    try:
        with _storage(_url(recid)).open("rb") as fp:
            return fp.read()
    except (FileNotFoundError, OSError):
        return None


def url_for_cover(recid):
    return f"/api/nmbgmr/cover/{recid}.jpg"


def cover_api(recid):
    """GET <id>.jpg: the rendered cover (public records). PUT <id> (image/jpeg body, admins):
    store it."""
    if request.method == "PUT":
        if not Permission(superuser_access).allows(g.identity):
            return jsonify({"status": 403, "message": "admins only"}), 403
        data = request.get_data()
        if not data or len(data) > MAX_BYTES or not data.startswith(b"\xff\xd8"):
            return jsonify({"status": 400, "message": "send a JPEG under 2 MB"}), 400
        with _storage(_url(recid)).open("wb") as fp:
            fp.write(data)
        _INDEX["ids"].add(recid)
        return jsonify({"id": recid, "bytes": len(data)})

    recid = recid[:-4] if recid.endswith(".jpg") else recid
    from invenio_rdm_records.proxies import current_rdm_records_service

    try:
        current_rdm_records_service.read(g.identity, recid)  # 404/403 for unknown or restricted
    except Exception:  # noqa: BLE001
        abort(404)
    try:
        with _storage(_url(recid)).open("rb") as fp:
            data = fp.read()
    except (FileNotFoundError, OSError):
        abort(404)
    resp = Response(data, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp
