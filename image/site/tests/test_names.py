"""The names vocabulary learning authors from published records (nmbgmr_site/names.py).
celery is stubbed: the image provides it.

    PYTHONPATH=image/site uv run --with pytest pytest image/site/tests/test_names.py
"""

import sys
import types

if "celery" not in sys.modules:
    celery = types.ModuleType("celery")
    celery.shared_task = lambda *a, **k: (lambda f: f)
    sys.modules["celery"] = celery

from nmbgmr_site.names import merged_entry, name_id, people_on  # noqa: E402

NMBGMR = "New Mexico Bureau of Geology and Mineral Resources"
ORCID = "0000-0002-1825-0097"


def creator(family, given, orcid=None, affs=()):
    p = {"type": "personal", "family_name": family, "given_name": given}
    if orcid:
        p["identifiers"] = [{"scheme": "orcid", "identifier": orcid}]
    return {"person_or_org": p, "affiliations": [{"name": a} for a in affs]}


def test_people_on_record():
    md = {"creators": [creator("Doe", "Ann B.", ORCID, [NMBGMR]),
                       {"person_or_org": {"type": "organizational", "name": "NMBGMR"}},
                       creator("Anonymous", "")],
          "contributors": [creator("Doe", "Ann B.")]}
    (key, person), = people_on(md)
    assert key == name_id("Doe", "Ann B.") == "nmbgmr-doe-ann-b"
    assert person["identifiers"] == {"orcid": ORCID}
    assert person["affiliations"] == [{"name": NMBGMR}]


def test_new_entry_carries_orcid_and_affiliation():
    (key, person), = people_on({"creators": [creator("Doe", "Ann B.", ORCID, [NMBGMR])]})
    data = merged_entry(key, person)
    assert data["id"] == key and data["given_name"] == "Ann B."
    assert data["identifiers"] == [{"scheme": "orcid", "identifier": ORCID}]
    assert data["affiliations"] == [{"name": NMBGMR}]


def test_existing_entry_learns_orcid_and_keeps_it():
    existing = {"id": "nmbgmr-doe-ann-b", "family_name": "Doe", "given_name": "Ann B.",
                "props": {"records": "3"}}
    (key, person), = people_on({"creators": [creator("Doe", "Ann B.", ORCID, [NMBGMR])]})
    data = merged_entry(key, person, existing)
    assert data["identifiers"] == [{"scheme": "orcid", "identifier": ORCID}]
    assert data["props"] == {"records": "3"}
    # A later record without the ORCID or affiliation changes nothing.
    learned = {**existing, **data}
    (key, bare), = people_on({"creators": [creator("Doe", "Ann B.")]})
    assert merged_entry(key, bare, learned) is None


def test_affiliation_moves_with_the_latest_record():
    existing = {"family_name": "Doe", "given_name": "Ann B.", "affiliations": [{"name": "USGS"}]}
    (key, person), = people_on({"creators": [creator("Doe", "Ann B.", affs=[NMBGMR])]})
    assert merged_entry(key, person, existing)["affiliations"] == [{"name": NMBGMR}]
    assert merged_entry(key, person, {**existing, "affiliations": [{"name": NMBGMR}]}) is None
