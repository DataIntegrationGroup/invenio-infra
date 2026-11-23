"""Bookstore admin: register publications for sale in Lightspeed Retail (R-Series).

UI (administrators only; 404 unless NMBGMR_LIGHTSPEED_ENABLED):
  GET  /nmbgmr/lightspeed                    maps (or any series) with their bookstore items;
                                             ?series=maps|all|<series>&q=...&todo=1&page=N
  GET  /nmbgmr/lightspeed/<recid>            the "register for sale" form for one record
  POST /nmbgmr/lightspeed/<recid>            create the items (one per format) and link them
  GET  /nmbgmr/lightspeed/connect            send the admin to Lightspeed to authorize
  GET  /nmbgmr/lightspeed/callback           Lightspeed's redirect back (code -> tokens)

Registering a format creates a Lightspeed item whose customSku is derived from the series and
number (OF-GM-318, OF-GM-318-CD) unless an item with that SKU already exists, in which case
it is linked instead: re-running never makes duplicates. The items are written back to the
record as ``custom_fields["nmbgmr:lightspeed_items"]`` ([{sku, item_id, format, registered}]),
a metadata-only edit of the published record (same version, same DOI).

Demo mode (NMBGMR_LIGHTSPEED_DEMO): the same pages against a stand-in Lightspeed kept in the
cache; no account, no credentials, nothing leaves the site. Items it links are marked
``demo: true`` and ignored (then replaced) once demo mode is off.

Tokens: the Lightspeed refresh token is kept in Secret Manager
(NMBGMR_LIGHTSPEED_REFRESH_TOKEN_SECRET, envs/prod/app/lightspeed.tf) because Lightspeed may
replace it on every refresh and the pods' Redis is not durable. The access token is shared
between pods through the cache. Without a secret configured (local development) the refresh
token lives in the cache.
"""

import base64
import re
import secrets
from datetime import datetime, timezone

import requests
from flask import (
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user
from flask_wtf.csrf import CSRFError, generate_csrf, validate_csrf
from invenio_access import Permission
from invenio_access.permissions import superuser_access, system_identity
from invenio_cache import current_cache
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_search.engine import dsl
from urllib.parse import urlencode
from wtforms.validators import ValidationError as WTFValidationError

from . import ask, catalog
from .lightspeed_client import (
    DEFAULT_API_URL,
    DEFAULT_AUTHORIZE_URL,
    DEFAULT_FORMATS,
    DEFAULT_SCOPE,
    DEFAULT_TOKEN_URL,
    DemoLightspeedClient,
    LightspeedClient,
    LightspeedError,
    NotConnected,
    item_description,
    item_payload,
    normalize_price,
    suggested_items,
)

LINK_FIELD = "nmbgmr:lightspeed_items"
MAP_SERIES = ["Open-file Geologic Map", "Geologic Map"]
PAGE_SIZE = 25
SKU_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,39}$")
CACHE_REFRESH_KEY = "nmbgmr:lightspeed:refresh"
CACHE_ACCOUNT_KEY = "nmbgmr:lightspeed:account"
STATE_KEY = "nmbgmr_lightspeed_state"
SECRETS_API = "https://secretmanager.googleapis.com/v1/"

LIST_FIELDS = [
    "id",
    "metadata.title",
    "metadata.publication_date",
    "custom_fields.nmbgmr:series",
    "custom_fields.nmbgmr:number",
    f"custom_fields.{LINK_FIELD}",
]


def _cfg(name, default=None):
    return current_app.config.get(f"NMBGMR_LIGHTSPEED_{name}", default)


def enabled():
    return bool(_cfg("ENABLED"))


def demo():
    """Demo mode: a stand-in Lightspeed inside the site (DemoLightspeedClient); nothing is
    sent anywhere. Records still get their items, marked ``demo``, so the whole flow shows."""
    return bool(_cfg("DEMO"))


def is_admin():
    return current_user.is_authenticated and Permission(superuser_access).allows(g.identity)


def _guard():
    """404 when off (the pages don't exist); login, then 403 for non-admins."""
    if not enabled():
        abort(404)
    if not current_user.is_authenticated:
        return redirect(url_for("security.login", next=request.full_path.rstrip("?")))
    if not is_admin():
        abort(403)
    return None


# ---------------------------------------------------------------------------- tokens


