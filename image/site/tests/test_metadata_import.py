"""DOI (DataCite JSON) and MARCXML -> InvenioRDM drafts (nmbgmr_site/metadata_import.py).
Needs no Invenio. The ofr437 fixtures are this site's own DataCite and MARCXML exports of
Open-file Report 437; datacite_dataset.json and loc_book.marc.xml are made up, shaped like
DataCite's REST API and a Library of Congress catalog record.

    PYTHONPATH=image/site uv run --with pytest pytest image/site/tests/test_metadata_import.py
"""

import io
import json
import urllib.error
from pathlib import Path

import pytest

from nmbgmr_site import metadata_import as mi

FIX = Path(__file__).parent / "fixtures"
SERIES = ["Open-file Report", "Bulletin", "Circular", "New Mexico Geology", "Other"]
COUNTIES = ["Socorro", "Taos", "Doña Ana", "Union"]
KW = {"series": SERIES, "counties": COUNTIES}


def datacite():
    return json.loads((FIX / "datacite_dataset.json").read_text())["data"]["attributes"]


def marc_records():
    return mi.from_marcxml((FIX / "loc_book.marc.xml").read_bytes(), **KW)


# ---------------------------------------------------------------- DOI handling

@pytest.mark.parametrize("text", ["10.58799/OFR-437", " https://doi.org/10.58799/OFR-437 ",
                                  "doi:10.58799/OFR-437", "https://doi.org/10.58799%2FOFR-437",
                                  "10.58799/OFR-437."])
def test_normalize_doi(text):
    assert mi.normalize_doi(text) == "10.58799/OFR-437"


def test_not_a_doi():
    assert mi.normalize_doi("OFR-437") is None
    assert mi.normalize_doi("") is None


def _http_error(url, code):
    return urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b""))


def test_fetch_doi_prefers_datacite_api():
    calls = []

    def get(url, accept, timeout):
        calls.append((url, accept))
        return {"data": {"attributes": {"doi": "10.5066/p9example"}}}

    assert mi.fetch_doi("https://doi.org/10.5066/P9EXAMPLE", get_json=get)["doi"] == "10.5066/p9example"
    assert calls == [("https://api.datacite.org/dois/10.5066/P9EXAMPLE", "application/vnd.api+json")]


def test_fetch_doi_falls_back_to_content_negotiation_for_crossref():
    calls = []

    def get(url, accept, timeout):
        calls.append(url)
        if "datacite.org" in url:
            raise _http_error(url, 404)
        assert accept == mi.DATACITE_JSON
        return {"doi": "10.1130/GES01234.1", "titles": [{"title": "An article"}]}

    assert mi.fetch_doi("10.1130/GES01234.1", get_json=get)["titles"][0]["title"] == "An article"
    assert calls[1] == "https://doi.org/10.1130/GES01234.1"


def test_fetch_doi_not_found():
    def get(url, accept, timeout):
        raise _http_error(url, 404)

    with pytest.raises(mi.NotFound):
        mi.fetch_doi("10.9999/none", get_json=get)


def test_fetch_doi_server_error_is_not_not_found():
    def get(url, accept, timeout):
        raise _http_error(url, 503)

    with pytest.raises(urllib.error.HTTPError):
        mi.fetch_doi("10.9999/none", get_json=get)


# ---------------------------------------------------------------- DataCite

def test_datacite_core_fields():
    d = mi.from_datacite(datacite(), **KW)
    m = d["metadata"]
    assert d["pids"] == {"doi": {"identifier": "10.5066/p9example", "provider": "external"}}
    assert d["files"] == {"enabled": False}
    assert m["title"] == "Apatite fission-track data, Socorro region"
    assert m["additional_titles"] == [{"title": "Thermochronology of the Rio Grande rift", "type": {"id": "subtitle"}}]
    assert m["resource_type"] == {"id": "dataset"}
    assert m["publication_date"] == "2021-03-04"
    assert m["publisher"] == "U.S. Geological Survey"
    assert m["languages"] == [{"id": "eng"}]
    assert m["version"] == "1.1"
    assert m["sizes"] == ["2 MB"] and m["formats"] == ["text/csv"]


