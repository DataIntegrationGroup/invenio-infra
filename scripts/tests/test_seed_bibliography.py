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
    # from the live records left generic
    assert sb.resource_type(entry(source="Geosphere")) == "publication-article"
    assert sb.resource_type(entry(source="New Mexico Earth Matters", volume="21", issue="1")) == "publication-article"
    assert sb.resource_type(entry(source="New Mexico Geological Society, Guidebook, 62nd Field Conference",
                                  pages="1-418")) == "publication-book"
    assert sb.resource_type(entry(source="Kues, Barry S.; Kelley, Shari A., ed(s)")) == "publication-book"
    assert sb.resource_type(entry(volume="TR-376", pages="52")) == "publication-report"
    assert sb.resource_type(entry(source="New Mexico State Highway Department, Materials Laboratory Bulletin")) \
        == "publication-report"
    assert sb.resource_type(entry(title="Digital data for three-dimensional geologic framework model")) == "dataset"
    assert sb.resource_type(entry(title="Data for: Horne et al. (2021)",
                                  source="Texas Data Repository, Bureau of Economic Geology")) == "dataset"
    assert sb.resource_type(entry(source="Dallas, TX", pages="1-251")) == "publication"  # only a place: can't tell
    assert sb.resource_type(entry(source="Las Cruces, New Mexico")) == "publication"
    assert sb.resource_type(entry(source="Geological Society America, Bulletin", volume="129")) == "publication-article"
    assert sb.resource_type(entry(source="New Mexico Geological Society, Guidebook, 62nd Field Conference",
                                  pages="285-297")) == "publication-section"
    assert sb.resource_type(entry(source="Geological Society, Special Publication", pages="447-500")) \
        == "publication-section"
    assert sb.resource_type(entry(source="American Geophysical Union (EOS), Transactions", volume="63")) \
        == "publication-article"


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


class FakeInvenio:
    """Answers the importer's searches from a list of records."""

    def __init__(self, records):
        self.records = records

    def _call_retry(self, method, path, **kw):
        import urllib.parse as up
        q = up.unquote(up.urlparse(path).query.split("q=", 1)[1].split("&size")[0])
        if "bibliography.key:" in q:
            key = q.split(':"', 1)[1].rstrip('"')
            hits = [r for r in self.records if r["custom_fields"]["nmbgmr:bibliography"]["key"] == key]
        else:
            hits = list(self.records)  # a phrase search: the caller checks the exact text
        return 200, {"hits": {"hits": hits}}


def test_find_citation_by_key_then_by_exact_citation():
    e = entry()
    rec = {"id": "aaaaa-11111", "custom_fields": {"nmbgmr:bibliography": {"key": "0" * 16, "citation": e["citation"]}}}
    other = {"id": "bbbbb-22222", "custom_fields": {"nmbgmr:bibliography": {"key": "1" * 16, "citation": "other"}}}
    inv = FakeInvenio([other, rec])
    assert sb.find_citation(inv, e)["id"] == "aaaaa-11111"  # key changed (parser fix): found by its text
    assert sb.find_citation(inv, {**e, "citation": "not imported"}) is None
    rec["custom_fields"]["nmbgmr:bibliography"]["key"] = e["key"]
    assert sb.find_citation(inv, e)["id"] == "aaaaa-11111"
    assert sb._is_citation_only(rec) and not sb._is_citation_only({"custom_fields": {}})


def test_other_printings_listed_on_the_record():
    e = entry(doi="10.56577/SM-2012.166")
    other = entry(citation="Kelley, 2012, ..., New Mexico Geology, v. 34 <2>", doi="",
                  url="https://geoinfo.nmt.edu/x")
    md = sb.to_invenio(e, others=[other])["metadata"]
    note = md["additional_descriptions"][0]
    assert note["type"] == {"id": "other"} and sb.ALSO_PRINTED in note["description"]
    assert "v. 34 &lt;2&gt;" in note["description"]  # escaped
    assert {"identifier": "https://geoinfo.nmt.edu/x", "scheme": "url"} in md["identifiers"]
    assert "additional_descriptions" not in sb.to_invenio(e)["metadata"]


def _rec(rid, created, title="Nogal Canyon caldera", family="Kelley", year="2012", ids=(),
         rtype="publication-conferencepaper"):
    return {"id": rid, "created": created,
            "metadata": {"title": title, "publication_date": year, "identifiers": list(ids),
                         "resource_type": {"id": rtype},
                         "creators": [{"person_or_org": {"family_name": family, "name": f"{family}, S."}}]},
            "custom_fields": {"nmbgmr:bibliography": {"key": rid, "citation": rid}}}


