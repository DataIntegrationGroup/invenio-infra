"""The GeoInfo bibliography parser (nmbgmr_site/bibliography.py), on real result rows
(fixtures/bibliography_page.html, cut from GeoInfo search results, 2026-12)."""

from pathlib import Path

from nmbgmr_site import bibliography as b

PAGE = (Path(__file__).parent / "fixtures" / "bibliography_page.html").read_text()


class _ByTitle(dict):
    def __getitem__(self, start):
        return next(e for title, e in self.items() if title.startswith(start))


def entries():
    """The fixture's citations, looked up by the start of their title."""
    total, found = b.parse_page(PAGE)
    assert total == 267
    return _ByTitle((e["title"], e) for e in found)


def test_every_row_parses():
    total, found = b.parse_page(PAGE)
    assert len(found) == 9
    assert all(e["key"] and len(e["key"]) == 16 for e in found)


def test_section_in_a_bureau_bulletin():
    e = entries()["The anatomy of a long-lived fau"]
    assert e["year"] == "2004"
    assert e["creators"][2] == ("Kelley", "Shari A.")
    assert e["url"] == "https://geoinfo.nmt.edu/publications/monographs/bulletins/160/"
    assert e["container"].startswith("Tectonics, geochronology, and volcanism")
    assert e["editors"] == "Cather, Steven M.; McIntosh, William C.; Kelley, Shari A."
    assert e["source"] == "New Mexico Bureau Geology Mineral Resources, Bulletin"
    assert (e["volume"], e["pages"]) == ("160", "113-138 CD-ROM")
    assert e["isbn"] == "1-883905-21-4"
    assert e["in_gic"] is True
    assert e["purchase_url"].startswith("https://geoinfo.nmt.edu/publications/search/home.cfml?Code=B00160")
    assert b.is_bureau(e)


def test_map_with_doi():
    e = entries()["Geologic map of the Sabinata F"]
    assert e["doi"] == "10.58799/OF-GM-184"
    assert b.link(e) == "https://doi.org/10.58799/OF-GM-184"
    assert e["creators"] == [("Allen", "B."), ("Koning", "D."), ("Frechette", "J."), ("Kelley", "S.")]


def test_journal_article_without_link():
    """No title link and no "in:": the last two fields before the numbers are publisher and series."""
    e = entries()["Characterization of the Precam"]
    assert e["title"] == "Characterization of the Precambrian basement in Mescalero # 1, Guadalupe County, New Mexico"
    assert e["source"] == "American Association Petroleum Geologists, Bulletin"
    assert (e["volume"], e["issue"], e["pages"]) == ("84", "8", "1235")
    assert e["in_gic"] is False
    assert b.link(e) is None
    assert not b.is_bureau(e)
    e = entries()["History of uplift in the Rio G"]
    assert e["source"] == "American Geophysical Union (EOS), Transactions"


def test_comma_separated_authors_and_editors_without_publisher():
    e = entries()["Late Cenozoic evolution of the"]
    assert [c[0] for c in e["creators"]] == ["Aslan", "Karlstrom", "Crossey", "Kelley", "Cole", "Lazear", "Darling"]
    assert e["editors"] == "Morgan, L.A.; Quane, S.L."
    assert e["container"].endswith("GSA Field Guide 18")


def test_nmgs_guidebook_with_abstract_link():
    e = entries()["Tectonic history of the norther"]
    assert e["url"].startswith("https://nmgs.nmt.edu/publications/guidebooks/")
    assert e["doi"] == "10.56577/FFC-35.67"
    assert e["abstract_url"] == "https://geoinfo.nmt.edu/search/bibliography/abstract.cfml?ID=687"
    assert "[View Abstract]" not in e["citation"]


def test_given_name_first_and_no_authors():
    found = entries()
    e = found["Geologic Map of the Bond Draw a"]
    assert e["creators"] == [("Allen", "Bruce D."), ("Attia", "Snir")]
    e = found["42nd Annual New Mexico Mineral"]
    assert e["creators"] == []


def test_stray_separators():
    left = ('<strong>Hobbs, Kevin M.; Kelley, Shari A.; Hampton, Brian;</strong>, 2025, <a href="https://x.org/1">'
            "Road log,</a> <em>in:</em> NMGS Guidebook, Hobbs, Kevin M.; Van Der Werff, Brittney;, <em>ed(s)</em>, "
            "New Mexico Geological Society, Guidebook, v. 75, pp. 53-84.")
    e = b.parse_row(left)
    assert e["authors"].endswith("Hampton, Brian")
    assert (e["container"], e["editors"]) == ("NMGS Guidebook", "Hobbs, Kevin M.; Van Der Werff, Brittney")
    assert (e["source"], e["volume"], e["pages"]) == ("New Mexico Geological Society, Guidebook", "75", "53-84")


