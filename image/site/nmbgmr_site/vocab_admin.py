"""Administration: the entries of one vocabulary, at /administration/vocabulary-types/<type>.

InvenioRDM's admin lists the vocabulary types (Site management > Vocabulary Types) and links
each to /administration/vocabulary-types/<type>, but invenio-vocabularies 13 registers no page
there, so every link was a 404 (its list view sets display_read, which the admin's
JavaScript ignores). This is that page: the entries, searchable, 50 a page, each with a
link to its JSON in the API. Administrators only; read-only.
"""

from flask import abort, g, redirect, render_template, request, url_for
from flask_login import current_user
from invenio_access import Permission
from invenio_access.permissions import superuser_access
from invenio_records_resources.proxies import current_service_registry
from invenio_vocabularies.proxies import current_service as vocabularies
from invenio_vocabularies.records.models import VocabularyType

# Vocabularies with a service (and API endpoint, /api/<type>) of their own; the rest share the
# generic one (/api/vocabularies/<type>).
OWN_SERVICE = ("names", "affiliations", "funders", "awards", "subjects")
PAGE_SIZE = 50


def _en(value):
    """A multilingual {"en": ...} value (or a plain string) as text."""
    if isinstance(value, dict):
        return value.get("en") or next(iter(value.values()), "")
    return value or ""


def entry_row(vtype, hit):
    """(id, label, details, api path) for one entry, whatever the vocabulary."""
    id_ = hit.get("id", "")
    if vtype == "names":
        label = hit.get("name") or ", ".join(x for x in (hit.get("family_name"), hit.get("given_name")) if x)
        details = "; ".join(a.get("name", "") for a in hit.get("affiliations") or [])
    elif vtype == "awards":
        label = _en(hit.get("title"))
        details = " · ".join(x for x in (hit.get("number"), (hit.get("funder") or {}).get("name")) if x)
    elif vtype in ("funders", "affiliations"):
        label = hit.get("name") or _en(hit.get("title"))
        details = " · ".join(x for x in (hit.get("acronym"), hit.get("country_name") or hit.get("country")) if x)
    elif vtype == "subjects":
        label = hit.get("subject") or _en(hit.get("title"))
        details = hit.get("scheme") or ""
    else:
        label = _en(hit.get("title"))
        props = hit.get("props") or {}
        details = " · ".join(f"{k}: {v}" for k, v in props.items() if v not in (None, ""))
    api = f"/api/{vtype}/{id_}" if vtype in OWN_SERVICE else f"/api/vocabularies/{vtype}/{id_}"
    return {"id": id_, "label": label, "details": details, "api": api}


def vocabulary_entries(vtype):
    if not current_user.is_authenticated:
        return redirect(url_for("security.login", next=request.full_path.rstrip("?")))
    if not Permission(superuser_access).allows(g.identity):
        abort(403)
    own = vtype in OWN_SERVICE
    if not own and VocabularyType.query.filter_by(id=vtype).one_or_none() is None:
        abort(404)

    q = (request.args.get("q") or "").strip()
    page = max(request.args.get("page", 1, type=int) or 1, 1)
    params = {"q": q, "page": page, "size": PAGE_SIZE}
    error, total, rows = None, 0, []
    try:
        if own:
            result = current_service_registry.get(vtype).search(g.identity, params=params)
        else:
            result = vocabularies.search(g.identity, params=params, type=vtype)
        total = result.total
        rows = [entry_row(vtype, hit) for hit in result.hits]
    except Exception as e:  # noqa: BLE001 - a malformed query shouldn't break the page
        error = str(e)[:300]
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return render_template(
        "nmbgmr_site/vocabulary_entries.html", vtype=vtype, q=q, page=min(page, pages), pages=pages,
        total=total, rows=rows, error=error,
        api_search=(f"/api/{vtype}" if own else f"/api/vocabularies/{vtype}"),
    )
