"""Map search: an API endpoint with a bounding-box filter, and the page that uses it.

UI:   GET /map-search
API:  GET /api/nmbgmr/map-search?bbox=minLon,minLat,maxLon,maxLat&relation=intersects&q=...

Both are registered through Invenio entry points (see pyproject.toml).
"""

from flask import Blueprint, g, jsonify, render_template, request
from flask_menu import current_menu
from invenio_i18n import lazy_gettext as _
from invenio_rdm_records.proxies import current_rdm_records_service

from .search import ROI_FIELD, RELATIONS, BBoxError, bbox_filter, has_region_filter, parse_bbox

SORTS = ("bestmatch", "newest", "oldest", "mostviewed", "mostdownloaded", "number", "number-desc")
MAX_SIZE = 500
MAX_WINDOW = 10000  # OpenSearch's default max result window


# ---------------------------------------------------------------------------- UI


def create_ui_blueprint(app):
    """Map search page."""
    bp = Blueprint("nmbgmr_site", __name__, template_folder="templates")

    @bp.route("/map-search")
    def map_search():
        return render_template("nmbgmr_site/map_search.html")

    return bp


def finalize_app(app):
    """Add "Map search" to the main menu, after Communities."""
    current_menu.submenu("main.map_search").register(
        endpoint="nmbgmr_site.map_search",
        text=_("Map search"),
        order=2,
    )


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
        "links": {
            "self": hit.get("links", {}).get("self"),
            "self_html": hit.get("links", {}).get("self_html"),
        },
    }


def search_records():
    """Search published records whose region of interest intersects/lies within a bbox.

    Query parameters:
      bbox      minLon,minLat,maxLon,maxLat (WGS84). Omit to get every record that has
                a region of interest.
      relation  "intersects" (default) or "within"
      q         optional full-text query, same syntax as /api/records
      sort      bestmatch | newest | oldest | mostviewed | mostdownloaded
      page/size paging; size up to 500
    """
    args = request.args
    try:
        relation = args.get("relation", "intersects")
        if relation not in RELATIONS:
            raise BBoxError(f"relation must be one of: {', '.join(RELATIONS)}")
        bbox = parse_bbox(args["bbox"]) if args.get("bbox") else None
        size = _int_arg("size", 100, 1, MAX_SIZE)
        page = _int_arg("page", 1, 1, MAX_WINDOW)
        if page * size > MAX_WINDOW:
            raise BBoxError(f"page * size can't exceed {MAX_WINDOW}; narrow the search instead")
        q = args.get("q", "").strip()
        sort = args.get("sort") or ("bestmatch" if q else "newest")
        if sort not in SORTS:
            raise BBoxError(f"sort must be one of: {', '.join(SORTS)}")
    except BBoxError as e:
        return _error(str(e))

    extra_filter = bbox_filter(bbox, relation) if bbox else has_region_filter()
    result = current_rdm_records_service.search(
        g.identity,
        params={"q": q, "sort": sort, "page": page, "size": size},
        extra_filter=extra_filter,
    )
    data = result.to_dict()
    return jsonify(
        {
            "total": data["hits"]["total"],
            "page": page,
            "size": size,
            "bbox": list(bbox) if bbox else None,
            "relation": relation,
            "field": ROI_FIELD,
            "hits": [_slim(h) for h in data["hits"]["hits"]],
        }
    )


def create_api_blueprint(app):
    """API blueprint (mounted under /api)."""
    bp = Blueprint("nmbgmr_site_api", __name__)
    bp.add_url_rule("/nmbgmr/map-search", "map_search", search_records, methods=["GET"])
    return bp
