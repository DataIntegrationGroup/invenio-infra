"""Tests for scripts/seed_geoinfo.py's container records: Mineral Symposium volumes and
volume sets (Memoir 50A-F). No network.

    python3 -m pytest scripts/tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seed_geoinfo as sg  # noqa: E402

PROGRAM = "https://geoinfo.nmt.edu/museum/minsymp/2010/program.pdf"


def abstract(year, n, **kw):
    base = {"year": year, "doi": f"10.58799/NMMS-{year}.{n}", "program": None, "volume": None,
            "volume_doi": None, "meeting": {"title": f"{year} New Mexico Mineral Symposium"}}
    return {**base, **kw}


def test_volumes_group_abstracts_by_year():
    vols = sg.nmms_volumes_from({
        "2010.1": abstract("2010", 1, program=PROGRAM, volume="31"),
        "2010.2": abstract("2010", 2),
        "2022.1": abstract("2022", 1, volume_doi="10.58799/NMMS-2022", volume="42"),
        "1990.1": abstract("1990", 1),  # nothing to point at
    })
    assert list(vols) == ["2010", "2022"]
    assert vols["2010"]["abstracts"] == 2 and vols["2010"]["program"] == PROGRAM
    assert vols["2022"]["volume_doi"] == "10.58799/NMMS-2022"


def test_volume_url_is_what_abstracts_point_at():
    assert sg.nmms_volume_url({"program": PROGRAM, "volume_doi": "10.58799/NMMS-2022"}) == PROGRAM
    assert sg.nmms_volume_url({"program": None, "volume_doi": "10.58799/NMMS-2022"}) == "https://doi.org/10.58799/NMMS-2022"


def test_volume_record():
    v = {"year": "2022", "program": None, "volume": "42", "volume_doi": "10.58799/NMMS-2022",
         "meeting": {"title": "42nd New Mexico Mineral Symposium", "place": "Socorro, NM"}, "abstracts": 12}
    pub = sg.nmms_volume_pub("2022", v)
    assert pub["title"] == "42nd New Mexico Mineral Symposium: Program and Abstracts"
    assert pub["doi"] == "10.58799/NMMS-2022" and pub["url"] == "https://doi.org/10.58799/NMMS-2022"
    assert pub["files"] == []
    assert "12 abstracts" in sg.generated_description(pub)
    rec = sg.to_invenio(pub, with_files=False)
    assert rec["metadata"]["resource_type"]["id"] == "publication-conferenceproceeding"
    assert rec["custom_fields"]["nmbgmr:series"] == "New Mexico Mineral Symposium"


def test_ordinals():
    assert [sg._ordinal(n) for n in (1, 2, 3, 11, 12, 13, 21, 42)] == \
        ["1st", "2nd", "3rd", "11th", "12th", "13th", "21st", "42nd"]


def test_series_name_maps_to_items_not_container():
    assert sg.SERIES_BY_NAME["New Mexico Mineral Symposium"] == "nmms"


def test_isbn_is_dropped_from_the_extent():
    assert sg.clean_physical("104 p. –1–883905–37–8") == "104 p"
    assert sg.clean_physical("104 p., ISBN 1-883905-37-8") == "104 p"
    assert sg.clean_physical("ISBN 978-1-883905-37-8") is None
    assert sg.clean_physical("79 pp., 7 figs., 10 plates") == "79 pp., 7 figs., 10 plates"
    assert sg.clean_physical(None) is None


def test_lettered_memoirs_live_under_their_set():
    assert sg.details_url("memoir", "50A").endswith("/memoirs/50/A/")
    assert sg.details_url("memoir", "50").endswith("/memoirs/50/")
    assert sg.volume_set_parent("memoir", "50A") == sg.details_url("memoir", "50")
    assert sg.volume_set_parent("memoir", "50") is None
    assert sg.volume_set_parent("bulletin", "50A") is None


def test_lettered_open_file_reports_link_to_their_parent_report():
    assert sg.volume_set_parent("ofr", "620A") == sg.details_url("ofr", "620")
    assert sg.volume_set_parent("ofr", "620A").endswith("details.cfml?Volume=620")
    assert sg.volume_set_parent("ofr", "377Q") == sg.details_url("ofr", "377")
    assert sg.volume_set_parent("ofr", "377AA") == sg.details_url("ofr", "377")
    assert sg.volume_set_parent("ofr", "220A") == sg.details_url("ofr", "220")
    assert sg.volume_set_parent("ofr", "377") is None
    # Grouped on GeoInfo without a parent publication of their own.
    assert sg.volume_set_parent("ofr", "444A") is None
    assert sg.volume_set_parent("ofr", "454CD") is None
    assert sg._series_of_url(sg.details_url("memoir", "50A")) == "memoir"
    page = '<a href="/publications/monographs/memoirs/50/A/">A</a><a href="/publications/monographs/memoirs/49/">'
    import re
    assert [m.replace("/", "") for m in re.findall(sg.SERIES["memoir"]["link"], page)] == ["50A", "49"]


def test_citation_only_records_are_not_imports():
    assert sg.is_citation_only({"custom_fields": {"nmbgmr:bibliography": {"key": "abc"}}})
    assert not sg.is_citation_only({"custom_fields": {}})