def _google_headers():
    try:
        return {"Authorization": f"Bearer {ask._access_token()}"}
    except ask.AskError as e:
        raise LightspeedError(f"can't reach Secret Manager: {e}", 503)


def _secret_name(value):
    """'lightspeed-refresh-token' -> 'projects/<this project>/secrets/lightspeed-refresh-token'."""
    if value.startswith("projects/"):
        return value
    try:
        return f"projects/{ask._project()}/secrets/{value}"
    except ask.AskError as e:
        raise LightspeedError(f"can't reach Secret Manager: {e}", 503)


def _access_secret(name):
    """Latest version of a secret -> (text or None, version name or None)."""
    r = requests.get(f"{SECRETS_API}{name}/versions/latest:access", headers=_google_headers(), timeout=10)
    if r.status_code in (400, 404):
        return None, None  # no version yet (404), or the latest is disabled/destroyed (400)
    if r.status_code >= 400:
        raise LightspeedError(f"Secret Manager: {r.status_code} reading {name.rsplit('/', 1)[-1]}", 503)
    body = r.json()
    text = base64.b64decode(body["payload"]["data"]).decode().strip()
    return (text or None), body.get("name")


class SecretManagerTokenStore:
    """Refresh token in a Secret Manager secret: each new token is a new version; the
    version it replaces is destroyed (best effort) so versions don't pile up."""

    def __init__(self, secret):
        self.name = _secret_name(secret)
        self._version = None

    def get_refresh_token(self):
        token, self._version = _access_secret(self.name)
        return token

    def set_refresh_token(self, token):
        if self._version is None:  # e.g. after Connect: find the version being replaced
            try:
                _, self._version = _access_secret(self.name)
            except LightspeedError:
                pass
        data = base64.b64encode(token.encode()).decode()
        r = requests.post(f"{SECRETS_API}{self.name}:addVersion", headers=_google_headers(), timeout=10,
                          json={"payload": {"data": data}})
        if r.status_code >= 400:
            raise LightspeedError(f"Secret Manager: {r.status_code} saving the Lightspeed token", 503)
        new_version = r.json().get("name")
        old, self._version = self._version, new_version
        if old and old != new_version:
            try:
                requests.post(f"{SECRETS_API}{old}:destroy", headers=_google_headers(), timeout=10, json={})
            except requests.RequestException:
                pass


class CacheTokenStore:
    """Local development: the refresh token in the cache (lost if Redis is flushed)."""

    def get_refresh_token(self):
        return current_cache.get(CACHE_REFRESH_KEY)

    def set_refresh_token(self, token):
        current_cache.set(CACHE_REFRESH_KEY, token, timeout=0)


_client_secret = {}


def _client_secret_value():
    value = _cfg("CLIENT_SECRET")
    if value:
        return value
    secret = _cfg("CLIENT_SECRET_SECRET")
    if not secret:
        raise LightspeedError("no Lightspeed client secret configured", 503)
    if secret not in _client_secret:
        text, _ = _access_secret(_secret_name(secret))
        if not text:
            raise LightspeedError("the Lightspeed client secret in Secret Manager has no value yet", 503)
        _client_secret[secret] = text
    return _client_secret[secret]


def _token_store():
    secret = _cfg("REFRESH_TOKEN_SECRET")
    return SecretManagerTokenStore(secret) if secret else CacheTokenStore()


def client():
    if demo():
        return DemoLightspeedClient(current_cache)
    if not _cfg("CLIENT_ID"):
        raise LightspeedError("NMBGMR_LIGHTSPEED_CLIENT_ID is not set", 503)
    return LightspeedClient(
        _cfg("CLIENT_ID"),
        _client_secret_value(),
        _token_store(),
        account_id=str(_cfg("ACCOUNT_ID") or "") or current_cache.get(CACHE_ACCOUNT_KEY),
        api_url=_cfg("API_URL", DEFAULT_API_URL),
        token_url=_cfg("TOKEN_URL", DEFAULT_TOKEN_URL),
        access_cache=current_cache,
    )


def _remember_account(c):
    if demo():
        return
    current_cache.set(CACHE_ACCOUNT_KEY, c.get_account_id(), timeout=0)


# ---------------------------------------------------------------------------- record link


class LinkError(Exception):
    pass


