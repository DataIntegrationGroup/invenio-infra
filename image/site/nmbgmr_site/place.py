""""What do we know about this place?" - one page per point (``/place?lat=..&lon=..``).

Server side: the publications whose region of interest covers the point, from the search
index (mapped footprints, i.e. geologic maps, then reports located by county).
In the browser (templates/nmbgmr_site/place.html): the geologic unit, county and 7.5'
quadrangle from the NMBGMR map portal (maps.nmt.edu), and the nearest wells with their
latest water level and hydrograph from the Weaver API (New Mexico Water Data Initiative).
"""

from flask import render_template, request
from invenio_search.engine import dsl

from . import catalog
from .search import PRECISION_FIELD, bbox_filter

# New Mexico with a margin; the page is about the Bureau's state.
LAT_RANGE, LON_RANGE = (31.0, 37.3), (-109.3, -102.7)
EPS = 0.0005  # ~50 m box around the point for the geo_shape query
FIELDS = catalog.LIST_FIELDS + ["custom_fields.nmbgmr:counties", "metadata.resource_type.id"]


def _coord(name, lo, hi):
    try:
        v = float(request.args.get(name, ""))
    except ValueError:
        return None
    return round(v, 5) if lo <= v <= hi else None


def place_page():
    lat, lon = _coord("lat", *LAT_RANGE), _coord("lon", *LON_RANGE)
    ctx = {"lat": lat, "lon": lon, "maps": [], "reports": [], "maps_total": 0, "reports_total": 0}
    if lat is not None and lon is not None:
        here = bbox_filter((lon - EPS, lat - EPS, lon + EPS, lat + EPS))
        county = dsl.Q("term", **{PRECISION_FIELD: "county"})
        # Mapped footprints: the geologic maps (and datasets) that cover this exact spot,
        # most detailed (newest) first.
        ctx["maps_total"], hits = catalog.search(here & ~county, size=48, fields=FIELDS,
                                                 sort=[{"metadata.publication_date": "desc"}])
        ctx["maps"] = [catalog.card(h) for h in hits]
        # Reports located by the counties they cover: about the area, not the exact spot.
        ctx["reports_total"], hits = catalog.search(here & county, size=25, fields=FIELDS,
                                                    sort=[{"metadata.publication_date": "desc"}])
        ctx["reports"] = [catalog.card(h) for h in hits]
    return render_template("nmbgmr_site/place.html", **ctx)
