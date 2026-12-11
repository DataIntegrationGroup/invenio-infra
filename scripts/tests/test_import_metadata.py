"""scripts/import_metadata.py: sources, invenio.cfg lists, and drafts without the network.

    PYTHONPATH=image/site uv run --with pytest pytest scripts/tests/test_import_metadata.py
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import import_metadata as im  # noqa: E402

FIX = Path(__file__).resolve().parents[2] / "image" / "site" / "tests" / "fixtures"


def test_cfg_lists_reads_series_and_counties():
    lists = im.cfg_lists()
    assert "Open-file Report" in lists["NMBGMR_SERIES"]
    assert "Socorro" in lists["NM_COUNTIES"]


def test_classify(tmp_path):
    f = tmp_path / "x.xml"
    f.write_text("<record/>")
    assert im.classify(str(f)) == "file"
    assert im.classify("10.58799/OFR-437") == "doi"
    assert im.classify("https://doi.org/10.58799/OFR-437") == "doi"
    assert im.classify("https://example.org/oai2d?verb=ListRecords&metadataPrefix=marcxml") == "url"
    with pytest.raises(SystemExit):
        im.classify("not-a-thing")


def test_read_dois(tmp_path):
    f = tmp_path / "dois.txt"
    f.write_text("# list\n10.5066/a\n\n  10.5066/b  \n")
    assert im.read_dois(f) == ["10.5066/a", "10.5066/b"]


def test_drafts_for_marcxml_file_and_doi(monkeypatch):
    monkeypatch.setattr(im.mi, "fetch_doi", lambda doi: {"doi": doi, "titles": [{"title": "From DOI"}],
                                                         "publicationYear": 2020, "creators": [{"name": "A, B"}]})
    log = []
    out = im.drafts_for([str(FIX / "loc_book.marc.xml"), "10.5066/x"], {}, log=log.append)
    assert [label.rsplit("/", 1)[-1] for label, _ in out] == ["loc_book.marc.xml #1", "loc_book.marc.xml #2", "x"]
    assert out[2][1]["metadata"]["title"] == "From DOI"
    assert log == []


def test_drafts_for_reports_missing_doi(monkeypatch):
    def missing(doi):
        raise im.mi.NotFound(doi)

    monkeypatch.setattr(im.mi, "fetch_doi", missing)
    log = []
    assert im.drafts_for(["10.5066/none"], {}, log=log.append) == []
    assert "no DataCite or Crossref metadata" in log[0]


def test_dry_run_prints_json(capsys):
    assert im.main(["--dry-run", str(FIX / "ofr437.marc.xml")]) == 0
    out = capsys.readouterr().out
    assert '"nmbgmr:series": "Open-file Report"' in out


def test_submit_needs_community():
    with pytest.raises(SystemExit):
        im.main(["--submit", "10.5066/x"])