def test_plan_dedupe():
    a = _rec("aaaaa-00001", "2026-12-01")
    b_ = _rec("bbbbb-00002", "2026-12-02", ids=[{"identifier": "10.56577/x", "scheme": "doi"}])
    c = _rec("ccccc-00003", "2026-12-03", title="Blasting machines")
    solo = _rec("ddddd-00004", "2026-12-03", title="Only once")
    catalog = {"id": "cmny5-zx652", "metadata": {"resource_type": {"id": "publication-conferencepaper"}}}
    plan = sb.plan_dedupe([a, b_, c, solo], {sb._record_work_key(c): catalog})
    by_keep = {k["id"]: ([x["id"] for x in xs], why) for k, xs, why in plan}
    assert by_keep == {"bbbbb-00002": (["aaaaa-00001"], "printing"),  # the one with a DOI is kept
                       "cmny5-zx652": (["ccccc-00003"], "catalog")}


def test_same_title_different_kind_is_two_works():
    """Live: a 2023 spring-meeting talk and the Earth Matters issue, both "Critical Minerals
    in New Mexico" by McLemore."""
    talk = _rec("aaaaa-00001", "2026-12-01", title="Critical Minerals in New Mexico", family="McLemore", year="2023")
    article = _rec("bbbbb-00002", "2026-12-02", title="Critical Minerals in New Mexico", family="McLemore",
                   year="2023", rtype="publication-article")
    issue = {"id": "rcwd6-1m885", "metadata": {"resource_type": {"id": "publication-article"}}}
    generic = _rec("ccccc-00003", "2026-12-03", title="Critical Minerals in New Mexico", family="McLemore",
                   year="2023", rtype="publication")
    plan = sb.plan_dedupe([talk, article, generic], {sb._record_work_key(talk): issue})
    assert [(k["id"], [x["id"] for x in xs]) for k, xs, _ in plan] == [("rcwd6-1m885", ["bbbbb-00002", "ccccc-00003"])]


def test_compatible_kinds():
    assert sb.compatible("publication-section", "publication-conferencepaper")  # proceedings paper
    assert sb.compatible("publication", "publication-dissertation")
    assert not sb.compatible("publication-dissertation", "publication-conferencepaper")
    assert not sb.compatible("publication-article", "publication-conferencepaper")


def test_listed_printing_found_by_exact_citation():
    """Live: after a title fix, "..., Little Hatchet Mountains, southwestern New Mexico, USA"
    and its other printing ended "...New Mexico"; the kept record still lists it."""
    keep = _rec("az8dk-hkw36", "2026-12-01", title="Timing, New Mexico, USA", rtype="publication-article")
    keep["metadata"]["additional_descriptions"] = [sb.also_printed(["Clinkscales, 2015, Timing &amp; more"])]
    copy = _rec("d4cjd-ran35", "2026-12-02", title="Timing, New Mexico", rtype="publication-article")
    copy["custom_fields"]["nmbgmr:bibliography"]["citation"] = "Clinkscales, 2015, Timing &amp; more"
    other = _rec("zzzzz-99999", "2026-12-02", title="Unrelated")
    assert sb.plan_dedupe([keep, copy, other], {}) == []  # titles differ: work_key misses it
    plan = sb.plan_listed([keep, copy, other])
    assert [(k["id"], [x["id"] for x in xs], r) for k, xs, r in plan] == [("az8dk-hkw36", ["d4cjd-ran35"], "listed")]
    assert sb.plan_listed([keep, copy], planned={"d4cjd-ran35"}) == []


def test_same_citation_twice_is_a_duplicate_whatever_the_types():
    """Live: a chapter created twice (same key and citation), one copy later retyped a book."""
    a = _rec("c2f5c-63s94", "2026-12-01T23:55:01", rtype="publication-article")
    b = _rec("qg0n5-68a14", "2026-12-01T23:55:09", rtype="publication-book")
    for r in (a, b):
        r["custom_fields"]["nmbgmr:bibliography"]["citation"] = "Goff, Fraser; Goff, Cathy, 2017, ..."
    b["metadata"]["additional_descriptions"] = [sb.also_printed(["the NMGS printing"])]
    plan = sb.plan_listed([a, b])
    assert [(k["id"], [x["id"] for x in xs]) for k, xs, _ in plan] == [("qg0n5-68a14", ["c2f5c-63s94"])]
