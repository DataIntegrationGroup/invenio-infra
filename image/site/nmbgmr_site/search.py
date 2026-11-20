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
DATE_FIELD = "metadata.publication_date_range"
RELATIONS = ("intersects", "within")
PRECISIONS = ("all", "footprint")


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
