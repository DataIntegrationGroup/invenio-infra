"""Publication-catalog views: series pages, author pages, previous/next in a series and
recently published.

UI:   /series                      all series (cards)
      /series/<slug>               one series: cover grid in number order
      /authors/<name>              one author: publications, years, co-authors
API:  /api/nmbgmr/neighbors?id=    previous/next publication in the record's series
      /api/nmbgmr/recent           most recently *published* (by publication date)

Every query goes through the records service's own search (permission filter, query parser)
but fetches only the fields shown, like map search: the full API representation of each
hit is what makes large result pages slow.
"""

import re
from flask import abort, g, jsonify, render_template, request
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_search.engine import dsl

from . import covers

# slug -> (nmbgmr:series value, page title, blurb)
SERIES = {
    "open-file-reports": ("Open-file Report", "Open-file Reports",
                          "Technical reports, data compilations and preliminary results, from 1946 to today."),
    "bulletins": ("Bulletin", "Bulletins", "In-depth monographs on the geology and resources of New Mexico."),
    "circulars": ("Circular", "Circulars", "Shorter studies on mineral deposits, stratigraphy, paleontology and more."),
    "memoirs": ("Memoir", "Memoirs", "Major monographs and regional syntheses."),
    "open-file-geologic-maps": ("Open-file Geologic Map", "Open-file Geologic Maps",
                                "1:24,000-scale geologic maps of USGS 7.5-minute quadrangles."),
    "geologic-maps": ("Geologic Map", "Geologic Maps", "Published geologic map series."),
}
SLUG_BY_SERIES = {v[0]: k for k, v in SERIES.items()}

LIST_FIELDS = [
    "id",
    "created",
    "metadata.title",
    "metadata.publication_date",
    "metadata.description",
    "metadata.creators.person_or_org.name",
    "custom_fields.nmbgmr:series",
    "custom_fields.nmbgmr:number",
    "custom_fields.nmbgmr:number_sort",
    "files.default_preview",
    "files.entries",
]
_IMAGE = re.compile(r"\.(png|jpe?g|gif|tiff?)$", re.I)
_TITLE_SUFFIX = re.compile(r"\s*\([^()]*\d[^()]*\)\s*$")  # "Title (Bulletin 29)"


def search(extra_filter=None, q="", sort=None, size=100, page=1, fields=LIST_FIELDS):
    """Permission-filtered search of published records returning plain dicts."""
    s = current_rdm_records_service._search(
        "search",
        g.identity,
        {"q": q, "sort": "bestmatch" if q else "newest", "page": page, "size": size},
        None,
        extra_filter=extra_filter,
        permission_action="read_deleted",
    ).source(includes=fields)
    if sort:
        s = s.sort(*sort)
    response = s.execute()
    total = response.hits.total
    return (total.value if hasattr(total, "value") else total), [h.to_dict() for h in response.hits]


def series_filter(series_value):
    return dsl.Q("term", **{"custom_fields.nmbgmr:series": series_value})


def file_keys(files):
    """File names from a record's "files": the API gives entries as a dict keyed by name,
    the search index as a list of entries with a "key"."""
    entries = (files or {}).get("entries") or {}
    if isinstance(entries, dict):
        return list(entries.keys())
    return [e.get("key") for e in entries if isinstance(e, dict) and e.get("key")]


def thumb(hit, size="!220,280"):
    """IIIF thumbnail URL of the record's cover / preview image, or None."""
    files = hit.get("files") or {}
    keys = file_keys(files)
    key = files.get("default_preview")
    if not key or not _IMAGE.search(key):
        key = next((k for k in keys if k.lower().startswith("cover.") and _IMAGE.search(k)), None)
    if not key:
        # No cover image among the files: the title page rendered by the importer, if any.
        return covers.url_for_cover(hit["id"]) if hit["id"] in covers.available() else None
    return f"/api/iiif/record:{hit['id']}:{key}/full/{size}/0/default.jpg"


def card(hit):
    md = hit.get("metadata") or {}
    cf = hit.get("custom_fields") or {}
    title = md.get("title") or ""
    if cf.get("nmbgmr:series"):
        title = _TITLE_SUFFIX.sub("", title)
    creators = [c.get("person_or_org", {}).get("name") for c in md.get("creators") or []]
    return {
        "id": hit["id"],
        "url": f"/records/{hit['id']}",
        "title": title,
        "year": (md.get("publication_date") or "")[:4],
        "series": cf.get("nmbgmr:series"),
        "number": cf.get("nmbgmr:number"),
        "creators": [c for c in creators if c],
        "thumb": thumb(hit),
        "description": md.get("description") or "",
    }


