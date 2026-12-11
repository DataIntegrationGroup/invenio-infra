"""Accessibility status of a record's files, required before a record with files is published.

Staff could publish a PDF without anyone checking it against WCAG, and nothing on the page
told readers when a document hadn't been checked. Each record with files now carries
``nmbgmr:accessibility`` (one of STATUSES), chosen in the upload form's Accessibility
section and checked by the community's reviewers; a first publish (or new version) without
it fails (AccessibilityComponent in components.py). Metadata-only records (bibliography entries,
web services) have no document to check and are exempt.

Documents created before the cutoff (NMBGMR_ACCESSIBILITY_CUTOFF_LABEL) may be published
unchecked as "historical"; the record page says so and how to ask for an accessible copy.
SOPs and required reading must be made accessible anyway: "remediation" marks them until
they are.

Plain values in and out (tested in image/site/tests/test_accessibility.py).
"""

FIELD = "nmbgmr:accessibility"
STATUSES = {
    "conforms": "Checked: meets WCAG 2.1 AA",
    "historical": "Historical document, not checked (created before April 2027)",
    "remediation": "Not yet accessible: remediation in progress (SOP or required reading)",
}
# Statuses that put a notice on the record page.
NOTICE = ("historical", "remediation")
MESSAGE = "Choose the accessibility status of the files (Accessibility section) before publishing."


def needs_status(record):
    """True when a record (or draft) dump has files and no valid accessibility status."""
    files_enabled = (record.get("files") or {}).get("enabled", True)
    status = (record.get("custom_fields") or {}).get(FIELD)
    return bool(files_enabled) and status not in STATUSES


# Documents published before this year are historical by definition (the ADA Title II date,
# April 2027). Records imported before the field existed have no status; they get the notice too.
CUTOFF_YEAR = 2027


def notice(record):
    """The status key when the record page should show an accessibility notice, else None."""
    status = (record.get("custom_fields") or {}).get(FIELD)
    if status in STATUSES:
        return status if status in NOTICE else None
    files_enabled = (record.get("files") or {}).get("enabled", True)
    year = ((record.get("metadata") or {}).get("publication_date") or "")[:4]
    if files_enabled and year.isdigit() and int(year) < CUTOFF_YEAR:
        return "historical"
    return None
