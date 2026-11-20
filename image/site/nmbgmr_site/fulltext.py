"""Full-text search inside publications (PDF text).

Text is extracted from each publication's PDFs at import (scripts/seed_geoinfo.py) and sent
to ``PUT /api/nmbgmr/fulltext/<record id>``. It is stored gzipped next to the record files
(``<default files location>/nmbgmr-fulltext/<id>.txt.gz``, i.e. the Cloud Storage bucket),
never in the record itself, so record pages and API responses stay small.

When a published record is indexed, ``FulltextDumperExt`` reads the text back and adds it to
the search document as ``custom_fields.nmbgmr:fulltext`` (a ``text`` custom field, see
invenio.cfg). RDM_SEARCH's query parser includes that field, so a plain search matches words
deep inside a report. ``ExcludeFulltextParam`` drops it from search hits' ``_source`` so
result pages don't carry megabytes of text. Re-indexing (``invenio rdm rebuild-all-indices``)
re-reads the stored text, so nothing is lost.
"""

import gzip

from flask import current_app, g, jsonify, request
from invenio_access.permissions import superuser_access
from invenio_access import Permission
from invenio_files_rest.models import Location
from invenio_records.dumpers import SearchDumperExt
from invenio_records_resources.services.records.params.base import ParamInterpreter

FIELD = "nmbgmr:fulltext"
SOURCE_PATH = f"custom_fields.{FIELD}"
MAX_CHARS = 2_000_000  # ~ a 600-page report; keeps index documents reasonable
PREFIX = "nmbgmr-fulltext"


# ---------------------------------------------------------------------------- storage


def _url(recid):
    location = Location.get_default()
    if location is None:
        raise RuntimeError("no default files location")
    return f"{location.uri.rstrip('/')}/{PREFIX}/{recid}.txt.gz"


def _storage(recid):
    url = _url(recid)
    if url.startswith("s3://"):
        from invenio_s3 import S3FSFileStorage

        return S3FSFileStorage(url)
    from invenio_files_rest.storage import PyFSFileStorage

    return PyFSFileStorage(url)


def save_text(recid, text):
    data = gzip.compress(text[:MAX_CHARS].encode("utf-8"), compresslevel=6)
    with _storage(recid).open("wb") as fp:
        fp.write(data)
    return len(text[:MAX_CHARS])


def load_text(recid):
    """The stored text, or None if there is none."""
    try:
        with _storage(recid).open("rb") as fp:
            return gzip.decompress(fp.read()).decode("utf-8")
    except (FileNotFoundError, OSError):
        return None
    except Exception:  # noqa: BLE001 - never block indexing over the extra text
        current_app.logger.warning("nmbgmr fulltext: could not read text for %s", recid, exc_info=True)
        return None


# ---------------------------------------------------------------------------- indexing


class FulltextDumperExt(SearchDumperExt):
    """Add the stored PDF text to published records' search documents."""

    def dump(self, record, data):
        if getattr(record, "is_draft", False) or not getattr(record, "pid", None):
            return
        text = load_text(record.pid.pid_value)
        if text:
            data.setdefault("custom_fields", {})[FIELD] = text

    def load(self, data, record_cls):
        (data.get("custom_fields") or {}).pop(FIELD, None)


class ExcludeFulltextParam(ParamInterpreter):
    """Search hits never include the (large) text field."""

    def apply(self, identity, search, params):
        return search.source(excludes=[SOURCE_PATH])


def install():
    """Hook the dumper extension and the search param into RDM (idempotent)."""
    from invenio_rdm_records.records.api import RDMRecord
    from invenio_rdm_records.services.config import (
        RDMSearchDraftsOptions,
        RDMSearchOptions,
        RDMSearchVersionsOptions,
    )

    extensions = RDMRecord.dumper._extensions  # shared with RDMDraft (CommonFieldsMixin)
    if not any(isinstance(e, FulltextDumperExt) for e in extensions):
        extensions.append(FulltextDumperExt())
    # RDMCommunityRecordSearchOptions shares RDMSearchOptions' list.
    for opts in (RDMSearchOptions, RDMSearchVersionsOptions, RDMSearchDraftsOptions):
        if ExcludeFulltextParam not in opts.params_interpreters_cls:
            opts.params_interpreters_cls.append(ExcludeFulltextParam)


# ---------------------------------------------------------------------------- API


def _record(recid):
    from invenio_rdm_records.proxies import current_rdm_records_service

    service = current_rdm_records_service
    return service, service.record_cls.pid.resolve(recid)


def fulltext_api(recid):
    """GET: how much text is stored (?text=1: and the text). PUT (text/plain body): store
    text and re-index. Admins only (the importer's token)."""
    if not Permission(superuser_access).allows(g.identity):
        return jsonify({"status": 403, "message": "admins only"}), 403
    try:
        service, record = _record(recid)
    except Exception:  # noqa: BLE001
        return jsonify({"status": 404, "message": f"no published record {recid}"}), 404

    if request.method == "GET":
        text = load_text(recid)
        body = {"id": recid, "chars": len(text) if text else 0}
        if request.args.get("text") in ("1", "true"):
            body["text"] = text or ""  # for the importer (counties, abstracts from the PDF text)
        return jsonify(body)
    text = request.get_data(as_text=True) or ""
    if not text.strip():
        return jsonify({"status": 400, "message": "empty body"}), 400
    chars = save_text(recid, text)
    service.indexer.index(record)
    return jsonify({"id": recid, "chars": chars})