def linked_items(record, all_modes=False):
    """The record's bookstore items. Outside demo mode, items registered in demo mode are
    left out (and dropped on the next registration), so they never block a real one."""
    items = list(((record.get("custom_fields") or {}).get(LINK_FIELD)) or [])
    if all_modes or demo():
        return items
    return [e for e in items if not e.get("demo")]


def _without_link(data):
    cf = dict(data.get("custom_fields") or {})
    cf.pop(LINK_FIELD, None)
    return data.get("metadata"), cf


def link_items(recid, entries):
    """Merge ``entries`` (by SKU) into the record's bookstore items and publish the edit.

    Refuses when the record has a draft with unpublished changes: publishing here would
    publish someone else's half-done edit along with the link.
    """
    svc = current_rdm_records_service
    record = svc.read(system_identity, recid).data
    draft = svc.edit(system_identity, recid)
    data = draft.data
    if _without_link(data) != _without_link(record):
        raise LinkError(
            "this record has unpublished edits; publish or discard that draft, then register again "
            "(the Lightspeed items were created: registering again links them without duplicating)")
    merged = {e["sku"]: e for e in linked_items(record)}
    for e in entries:
        merged[e["sku"]] = e
    data.setdefault("custom_fields", {})[LINK_FIELD] = sorted(merged.values(), key=lambda e: e["sku"])
    svc.update_draft(system_identity, recid, data)
    svc.publish(system_identity, recid)


# ---------------------------------------------------------------------------- views


def _formats():
    return _cfg("FORMATS") or DEFAULT_FORMATS


def _connected():
    if demo():
        return True
    try:
        return bool(_token_store().get_refresh_token())
    except LightspeedError:
        return False


