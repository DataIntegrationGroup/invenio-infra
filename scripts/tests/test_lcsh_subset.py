"""scripts/lcsh_subset.py: parsing id.loc.gov suggest2 responses and writing the YAML."""

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lcsh_subset  # noqa: E402

RESPONSE = {"q": "Geology--New Mexico", "count": 3, "hits": [
    {"aLabel": "Geology--New Mexico", "uri": "http://id.loc.gov/authorities/subjects/sh85054164"},
    {"aLabel": "Geology", "uri": "https://id.loc.gov/authorities/subjects/sh85054138"},
    {"aLabel": "Rocks (Juvenile)", "uri": "http://id.loc.gov/authorities/childrensSubjects/sj96005412"},
    {"aLabel": "", "uri": "http://id.loc.gov/authorities/subjects/sh0"},
]}


def test_entries_keep_only_lcsh_headings():
    got = lcsh_subset.entries_from(RESPONSE)
    assert [e["id"] for e in got] == ["sh85054164", "sh85054138"]
    assert got[1]["props"]["uri"] == "http://id.loc.gov/authorities/subjects/sh85054138"
    assert all(e["scheme"] == "LCSH" for e in got)


def test_yaml():
    text = lcsh_subset.to_yaml(lcsh_subset.entries_from(RESPONSE)[:1])
    assert text.endswith('- id: sh85054164\n  scheme: LCSH\n  subject: "Geology--New Mexico"\n'
                         '  props:\n    uri: http://id.loc.gov/authorities/subjects/sh85054164\n')
    assert lcsh_subset.to_yaml([]).endswith("\n[]\n")
