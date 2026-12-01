"""Tests for scripts/seed_bibliography.py's mapping of citations to records (no network).

    python3 -m pytest scripts/tests
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seed_bibliography as sb  # noqa: E402
from nmbgmr_site import bibliography as bib  # noqa: E402 - seed_bibliography put it on the path


def entry(**kw):
    base = {"authors": "Kelley, Shari A.; Duncan, Ian J.", "creators": [["Kelley", "Shari A."], ["Duncan", "Ian J."]],
            "year": "1984", "title": "Tectonic history of the northern Rio Grande rift, Taos County, New Mexico",
            "url": "", "container": "", "editors": "", "source": "", "volume": "", "issue": "", "pages": "",
            "isbn": "", "issn": "", "doi": "", "abstract_url": "", "purchase_url": "", "in_gic": True,
            "citation": "Kelley, Shari A.; Duncan, Ian J., 1984, Tectonic history ..."}
    e = {**base, **kw}
    e["key"] = bib.entry_key(e)
    return e


def test_section_with_editors_and_doi():
    e = entry(container="Rio Grande rift--Northern New Mexico", editors="Baldridge, W. S.; Zidek, J.",
              source="New Mexico Geological Society, Guidebook, 35th Field Conference", pages="67-73",
              doi="10.56577/FFC-35.67", url="https://nmgs.nmt.edu/publications/guidebooks/details.cfml?ID=27966")
    r = sb.to_invenio(e, today=date(2026, 12, 1))
    md, cf = r["metadata"], r["custom_fields"]
    assert md["resource_type"] == {"id": "publication-section"}
    assert md["publication_date"] == "1984"
    assert md["creators"][0]["person_or_org"] == {"type": "personal", "family_name": "Kelley", "given_name": "Shari A."}
    assert [c["role"]["id"] for c in md["contributors"]] == ["editor", "editor"]
    assert {"identifier": "10.56577/FFC-35.67", "scheme": "doi"} in md["identifiers"]
    assert "pids" not in r  # a citation, not the DOI's landing page
    assert r["files"] == {"enabled": False}
    assert cf["nmbgmr:bibliography"]["key"] == e["key"]
    assert cf["nmbgmr:bibliography"]["in_gic"] is True
    assert cf["nmbgmr:bibliography"]["harvested"] == "2026-12-01"
    assert cf["nmbgmr:counties"] == ["Taos"]


def test_journal_article_gets_journal_field():
    e = entry(title="History of uplift", source="American Geophysical Union (EOS), Transactions",
              volume="63", issue="45", pages="1117")
    r = sb.to_invenio(e)
    assert r["metadata"]["resource_type"]["id"] == "publication-article"
    assert r["custom_fields"]["journal:journal"] == {
        "title": "American Geophysical Union (EOS), Transactions", "volume": "63", "issue": "45", "pages": "1117"}
    assert "nmbgmr:counties" not in r["custom_fields"]


def test_resource_types():
    assert sb.resource_type(entry(title="Rift ages (abs.)", container="GSA, Abstracts with Programs")) \
        == "publication-conferencepaper"
    assert sb.resource_type(entry(container="M.S. thesis, University of New Mexico")) == "publication-dissertation"
    assert sb.resource_type(entry(title="Geologic map of the Socorro quadrangle", source="USGS")) == "image-map"
    assert sb.resource_type(entry(source="U.S. Geological Survey, Open-file Report")) == "publication-report"
    assert sb.resource_type(entry()) == "publication"
    assert sb.resource_type(entry(source="Water Resources Research", issue="7")) == "publication-article"
    assert sb.resource_type(entry(source="Geosphere", volume="11")) == "publication-article"
    assert sb.resource_type(entry(source="U.S. Geological Survey, Data Series", issue="963")) == "publication-report"
    assert sb.resource_type(entry(source="Society of Exploration Geophysicists, Expanded Abstracts", pages="1-5")) \
        == "publication-conferencepaper"


def test_no_authors_no_year():
    r = sb.to_invenio(entry(creators=[], authors=""))
    assert r["metadata"]["creators"] == [{"person_or_org": {"type": "organizational", "name": "Unknown author"}}]
    assert sb.to_invenio(entry(year="")) is None


def test_bad_isbn_left_out():
    assert "identifiers" not in sb.to_invenio(entry(isbn="1-883905-21-5"))["metadata"]
    ids = sb.to_invenio(entry(isbn="1-883905-21-4"))["metadata"]["identifiers"]
    assert ids == [{"identifier": "1-883905-21-4", "scheme": "isbn"}]


def test_capped_year_keeps_the_first_500_and_adds_each_publisher(monkeypatch):
    """Over the cap: the unfiltered search's rows (with citations no publisher search returns)
    plus every publisher's."""
    calls = []

    def fake_search(log, **query):
        calls.append(query.get("publisher", "ANY"))
        if "publisher" not in query:
            return 500, [entry(title="No publisher")]
        return 10, [entry(title=f"From {query['publisher']}")]

    monkeypatch.setattr(sb, "_search_all", fake_search)
    rows, note = sb.harvest_year(2010, log=lambda *_: None)
    assert calls == ["ANY", "NMBGMR", "USGS", "NMGS", "Other"]
    assert [e["title"] for e in rows] == ["No publisher", "From NMBGMR", "From USGS", "From NMGS", "From Other"]
    assert "2010: over 500" in note and "read 5" in note


def test_small_year_is_one_search(monkeypatch):
    monkeypatch.setattr(sb, "_search_all", lambda log, **q: (21, [entry()]))
    rows, note = sb.harvest_year(1900, log=lambda *_: None)
    assert len(rows) == 1 and note is None
