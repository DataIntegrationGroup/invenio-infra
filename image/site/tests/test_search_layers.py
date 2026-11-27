"""Map search layer filters (nmbgmr_site/search.py) against the real OpenSearch DSL, with
invenio_search stubbed: the image provides it, a laptop or CI runner may not.

    uv run --with opensearch-dsl --with pytest pytest image/site/tests/test_search_layers.py
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

dsl = pytest.importorskip("opensearch_dsl")
if "invenio_search.engine" not in sys.modules:
    engine = types.ModuleType("invenio_search.engine")
    engine.dsl = dsl
    sys.modules.setdefault("invenio_search", types.ModuleType("invenio_search"))
    sys.modules["invenio_search.engine"] = engine

spec = importlib.util.spec_from_file_location(
    "nmbgmr_search", Path(__file__).resolve().parents[1] / "nmbgmr_site" / "search.py")
search = importlib.util.module_from_spec(spec)
spec.loader.exec_module(search)

POINT = {"term": {"custom_fields.nmbgmr:region_precision": "point"}}
PHOTO = {"term": {"metadata.resource_type.id": "image-photo"}}


def clauses(layers, series=None):
    return search.layer_filter(layers, series).to_dict()["bool"]["should"]


def test_parse_layers():
    assert search.parse_layers("photos, publications,photos") == ("photos", "publications")
    with pytest.raises(search.BBoxError):
        search.parse_layers("photos,maps")
    with pytest.raises(search.BBoxError):
        search.parse_layers(" , ")


def test_publications_are_everything_without_a_point():
    assert clauses(("publications",)) == [{"bool": {"must_not": [POINT]}}]


def test_series_narrows_only_publications():
    pubs, photos = clauses(("publications", "photos"), ["Bulletin"])
    assert pubs == {"bool": {"must": [{"terms": {"custom_fields.nmbgmr:series": ["Bulletin"]}}],
                             "must_not": [POINT]}}
    assert photos == {"bool": {"must": [POINT, PHOTO]}}


def test_documents_are_points_that_are_not_photos():
    assert clauses(("documents",)) == [{"bool": {"must": [POINT], "must_not": [PHOTO]}}]


def test_any_layer_matches():
    f = search.layer_filter(search.LAYERS).to_dict()["bool"]
    assert f["minimum_should_match"] == 1 and len(f["should"]) == 3


@pytest.mark.parametrize("precision, rtype, layer", [
    (None, "publication-report", "publications"),
    ("county", "publication-report", "publications"),
    ("point", "image-photo", "photos"),
    ("point", "image-map", "documents"),
])
def test_layer_of(precision, rtype, layer):
    assert search.layer_of(precision, rtype) == layer


def test_counts_aggs_split_publications_photos_documents():
    aggs = {k: v.to_dict() for k, v in search.counts_aggs().items()}
    assert aggs["photos"] == {"filter": {"bool": {"must": [POINT, PHOTO]}}}
    assert aggs["documents"] == {"filter": {"bool": {"must": [POINT], "must_not": [PHOTO]}}}
    assert aggs["series"]["aggs"]["by"] == {"terms": {"field": "custom_fields.nmbgmr:series", "size": 50}}


def test_read_counts():
    raw = {"series": {"doc_count": 7, "by": {"buckets": [{"key": "Bulletin", "doc_count": 5},
                                                          {"key": "Memoir", "doc_count": 2}]}},
           "publications": {"doc_count": 9}, "photos": {"doc_count": 3}}
    assert search.read_counts(raw) == {"series": {"Bulletin": 5, "Memoir": 2},
                                       "publications": 9, "photos": 3, "documents": 0}


def test_has_files_filter():
    assert search.has_files_filter().to_dict() == {"term": {"files.enabled": True}}


def test_county_filters():
    assert search.county_filter([]) is None
    assert search.county_filter(["Socorro", "Taos"]).to_dict() == {
        "terms": {"custom_fields.nmbgmr:counties": ["Socorro", "Taos"]}}
    assert search.county_level_filter().to_dict() == {"term": {"custom_fields.nmbgmr:region_precision": "county"}}