def test_datacite_creators_with_orcid_and_affiliation():
    mesa, usgs = mi.from_datacite(datacite(), **KW)["metadata"]["creators"]
    assert mesa == {
        "person_or_org": {"type": "personal", "family_name": "Mesa", "given_name": "Alex R.",
                          "identifiers": [{"scheme": "orcid", "identifier": "0000-0002-1825-0097"}]},
        "affiliations": [{"name": "New Mexico Bureau of Geology and Mineral Resources"}],
    }
    # No nameType, but plainly an organization.
    assert usgs == {"person_or_org": {"type": "organizational", "name": "U.S. Geological Survey"}}


def test_datacite_contributor_roles():
    curator, translator = mi.from_datacite(datacite(), **KW)["metadata"]["contributors"]
    assert curator["role"] == {"id": "datacurator"}
    assert translator["role"] == {"id": "other"}  # no "translator" role in Invenio


def test_datacite_descriptions_dates_subjects():
    m = mi.from_datacite(datacite(), **KW)["metadata"]
    assert m["description"] == "<p>Fission-track ages from 40 samples.</p><p>Collected 2018 to 2019.</p>"
    assert m["additional_descriptions"] == [
        {"description": "<p>Samples were irradiated at Oregon State.</p>", "type": {"id": "methods"}}]
    # Issued is the publication date; Updated is DataCite's own bookkeeping.
    assert m["dates"] == [{"date": "2018-05-01/2019-09-30", "type": {"id": "collected"}}]
    assert [s["subject"] for s in m["subjects"]] == ["thermochronology", "Socorro County (N.M.)"]


def test_datacite_relations_rights_funding():
    m = mi.from_datacite(datacite(), **KW)["metadata"]
    # "Collects" isn't one of Invenio's relation types: dropped rather than failing the draft.
    assert m["related_identifiers"] == [
        {"identifier": "10.58799/OFR-600", "scheme": "doi", "relation_type": {"id": "issupplementto"},
         "resource_type": {"id": "publication-report"}}]
    assert m["rights"] == [{"id": "cc0-1.0"}]
    assert m["funding"] == [{"funder": {"name": "National Science Foundation"},
                             "award": {"title": {"en": "Rift thermal history"}, "number": "EAR-1234567"}}]


def test_datacite_geolocation_to_map_search_region_and_county():
    d = mi.from_datacite(datacite(), **KW)
    cf = d["custom_fields"]
    assert cf["nmbgmr:region_of_interest"] == (
        "POLYGON((-107.2 33.8, -106.6 33.8, -106.6 34.3, -107.2 34.3, -107.2 33.8))")
    assert cf["nmbgmr:region_precision"] == "footprint"
    assert cf["nmbgmr:counties"] == ["Socorro"]
    feature = d["metadata"]["locations"]["features"][0]
    assert feature["place"] == "Socorro, New Mexico"
    assert feature["geometry"]["type"] == "Polygon"


def test_datacite_point_gets_a_small_square():
    a = {"doi": "10.1/x", "titles": [{"title": "T"}], "publicationYear": "2020",
         "creators": [{"name": "A, B"}],
         "geoLocations": [{"geoLocationPoint": {"pointLongitude": "-106.9", "pointLatitude": "34.06"}}]}
    d = mi.from_datacite(a, **KW)
    assert d["custom_fields"]["nmbgmr:region_precision"] == "point"
    assert d["metadata"]["locations"]["features"][0]["geometry"] == {"type": "Point", "coordinates": [-106.9, 34.06]}


def test_bureau_doi_gets_series_and_number():
    a = json.loads((FIX / "ofr437.datacite.json").read_text())
    d = mi.from_datacite(a, **KW)
    assert d["custom_fields"]["nmbgmr:series"] == "Open-file Report"
    assert d["custom_fields"]["nmbgmr:number"] == "437"
    assert d["metadata"]["resource_type"] == {"id": "publication-report"}
    # Another InvenioRDM's community pages aren't relations of the work.
    assert "related_identifiers" not in d["metadata"]


def test_other_publishers_series_is_not_ours():
    assert mi.match_series("Bulletin 33", SERIES, "Utah Geological Survey") is None
    assert mi.match_series("Bulletin ; 164", SERIES, "New Mexico Bureau of Geology and Mineral Resources") == ("Bulletin", "164")


