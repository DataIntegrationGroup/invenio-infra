"""Spatial filtering on the region-of-interest custom field.

The field (``nmbgmr:region_of_interest``, see invenio.cfg) is indexed as an OpenSearch
``geo_shape``, so a bounding box can be matched with a ``geo_shape`` query. The query is
passed to the records service as ``extra_filter``, which ANDs it with the service's own
permission filter: callers only ever see records they're allowed to see.
"""

from invenio_search.engine import dsl

ROI_FIELD = "custom_fields.nmbgmr:region_of_interest"
PRECISION_FIELD = "custom_fields.nmbgmr:region_precision"
SERIES_FIELD = "custom_fields.nmbgmr:series"
COUNTIES_FIELD = "custom_fields.nmbgmr:counties"
DATE_FIELD = "metadata.publication_date_range"
RESOURCE_TYPE_FIELD = "metadata.resource_type.id"
RELATIONS = ("intersects", "within")
PRECISIONS = ("all", "footprint")
# Map layers: publications (mapped footprints and county-level regions) and the Photo &
# Document Archive's items, which are located by a point (region_precision "point", a small
# square around it: scripts/seed_photoarchive.py). Archive photos are image-photo records;
# everything else with a point is an archive document.
LAYERS = ("publications", "photos", "documents")


class BBoxError(ValueError):
    """Invalid bounding box."""


def parse_bbox(value):
    """Parse ``"minLon,minLat,maxLon,maxLat"`` (WGS84 degrees) into a 4-tuple."""
    try:
        parts = [float(v) for v in str(value).split(",")]
    except ValueError:
        raise BBoxError("bbox must be four numbers: minLon,minLat,maxLon,maxLat")
    if len(parts) != 4:
        raise BBoxError("bbox must be four numbers: minLon,minLat,maxLon,maxLat")
    west, south, east, north = parts
    if not (-180 <= west <= 180 and -180 <= east <= 180 and -90 <= south <= 90 and -90 <= north <= 90):
        raise BBoxError("bbox is out of range: longitudes -180..180, latitudes -90..90")
    if west >= east or south >= north:
        raise BBoxError("bbox must have minLon < maxLon and minLat < maxLat")
    return west, south, east, north


def bbox_filter(bbox, relation="intersects"):
    """Records whose region of interest intersects (or lies within) the bounding box."""
    if relation not in RELATIONS:
        raise BBoxError(f"relation must be one of: {', '.join(RELATIONS)}")
    west, south, east, north = bbox
    return dsl.Q(
        "geo_shape",
        **{
            ROI_FIELD: {
                # envelope = [[minLon, maxLat], [maxLon, minLat]] (upper-left, lower-right)
                "shape": {"type": "envelope", "coordinates": [[west, north], [east, south]]},
                "relation": relation,
            }
        },
    )


def has_region_filter():
    """Records that have a region of interest at all."""
    return dsl.Q("exists", field=ROI_FIELD)


def precision_filter(precision):
    """"footprint": leave out county-level (approximate) regions. Records without the
    flag are mapped footprints."""
    if precision == "footprint":
        return ~dsl.Q("term", **{PRECISION_FIELD: "county"})
    return None


def parse_layers(value):
    """``"publications,photos"`` -> a tuple of known layer names (at least one)."""
    layers = tuple(dict.fromkeys(v.strip() for v in str(value).split(",") if v.strip()))
    unknown = [v for v in layers if v not in LAYERS]
    if unknown or not layers:
        raise BBoxError(f"layers must be one or more of: {', '.join(LAYERS)}")
    return layers


def layer_filter(layers, series=None):
    """Records in any of ``layers``. ``series`` narrows the publications layer only (archive
    items have no series)."""
    point = dsl.Q("term", **{PRECISION_FIELD: "point"})
    photo = dsl.Q("term", **{RESOURCE_TYPE_FIELD: "image-photo"})
    clauses = []
    if "publications" in layers:
        clauses.append(~point & series_filter(series) if series else ~point)
    if "photos" in layers:
        clauses.append(point & photo)
    if "documents" in layers:
        clauses.append(point & ~photo)
    return dsl.Q("bool", should=clauses, minimum_should_match=1)


def layer_of(precision, resource_type_id):
    """Which map layer a hit belongs to."""
    if precision != "point":
        return "publications"
    return "photos" if resource_type_id == "image-photo" else "documents"


def counts_aggs():
    """Aggregations behind the layer panel's counts: per series (publications only) and per
    archive layer. Computed before the layer/series filter (which callers apply as a
    post_filter), so a switched-off layer still shows what turning it on would add."""
    point = dsl.Q("term", **{PRECISION_FIELD: "point"})
    photo = dsl.Q("term", **{RESOURCE_TYPE_FIELD: "image-photo"})
    return {
        "series": dsl.A("filter", filter=~point, aggs={"by": dsl.A("terms", field=SERIES_FIELD, size=50)}),
        "publications": dsl.A("filter", filter=~point),
        "photos": dsl.A("filter", filter=point & photo),
        "documents": dsl.A("filter", filter=point & ~photo),
    }


def read_counts(aggs):
    """``counts_aggs()`` results -> ``{"series": {name: n}, "publications": n, "photos": n, "documents": n}``."""
    aggs = aggs if isinstance(aggs, dict) else aggs.to_dict()
    out = {"series": {b["key"]: b["doc_count"] for b in aggs.get("series", {}).get("by", {}).get("buckets", [])}}
    for layer in LAYERS:
        out[layer] = aggs.get(layer, {}).get("doc_count", 0)
    return out


def has_files_filter():
    """Records with files attached (not metadata-only)."""
    return dsl.Q("term", **{"files.enabled": True})


def county_filter(counties):
    """Records that name any of ``counties`` (all precisions: a mapped footprint names its
    counties too)."""
    return dsl.Q("terms", **{COUNTIES_FIELD: list(counties)}) if counties else None


def county_level_filter():
    """Records located only by the counties they cover (no mapped footprint)."""
    return dsl.Q("term", **{PRECISION_FIELD: "county"})


def series_filter(series):
    return dsl.Q("terms", **{SERIES_FIELD: list(series)}) if series else None


def year_filter(year_from, year_to):
    if not year_from and not year_to:
        return None
    rng = {}
    if year_from:
        rng["gte"] = f"{int(year_from):04d}-01-01"
    if year_to:
        rng["lte"] = f"{int(year_to):04d}-12-31"
    return dsl.Q("range", **{DATE_FIELD: rng})
