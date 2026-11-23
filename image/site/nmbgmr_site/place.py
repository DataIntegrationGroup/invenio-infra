""""What do we know about this place?" - one page per point (``/place?lat=..&lon=..``).

Server side: the publications whose region of interest covers the point, from the search
index (mapped footprints, i.e. geologic maps, then reports located by county).
In the browser (templates/nmbgmr_site/place.html): the geologic unit, county and 7.5'
quadrangle from the NMBGMR map portal (maps.nmt.edu), and the nearest wells with their
latest water level and hydrograph from the Weaver API (New Mexico Water Data Initiative).

/place/report?lat=..&lon=.. is the same as a one-page printable report (save as PDF from the
browser's print dialog; ?print=1 opens it): a map, the geology, nearby wells with a
hydrograph, and the publications to cite, with DOIs.
"""

from datetime import date

from flask import render_template, request
from invenio_search.engine import dsl

from . import catalog
from .search import PRECISION_FIELD, bbox_filter

# New Mexico with a margin; the page is about the Bureau's state.
LAT_RANGE, LON_RANGE = (31.0, 37.3), (-109.3, -102.7)
EPS = 0.0005  # ~50 m box around the point for the geo_shape query
FIELDS = catalog.LIST_FIELDS + ["custom_fields.nmbgmr:counties", "metadata.resource_type.id"]
REPORT_FIELDS = FIELDS + ["pids.doi.identifier", "custom_fields.nmbgmr:scale"]


def _coord(name, lo, hi):
    try:
        v = float(request.args.get(name, ""))
    except ValueError:
        return None
    return round(v, 5) if lo <= v <= hi else None


def _publications(lat, lon, maps_size, reports_size, fields, make):
    """(maps_total, maps, reports_total, reports) covering the point."""
    here = bbox_filter((lon - EPS, lat - EPS, lon + EPS, lat + EPS))
    county = dsl.Q("term", **{PRECISION_FIELD: "county"})
    newest = [{"metadata.publication_date": "desc"}]
    # Mapped footprints: the geologic maps (and datasets) that cover this exact spot,
    # most detailed (newest) first.
    maps_total, hits = catalog.search(here & ~county, size=maps_size, fields=fields, sort=newest)
    maps = [make(h) for h in hits]
    # Reports located by the counties they cover: about the area, not the exact spot.
    reports_total, hits = catalog.search(here & county, size=reports_size, fields=fields, sort=newest)
    return maps_total, maps, reports_total, [make(h) for h in hits]


def place_page():
    lat, lon = _coord("lat", *LAT_RANGE), _coord("lon", *LON_RANGE)
    ctx = {"lat": lat, "lon": lon, "maps": [], "reports": [], "maps_total": 0, "reports_total": 0}
    if lat is not None and lon is not None:
        ctx["maps_total"], ctx["maps"], ctx["reports_total"], ctx["reports"] = _publications(
            lat, lon, 48, 25, FIELDS, catalog.card)
    return render_template("nmbgmr_site/place.html", **ctx)


def _cite(hit):
    """A short reference: 'Smith, J., and Doe, A., 2010, Title: NMBGMR Open-file Report 123.'"""
    c = catalog.card(hit)
    names = c["creators"]
    who = (", ".join(names[:-1]) + ", and " + names[-1]) if len(names) > 1 else (names[0] if names else "")
    series = f"NMBGMR {c['series']} {c['number'] or ''}".strip() if c["series"] else "NMBGMR"
    doi = ((hit.get("pids") or {}).get("doi") or {}).get("identifier")
    scale = (hit.get("custom_fields") or {}).get("nmbgmr:scale")
    return {**c, "who": who, "series_label": series, "doi": doi,
            "scale": f"1:{int(scale):,}" if scale else None}


def place_report():
    lat, lon = _coord("lat", *LAT_RANGE), _coord("lon", *LON_RANGE)
    if lat is None or lon is None:
        return render_template("nmbgmr_site/place.html", lat=None, lon=None, maps=[], reports=[],
                               maps_total=0, reports_total=0)
    maps_total, maps, reports_total, reports = _publications(lat, lon, 12, 12, REPORT_FIELDS, _cite)
    return render_template("nmbgmr_site/place_report.html", lat=lat, lon=lon, maps=maps, reports=reports,
                           maps_total=maps_total, reports_total=reports_total,
                           today=date.today().strftime("%B %-d, %Y"),
                           page_url=request.url_root.rstrip("/") + f"/place?lat={lat}&lon={lon}",
                           auto_print=request.args.get("print") == "1")
