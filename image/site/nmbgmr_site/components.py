"""Records service component: keep ``nmbgmr:number_sort`` in step with ``nmbgmr:number``.

Series numbers are text ("615", "377T"), which sorts 100 before 29. This derives an integer
from the leading digits whenever a draft is created or updated (upload form, API, importer),
so the "Series number" sort option orders publications the way GeoInfo lists them. Added to
RDM_RECORDS_SERVICE_COMPONENTS in invenio.cfg, after the stock CustomFieldsComponent.
"""

import re

from invenio_records_resources.services.records.components import ServiceComponent

NUMBER_FIELD = "nmbgmr:number"
SORT_FIELD = "nmbgmr:number_sort"
_LEADING_DIGITS = re.compile(r"\s*(\d+)")


def number_sort_key(number):
    """'615' -> 615, '377T' -> 377, '0042' -> 42, None/'' / 'n.a.' -> None."""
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
