"""Publication-catalog views: series pages, author pages, previous/next in a series and
recently published.

UI:   /series                      all series (cards)
      /series/<slug>               one series: cover grid in number order
      /authors                     every author, A-Z, with publication counts
      /authors/<name>              one author: publications, years, co-authors
Template global nmbgmr_front(): the front page's counts and recently published.
API:  /api/nmbgmr/neighbors?id=    previous/next publication in the record's series
      /api/nmbgmr/recent           most recently *published* (by publication date)
      /api/nmbgmr/author-works?name=  an author's publications outside the catalog (the
                                   Bibliography of New Mexico Geology: bibliography.py)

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

from . import bibliography, covers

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
    "mineral-symposium": ("New Mexico Mineral Symposium", "New Mexico Mineral Symposium",
                          "Abstracts of the Mineral Museum's annual symposium on minerals and mining, since 1979."),
}
SLUG_BY_SERIES = {v[0]: k for k, v in SERIES.items()}
# /series groups its cards under these headings (series missing here go under "Other").
SERIES_GROUPS = [
    ("Reports and monographs", ["open-file-reports", "bulletins", "circulars", "memoirs", "argon-reports"]),
    ("Maps", ["open-file-geologic-maps", "geologic-maps", "resource-maps", "hydrogeologic-sheets"]),
    ("Water resources", ["hydrologic-reports", "groundwater-reports"]),
    ("Journals and magazines", ["new-mexico-geology", "isochron-west", "lite-geology", "earth-matters"]),
    ("Guidebooks", ["scenic-trips", "decision-makers"]),
    ("Meetings", ["mineral-symposium"]),
]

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


# Citation-only records: entries of the Bibliography of New Mexico Geology that the Bureau
# doesn't hold (scripts/seed_bibliography.py). They carry nmbgmr:bibliography; publications
# the catalog holds never do. Front-page numbers, "recently published" and /authors count
# the catalog only; author pages list citation-only records under "Published elsewhere".
BIB_FIELD = "custom_fields.nmbgmr:bibliography.key"


def catalog_filter():
    return ~dsl.Q("exists", field=BIB_FIELD)


def is_citation_only(hit):
    return bool(((hit.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("key"))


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
            flt = catalog_filter() if flt is None else flt & catalog_filter()
            return search(flt, size=1, fields=["id"], identity=ident)[0]

        data = {
            "years": date.today().year - 1946,  # first Open-file Report
            "records": count(),
            "mapped": count(dsl.Q("exists", field="custom_fields.nmbgmr:region_of_interest")),
            "fulltext": count(dsl.Q("exists", field="custom_fields.nmbgmr:fulltext")),
            "series": {value: count(series_filter(value)) for value, _, _ in SERIES.values()},
            "communities": {},
            "recent": [card(h) for h in search(catalog_filter(), size=4, identity=ident, sort=[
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


def _open_cover(recid, thumb_url):
    """The cover image behind a card's thumb URL (a record file shown through IIIF, or a title
    page rendered by the importer) as a reduced-size PIL image, or None."""
    import io

    from PIL import Image

    m = _IIIF_KEY.match(thumb_url or "")
    if thumb_url == covers.url_for_cover(recid):
        data = covers.read_cover(recid)
        if not data:
            return None
        fp = io.BytesIO(data)
    elif m:
        # The thumbnail visitors get (a small JPEG from the IIIF server), else the file itself.
        try:
            import requests

            base = current_app.config.get("SITE_UI_URL", "").rstrip("/")
            r = requests.get(base + thumb_url, timeout=30)
            r.raise_for_status()
            fp = io.BytesIO(r.content)
        except Exception as e:  # noqa: BLE001
            current_app.logger.info("nmbgmr: IIIF thumbnail of %s: %s; reading the file", recid, e)
            fp = current_rdm_records_service.files.get_file_content(public_identity(), recid, m.group(1)).open_stream("rb")
    else:
        return None
    with fp:
        image = Image.open(fp)
        image.draft("RGB", (240, 320))  # JPEG: decode at a reduced size
        image.load()
        return image


def colorfulness(image):
    """How much a cover reads as a picture: mean saturation, less a penalty for pages that are
    nearly white or nearly black. Typeset title pages score about zero or below."""
    from PIL import ImageStat

    small = image.convert("RGB")
    small.thumbnail((60, 80))
    saturation = ImageStat.Stat(small.convert("HSV")).mean[1]
    brightness = ImageStat.Stat(small.convert("L")).mean[0]
    return saturation - 0.3 * abs(brightness - 150)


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
            image = _open_cover(recid, thumb_url)
            if image is not None:
                answer = text_only(image)
        except Exception:  # noqa: BLE001 - unreadable or not an image
            current_app.logger.warning("nmbgmr: could not read cover of %s", recid)
        current_cache.set(key, answer, timeout=COVER_TEXT_TTL)
    return answer


def _collect_authors():
    """Every creator name with its number of publications, sorted A-Z. Creator names are a
    text field in the index (no aggregations), so read them from the records: about a
    thousand small hits, a few seconds."""
    _, hits = search(catalog_filter(), size=10000, fields=["metadata.creators.person_or_org.name"],
                     identity=public_identity())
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


# Three covers per series for the /series cards, the most colorful of a sample spread over
# the series (pictures and maps rather than typeset title pages). Reading the images takes a
# while, so refresh_series_fans rebuilds them in the background (CELERY_BEAT_SCHEDULE);
# a request finding none shows the series' first covers until then.
FANS_KEY = "nmbgmr-series-fans"
FANS_TTL = 7 * 24 * 3600  # seconds
FAN_SAMPLE = 24


def _fan_for(value):
    total, hits = search(series_filter(value), size=1000, identity=public_identity(),
                         sort=[{"custom_fields.nmbgmr:number_sort": {"order": "asc", "missing": "_last"}}])
    cards = [c for c in (card(h) for h in hits) if c["thumb"]]
    if not cards:
        return []
    step = max(1, len(cards) // FAN_SAMPLE)
    scored = []
    for c in cards[::step][:FAN_SAMPLE]:
        try:
            image = _open_cover(c["id"], c["thumb"])
        except Exception as e:  # noqa: BLE001 - unreadable cover: skip it
            current_app.logger.warning("nmbgmr: series cover %s of %s: %r", c["thumb"], c["id"], e)
            image = None
        if image is not None:
            scored.append((colorfulness(image), c["thumb"]))
    best = [t for _, t in sorted(scored, key=lambda st: -st[0])[:3]]
    if len(best) == 3:
        best = [best[1], best[0], best[2]]  # the most colorful in front, in the middle
    return best or [c["thumb"] for c in cards[:3]]


def build_series_fans():
    fans = {}
    for slug, (value, _, _) in SERIES.items():
        try:
            fans[slug] = _fan_for(value)
        except Exception:  # noqa: BLE001 - one series failing shouldn't blank the others
            current_app.logger.exception("nmbgmr: covers for series %s", slug)
    current_cache.set(FANS_KEY, fans, timeout=FANS_TTL)
    return fans


@shared_task(ignore_result=True)
def refresh_series_fans():
    """Re-pick the /series card covers (celery beat, every 6 hours)."""
    build_series_fans()


def series_fans():
    """{slug: [thumb URLs]} from the cache; None until the background task has run."""
    fans = current_cache.get(FANS_KEY)
    if fans is None and not current_cache.get(FANS_KEY + ":queued"):
        current_cache.set(FANS_KEY + ":queued", True, timeout=900)  # one rebuild at a time
        try:
            refresh_series_fans.delay()
        except Exception:  # noqa: BLE001 - no broker: the beat schedule will get to it
            pass
    return fans


# ---------------------------------------------------------------------------- UI


def authors_index():
    groups = {}
    for name, n in authors():
        letter = name[:1].upper()
        groups.setdefault(letter if letter.isalpha() else "#", []).append((name, n))
    return render_template("nmbgmr_site/authors.html", groups=sorted(groups.items()), total=sum(len(v) for v in groups.values()))



def series_index():
    fans = series_fans() or {}
    rows = {}
    for slug, (value, title, blurb) in SERIES.items():
        total, hits = search(series_filter(value), size=3,
                             sort=[{"custom_fields.nmbgmr:number_sort": {"order": "asc", "missing": "_last"}}])
        # Until the colorful picks are cached: the series' first covers.
        covers_ = fans.get(slug) or [c["thumb"] for c in (card(h) for h in hits) if c["thumb"]]
        rows[slug] = {"slug": slug, "title": title, "blurb": blurb, "total": total, "covers": covers_[:3]}
    groups = [(heading, [rows[s] for s in slugs if s in rows]) for heading, slugs in SERIES_GROUPS]
    grouped = {s for _, slugs in SERIES_GROUPS for s in slugs}
    other = [r for s, r in rows.items() if s not in grouped]
    if other:
        groups.append(("Other", other))
    return render_template("nmbgmr_site/series_index.html", groups=[g for g in groups if g[1]])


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


AUTHOR_FIELDS = [*LIST_FIELDS, "pids.doi.identifier", "metadata.identifiers", "metadata.related_identifiers",
                 "custom_fields.nmbgmr:bibliography"]


def author_hits(name):
    """Every published record with ``name`` among its creators, newest first."""
    q = 'metadata.creators.person_or_org.name:"{}"'.format(name.replace("\\", "\\\\").replace('"', '\\"'))
    _, hits = search(q=q, size=500, sort=[{"metadata.publication_date": "desc"}], fields=AUTHOR_FIELDS)
    # The query also matches name variants; keep exact matches (case-insensitive).
    return [h for h in hits if any((c.get("person_or_org", {}).get("name") or "").lower() == name.lower()
                                   for c in (h.get("metadata") or {}).get("creators") or [])] or hits


def author_page(name):
    name = name.strip()
    if not name:
        abort(404)
    # Citation-only records go under "Published elsewhere" (author-works), not the cover grid.
    cards = [card(h) for h in author_hits(name) if not is_citation_only(h)]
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
        bibliography_url=bibliography.search_url(author=bibliography.query_name(name)),
    )


# ---------------------------------------------------------------------------- publications elsewhere

BIB_AUTHOR_TTL = 24 * 3600  # seconds; the bibliography grows by a few entries a week
BIB_FAILED_TTL = 300  # GeoInfo down: try again in five minutes, not on every page view
BIB_TIMEOUT = 20  # seconds per GeoInfo page
BIB_USER_AGENT = "nmbgmr-invenio (author pages; https://geoinfo.nmt.edu)"


BIB_TRIES = 3  # GeoInfo resets connections under load; a retry a second later usually works
BIB_PARTIAL_TTL = 3600  # some pages failed: keep what came back, ask again within the hour


def _fetch_bibliography(name):
    """{"entries", "found", "truncated", "partial"} for an author from GeoInfo's bibliography
    search: the citations naming that person (bibliography.author_matches), one per
    entry_key. The first page failing raises; a later page failing (after retries) leaves
    it out and sets "partial"."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    import requests

    query = bibliography.query_name(name)

    def page(start):
        for attempt in range(BIB_TRIES):
            try:
                r = requests.get(bibliography.search_url(author=query, start=start), timeout=BIB_TIMEOUT,
                                 headers={"User-Agent": BIB_USER_AGENT})
                r.raise_for_status()
                return bibliography.parse_page(r.text)
            except requests.RequestException:
                if attempt == BIB_TRIES - 1:
                    raise
                time.sleep(1 + attempt)

    def later_page(start):
        try:
            return page(start)[1]
        except requests.RequestException as e:
            current_app.logger.info("nmbgmr: bibliography page %s for %r: %r", start, name, e)
            return None

    found, rows = page(1)
    starts = range(1 + bibliography.PAGE_SIZE, min(found, bibliography.SEARCH_CAP) + 1, bibliography.PAGE_SIZE)
    partial = False
    with ThreadPoolExecutor(max_workers=2) as pool:  # polite to GeoInfo: two at a time
        for more in pool.map(later_page, starts):
            if more is None:
                partial = True
            else:
                rows += more
    return {"entries": bibliography.pick_entries(rows, name), "found": found,
            "truncated": found >= bibliography.SEARCH_CAP, "partial": partial}


