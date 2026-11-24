"""Publication-catalog views: series pages, author pages, previous/next in a series and
recently published.

UI:   /series                      all series (cards)
      /series/<slug>               one series: cover grid in number order
      /authors                     every author, A-Z, with publication counts
      /authors/<name>              one author: publications, years, co-authors
Template global nmbgmr_front(): the front page's counts and recently published.
API:  /api/nmbgmr/neighbors?id=    previous/next publication in the record's series
      /api/nmbgmr/recent           most recently *published* (by publication date)

Every query goes through the records service's own search (permission filter, query parser)
but fetches only the fields shown, like map search: the full API representation of each
hit is what makes large result pages slow.
"""

import re
from collections import Counter
from datetime import date

from celery import shared_task
from flask import abort, current_app, g, jsonify, render_template, request
from flask_principal import AnonymousIdentity
from invenio_access.permissions import any_user, system_identity
from invenio_cache import current_cache
from invenio_communities.proxies import current_communities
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
    "new-mexico-geology": ("New Mexico Geology", "New Mexico Geology",
                           "The Bureau's journal: articles on New Mexico geology since 1979."),
    "hydrologic-reports": ("Hydrologic Report", "Hydrologic Reports",
                           "County and basin water-resource reports, 1971 to 1984."),
    "groundwater-reports": ("Groundwater Report", "Groundwater Reports",
                            "Geology and groundwater of New Mexico's counties and basins, 1948 to 1970."),
    "hydrogeologic-sheets": ("Hydrogeologic Sheet", "Hydrogeologic Sheets",
                             "1:62,500 maps with groundwater elevations and chemistry."),
    "resource-maps": ("Resource Map", "Resource Maps",
                      "Statewide and regional maps of New Mexico's natural resources."),
    "argon-reports": ("Open-file Argon Report", "Open-file Argon Reports",
                      "40Ar/39Ar dating reports of the New Mexico Geochronology Research Laboratory."),
    "lite-geology": ("Lite Geology", "Lite Geology",
                     "The Bureau's magazine for teachers and the public, since 1992."),
    "earth-matters": ("New Mexico Earth Matters", "New Mexico Earth Matters",
                      "The Bureau's newsletter on geologic issues facing New Mexico, since 2001."),
    "scenic-trips": ("Scenic Trip", "Scenic Trips to the Geologic Past",
                     "Road logs and guides to New Mexico's landscapes, geology and history."),
    "decision-makers": ("Decision-Makers Field Guide", "Decision-Makers Field Guides",
                        "Guidebooks of the Decision-Makers Field Conferences on water, energy and land, 2001 to 2009."),
    "isochron-west": ("Isochron/West", "Isochron/West",
                      "Isotopic ages of rocks and minerals of the western United States, 1971 to 1996."),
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


