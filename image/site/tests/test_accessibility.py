"""Accessibility status rules (nmbgmr_site/accessibility.py). Needs no Invenio."""

from nmbgmr_site.accessibility import STATUSES, needs_status, notice


def rec(status=None, files=True):
    cf = {"nmbgmr:accessibility": status} if status else {}
    return {"files": {"enabled": files}, "custom_fields": cf}


def test_records_with_files_need_a_status():
    assert needs_status(rec())
    assert needs_status(rec("maybe"))
    assert not any(needs_status(rec(s)) for s in STATUSES)


def test_metadata_only_records_are_exempt():
    assert not needs_status(rec(files=False))


def test_notice_for_historical_and_remediation_only():
    assert notice(rec("historical")) == "historical"
    assert notice(rec("remediation")) == "remediation"
    assert notice(rec("conforms")) is None
    assert notice(rec()) is None


def test_older_documents_without_a_status_are_historical():
    old = {**rec(), "metadata": {"publication_date": "1999-05"}}
    assert notice(old) == "historical"
    assert notice({**old, "files": {"enabled": False}}) is None
    assert notice({**rec(), "metadata": {"publication_date": "2027-06-01"}}) is None
    assert notice({**rec("conforms"), "metadata": {"publication_date": "1999"}}) is None