def index():
    guarded = _guard()
    if guarded:
        return guarded
    series = request.args.get("series", "maps")
    q = request.args.get("q", "").strip()
    todo = request.args.get("todo") == "1"
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    if series == "maps":
        extra = dsl.Q("terms", **{"custom_fields.nmbgmr:series": MAP_SERIES})
    elif series == "all":
        extra = dsl.Q("exists", field="custom_fields.nmbgmr:series")
    else:
        extra = dsl.Q("term", **{"custom_fields.nmbgmr:series": series})
    if todo:
        extra &= ~dsl.Q("exists", field=f"custom_fields.{LINK_FIELD}.sku")
    total, hits = catalog.search(extra_filter=extra, q=q, size=PAGE_SIZE, page=page, fields=LIST_FIELDS,
                                 sort=None if q else ["-metadata.publication_date", "-created"])
    rows = []
    for h in hits:
        cf = h.get("custom_fields") or {}
        rows.append({"id": h["id"], "title": (h.get("metadata") or {}).get("title"),
                     "date": (h.get("metadata") or {}).get("publication_date"),
                     "series": cf.get("nmbgmr:series"), "number": cf.get("nmbgmr:number"),
                     "items": linked_items(h)})
    pages = max(1, -(-total // PAGE_SIZE))
    return render_template("nmbgmr_site/lightspeed.html", rows=rows, total=total, page=page, pages=pages,
                           series=series, q=q, todo=todo, connected=_connected(), demo=demo(),
                           series_options=current_app.config.get("NMBGMR_SERIES", []))


def _read_record(recid):
    try:
        return current_rdm_records_service.read(g.identity, recid).data
    except Exception:  # noqa: BLE001  (unknown id, deleted, not visible)
        abort(404)


def _rows_for(record):
    cf = record.get("custom_fields") or {}
    linked = {e.get("format"): e for e in linked_items(record)}
    rows = []
    for i, s in enumerate(suggested_items(cf.get("nmbgmr:series"), cf.get("nmbgmr:number"), _formats())):
        rows.append({**s, "first": i == 0, "linked": linked.get(s["key"]),
                     "include": i == 0 and s["key"] not in linked, "price": "", "error": None, "result": None})
    return rows


def register(recid):
    guarded = _guard()
    if guarded:
        return guarded
    record = _read_record(recid)
    cf = record.get("custom_fields") or {}
    rows = _rows_for(record)
    problem = None

    if request.method == "POST":
        try:
            validate_csrf(request.form.get("csrf_token"))
        except (CSRFError, WTFValidationError):
            abort(400, "The form expired; reload the page and try again.")
        # 1. Read and check every row before calling Lightspeed.
        for row in rows:
            key = row["key"]
            row["include"] = request.form.get(f"{key}-include") == "1"
            row["sku"] = (request.form.get(f"{key}-sku") or "").strip().upper()
            row["price"] = (request.form.get(f"{key}-price") or "").strip()
            if not row["include"]:
                continue
            if not SKU_RE.match(row["sku"]):
                row["error"] = "SKU: letters, digits, '-', '.' or '_', up to 40 characters."
            try:
                row["price_value"] = normalize_price(row["price"])
            except ValueError:
                row["error"] = "Price: a number like 12 or 12.50, or leave it blank."
        chosen = [r for r in rows if r["include"]]
        skus = [r["sku"] for r in chosen]
        if not chosen:
            problem = "Tick at least one format."
        elif len(set(skus)) != len(skus):
            problem = "Two formats have the same SKU."
        elif not any(r["error"] for r in rows):
            # 2. Create (or find) the items, then link whatever succeeded.
            try:
                c = client()
                _remember_account(c)
                entries = []
                for row in chosen:
                    payload = item_payload(
                        item_description(cf.get("nmbgmr:series"), cf.get("nmbgmr:number"),
                                         record["metadata"].get("title"), row["label"], row["first"]),
                        row["sku"], row.get("price_value"), _cfg("CATEGORY_ID"))
                    try:
                        item, created = c.register(payload)
                    except NotConnected:
                        raise
                    except LightspeedError as e:
                        row["error"] = str(e)
                        continue
                    row["result"] = {"item_id": str(item["itemID"]), "created": created,
                                     "price_ignored": not created and row.get("price_value") is not None}
                    entries.append({"sku": row["sku"], "item_id": str(item["itemID"]), "format": row["key"],
                                    "registered": datetime.now(timezone.utc).date().isoformat(),
                                    **({"demo": True} if demo() else {})})
                if entries:
                    try:
                        link_items(recid, entries)
                    except LinkError as e:
                        problem = str(e)
                    else:
                        record = current_rdm_records_service.read(g.identity, recid).data
                        for row in rows:
                            row["linked"] = next((e for e in linked_items(record) if e.get("format") == row["key"]),
                                                 row["linked"])
            except NotConnected as e:
                problem = f"{e}. An administrator has to connect the bookstore's Lightspeed account first."
            except LightspeedError as e:
                problem = str(e)

    return render_template("nmbgmr_site/lightspeed_register.html", record=record, cf=cf, rows=rows,
                           problem=problem, csrf_token=generate_csrf(), connected=_connected(),
                           back=request.args.get("back") or url_for("nmbgmr_site.lightspeed"),
                           admin_url=None if demo() else _cfg("ITEM_URL"), demo=demo())


def connect():
    guarded = _guard()
    if guarded:
        return guarded
    if demo():
        flash("Demo mode: there is no Lightspeed account to connect; registering works without one.", "success")
        return redirect(url_for("nmbgmr_site.lightspeed"))
    if not _cfg("CLIENT_ID"):
        abort(503, "NMBGMR_LIGHTSPEED_CLIENT_ID is not set")
    state = secrets.token_urlsafe(24)
    session[STATE_KEY] = state
    params = {"response_type": "code", "client_id": _cfg("CLIENT_ID"),
              "scope": _cfg("SCOPE", DEFAULT_SCOPE), "state": state}
    return redirect(f"{_cfg('AUTHORIZE_URL', DEFAULT_AUTHORIZE_URL)}?{urlencode(params)}")


def callback():
    guarded = _guard()
    if guarded:
        return guarded
    expected = session.pop(STATE_KEY, None)
    if not expected or request.args.get("state") != expected:
        abort(400, "This sign-in link has expired or was not started here; connect again.")
    if request.args.get("error"):
        flash(f"Lightspeed did not authorize the connection: {request.args['error']}", "error")
        return redirect(url_for("nmbgmr_site.lightspeed"))
    try:
        c = client()
        c.exchange_code(request.args.get("code", ""))
        current_cache.delete(CACHE_ACCOUNT_KEY)
        c.account_id = str(_cfg("ACCOUNT_ID")) if _cfg("ACCOUNT_ID") else None
        _remember_account(c)
        flash(f"Connected to Lightspeed account {c.account_id}.", "success")
    except LightspeedError as e:
        flash(f"Connecting to Lightspeed failed: {e}", "error")
    return redirect(url_for("nmbgmr_site.lightspeed"))
