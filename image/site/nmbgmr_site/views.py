"""Map search: an API endpoint with a bounding-box filter, and the page that uses it.

UI:   GET /map-search, /series, /series/<slug>, /authors, /authors/<name>   (catalog.py)
      GET /place?lat=..&lon=..   what we know about a point (place.py)
      GET /place/report?lat=..&lon=..   the same as a printable one-page report (PDF via print)
API:  GET /api/nmbgmr/map-search?bbox=minLon,minLat,maxLon,maxLat&relation=intersects&q=...
      GET|PUT /api/nmbgmr/fulltext/<record id>   (PDF text for full-text search; admins)
      GET /api/nmbgmr/snippets?q=...&ids=a,b,c  (where q matched inside each record's PDF text)
      GET /ask, POST /api/nmbgmr/ask {"question"}  (answers from the publications; ask.py)
      GET /help/guide                               (the staff guide, signed in; guide.py)
      GET /usage, /usage.csv                        (usage dashboard, signed in; usage.py)
      GET /nmbgmr/goto/<id>?text=...           (UI: open the PDF at the page with that passage)
      GET /api/nmbgmr/cover/<id>.jpg, PUT /api/nmbgmr/cover/<id>  (title-page covers; covers.py)
      GET /api/nmbgmr/author-works?name=...    (an author's publications elsewhere; catalog.py)
      GET /nmbgmr/lightspeed[/<id>], POST /nmbgmr/lightspeed/<id>  (bookstore items; admins; lightspeed.py)
      GET|POST /uploads/import   draft from a DOI or MARCXML (signed in; import_views.py)

Both are registered through Invenio entry points (see pyproject.toml).
"""

import re

from flask import Blueprint, current_app, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from flask_menu import current_menu
from invenio_i18n import lazy_gettext as _
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_search.engine import dsl

from . import (
    accessibility,
    ask,
    authentik,
    catalog,
    citation,
    covers,
    fulltext,
    guide,
    import_views,
    lightspeed,
    place,
    relations,
    usage,
    vocab_admin,
    water,
)
from .search import (
    COUNTIES_FIELD,
    LAYERS,
    PRECISIONS,
    RELATIONS,
    ROI_FIELD,
    BBoxError,
    bbox_filter,
    counts_aggs,
    county_filter,
    county_level_filter,
    has_files_filter,
    has_region_filter,
    layer_filter,
    layer_of,
    parse_bbox,
    parse_layers,
    precision_filter,
    read_counts,
    series_filter,
    year_filter,
)

SORTS = ("bestmatch", "published-desc", "published-asc", "newest", "oldest", "mostviewed", "mostdownloaded", "number", "number-desc")
MAX_SIZE = 500
MAX_WINDOW = 10000  # OpenSearch's default max result window


# ---------------------------------------------------------------------------- UI


def create_ui_blueprint(app):
    """Map search page."""
    bp = Blueprint("nmbgmr_site", __name__, template_folder="templates")

    @bp.route("/map-search")
    def map_search():
        return render_template("nmbgmr_site/map_search.html")

    # Publication catalog: series pages and author pages (catalog.py).
    bp.add_url_rule("/series", "series_index", catalog.series_index)
    bp.add_url_rule("/series/<slug>", "series", catalog.series_page)
    bp.add_url_rule("/authors", "authors", catalog.authors_index)
    bp.add_url_rule("/authors/<path:name>", "author", catalog.author_page)
    # "Ask the library" (ask.py): Gemini answers citing the publications
    bp.add_url_rule("/ask", "ask", ask.ask_page)
    # "What do we know about this place?" (place.py)
    bp.add_url_rule("/place", "place", place.place_page)
    bp.add_url_rule("/place/report", "place_report", place.place_report)
    # The staff guide, rendered from app_data/guide (guide.py); signed-in users only.
    bp.add_url_rule("/help/guide", "guide", guide.guide_page)
    # Usage dashboard for managers (usage.py); signed-in users.
    bp.add_url_rule("/usage", "usage", usage.usage_page)
    bp.add_url_rule("/usage.csv", "usage_csv", usage.usage_csv)
    # The page the admin's Vocabulary Types list links to; invenio-vocabularies has none (404).
    bp.add_url_rule("/administration/vocabulary-types/<vtype>", "vocabulary_entries",
                    vocab_admin.vocabulary_entries)
    bp.add_url_rule("/help/guide/screenshots/<name>", "guide_screenshot", guide.guide_screenshot)
    # Bookstore: register publications for sale in Lightspeed (lightspeed.py); admins only.
    bp.add_url_rule("/nmbgmr/lightspeed", "lightspeed", lightspeed.index)
    bp.add_url_rule("/nmbgmr/lightspeed/connect", "lightspeed_connect", lightspeed.connect)
    bp.add_url_rule("/nmbgmr/lightspeed/callback", "lightspeed_callback", lightspeed.callback)
    bp.add_url_rule("/nmbgmr/lightspeed/<recid>", "lightspeed_register", lightspeed.register,
                    methods=["GET", "POST"])
    # Browsers and crawlers ask for these at the site root; pages link /static/favicon.ico.
    bp.add_url_rule("/favicon.ico", "favicon",
                    lambda: redirect(url_for("static", filename="favicon.ico"), code=301))
    bp.add_url_rule("/apple-touch-icon.png", "apple_touch_icon",
                    lambda: redirect(url_for("static", filename="images/apple-touch-icon.png"), code=301))
    # Start a draft from a DOI or MARCXML (import_views.py). A fixed path, so Werkzeug
    # prefers it to RDM's /uploads/<pid_value>.
    bp.add_url_rule("/uploads/import", "metadata_import", import_views.import_page, methods=["GET", "POST"])
    # A passage of a record's PDF text -> the PDF previewer at that page (fulltext.py).
    bp.add_url_rule("/nmbgmr/goto/<recid>", "goto", fulltext.goto)

    return bp


