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