def test_datacite_without_creators_or_issued_date():
    d = mi.from_datacite({"titles": [{"title": "T"}], "publisher": {"name": "NMBGMR"}, "publicationYear": 1999})
    assert d["metadata"]["creators"] == [{"person_or_org": {"type": "organizational", "name": "NMBGMR"}}]
    assert d["metadata"]["publication_date"] == "1999"
    assert d["pids"] == {}


def test_crossref_style_affiliations_as_strings():
    a = {"doi": "10.1130/x", "titles": [{"title": "T"}], "publicationYear": 2015,
         "types": {"resourceTypeGeneral": "JournalArticle"},
         "creators": [{"name": "Smith, Jo", "affiliation": ["NMT", "NMT"]}],
         "container": {"type": "Journal", "title": "Geosphere", "volume": "11", "issue": "2",
                       "firstPage": "300", "lastPage": "320"}}
    d = mi.from_datacite(a)
    assert d["metadata"]["creators"][0]["affiliations"] == [{"name": "NMT"}]
    assert d["metadata"]["resource_type"] == {"id": "publication-article"}
    assert d["custom_fields"]["journal:journal"] == {"title": "Geosphere", "volume": "11", "issue": "2",
                                                     "pages": "300-320"}


@pytest.mark.parametrize("general,specific,expected", [
    ("Text", "Report", "publication-report"), ("Text", "Geologic map", "image-map"),
    ("Image", "Map", "image-map"), ("Text", "", "publication"), ("BookChapter", "", "publication-section"),
    ("Nonsense", "", "other"), (None, None, "other")])
def test_resource_types(general, specific, expected):
    assert mi.resource_type(general, specific) == expected


@pytest.mark.parametrize("args,expected", [
    (("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"), {"id": "cc-by-4.0"}),
    (("x", "https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode"), {"id": "cc-by-nc-sa-4.0"}),
    (("Public domain", None), {"title": {"en": "Public domain"}}),
    (("In copyright", "https://rightsstatements.org/vocab/InC/1.0/"),
     {"title": {"en": "In copyright"}, "link": "https://rightsstatements.org/vocab/InC/1.0/"})])
def test_rights(args, expected):
    assert mi.rights(*args) == expected


def test_language_codes():
    assert mi.language("en") == {"id": "eng"}
    assert mi.language("fre") == {"id": "fra"}
    assert mi.language("und") is None and mi.language("") is None


# ---------------------------------------------------------------- MARCXML

def test_marc_book():
    book = marc_records()[0]
    m, cf = book["metadata"], book["custom_fields"]
    assert book["pids"]["doi"]["identifier"] == "10.58799/B-164"
    assert m["title"] == "Geology of the Socorro area: a field guide"
    assert m["additional_titles"] == [{"title": "Socorro field guide", "type": {"id": "alternative-title"}}]
    assert m["resource_type"] == {"id": "publication-book"}
    assert m["publication_date"] == "2019"
    assert m["publisher"] == "New Mexico Bureau of Geology and Mineral Resources"
    assert m["version"] == "Second edition"
    assert m["languages"] == [{"id": "eng"}]
    assert m["description"] == "<p>A guide to the geology around Socorro.</p>"
    assert {"identifier": "9781883905456", "scheme": "isbn"} in m["identifiers"]
    assert {"identifier": "https://geoinfo.nmt.edu/publications/bulletins/164/", "scheme": "url"} in m["identifiers"]
    assert [s["subject"] for s in m["subjects"]] == ["Geology -- New Mexico -- Socorro County",
                                                     "Socorro County (N.M.) -- Guidebooks"]
    assert cf["nmbgmr:series"] == "Bulletin" and cf["nmbgmr:number"] == "164"
    assert cf["nmbgmr:counties"] == ["Socorro"]
    assert cf["nmbgmr:region_of_interest"] == "POLYGON((-107.5 34.0, -107.0 34.0, -107.0 34.5, -107.5 34.5, -107.5 34.0))"


