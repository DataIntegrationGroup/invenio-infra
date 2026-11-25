"""Tests for scripts/seed_photoarchive.py's mapping (no network).

    python3 -m pytest scripts/tests
"""

import hashlib
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seed_photoarchive as pa  # noqa: E402


def row(**kw):
    base = {"Resource ID(s)": "25", "Resource type": "Photo", "Access": "Open",
            "Title": "Rocky Cliff Coal mine near Gallup, 1905", "State": "New Mexico",
            "Date entered (yyyy-mm-dd)": "2019-04-24"}
    return {**base, **kw}


@pytest.mark.parametrize("raw, expected", [
    ("1905", ("1905", False)),
    ("1938-09", ("1938-09", False)),
    ("1939-04-28", ("1939-04-28", False)),
    ("2019-11-7", ("2019-11-07", False)),
    ("2025/09/25", ("2025-09-25", False)),
    ("12/31/2021", ("2021-12-31", False)),
    ("07-20-2022", ("2022-07-20", False)),
    ("11-19-91", ("1991-11-19", False)),
    ("~1890", ("1890", True)),
    ("~1930-1950", ("1930/1950", True)),
    ("1890/1910", ("1890/1910", False)),
    ("1989-01/1989-02", ("1989-01/1989-02", False)),
    ("1990s", ("1990/1999", False)),
    ("1950's/1960's", ("1950/1969", False)),
    ("late 1920s ; early 1930s", ("1920/1939", True)),
    ("June 1979", ("1979-06", False)),
    ("Summer 1928", ("1928", True)),
    ("Unknown", (None, False)),
    ("Pre 1998", (None, False)),
    ("", (None, False)),
    ("Arthur Roberts", (None, False)),
])
def test_parse_date(raw, expected):
    assert pa.parse_date(raw) == expected


def test_unknown_date_falls_back_to_an_interval_bounded_by_pre_year():
    rec = pa.to_invenio(row(**{"Historic date (YYYY-MM-DD)": "Pre 1998"}))
    assert rec["metadata"]["publication_date"] == f"{pa.UNKNOWN_START}/1998"
    assert "dates" not in rec["metadata"] or all(d["type"]["id"] != "created" for d in rec["metadata"]["dates"])
    rec = pa.to_invenio(row(**{"Historic date (YYYY-MM-DD)": "Unknown"}))
    assert rec["metadata"]["publication_date"] == f"{pa.UNKNOWN_START}/2019"


def test_counties_only_for_new_mexico():
    assert pa.counties_for(row(County="Dona Ana")) == ["Doña Ana"]
    assert pa.counties_for(row(County="Wythe", State="Virginia")) == []
    assert pa.counties_for(row(County="El Paso", State="")) == []


def test_point_fixes_unsigned_longitude_and_drops_points_outside_new_mexico():
    assert pa.point_for(row(**{"Latitude (decimal)": "35.553363", "Longitude (decimal)": "-108.72201"})) \
        == (-108.72201, 35.553363, None)
    assert pa.point_for(row(**{"Latitude (decimal)": "34.1", "Longitude (decimal)": "107.2"})) \
        == (-107.2, 34.1, "longitude sign corrected")
    assert pa.point_for(row(**{"Latitude (decimal)": "40.0", "Longitude (decimal)": "-80.0"})) is None
    assert pa.point_for(row(**{"Latitude (decimal)": "0", "Longitude (decimal)": "0"})) is None
    assert pa.point_for(row(State="Virginia", **{"Latitude (decimal)": "36.9", "Longitude (decimal)": "-81.0"})) \
        == (-81.0, 36.9, None)


def test_square_is_a_closed_ring_around_the_point():
    wkt = pa.square_wkt(-107.0, 34.0)
    pts = wkt[len("POLYGON(("):-2].split(", ")
    assert pts[0] == pts[-1] and len(pts) == 5
    assert "-107.0005 33.9995" in wkt and "-106.9995 34.0005" in wkt


@pytest.mark.parametrize("fields, expected", [
    ({"PublishedDocType": "Newspaper Article"}, "publication-article"),
    ({"PublishedDocType": "Excerpt of printed matter"}, "publication-section"),
    ({"Unpublished": "Thesis"}, "publication-dissertation"),
    ({"Document Type": "Report, Sketch Maps"}, "publication-report"),
    ({"Document Type": "Sketch Maps"}, "image-map"),
    ({"Keywords - Subject": "Map, Mill, Mine"}, "image-map"),
    ({"Correspondence": "Memorandum-Bureau"}, "publication-other"),
])
def test_document_resource_types(fields, expected):
    assert pa.resource_type_for(row(**fields), pa.KINDS["Document"]) == expected


