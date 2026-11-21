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

Page map: when the importer sends the text page by page (JSON, see ``fulltext_api``), a
small ``<id>.pages.json`` sidecar records where each file and page starts in the stored text.
``locate()`` turns a passage (a search highlight) into ``(file key, page number)``, so search
results and answers can open the PDF previewer at that page (``goto``).
"""

import bisect
import gzip
import json
import re
import time
from urllib.parse import quote

from flask import abort, current_app, g, jsonify, redirect, request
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


def _storage(recid, suffix=".txt.gz"):
    url = _url(recid)[: -len(".txt.gz")] + suffix
    if url.startswith("s3://"):
        from invenio_s3 import S3FSFileStorage

        return S3FSFileStorage(url)
    from invenio_files_rest.storage import PyFSFileStorage

    return PyFSFileStorage(url)


def save_text(recid, text, page_map=None):
    """Store the text (and its page map: ``[{"key", "start", "pages": [offsets]}]``)."""
    data = gzip.compress(text[:MAX_CHARS].encode("utf-8"), compresslevel=6)
    with _storage(recid).open("wb") as fp:
        fp.write(data)
    with _storage(recid, ".pages.json").open("wb") as fp:
        fp.write(json.dumps({"files": page_map or []}).encode("utf-8"))
    _cache.pop(recid, None)
    return len(text[:MAX_CHARS])


def join_pages(files):
    """``[{"key", "pages": [str]}]`` -> (text, page map). Pages are joined with blank lines,
    the same separator the plain-text upload uses between files."""
    parts, page_map, pos = [], [], 0
    for f in files:
        pages = [p if isinstance(p, str) else "" for p in (f.get("pages") or [])]
        if not any(p.strip() for p in pages) or pos >= MAX_CHARS:
            continue
        if parts:
            parts.append("\n\n"); pos += 2
        starts = []
        for i, p in enumerate(pages):
            if i:
                parts.append("\n\n"); pos += 2
            starts.append(pos)
            parts.append(p); pos += len(p)
        page_map.append({"key": str(f.get("key") or ""), "start": starts[0], "pages": starts})
    return "".join(parts), page_map


def load_page_map(recid):
    try:
        with _storage(recid, ".pages.json").open("rb") as fp:
            return json.loads(fp.read().decode("utf-8")).get("files") or []
    except Exception:  # noqa: BLE001 - no map (older text) or unreadable
        return []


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


# ---------------------------------------------------------------------------- pages

_cache = {}  # recid -> (time, text, page map); a few records, for answers citing passages
_CACHE_S, _CACHE_N = 300, 32


def _text_and_map(recid):
    hit = _cache.get(recid)
    if hit and time.monotonic() - hit[0] < _CACHE_S:
        return hit[1], hit[2]
    text, page_map = load_text(recid) or "", load_page_map(recid)
    if len(_cache) >= _CACHE_N:
        _cache.pop(min(_cache, key=lambda k: _cache[k][0]), None)
    _cache[recid] = (time.monotonic(), text, page_map)
    return text, page_map


_WORD = re.compile(r"\w+")


def find(text, passage):
    """Character offset of ``passage`` (e.g. a search highlight, tags stripped) in ``text``,
    tolerant of whitespace and punctuation differences; -1 if not found."""
    words = _WORD.findall(re.sub(r"<[^>]+>", "", passage or ""))
    for n in (12, 6):
        # The first words, then (fragments can start mid-sentence after an odd character)
        # a run from the middle.
        for chunk in (words[:n], words[len(words) // 2: len(words) // 2 + n]):
            if len(chunk) < 3:
                continue
            m = re.search(r"\W+".join(map(re.escape, chunk)), text)
            if m:
                return m.start()
    return -1


def locate(recid, passage):
    """``(file key, 1-based page)`` of a passage of a record's text, or None (not found, or
    the text was stored without a page map)."""
    text, page_map = _text_and_map(recid)
    if not text or not page_map:
        return None
    pos = find(text, passage)
    if pos < 0:
        return None
    entry = None
    for f in page_map:
        if f["start"] <= pos:
            entry = f
    if not entry:
        return None
    return entry["key"], max(bisect.bisect_right(entry["pages"], pos), 1)


def page_url(recid, key, page):
    return f"/records/{recid}/preview/{quote(key)}?include_deleted=0#page={int(page)}"


def goto(recid):
    """UI: ``/nmbgmr/goto/<id>?text=<passage>`` redirects to the PDF previewer at the page
    with that passage, or to the record page if it can't tell."""
    from invenio_rdm_records.proxies import current_rdm_records_service

    try:
        current_rdm_records_service.read(g.identity, recid)
    except Exception:  # noqa: BLE001 - unknown or not visible
        abort(404)
    hit = locate(recid, request.args.get("text", "")[:2000])
    return redirect(page_url(recid, *hit) if hit else f"/records/{recid}")


# ---------------------------------------------------------------------------- highlighting

_offset_option = {"ok": None}  # does this search engine take max_analyzed_offset?


def execute_highlighted(search, highlight, options):
    """Run ``search`` highlighting the PDF text. Long reports exceed the engine's default
    highlight limit (1M characters), so ask for more where the engine takes the option;
    if it doesn't, remember that (one failed request per process, not per search) and
    highlight what it can. Returns None if highlighting fails altogether."""
    attempts = ([{"max_analyzed_offset": 999_999}] if _offset_option["ok"] is not False else []) + [{}]
    for extra in attempts:
        try:
            response = search.highlight(SOURCE_PATH, **highlight).highlight_options(**options, **extra).execute()
            if extra:
                _offset_option["ok"] = True
            return response
        except Exception as e:  # noqa: BLE001
            if extra and "max_analyzed_offset" in str(e):
                # Only the option's own rejection counts: a bad query fails both ways.
                _offset_option["ok"] = False
            current_app.logger.warning("nmbgmr: highlight failed (%s): %s", extra or "plain", str(e)[:500])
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
    """GET: how much text is stored and whether it has a page map (?text=1: and the text).
    PUT: store text and re-index; the body is either plain text or JSON
    ``{"files": [{"key": "Bulletin-163.pdf", "pages": ["page 1 text", ...]}, ...]}``.
    Admins only (the importer's token)."""
    if not Permission(superuser_access).allows(g.identity):
        return jsonify({"status": 403, "message": "admins only"}), 403
    try:
        service, record = _record(recid)
    except Exception:  # noqa: BLE001
        return jsonify({"status": 404, "message": f"no published record {recid}"}), 404

    if request.method == "GET":
        text = load_text(recid)
        body = {"id": recid, "chars": len(text) if text else 0, "paged": bool(text and load_page_map(recid))}
        if request.args.get("text") in ("1", "true"):
            body["text"] = text or ""  # for the importer (counties, abstracts from the PDF text)
        return jsonify(body)
    page_map = None
    if request.is_json:
        files = (request.get_json(silent=True) or {}).get("files")
        if not isinstance(files, list):
            return jsonify({"status": 400, "message": 'expected {"files": [{"key", "pages"}]}'}), 400
        text, page_map = join_pages([f for f in files if isinstance(f, dict)])
    else:
        text = request.get_data(as_text=True) or ""
    if not text.strip():
        return jsonify({"status": 400, "message": "empty body"}), 400
    chars = save_text(recid, text, page_map)
    service.indexer.index(record)
    return jsonify({"id": recid, "chars": chars})