def finalize_app(app):
    """Add "Map search" to the main menu, after Communities; hook in full-text indexing."""
    fulltext.install()
    # Authentik login: sync Invenio roles from Authentik groups at each login (authentik.py).
    authentik.install(app)
    # Front page numbers and recently published, rendered on the server (catalog.front_page).
    app.jinja_env.globals["nmbgmr_front"] = catalog.front_page
    # Cover thumbnail URL for a record (og:image on record pages, templates/nmbgmr/record_detail.html).
    app.jinja_env.globals["nmbgmr_thumb"] = catalog.thumb
    # Record pages: the Bureau's citation style with the DOI as the link (citation.py).
    app.jinja_env.globals["nmbgmr_citation"] = citation.bureau_citation
    # Record pages: "Part of" / "Contents" / "In this issue", from either end (relations.py).
    app.jinja_env.globals["nmbgmr_record_links"] = relations.record_links
    # Record pages: notice on historical / not yet accessible documents (accessibility.py).
    app.jinja_env.globals["nmbgmr_accessibility_notice"] = accessibility.notice
    # Record pages: groundwater in the record's area since publication (water.py).
    app.jinja_env.globals["nmbgmr_water_panel"] = water.water_panel
    # Record pages: the bookstore box for administrators (templates/nmbgmr/sidebar_facts.html).
    app.jinja_env.globals["nmbgmr_lightspeed_admin"] = lambda: lightspeed.enabled() and lightspeed.is_admin()
    # Main menu: Map search, Series, Authors, Communities, Ask the library (signed-in users
    # only, like the page itself: ask.py), About. Communities is
    # registered by invenio-communities (order 1); registering it again just reorders it.
    # No "Search" item: inner pages have the search box in the header, the home page its big
    # search box, and the header has to fit a 1200 px screen (the desktop menu's minimum).
    # The "+" menu: "Import metadata" under RDM's "New upload" (order 1).
    current_menu.submenu("plus.import").register(
        endpoint="nmbgmr_site.metadata_import", text=_("Import metadata"), order=1.5)
    current_menu.submenu("main.search").register(
        endpoint="invenio_search_ui.search", text=_("Search"), order=0, visible_when=lambda: False)
    current_menu.submenu("main.map_search").register(
        endpoint="nmbgmr_site.map_search",
        text=_("Map search"),
        order=1,
    )
    current_menu.submenu("main.series").register(endpoint="nmbgmr_site.series_index", text=_("Series"), order=2)
    current_menu.submenu("main.authors").register(endpoint="nmbgmr_site.authors", text=_("Authors"), order=2.5)
    current_menu.submenu("main.communities").register(
        endpoint="invenio_communities.communities_frontpage", text=_("Communities"), order=3)
    current_menu.submenu("main.ask").register(
        endpoint="nmbgmr_site.ask",
        text=_("Ask the library"),
        order=4,
        visible_when=lambda: bool(current_app.config.get("NMBGMR_ASK_ENABLED")) and current_user.is_authenticated,
    )
    # The static About page (app_data/pages.yaml, routed by invenio.cfg APP_RDM_PAGES).
    if "invenio_app_rdm.nmbgmr_page_about" in app.view_functions:
        current_menu.submenu("main.about").register(
            endpoint="invenio_app_rdm.nmbgmr_page_about", text=_("About"), order=5)