def test_marc_editors_become_creators_when_there_is_no_author():
    m = marc_records()[0]["metadata"]
    smith, lee = m["creators"]
    assert smith["role"] == {"id": "editor"} and lee["role"] == {"id": "editor"}
    assert smith["person_or_org"]["identifiers"] == [{"scheme": "orcid", "identifier": "0000-0001-2345-6789"}]
    assert lee["person_or_org"] == {"type": "personal", "family_name": "Lee", "given_name": "Ann"}
    assert m["contributors"] == [{"person_or_org": {"type": "organizational", "name": "New Mexico Geological Society"},
                                  "role": {"id": "other"}}]


def test_marc_notes_contents_series():
    types = [d["type"]["id"] for d in marc_records()[0]["metadata"]["additional_descriptions"]]
    assert types == ["table-of-contents", "series-information", "other"]


def test_marc_journal_article():
    art = marc_records()[1]
    assert art["metadata"]["resource_type"] == {"id": "publication-article"}
    assert art["metadata"]["title"] == "Rift basins revisited"
    assert art["metadata"]["creators"][0]["person_or_org"]["family_name"] == "Example"
    assert art["metadata"]["languages"] == [{"id": "spa"}]
    assert art["custom_fields"]["journal:journal"] == {"title": "New Mexico Geology", "volume": "37",
                                                       "issue": "2", "pages": "25-40"}
    assert art["pids"] == {}


def test_marc_invenio_export_round_trip():
    """This site's own MARCXML export: main entry first, type from 980, no file links."""
    (d,) = mi.from_marcxml((FIX / "ofr437.marc.xml").read_bytes(), **KW)
    m = d["metadata"]
    assert [c["person_or_org"]["family_name"] for c in m["creators"]] == ["Haneberg", "Bauer", "Chavez"]
    assert m["resource_type"] == {"id": "publication-report"}
    assert m["description"].startswith("<p>Open-file Report 437 of the New Mexico Bureau")
    assert "identifiers" not in m  # 856 there is the PDF on the exporting site
    assert m["rights"] == [{"title": {"en": "In Copyright - Educational Use Permitted"},
                            "link": "https://rightsstatements.org/vocab/InC-EDU/1.0/"}]
    assert d["custom_fields"]["nmbgmr:series"] == "Open-file Report"


def test_marc_without_namespace_and_inside_oai_pmh():
    xml = b"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords><record><metadata>
      <marc:record xmlns:marc="http://www.loc.gov/MARC21/slim"><marc:leader>00000nam a2200000 a 4500</marc:leader>
      <marc:datafield tag="245" ind1="0" ind2="0"><marc:subfield code="a">One.</marc:subfield></marc:datafield>
      </marc:record></metadata></record></ListRecords></OAI-PMH>"""
    (one,) = mi.from_marcxml(xml)
    assert one["metadata"]["title"] == "One"
    plain = b"<record><leader>00000nam a2200000 a 4500</leader><datafield tag='245' ind1='0' ind2='0'>" \
            b"<subfield code='a'>Two /</subfield></datafield></record>"
    assert mi.from_marcxml(plain)[0]["metadata"]["title"] == "Two"


def test_marc_rejects_entities_and_bad_xml():
    with pytest.raises(ValueError):
        mi.parse_marcxml(b'<!DOCTYPE x [<!ENTITY a "b">]><record/>')
    with pytest.raises(SyntaxError):
        mi.parse_marcxml(b"<record><unclosed></record>")


@pytest.mark.parametrize("leader,extra,expected", [
    ("00000cem a2200000 a 4500", "", "image-map"),
    ("00000nam a2200000 a 4500", '<datafield tag="502" ind1=" " ind2=" "><subfield code="a">Thesis (M.S.)</subfield></datafield>',
     "publication-dissertation"),
    ("00000nas a2200000 a 4500", "", "publication-journal"),
    ("00000nam a2200000 a 4500", '<datafield tag="088" ind1=" " ind2=" "><subfield code="a">OFR-1</subfield></datafield>',
     "publication-report"),
    ("00000nkm a2200000 a 4500", "", "image")])
def test_marc_types(leader, extra, expected):
    xml = f'<record xmlns="{mi.MARC_NS}"><leader>{leader}</leader>{extra}</record>'
    assert mi.from_marcxml(xml)[0]["metadata"]["resource_type"] == {"id": expected}


def test_problems_lists_what_the_source_lacked():
    assert mi.problems({"metadata": {"title": "x"}}) == ["publication date"]