def test_editors_and_nothing_after():
    """Live: Broadhead 1989 ends at "ed(s),", no publisher or pages (broke author lookups)."""
    e = b.parse_row("<strong>Broadhead, Ronald F.</strong>, 1989, Petroleum production and frontier exploration "
                    "in New Mexico, <em>in:</em> Energy frontiers in the Rockies, Lorenz, John C.; Lucas, Spencer G., "
                    "<em>ed(s)</em>,")
    assert e["title"] == "Petroleum production and frontier exploration in New Mexico"
    assert (e["container"], e["editors"]) == ("Energy frontiers in the Rockies", "Lorenz, John C.; Lucas, Spencer G.")
    assert (e["source"], e["volume"], e["pages"]) == ("", "", "")


def test_a_bad_row_does_not_sink_the_page(monkeypatch):
    real = b.parse_row
    calls = []

    def flaky(left, right=""):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError("odd row")
        return real(left, right)

    monkeypatch.setattr(b, "parse_row", flaky)
    total, found = b.parse_page(PAGE)
    assert total == 267 and len(found) == 8


def test_title_linked_to_its_doi():
    e = b.parse_row('<strong>Bartolino, James R.</strong>, 1997, <a href="https://doi.org/10.3133/ofr97116">'
                    "U.S. Geological Survey Middle Rio Grande Basin study--Proceedings of the First Annual Workshop,"
                    "</a> U.S. Geological Survey, Open-file Report, v. 97-116, pp. 1-95.")
    assert e["title"].startswith("U.S. Geological Survey Middle Rio Grande Basin study")
    assert e["doi"] == "10.3133/ofr97116"
    assert e["source"] == "U.S. Geological Survey, Open-file Report"


def test_split_authors():
    assert b.split_authors("Domitrovic, Anna") == [("Domitrovic", "Anna")]
    assert b.split_authors("Alex Rinehart, Daniel J Koning, and Stacy Timmons") == [
        ("Rinehart", "Alex"), ("Koning", "Daniel J"), ("Timmons", "Stacy")]
    assert b.split_authors("Baker, D. H., Jr.; Foster, R. W.") == [("Baker", "D. H."), ("Foster", "R. W.")]


def test_author_matches_one_person():
    name = "Kelley, Shari A."
    for person in [("Kelley", "Shari A."), ("Kelley", "S. A."), ("Kelley", "S."), ("Kelley", "Shari"),
                   ("KELLEY", "S.A."), ("Kelley", "Shari.")]:
        assert b.author_matches(person, name), person
    for person in [("Kelley", "Scott"), ("Kelley", "Richard E."), ("Kelley", "S. W."), ("Kelly", "Shari A."),
                   ("Kelley", "")]:
        assert not b.author_matches(person, name), person
    assert b.author_matches(("Muñoz", "J."), "Munoz, Jose")
    assert b.author_matches(("Kelley", "Shari"), "Shari Kelley")


def test_query_name():
    assert b.query_name("Kelley, Shari A.") == "Kelley, S"
    assert b.query_name("Shari Kelley") == "Kelley, S"
    assert b.query_name("Kelley") == "Kelley"


def test_entry_key_ignores_formatting_but_not_venue():
    base = {"creators": [("Kelley", "S.")], "year": "2010", "title": "Rift  uplift,", "source": "GSA, Abstracts"}
    same = {**base, "creators": [("KELLEY", "Shari")], "title": "Rift uplift"}
    elsewhere = {**base, "source": "New Mexico Geology"}
    assert b.entry_key(base) == b.entry_key(same)
    assert b.entry_key(base) != b.entry_key(elsewhere)


def test_search_url():
    url = b.search_url(author="Kelley, S", start=51)
    assert url.startswith(b.SEARCH + "?title=&author=Kelley%2C+S&publisher=ANY")
    assert "StartRow=51" in url and url.count("StartRow") == 1


def test_pick_entries_keeps_one_copy_with_links():
    _, found = b.parse_page(PAGE)
    picked = b.pick_entries(found, "Kelley, Shari A.")
    # Every fixture row names Shari Kelley except the 2022 ones (Allen & Attia, the symposium).
    assert len(picked) == 7
    bare = {**picked[0], "doi": "", "url": "", "abstract_url": ""}
    assert b.pick_entries([bare, picked[0]], "Kelley, Shari A.") == [picked[0]]
    # Initials alone can't tell Shari from Scott: "Kelley, S." is both.
    scott = b.pick_entries(found, "Kelley, Scott")
    assert scott and all(any(p == ("Kelley", "S.") for p in e["creators"]) for e in scott)


