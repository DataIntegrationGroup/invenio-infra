"""Container and item links (nmbgmr_site/relations.py): the queries, from either end. Needs
no Invenio (record_links imports it only when called).

    PYTHONPATH=image/site uv run --with pytest pytest image/site/tests/test_relations.py
"""

from nmbgmr_site.relations import find_query, is_linked, issue_query, link_queries, own_identifiers, quote

LANDING = "https://repo.example/records/abcde-12345"
VOLUME = {
    "id": "abcde-12345",
    "pids": {"doi": {"identifier": "10.58799/NMMS-2010"}},
    "metadata": {"identifiers": [{"scheme": "url", "identifier": "https://geoinfo.nmt.edu/x/2010/"}]},
}
ABSTRACT = {
    "id": "zzzzz-00001",
    "metadata": {"related_identifiers": [
        {"identifier": "https://doi.org/10.58799/NMMS-2010", "scheme": "doi", "relation_type": {"id": "ispartof"}},
        {"identifier": "https://example.org/other", "scheme": "url", "relation_type": {"id": "references"}},
    ]},
}


def test_container_finds_its_items_from_their_is_part_of():
    q = link_queries(VOLUME, LANDING)["contents"]
    assert 'metadata.related_identifiers.identifier:(' in q
    for ident in ("10.58799/NMMS-2010", "https://doi.org/10.58799/NMMS-2010",
                  "https://geoinfo.nmt.edu/x/2010/", LANDING):
        assert quote(ident) in q
    assert "metadata.related_identifiers.relation_type.id:(ispartof)" in q
    assert q.endswith('AND NOT id:"abcde-12345"')


def test_item_finds_its_container_by_doi():
    q = link_queries(ABSTRACT)["part_of"]
    assert 'pids.doi.identifier:"10.58799/NMMS-2010"' in q
    assert "example.org/other" not in q


def test_container_with_has_part_points_back():
    vol = {**VOLUME, "metadata": {**VOLUME["metadata"], "related_identifiers": [
        {"identifier": "https://repo.example/records/zzzzz-00001", "relation_type": {"id": "haspart"}}]}}
    assert 'id:"zzzzz-00001"' in link_queries(vol, LANDING)["contents"]
    # ...and the item finds the container that lists it, though it has no link itself.
    q = link_queries({"id": "zzzzz-00001", "metadata": {}}, "https://repo.example/records/zzzzz-00001")["part_of"]
    assert "relation_type.id:(haspart)" in q


def test_no_links_no_queries():
    assert link_queries({"id": "x", "metadata": {}}) == {"part_of": "", "contents": "", "issue": ""}
    assert find_query([]) == ""


def test_issue_siblings():
    rec = {"custom_fields": {"journal:journal": {"title": "New Mexico Geology", "volume": "44", "issue": "1"}}}
    q = issue_query(rec)
    assert 'custom_fields.journal\\:journal.title.keyword:"New Mexico Geology"' in q
    assert 'issue:"1"' in q and 'volume:"44"' in q
    assert issue_query({"custom_fields": {"journal:journal": {"title": "X"}}}) == ""


def test_quotes_are_escaped():
    assert quote('a "b"') == '"a \\"b\\""'
    assert own_identifiers({"pids": {"doi": {"identifier": "10.1/x"}}})[:2] == ["10.1/x", "https://doi.org/10.1/x"]


def test_bare_record_id_links_both_ways():
    item = {"id": "zzzzz-00002", "metadata": {"related_identifiers": [
        {"identifier": "abcde-12345", "scheme": "other", "relation_type": {"id": "ispartof"}}]}}
    assert 'id:"abcde-12345"' in link_queries(item)["part_of"]
    # The container's own query covers items that name it by bare id.
    assert quote("abcde-12345") in link_queries(VOLUME, LANDING)["contents"]
    assert "id:" not in find_query(["not-a-record-id"])


def test_prefix_urls_are_not_links():
    m50 = "https://geoinfo.nmt.edu/publications/monographs/memoirs/50/"
    a = {"id": "aaaaa-0000a", "pids": {"doi": {"identifier": "10.58799/M-50A"}},
         "metadata": {"identifiers": [{"identifier": m50 + "A/"}],
                      "related_identifiers": [{"identifier": m50, "relation_type": {"id": "ispartof"}}]}}
    b = {"id": "bbbbb-0000b", "metadata": {"identifiers": [{"identifier": m50 + "B/"}],
                                           "related_identifiers": [{"identifier": m50, "relation_type": {"id": "ispartof"}}]}}
    memoir = {"id": "mmmmm-00050", "metadata": {"identifiers": [{"identifier": m50}]}}
    assert is_linked("part_of", a, memoir)
    assert not is_linked("part_of", a, b)  # a sibling, found by the phrase match
    assert is_linked("contents", memoir, a)
    assert not is_linked("contents", b, a)
    bib = {**memoir, "custom_fields": {"nmbgmr:bibliography": {"key": "k"}}}
    assert not is_linked("part_of", a, bib)


def test_links_by_doi_and_bare_id():
    item = {"id": "zzzzz-00003", "metadata": {"related_identifiers": [
        {"identifier": "https://doi.org/10.58799/NMMS-2010", "relation_type": {"id": "ispartof"}}]}}
    assert is_linked("part_of", item, VOLUME)
    assert is_linked("contents", VOLUME, item, LANDING)
    bare = {"id": "zzzzz-00004", "metadata": {"related_identifiers": [
        {"identifier": "abcde-12345", "relation_type": {"id": "ispartof"}}]}}
    assert is_linked("contents", VOLUME, bare, LANDING)
