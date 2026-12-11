"""The Bureau citation style (nmbgmr_site/citation.py). Needs no Invenio.

    PYTHONPATH=image/site uv run --with pytest pytest image/site/tests/test_citation.py
"""

from nmbgmr_site.citation import bureau_citation, initials, join_names, permanent_url


def person(family, given):
    return {"person_or_org": {"type": "personal", "family_name": family, "given_name": given}}


OFR_615 = {
    "pids": {"doi": {"identifier": "10.58799/OFR-615", "provider": "external"}},
    "metadata": {
        "title": "White Paper: A Summary of the Hydrogeology of the San Agustin Plains, New Mexico (Open-file Report 615)",
        "publication_date": "2020",
        "publisher": "New Mexico Bureau of Geology and Mineral Resources",
        "creators": [person("Rinehart", "Alex"), person("Koning", "Daniel J."), person("Timmons", "Stacy")],
    },
    "custom_fields": {"nmbgmr:series": "Open-file Report", "nmbgmr:number": "615"},
}


def test_matches_the_how_to_cite_example():
    text, url = bureau_citation(OFR_615, "https://repo.example/records/abc")
    assert text == ("Rinehart, A., Koning, D. J., and Timmons, S., 2020, White Paper: A Summary of the "
                    "Hydrogeology of the San Agustin Plains, New Mexico: New Mexico Bureau of Geology and "
                    "Mineral Resources, Open-file Report 615.")
    assert url == "https://doi.org/10.58799/OFR-615"


def test_memoir_volume_keeps_series_and_letter():
    rec = {
        "pids": {"doi": {"identifier": "10.58799/M-50A"}},
        "metadata": {"title": "Energy and Mineral Resources of New Mexico: Petroleum Geology (Memoir 50A)",
                     "publication_date": "2017-01-01", "creators": [person("Broadhead", "Ronald F.")]},
        "custom_fields": {"nmbgmr:series": "Memoir", "nmbgmr:number": "50A"},
    }
    text, url = bureau_citation(rec)
    assert text == ("Broadhead, R. F., 2017, Energy and Mineral Resources of New Mexico: Petroleum Geology: "
                    "New Mexico Bureau of Geology and Mineral Resources, Memoir 50A.")
    assert url == "https://doi.org/10.58799/M-50A"


def test_journal_article():
    rec = {
        "metadata": {"title": "Pecos River terraces.", "publication_date": "2022",
                     "creators": [person("Love", "David W.")]},
        "custom_fields": {"nmbgmr:series": "New Mexico Geology", "nmbgmr:number": "v44n1.24",
                          "journal:journal": {"title": "New Mexico Geology", "volume": "44", "issue": "1",
                                              "pages": "24-36"}},
    }
    text, _ = bureau_citation(rec)
    assert text == "Love, D. W., 2022, Pecos River terraces: New Mexico Geology, v. 44, no. 1, p. 24-36."


def test_no_doi_falls_back_to_landing_page():
    rec = {"metadata": {"title": "Field notes", "creators": [
        {"person_or_org": {"type": "organizational", "name": "NMBGMR Geologic Mapping Program"}}]}}
    text, url = bureau_citation(rec, "https://repo.example/records/xyz")
    assert text == "NMBGMR Geologic Mapping Program, Field notes: New Mexico Bureau of Geology and Mineral Resources."
    assert url == "https://repo.example/records/xyz"


def test_doi_from_identifiers_and_full_url():
    assert permanent_url({"metadata": {"identifiers": [{"scheme": "doi", "identifier": "10.1/x"}]}}) == "https://doi.org/10.1/x"
    assert permanent_url({"pids": {"doi": {"identifier": "https://doi.org/10.1/y"}}}) == "https://doi.org/10.1/y"


def test_names():
    assert initials("Virginia T.") == "V. T."
    assert initials("Jean-Pierre") == "J.-P."
    assert join_names(["A, B.", "C, D."]) == "A, B., and C, D."
    assert join_names(["A, B."]) == "A, B."
    assert bureau_citation({"metadata": {}}) == (None, None)


def test_volume_record_does_not_repeat_its_journal():
    vol = {"metadata": {"title": "31st New Mexico Mineral Symposium: Program and Abstracts",
                        "publication_date": "2010", "creators": [{"person_or_org": {
                            "type": "organizational", "name": "New Mexico Bureau of Geology and Mineral Resources"}}]},
           "custom_fields": {"nmbgmr:series": "New Mexico Mineral Symposium", "nmbgmr:number": "2010",
                             "journal:journal": {"title": "New Mexico Mineral Symposium: Program and Abstracts",
                                                 "volume": "31"}}}
    text, _ = bureau_citation(vol)
    assert text.count("Program and Abstracts") == 1