def bibliography_for(name):
    """The author's bibliography entries, from the cache or GeoInfo; None if GeoInfo can't
    be reached."""
    key = "nmbgmr-bib-author:" + bibliography.fold(name)
    data = current_cache.get(key)
    if data is None:
        try:
            data = _fetch_bibliography(name)
        except Exception as e:  # noqa: BLE001 - GeoInfo down or changed: the page works without it
            current_app.logger.warning("nmbgmr: bibliography lookup for %r: %r", name, e)
            current_cache.set(key, {"error": True}, timeout=BIB_FAILED_TTL)
            return None
        current_cache.set(key, data, timeout=BIB_PARTIAL_TTL if data["partial"] else BIB_AUTHOR_TTL)
    return None if data.get("error") else data


def _held(hits):
    """The author's records as bibliography.not_held wants them: DOIs, URLs, title, key."""
    out = []
    for h in hits:
        md = h.get("metadata") or {}
        doi = ((h.get("pids") or {}).get("doi") or {}).get("identifier")
        idents = (md.get("identifiers") or []) + (md.get("related_identifiers") or [])
        out.append({
            "dois": ([doi] if doi else []) + [i.get("identifier") for i in idents if i.get("scheme") == "doi"],
            "urls": [i.get("identifier") for i in idents if (i.get("identifier") or "").startswith("http")],
            "title": card(h)["title"],
            "key": ((h.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("key"),
        })
    return out


def _record_work(h):
    """A citation-only record of the bibliography as a "published elsewhere" line."""
    md = h.get("metadata") or {}
    bib = (h.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}
    idents = md.get("identifiers") or []
    # Citation-only records keep their DOI in identifiers (seed_bibliography.to_invenio).
    doi = (((h.get("pids") or {}).get("doi") or {}).get("identifier")
           or next((i.get("identifier") for i in idents if i.get("scheme") == "doi"), ""))
    url = next((i.get("identifier") for i in idents if i.get("scheme") == "url"), "")
    return bibliography.work({
        "title": md.get("title"), "year": (md.get("publication_date") or "")[:4], "doi": doi, "url": url,
        "authors": "; ".join(c.get("person_or_org", {}).get("name") or "" for c in md.get("creators") or []),
        "container": bib.get("container") or "", "source": bib.get("source") or "",
        "in_gic": bib.get("in_gic"), "volume": bib.get("volume"), "issue": bib.get("issue"),
        "pages": bib.get("pages"), "abstract_url": bib.get("abstract_url"), "purchase_url": bib.get("purchase_url"),
    }, record_url=f"/records/{h['id']}")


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
    _, hits = search(catalog_filter(), size=size, sort=[{"metadata.publication_date": "desc"}, {"created": "desc"}])
    return jsonify({"hits": [card(h) for h in hits]})


def author_works():
    """An author's publications outside the catalog: citation-only records of the
    Bibliography of New Mexico Geology, then the GeoInfo bibliography's other entries for
    that person (looked up live, cached a day), minus anything the catalog already has.

        {"name", "works": [{"title", "year", "authors", "where", "numbers", "link", "doi",
                            "abstract_url", "purchase_url", "in_gic", "record_url"}],
         "bibliography": "ok" | "unavailable", "truncated": bool, "partial": bool, "bibliography_url"}

    "partial": GeoInfo didn't answer for some result pages; the list is incomplete.
    """
    name = (request.args.get("name") or "").strip()
    if not name or len(name) > 200:
        return jsonify({"status": 400, "message": "name required"}), 400
    hits = author_hits(name)
    works = [_record_work(h) for h in hits if is_citation_only(h)]
    bib = bibliography_for(name)
    if bib:
        works += [bibliography.work(e) for e in bibliography.not_held(bib["entries"], _held(hits))]
    works.sort(key=lambda w: (w["year"] or "0000", w["title"] or ""), reverse=True)
    return jsonify({
        "name": name,
        "works": works,
        "bibliography": "ok" if bib else "unavailable",
        "truncated": bool(bib and bib["truncated"]),
        "partial": bool(bib and bib.get("partial")),
        "bibliography_url": bibliography.search_url(author=bibliography.query_name(name)),
    })