def test_photo_record():
    rec = pa.to_invenio(row(**{
        "Historic date (YYYY-MM-DD)": "1905", "Creator": "Schrader, F. C.",
        "Credit": "USGS photo by F. C. Schrader, no. 1327", "Copyright code": "USGS",
        "GrantFund": "G20AS00008 ​USGS ​NGGDPP", "County": "McKinley",
        "Commodity": "coal", "Mining District": "Gallup coal field DIS119",
        "Keywords - Main": "Mining", "Keywords - Other": "Rocky Cliff, Gallup, Horses, Ore",
        "Latitude (decimal)": "35.553363", "Longitude (decimal)": "-108.72201", "datumcoord": "NAD27",
        "Database_CategoryTree": '"Mines DBase/Mine_ID"', "Database_RecordID": "NMMK0556, NMMK0557",
        "Collection or Project name": "U.S. Geological Survey",
    }))
    m, cf = rec["metadata"], rec["custom_fields"]
    assert m["resource_type"] == {"id": "image-photo"}
    assert m["publication_date"] == "1905"
    assert m["creators"] == [{"person_or_org": {"type": "personal", "family_name": "Schrader", "given_name": "F. C."}}]
    assert m["identifiers"] == [{"identifier": "https://photoarchive.nmt.edu/pages/view.php?ref=25", "scheme": "url"}]
    assert m["rights"][0]["link"].endswith("/NoC-US/1.0/")
    assert m["rights"][0]["description"]["en"].startswith("Credit: USGS photo by F. C. Schrader")
    assert m["funding"][0]["award"]["number"] == "G20AS00008"
    assert m["locations"]["features"][0]["geometry"] == {"type": "Point", "coordinates": [-108.72201, 35.553363]}
    assert {"subject": "McKinley County"} in m["subjects"] and {"subject": "Horses"} in m["subjects"]
    assert cf["nmbgmr:counties"] == ["McKinley"]
    assert cf["nmbgmr:commodities"] == ["coal"]
    assert cf["nmbgmr:mine_ids"] == ["NMMK0556", "NMMK0557"]
    assert cf["nmbgmr:region_precision"] == "point"
    assert rec["access"] == {"record": "public", "files": "public"}


def test_restricted_item_keeps_public_metadata_and_restricts_files():
    rec = pa.to_invenio(row(Access="Restricted"))
    assert rec["access"] == {"record": "public", "files": "restricted"}


def test_missing_creator_is_unknown_not_the_bureau():
    assert pa.creators_for(row()) == [{"person_or_org": {"type": "organizational", "name": "Unknown"}}]
    assert pa.creators_for(row(Creator="Dr. Virginia McLemore"))[0]["person_or_org"]["family_name"] == "McLemore"


def test_unknown_rights_code_is_not_evaluated():
    assert pa.rights_for(row())[0]["link"].endswith("/CNE/1.0/")
    # Each record gets its own copy; the shared statement isn't modified.
    pa.rights_for(row(**{"Copyright code": "NMBGMR", "Credit": "X"}))
    assert not pa.RIGHTS["nmbgmr"]["description"]["en"].startswith("Credit")


def test_resourcespace_request_is_signed_with_the_private_key(monkeypatch):
    seen = {}

    def fake_http(method, url, **kw):
        seen["url"] = url
        return 200, b'"https://photoarchive.nmt.edu/filestore/x/25_abc.jpg"'

    monkeypatch.setattr(pa.geo, "http", fake_http)
    rs = pa.ResourceSpace("https://photoarchive.nmt.edu/", "importer", "secret")
    assert rs.path("25", "jpg") == "https://photoarchive.nmt.edu/filestore/x/25_abc.jpg"
    query, sign = seen["url"].split("/api/?", 1)[1].rsplit("&sign=", 1)
    assert sign == hashlib.sha256(("secret" + query).encode()).hexdigest()
    params = dict(urllib.parse.parse_qsl(query, keep_blank_values=True))
    assert params["function"] == "get_resource_path" and params["param1"] == "25" and params["param5"] == "jpg"


def test_tiff_original_gets_a_jpeg_preview_and_alternatives_follow():
    class FakeRS:
        def path(self, ref, ext, size="", alternative=-1):
            return f"{ref}/{ext}/{size}/{alternative}"

        def alternatives(self, ref):
            return [{"ref": 7, "file_name": "scan.tif", "file_extension": "tif", "description": "back"}]

        def fetch(self, url):
            return url.encode()

    files, thumb = pa.plan_files(row(**{"Original filename": "scan.tif"}), FakeRS())
    assert [f["key"] for f in files] == ["scan.tif", "scan_screen.jpg", "scan_alt7.tif"]
    assert [f["preview"] for f in files] == [False, True, False]
    assert files[2]["fetch"]() == b"25/tif//7"
    assert thumb() == b"25/jpg/pre/-1"


def test_local_files_match_on_original_filename_then_resource_id(tmp_path):
    (tmp_path / "P-02315.JPG").write_bytes(b"a")
    (tmp_path / "983_original.pdf").write_bytes(b"b")
    local = pa.LocalFiles(tmp_path)
    assert local.find(row(**{"Original filename": "p-02315.jpg"})).name == "P-02315.JPG"
    assert local.find(row(**{"Resource ID(s)": "983", "Original filename": "gone.pdf"})).name == "983_original.pdf"


def test_demo_screen_copy_keeps_the_original_name_and_becomes_the_thumbnail(tmp_path):
    (tmp_path / "25_scr_RS25_p-03023.jpg").write_bytes(b"jpeg")
    files, thumb = pa.plan_files(row(**{"Original filename": "p-03023.tif"}), local=pa.LocalFiles(tmp_path))
    assert [(f["key"], f["description"], f["preview"]) for f in files] == \
        [("p-03023_screen.jpg", "Screen-size copy", True)]
    assert thumb() == b"jpeg"


@pytest.mark.skipif(not (pa.DEMO_DIR / "demo.csv").exists(), reason="demo sample not added yet")
def test_demo_sample_ships_files_for_every_row():
    demo = pa.read_export(str(pa.DEMO_DIR / "demo.csv"))
    local = pa.LocalFiles(pa.DEMO_DIR / "files")
    assert demo and all(local.find(r) for r in demo)
    assert all(r["Access"] == "Open" for r in demo)