def search(extra_filter=None, q="", sort=None, size=100, page=1, fields=LIST_FIELDS, identity=None):
    """Permission-filtered search of published records returning plain dicts."""
    s = current_rdm_records_service._search(
        "search",
        identity or g.identity,
        {"q": q, "sort": "bestmatch" if q else "published-desc", "page": page, "size": size},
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
    cover = thumb(hit)
    return {
        "id": hit["id"],
        "url": f"/records/{hit['id']}",
        "title": title,
        "year": (md.get("publication_date") or "")[:4],
        "series": cf.get("nmbgmr:series"),
        "number": cf.get("nmbgmr:number"),
        "creators": [c for c in creators if c],
        "thumb": cover,
        # Set by front_page() (cover_is_text): a cover that is just typeset text is
        # unreadable as a small strip, so the front page shows the series and number.
        "titlepage": False,
        "description": md.get("description") or "",
    }


def _year_range(cards):
    years = sorted(c["year"] for c in cards if c["year"].isdigit())
    return (years[0], years[-1]) if years else (None, None)


def public_identity():
    """What an anonymous visitor may see: front-page numbers are the same for everyone, so
    they can be cached once rather than per user."""
    identity = AnonymousIdentity()
    identity.provides.add(any_user)
    return identity


FRONT_TTL = 600  # seconds


def front_page(community_slugs=()):
    """Counts and the most recently published records for the front page, rendered on the
    server (cached FRONT_TTL seconds). None if search is unavailable: the template then
    shows links instead of numbers."""
    key = "nmbgmr-front:" + ",".join(community_slugs)
    data = current_cache.get(key)
    if data:
        return data
    try:
        ident = public_identity()

        def count(flt=None):
            return search(flt, size=1, fields=["id"], identity=ident)[0]

        data = {
            "years": date.today().year - 1946,  # first Open-file Report
            "records": count(),
            "mapped": count(dsl.Q("exists", field="custom_fields.nmbgmr:region_of_interest")),
            "fulltext": count(dsl.Q("exists", field="custom_fields.nmbgmr:fulltext")),
            "series": {value: count(series_filter(value)) for value, _, _ in SERIES.values()},
            "communities": {},
            "recent": [card(h) for h in search(size=4, identity=ident, sort=[
                {"metadata.publication_date": "desc"}, {"created": "desc"}])[1]],
        }
        for c in data["recent"]:
            # Covers that are just a typeset title page show the series and number instead.
            if c["thumb"] and not c["titlepage"]:
                c["titlepage"] = cover_is_text(c["id"], c["thumb"])
        for slug in community_slugs:
            try:
                cid = str(current_communities.service.read(system_identity, slug).id)
            except Exception:  # noqa: BLE001 - community not created on this instance
                continue
            data["communities"][slug] = count(dsl.Q("term", **{"parent.communities.ids": cid}))
    except Exception:  # noqa: BLE001 - search down or still starting: render without numbers
        current_app.logger.exception("nmbgmr: front page data")
        return None
    current_cache.set(key, data, timeout=FRONT_TTL)
    return data


# Rebuilt every 30 minutes by refresh_authors (CELERY_BEAT_SCHEDULE in invenio.cfg), so
# visitors never wait for it; the long expiry only matters if the scheduler stops.
AUTHORS_KEY = "nmbgmr-authors"
AUTHORS_TTL = 24 * 3600  # seconds

_IIIF_KEY = re.compile(r"^/api/iiif/record:[^:]+:(.+)/full/")
COVER_TEXT_TTL = 7 * 24 * 3600  # seconds; a record's cover image rarely changes


def text_only(image):
    """True for a page that is text on white (a typeset title page), False for a picture,
    a map or a designed cover. Measured on a small copy: almost no color, mostly white."""
    from PIL import ImageStat

    small = image.convert("RGB")
    small.thumbnail((120, 160))
    saturation = ImageStat.Stat(small.convert("HSV")).mean[1]
    brightness = ImageStat.Stat(small.convert("L")).mean[0]
    return saturation < 15 and brightness > 210


def cover_is_text(recid, thumb_url):
    """Whether a record's cover image (a file of the record shown through IIIF, or a title
    page rendered by the importer) is just a text title page. Reads the file once and caches the answer COVER_TEXT_TTL seconds;
    False when it can't be read."""
    rendered = thumb_url == covers.url_for_cover(recid)  # title page rendered from the PDF
    m = _IIIF_KEY.match(thumb_url or "")
    if not m and not rendered:
        return False
    key = f"nmbgmr-cover-text:{recid}:{m.group(1) if m else 'rendered'}"
    answer = current_cache.get(key)
    if answer is None:
        # A rendered title page is usually typeset text; a magazine's is its designed cover.
        answer = rendered
        try:
            import io

            from PIL import Image

            if rendered:
                data = covers.read_cover(recid)
                fp = io.BytesIO(data) if data else None
            else:
                item = current_rdm_records_service.files.get_file_content(public_identity(), recid, m.group(1))
                fp = item.open_stream("rb")
            if fp is not None:
                with fp:
                    image = Image.open(fp)
                    image.draft("RGB", (240, 320))  # JPEG: decode at a reduced size
                    answer = text_only(image)
        except Exception:  # noqa: BLE001 - unreadable or not an image
            current_app.logger.warning("nmbgmr: could not read cover of %s", recid)
        current_cache.set(key, answer, timeout=COVER_TEXT_TTL)
    return answer


def _collect_authors():
    """Every creator name with its number of publications, sorted A-Z. Creator names are a
    text field in the index (no aggregations), so read them from the records: about a
    thousand small hits, a few seconds."""
    _, hits = search(size=10000, fields=["metadata.creators.person_or_org.name"], identity=public_identity())
    counts = Counter()
    for h in hits:
        seen = {c.get("person_or_org", {}).get("name") for c in (h.get("metadata") or {}).get("creators") or []}
        counts.update(n.strip() for n in seen if n and n.strip())
    return sorted(counts.items(), key=lambda kv: kv[0].lower())


def authors():
    """The /authors list from the cache; built here only if the cache is empty (first
    request after a deploy or a Redis flush)."""
    names = current_cache.get(AUTHORS_KEY)
    if names is None:
        names = _collect_authors()
        current_cache.set(AUTHORS_KEY, names, timeout=AUTHORS_TTL)
    return names


@shared_task(ignore_result=True)
def refresh_authors():
    """Rebuild the /authors list in the background (celery beat, every 30 minutes)."""
    current_cache.set(AUTHORS_KEY, _collect_authors(), timeout=AUTHORS_TTL)


# ---------------------------------------------------------------------------- UI


def authors_index():
    groups = {}
    for name, n in authors():
        letter = name[:1].upper()
        groups.setdefault(letter if letter.isalpha() else "#", []).append((name, n))
    return render_template("nmbgmr_site/authors.html", groups=sorted(groups.items()), total=sum(len(v) for v in groups.values()))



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