# ---------------------------------------------------------------------------- API


def _error(message, status=400):
    return jsonify({"status": status, "message": message}), status


def _int_arg(name, default, minimum, maximum):
    raw = request.args.get(name, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise BBoxError(f"{name} must be an integer")
    return max(minimum, min(maximum, value))


# Only these fields are fetched from the index (see search_records).
MAP_FIELDS = [
    "id",
    "metadata.title",
    "metadata.publication_date",
    "metadata.resource_type.id",
    "metadata.resource_type.title",
    "custom_fields.nmbgmr:series",
    "custom_fields.nmbgmr:number",
    "custom_fields.nmbgmr:counties",
    "custom_fields.nmbgmr:region_of_interest",
    "custom_fields.nmbgmr:region_precision",
]


def _record_links(recid):
    ui = current_app.config.get("SITE_UI_URL", "").rstrip("/")
    api = current_app.config.get("SITE_API_URL", "").rstrip("/")
    return {"self": f"{api}/records/{recid}", "self_html": f"{ui}/records/{recid}"}


def _slim(hit):
    """Just what a map needs: title, date, series/number, region and the record URL."""
    metadata = hit.get("metadata", {})
    custom = hit.get("custom_fields", {})
    resource_type = metadata.get("resource_type", {}).get("title", {})
    return {
        "id": hit.get("id"),
        "title": metadata.get("title"),
        "publication_date": metadata.get("publication_date"),
        "resource_type": resource_type.get("en") if isinstance(resource_type, dict) else None,
        "series": custom.get("nmbgmr:series"),
        "number": custom.get("nmbgmr:number"),
        "counties": custom.get("nmbgmr:counties", []),
        "region_of_interest": custom.get("nmbgmr:region_of_interest"),
        # "county" = rough region from the counties a report names; "point" = an archive
        # photo or document located by a point; else a mapped footprint
        "region_precision": custom.get("nmbgmr:region_precision") or "footprint",
        "layer": layer_of(custom.get("nmbgmr:region_precision"), metadata.get("resource_type", {}).get("id")),
        "links": {
            "self": hit.get("links", {}).get("self"),
            "self_html": hit.get("links", {}).get("self_html"),
        },
    }


def _map_args(args):
    """Parse and check the filters shared by map-search and map-features (BBoxError if bad)."""
    relation = args.get("relation", "intersects")
    if relation not in RELATIONS:
        raise BBoxError(f"relation must be one of: {', '.join(RELATIONS)}")
    precision = args.get("precision", "all")
    if precision not in PRECISIONS:
        raise BBoxError(f"precision must be one of: {', '.join(PRECISIONS)}")
    return {
        "relation": relation,
        "bbox": parse_bbox(args["bbox"]) if args.get("bbox") else None,
        "q": args.get("q", "").strip(),
        "precision": precision,
        "series": [v.strip() for v in args.get("series", "").split(",") if v.strip()],
        "counties": [v.strip() for v in args.get("counties", "").split(",") if v.strip()],
        "year_from": _int_arg("year_from", 0, 0, 9999) or None,
        "year_to": _int_arg("year_to", 0, 0, 9999) or None,
        "layers": parse_layers(args["layers"]) if args.get("layers") else None,
        "with_files": args.get("files") in ("1", "true"),
    }


def _map_filters(a):
    """(query filter, layer/series filter) for parsed map args. The second is applied as a
    post_filter, so aggregations can still count every layer and series in the area."""
    extra_filter = bbox_filter(a["bbox"], a["relation"]) if a["bbox"] else has_region_filter()
    # Without layers, the original behaviour: series filters everything.
    by_kind = layer_filter(a["layers"], a["series"]) if a["layers"] else series_filter(a["series"])
    for extra in (precision_filter(a["precision"]), year_filter(a["year_from"], a["year_to"]),
                  county_filter(a["counties"]), has_files_filter() if a["with_files"] else None):
        if extra is not None:
            extra_filter &= extra
    return extra_filter, by_kind


def _map_search(a, sort, page, size, fields):
    """The records service's own query (permission filter, query parser, sort, paging) but
    fetching only ``fields`` from the index: service.search() would build the full API
    representation of every hit (links, stats, files, parent), which for a page of 100
    records takes seconds."""
    extra_filter, by_kind = _map_filters(a)
    search = current_rdm_records_service._search(
        "search",
        g.identity,
        {"q": a["q"], "sort": sort, "page": page, "size": size},
        None,
        extra_filter=extra_filter,
        permission_action="read_deleted",  # as service.search() for published records
    ).source(includes=fields)
    return search, by_kind


def search_records():
    """Search published records whose region of interest intersects/lies within a bbox.

    Query parameters:
      bbox      minLon,minLat,maxLon,maxLat (WGS84). Omit to get every record that has
                a region of interest.
      relation  "intersects" (default) or "within"
      q         optional full-text query, same syntax as /api/records
      series    series name(s), comma-separated, e.g. "Bulletin,Circular"
      counties  county name(s), comma-separated: records that name any of them
      year_from / year_to   publication year range (inclusive)
      precision "all" (default) or "footprint" (leave out county-level regions)
      files     "1": only records with files attached (not metadata-only)
      layers    publications,photos,documents (default all). Photos and documents are the
                Photo & Document Archive's items, located by a point; with layers given,
                series narrows only the publications layer
      sort      bestmatch | published-desc | published-asc | newest | oldest | mostviewed | mostdownloaded | number | number-desc
      page/size paging; size up to 500
    """
    args = request.args
    try:
        a = _map_args(args)
        size = _int_arg("size", 100, 1, MAX_SIZE)
        page = _int_arg("page", 1, 1, MAX_WINDOW)
        if page * size > MAX_WINDOW:
            raise BBoxError(f"page * size can't exceed {MAX_WINDOW}; narrow the search instead")
        sort = args.get("sort") or ("bestmatch" if a["q"] else "published-desc")
        if sort not in SORTS:
            raise BBoxError(f"sort must be one of: {', '.join(SORTS)}")
    except BBoxError as e:
        return _error(str(e))

    search, by_kind = _map_search(a, sort, page, size, MAP_FIELDS)
    # Layer and series narrow the hits only (post_filter), so the aggregations count every
    # layer and series in the area: the layer panel shows what switching one on would add.
    if by_kind is not None:
        search = search.post_filter(by_kind)
    for name, agg in counts_aggs().items():
        search.aggs.bucket(name, agg)
    response = search.execute()
    total = response.hits.total
    hits = []
    for h in response.hits:
        doc = h.to_dict()
        doc["links"] = _record_links(doc.get("id"))
        hits.append(doc)
    return jsonify(
        {
            "total": total.value if hasattr(total, "value") else total,
            "page": page,
            "size": size,
            "bbox": list(a["bbox"]) if a["bbox"] else None,
            "relation": a["relation"],
            "precision": a["precision"],
            "layers": list(a["layers"] or LAYERS),
            "field": ROI_FIELD,
            "counts": read_counts(response.aggregations.to_dict()),
            "hits": [_slim(h) for h in hits],
        }
    )


FEATURE_CAP = 5000
FEATURE_FIELDS = [
    "id",
    "metadata.title",
    "metadata.resource_type.id",
    "custom_fields.nmbgmr:series",
    "custom_fields.nmbgmr:region_of_interest",
    "custom_fields.nmbgmr:region_precision",
]


def map_features():
    """Everything the map draws for a search: the same parameters as map-search (no paging).

    Returns every matching record with a mapped footprint or a point (newest first, up to
    FEATURE_CAP), and for the county-level records, how many there are per county: drawing
    each one's county outline would tile the map. The results list pages through the same
    search with map-search, so the map shows the whole result, not just the loaded page.

        {"total": n, "truncated": bool, "county_total": n, "county_counts": {"Socorro": 12, ...},
         "features": [{"id", "title", "series", "layer", "region_of_interest"}, ...]}
    """
    try:
        a = _map_args(request.args)
    except BBoxError as e:
        return _error(str(e))
    search, by_kind = _map_search(a, "published-desc", 1, FEATURE_CAP, FEATURE_FIELDS)
    county = county_level_filter()
    kind = by_kind if by_kind is not None else dsl.Q("match_all")
    search = search.post_filter(kind & ~county)
    search.aggs.bucket("county", dsl.A("filter", filter=kind & county,
                                       aggs={"by": dsl.A("terms", field=COUNTIES_FIELD, size=100)}))
    response = search.execute()
    total = response.hits.total
    total = total.value if hasattr(total, "value") else total
    agg = response.aggregations.to_dict().get("county", {})
    features = []
    for h in response.hits:
        doc = h.to_dict()
        custom = doc.get("custom_fields", {})
        features.append({
            "id": doc.get("id"),
            "title": doc.get("metadata", {}).get("title"),
            "series": custom.get("nmbgmr:series"),
            "layer": layer_of(custom.get("nmbgmr:region_precision"),
                              doc.get("metadata", {}).get("resource_type", {}).get("id")),
            "region_of_interest": custom.get("nmbgmr:region_of_interest"),
            "url": _record_links(doc.get("id"))["self_html"],
        })
    return jsonify({
        "total": total,
        "truncated": total > len(features),
        "county_total": agg.get("doc_count", 0),
        "county_counts": {b["key"]: b["doc_count"] for b in agg.get("by", {}).get("buckets", [])},
        "features": features,
    })


_RECID = re.compile(r"^[a-z0-9]{5}-[a-z0-9]{5}$")


def snippets():
    """Extras for one page of search results (``ids``): cover thumbnails, series labels, and
    with ``q`` the passages of each record's PDF text that matched.

    A series label is the record's series and number ("Open-file Geologic Map 318") and its
    title without the "(<series> <number>)" the importer appends: the results list cuts
    titles at 100 characters, which for long titles cut off exactly that suffix.

    Used by the search pages (templates/nmbgmr/search_snippets.html). Same query and
    permission filter as the records search; the search engine highlights the stored text
    (HTML-escaped, matches in <mark>).
    """
    q = request.args.get("q", "").strip()
    ids = [i for i in request.args.get("ids", "").split(",") if _RECID.match(i)][:50]
    if not ids:
        return jsonify({"snippets": {}, "thumbs": {}, "labels": {}})
    search = current_rdm_records_service._search(
        "search",
        g.identity,
        {"q": q, "page": 1, "size": len(ids)},
        None,
        extra_filter=dsl.Q("terms", id=ids),
        permission_action="read_deleted",
    ).source(includes=["id", "files.default_preview", "files.entries", "metadata.title",
                       "custom_fields.nmbgmr:series", "custom_fields.nmbgmr:number"])
    response = None
    if q:
        hl = {"fragment_size": 220, "number_of_fragments": 2, "no_match_size": 0}
        opts = {"pre_tags": ["<mark>"], "post_tags": ["</mark>"], "encoder": "html"}
        response = fulltext.execute_highlighted(search, hl, opts)
    if response is None:
        response = search.execute()
    snips, thumbs, labels = {}, {}, {}
    for h in response.hits:
        label = series_label(h.to_dict())
        if label:
            labels[h.id] = label
        frags = (h.meta.to_dict().get("highlight") or {}).get(fulltext.SOURCE_PATH)
        if frags:
            snips[h.id] = [" ".join(f.split()) for f in frags]
        url = catalog.thumb(h.to_dict(), size="!120,160")
        if url:
            thumbs[h.id] = url
    return jsonify({"snippets": snips, "thumbs": thumbs, "labels": labels})


def series_label(hit):
    """{"series", "number", "label", "title"} for a series publication, else None."""
    cf = hit.get("custom_fields") or {}
    series, number = cf.get("nmbgmr:series"), cf.get("nmbgmr:number")
    if not series or not number:
        return None
    label = f"{series} {number}"
    title = (hit.get("metadata") or {}).get("title") or ""
    suffix = f" ({label})"
    if title.endswith(suffix):
        title = title[: -len(suffix)]
    return {"series": series, "number": number, "label": label, "title": title}


def create_api_blueprint(app):
    """API blueprint (mounted under /api)."""
    bp = Blueprint("nmbgmr_site_api", __name__)
    bp.add_url_rule("/nmbgmr/map-search", "map_search", search_records, methods=["GET"])
    bp.add_url_rule("/nmbgmr/map-features", "map_features", map_features, methods=["GET"])
    bp.add_url_rule("/nmbgmr/fulltext/<recid>", "fulltext", fulltext.fulltext_api, methods=["GET", "PUT"])
    bp.add_url_rule("/nmbgmr/snippets", "snippets", snippets, methods=["GET"])
    bp.add_url_rule("/nmbgmr/ask", "ask", ask.ask_api, methods=["POST"])
    bp.add_url_rule("/nmbgmr/neighbors", "neighbors", catalog.neighbors, methods=["GET"])
    bp.add_url_rule("/nmbgmr/recent", "recent", catalog.recent, methods=["GET"])
    bp.add_url_rule("/nmbgmr/author-works", "author_works", catalog.author_works, methods=["GET"])
    bp.add_url_rule("/nmbgmr/cover/<recid>", "cover", covers.cover_api, methods=["GET", "PUT"])
    return bp