def _year_range(cards):
    years = sorted(c["year"] for c in cards if c["year"].isdigit())
    return (years[0], years[-1]) if years else (None, None)


# ---------------------------------------------------------------------------- UI


def series_index():
    rows = []
    for slug, (value, title, blurb) in SERIES.items():
        total, hits = search(series_filter(value), size=1, sort=[{"custom_fields.nmbgmr:number_sort": "desc"}])
        latest = card(hits[0]) if hits else None
        rows.append({"slug": slug, "title": title, "blurb": blurb, "total": total, "latest": latest})
    return render_template("nmbgmr_site/series_index.html", series=rows)


def series_page(slug):
    if slug not in SERIES:
        abort(404)
    value, title, blurb = SERIES[slug]
    total, hits = search(series_filter(value), size=1000,
                         sort=[{"custom_fields.nmbgmr:number_sort": {"order": "asc", "missing": "_last"}},
                               {"custom_fields.nmbgmr:number": "asc"}])
    cards = [card(h) for h in hits]
    first, last = _year_range(cards)
    return render_template("nmbgmr_site/series.html", slug=slug, value=value, title=title, blurb=blurb,
                           total=total, cards=cards, first_year=first, last_year=last)


def author_page(name):
    name = name.strip()
    if not name:
        abort(404)
    q = 'metadata.creators.person_or_org.name:"{}"'.format(name.replace("\\", "\\\\").replace('"', '\\"'))
    total, hits = search(q=q, size=500, sort=[{"metadata.publication_date": "desc"}])
    # The query also matches name variants; keep exact matches (case-insensitive).
    hits = [h for h in hits if any((c.get("person_or_org", {}).get("name") or "").lower() == name.lower()
                                   for c in (h.get("metadata") or {}).get("creators") or [])] or hits
    cards = [card(h) for h in hits]
    coauthors, series = {}, {}
    for c in cards:
        for n in c["creators"]:
            if n.lower() != name.lower():
                coauthors[n] = coauthors.get(n, 0) + 1
        if c["series"]:
            series[c["series"]] = series.get(c["series"], 0) + 1
    first, last = _year_range(cards)
    return render_template(
        "nmbgmr_site/author.html", name=name, total=len(cards), cards=cards, first_year=first, last_year=last,
        coauthors=sorted(coauthors.items(), key=lambda kv: (-kv[1], kv[0]))[:15],
        series=sorted(series.items(), key=lambda kv: -kv[1]),
        series_slugs=SLUG_BY_SERIES,
    )


# ---------------------------------------------------------------------------- API


def neighbors():
    """Previous and next publication in the record's series (by series number)."""
    recid = request.args.get("id", "")
    if not re.fullmatch(r"[a-z0-9]{5}-[a-z0-9]{5}", recid):
        return jsonify({"status": 400, "message": "id required"}), 400
    _, hits = search(dsl.Q("term", id=recid), size=1, fields=LIST_FIELDS)
    if not hits:
        return jsonify({"prev": None, "next": None})
    cf = hits[0].get("custom_fields") or {}
    series, num = cf.get("nmbgmr:series"), cf.get("nmbgmr:number_sort")
    if not series or num is None:
        return jsonify({"prev": None, "next": None})
    out = {"series": series, "series_url": f"/series/{SLUG_BY_SERIES[series]}" if series in SLUG_BY_SERIES else None}
    key = "custom_fields.nmbgmr:number_sort"
    others = series_filter(series) & ~dsl.Q("term", id=recid)
    number = cf.get("nmbgmr:number") or ""
    for name, op, order in (("prev", "lt", "desc"), ("next", "gt", "asc")):
        # Lettered parts sharing a number (377Q, 377T) first, then the adjacent number.
        _, near = search(others & dsl.Q("term", **{key: num})
                         & dsl.Q("range", **{"custom_fields.nmbgmr:number": {op: number}}),
                         size=1, sort=[{"custom_fields.nmbgmr:number": order}])
        if not near:
            _, near = search(others & dsl.Q("range", **{key: {op: num}}), size=1,
                             sort=[{key: order}, {"custom_fields.nmbgmr:number": order}])
        out[name] = ({k: card(near[0])[k] for k in ("id", "url", "title", "number", "year")} if near else None)
    return jsonify(out)


def recent():
    """Most recently published (publication date, newest first) for the front page."""
    size = min(max(int(request.args.get("size", 6) or 6), 1), 24)
    _, hits = search(size=size, sort=[{"metadata.publication_date": "desc"}, {"created": "desc"}])
    return jsonify({"hits": [card(h) for h in hits]})
