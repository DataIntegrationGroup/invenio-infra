"""Records service component: keep ``nmbgmr:number_sort`` in step with ``nmbgmr:number``.

Series numbers are text ("615", "377T"), which sorts 100 before 29. This derives an integer
from the leading digits whenever a draft is created or updated (upload form, API, importer),
so the "Series number" sort option orders publications the way GeoInfo lists them. Added to
RDM_RECORDS_SERVICE_COMPONENTS in invenio.cfg, after the stock CustomFieldsComponent.
"""

import re

from invenio_records_resources.services.records.components import ServiceComponent
from invenio_records_resources.services.uow import TaskOp
from marshmallow import ValidationError

from .accessibility import FIELD as ACCESSIBILITY_FIELD
from .accessibility import MESSAGE as ACCESSIBILITY_MESSAGE
from .accessibility import needs_status
from .names import learn_names

NUMBER_FIELD = "nmbgmr:number"
SORT_FIELD = "nmbgmr:number_sort"
_LEADING_DIGITS = re.compile(r"\s*(\d+)")
# New Mexico Geology articles are numbered by their DOI suffix: "v44n1.24" = volume 44,
# number 1, starting on page 24.
_JOURNAL_NUMBER = re.compile(r"\s*v(\d+)n(\d+)(?:\.(\d+))?\s*$")  # also "v18n1" (Earth Matters)
# Isochron/West papers: "63.21" = issue 63, starting on page 21; Mineral Symposium
# abstracts: "2010.350" = 2010 meeting, abstract 350.
_ISSUE_PAGE = re.compile(r"\s*(\d+)\.(\d+)\s*$")


def number_sort_key(number):
    """'615' -> 615, '377T' -> 377, '0042' -> 42, 'v44n1.24' -> 4401024 (volume, number,
    first page), None/'' / 'n.a.' -> None."""
    j = _JOURNAL_NUMBER.match(str(number or ""))
    if j:
        vol, issue, page = (int(g or 0) for g in j.groups())
        return vol * 100000 + issue * 1000 + page
    ip = _ISSUE_PAGE.match(str(number or ""))
    if ip:
        first, second = int(ip.group(1)), int(ip.group(2))
        if first >= 1900:  # Mineral Symposium "2010.350": year, then abstract id (past 999)
            return first * 100000 + second
        return first * 1000 + second
    m = _LEADING_DIGITS.match(str(number or ""))
    return int(m.group(1)) if m else None


class NumberSortComponent(ServiceComponent):
    """Derive the integer sort key from the series number."""

    def _apply(self, record):
        custom_fields = dict(record.get("custom_fields") or {})
        key = number_sort_key(custom_fields.get(NUMBER_FIELD))
        if key is None:
            custom_fields.pop(SORT_FIELD, None)
        else:
            custom_fields[SORT_FIELD] = key
        record["custom_fields"] = custom_fields

    def create(self, identity, data=None, record=None, **kwargs):
        self._apply(record)

    def update_draft(self, identity, data=None, record=None, **kwargs):
        self._apply(record)


LIGHTSPEED_FIELD = "nmbgmr:lightspeed_items"


class KeepLightspeedItemsComponent(ServiceComponent):
    """Keep a record's bookstore items (``nmbgmr:lightspeed_items``) across edits that don't
    send them.

    The field is written only by the bookstore admin page (lightspeed.py) and isn't in the
    upload form, so a save from the form (or an API client that doesn't know the field)
    would otherwise drop it. Runs before the stock CustomFieldsComponent, which replaces the
    draft's custom fields with the incoming ones.
    """

    def update_draft(self, identity, data=None, record=None, **kwargs):
        if data is None or record is None:
            return
        kept = (record.get("custom_fields") or {}).get(LIGHTSPEED_FIELD)
        incoming = data.setdefault("custom_fields", {}) if isinstance(data, dict) else None
        if kept and incoming is not None and LIGHTSPEED_FIELD not in incoming:
            incoming[LIGHTSPEED_FIELD] = kept


class NamesVocabularyComponent(ServiceComponent):
    """After a publish, teach the ``names`` vocabulary the record's authors with their ORCID
    and affiliations (names.py), so the deposit form offers them filled in next time. A task
    after the commit: a vocabulary problem never blocks a publish."""

    def publish(self, identity, draft=None, record=None, **kwargs):
        if record is not None:
            self.uow.register(TaskOp(learn_names, record.pid.pid_value))


class AccessibilityComponent(ServiceComponent):
    """Refuse to publish a record with files until its accessibility status is set
    (accessibility.py). Runs for every identity (accepting a review publishes as the system),
    on a record's first publish and on new versions; metadata edits of records published
    before the field existed still go through."""

    def publish(self, identity, draft=None, record=None, **kwargs):
        if draft is None or getattr(draft, "is_published", False):
            return
        files = getattr(draft, "files", None)
        dump = {"files": {"enabled": bool(getattr(files, "enabled", True))},
                "custom_fields": draft.get("custom_fields")}
        if needs_status(dump):
            raise ValidationError({"custom_fields": {ACCESSIBILITY_FIELD: [ACCESSIBILITY_MESSAGE]}})