def test_not_held_drops_what_the_catalog_shows():
    _, found = b.parse_page(PAGE)
    picked = b.pick_entries(found, "Kelley, Shari A.")
    held = [
        {"dois": ["10.58799/of-gm-184"], "urls": [], "title": "", "key": None},  # DOI, other case
        {"dois": [], "urls": ["https://geoinfo.nmt.edu/publications/maps/geologic/gm/85"], "title": "x", "key": None},
        {"dois": [], "urls": [], "title": "HISTORY OF UPLIFT in the Rio Grande Rift.", "key": None},
        {"dois": [], "urls": [], "title": "", "key": picked[0]["key"]},
    ]
    left = b.not_held(picked, held)
    titles = " | ".join(e["title"] for e in left)
    assert "Sabinata" not in titles and "Laguna Peak" not in titles and "History of uplift" not in titles
    assert picked[0]["title"] not in titles
    assert len(left) == len(picked) - 4


def test_work_line():
    e = entries()["Characterization of the Precam"]
    w = b.work(e)
    assert w["where"] == "American Association Petroleum Geologists, Bulletin"
    assert w["numbers"] == "v. 84, no. 8, p. 1235"
    assert w["link"] is None and w["record_url"] is None
    w = b.work(entries()["Tectonic history of the norther"], record_url="/records/abcde-12345")
    assert w["where"] == "Rio Grande rift--Northern New Mexico"
    assert w["source"].startswith("New Mexico Geological Society, Guidebook")
    nmgs = {"title": "T", "container": "New Mexico Geological Society, Guidebook, 74th Field Conference",
            "source": "New Mexico Geological Society, Guidebook, 74th Field Conference"}
    assert b.work(nmgs)["source"] == ""
    assert w["link"] == "https://doi.org/10.56577/FFC-35.67"
    assert w["record_url"] == "/records/abcde-12345" and w["in_gic"] is True


def test_best_copies_keeps_the_one_with_the_doi():
    _, found = b.parse_page(PAGE)
    e = found[1]
    bare = {**e, "doi": "", "url": "", "abstract_url": ""}
    assert b.best_copies([bare, e, found[0]]) == [e, found[0]]


def test_thesis_without_link():
    e = b.parse_row("<strong>Blackford, Rodney G.</strong>, 2015, The effect of pyrite concentrations on resistivity "
                    "measurements: Implications for hydrocarbon exploration, M.S. thesis, New Mexico State University, "
                    "Las Cruces, NM, pp. 1-120.")
    assert e["title"] == "The effect of pyrite concentrations on resistivity measurements: Implications for hydrocarbon exploration"
    assert e["source"] == "M.S. thesis, New Mexico State University, Las Cruces, NM"
    assert e["pages"] == "1-120"


def test_place_in_a_title_is_not_a_publisher():
    """Live: "..., New Mexico, Water Resources Research" lost ", New Mexico" to the publisher."""
    e = b.parse_row("<strong>Kelley, Shari A.</strong>, 1999, Tectonic controls on the hydrogeology of the Rio Grande "
                    "rift, New Mexico, Water Resources Research, v. 35, no. 9, pp. 2641-2659.")
    assert e["title"] == "Tectonic controls on the hydrogeology of the Rio Grande rift, New Mexico"
    assert e["source"] == "Water Resources Research"
    e = b.parse_row("<strong>Kelley, S.</strong>, 2011, Provenance evidence, northern New Mexico, Geosphere, v. 7, pp. 1175-1193.")
    assert (e["title"], e["source"]) == ("Provenance evidence, northern New Mexico", "Geosphere")


def _printing(citation, venue, doi="", url=""):
    e = {"creators": [("Kelley", "Shari A.")], "authors": "Kelley, Shari A.", "year": "2012",
         "title": "Nogal Canyon caldera, southern San Mateo Mountains", "container": venue, "source": "",
         "volume": "", "pages": "", "doi": doi, "url": url, "abstract_url": "", "citation": citation}
    e["key"] = b.entry_key(e)
    return e


def test_printings_of_one_work_group_together():
    nmg = _printing("in NMG", "New Mexico Geological Society, 2012 Annual Spring Meeting, New Mexico Geology")
    sm = _printing("in proceedings", "2012 New Mexico Geological Society Annual Spring Meeting",
                   doi="10.56577/SM-2012.166")
    other = {**_printing("x", "y"), "title": "Another abstract"}
    other["key"] = b.entry_key(other)
    assert nmg["key"] != sm["key"] and b.work_key(nmg) == b.work_key(sm)
    groups = b.group_printings([nmg, other, sm])
    assert groups == [[sm, nmg], [other]]  # the printing with the DOI stands for the work
    bureau = _printing("bureau", "Mineral Symposium", doi="10.58799/NMMS-2012.461")
    assert b.group_printings([sm, bureau])[0][0] is bureau  # a Bureau printing wins: the catalog has it
    assert b.pick_entries([nmg, sm], "Kelley, Shari A.") == [sm]
    # catalog titles carry the series: "Title (Bulletin 160)"
    assert b.work_key_of("Kelley", "2012-05-01", sm["title"] + " (Bulletin 160)") == b.work_key(sm)
