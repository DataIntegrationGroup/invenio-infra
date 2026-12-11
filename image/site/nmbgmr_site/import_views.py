"""``/uploads/import``: start a draft from a DOI or a MARCXML file (metadata_import.py).

Signed-in users only, like the upload form. Each imported record becomes a draft owned by
the person importing it; with a community chosen, the draft is filed for that community's
review (the same request the form's "Select a community" makes). Nothing is published here:
the depositor opens the draft in the upload form, checks it, adds files and submits it for
review as usual (staff guide, section 5C).
"""

import urllib.error

from flask import abort, current_app, g, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError, generate_csrf, validate_csrf
from invenio_communities.proxies import current_communities
from invenio_rdm_records.proxies import current_rdm_records_service
from wtforms.validators import ValidationError as WTFValidationError

from . import metadata_import as mi

MAX_RECORDS = 50  # per upload here; more than that is a job for scripts/import_metadata.py


def _communities():
    try:
        res = current_communities.service.search(g.identity, params={"size": 100})
        hits = list(res.hits)
    except Exception:  # noqa: BLE001 - the page still works without the list
        current_app.logger.exception("community list for metadata import")
        return []
    return sorted(({"id": h["id"], "title": h["metadata"]["title"]} for h in hits), key=lambda c: c["title"].lower())


def _existing(doi):
    """A published record that already has this DOI, or None."""
    if not doi:
        return None
    res = current_rdm_records_service.search(
        g.identity, params={"q": 'pids.doi.identifier:"{}"'.format(doi.replace("\\", "\\\\").replace('"', '\\"')), "size": 1})
    for hit in res.hits:
        return hit
    return None


def _create(draft, community_id):
    """Create one draft and file it for review. -> result dict for the page."""
    meta = draft["metadata"]
    out = {"title": meta.get("title") or "(no title)", "doi": (draft["pids"].get("doi") or {}).get("identifier")}
    dup = _existing(out["doi"])
    if dup:
        out["existing"] = dup["id"]
        return out
    item = current_rdm_records_service.create(g.identity, draft)
    out["id"] = item.id
    out["missing"] = mi.problems(draft)
    out["errors"] = [e.get("field") for e in (item.errors or []) if e.get("field")]
    if community_id:
        try:
            current_rdm_records_service.review.update(
                g.identity, item.id, {"receiver": {"community": community_id}, "type": "community-submission"})
            out["community"] = True
        except Exception as e:  # noqa: BLE001 - the draft exists; say why it isn't filed
            out["community_error"] = str(e) or e.__class__.__name__
    return out


def import_page():
    if not current_user.is_authenticated:
        return redirect(url_for("security.login", next=request.path))
    communities = _communities()
    form = {"doi": "", "community": request.args.get("community", ""), "metadata_only": True}
    problem = None
    if request.method == "POST":
        try:
            validate_csrf(request.form.get("csrf_token"))
        except (CSRFError, WTFValidationError):
            abort(400, "The form expired; reload the page and try again.")
        form = {"doi": (request.form.get("doi") or "").strip(),
                "community": request.form.get("community") or "",
                "metadata_only": request.form.get("metadata_only") == "1"}
        upload = request.files.get("marcxml")
        has_file = bool(upload and upload.filename)
        if form["community"] and form["community"] not in {c["id"] for c in communities}:
            form["community"] = ""
        kw = {"series": current_app.config.get("NMBGMR_SERIES", ()),
              "counties": current_app.config.get("NM_COUNTIES", ()),
              "metadata_only": form["metadata_only"]}
        drafts = []
        if form["doi"] and has_file:
            problem = "Give a DOI or a MARCXML file, not both."
        elif form["doi"]:
            doi = mi.normalize_doi(form["doi"])
            if not doi:
                problem = "That doesn't look like a DOI. A DOI starts with 10. (for example 10.58799/OFR-437)."
            else:
                try:
                    drafts = [mi.from_datacite(mi.fetch_doi(doi), **kw)]
                except mi.NotFound:
                    problem = f"No DataCite or Crossref record was found for {doi}."
                except (urllib.error.URLError, OSError, ValueError) as e:
                    current_app.logger.warning("DOI lookup %s failed: %s", doi, e)
                    problem = "The DOI lookup failed. Try again in a minute."
        elif has_file:
            try:
                drafts = mi.from_marcxml(upload.read(mi.MAX_XML_BYTES + 1), **kw)
                if not drafts:
                    problem = "No MARC records were found in that file."
                elif len(drafts) > MAX_RECORDS:
                    problem = (f"The file has {len(drafts)} records. Import up to {MAX_RECORDS} at a time here; "
                               "ask an administrator to run scripts/import_metadata.py for more.")
                    drafts = []
            except (ValueError, SyntaxError) as e:  # ET.ParseError is a SyntaxError
                problem = f"That file couldn't be read as MARCXML ({e})."
        else:
            problem = "Enter a DOI or choose a MARCXML file."
        if drafts and not problem:
            results = []
            for d in drafts:
                try:
                    results.append(_create(d, form["community"]))
                except Exception as e:  # noqa: BLE001 - report the record, carry on with the rest
                    current_app.logger.exception("metadata import")
                    results.append({"title": d["metadata"].get("title") or "(no title)",
                                    "failed": str(e) or e.__class__.__name__})
            community = next((c for c in communities if c["id"] == form["community"]), None)
            return render_template("nmbgmr_site/import_done.html", results=results, community=community)
    return render_template("nmbgmr_site/import.html", communities=communities, form=form,
                           problem=problem, csrf_token=generate_csrf(), max_records=MAX_RECORDS)
