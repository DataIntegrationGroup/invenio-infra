"""Record pages: "Groundwater in this area since publication" (templates/nmbgmr/water_now.html).

Template global nmbgmr_water_panel(record_ui) says whether a record gets the panel and with
what: it needs a region of interest and to be in a water community (Hydrogeology & Water
Resources, or Data & Web Services). The water levels themselves are fetched by the browser
from the Weaver API (static/nmbgmr/water.js), only when the panel scrolls into view.
"""

from invenio_access.permissions import system_identity
from invenio_cache import current_cache

WATER_COMMUNITIES = ("nm-hydrogeology", "nmbgmr-data")


def _water_community_ids():
    """UUIDs of the water communities (records carry community ids, not slugs). Cached a day."""
    key = "nmbgmr-water-community-ids"
    ids = current_cache.get(key)
    if ids is None:
        from invenio_communities.proxies import current_communities

        ids = []
        for slug in WATER_COMMUNITIES:
            try:
                ids.append(str(current_communities.service.read(system_identity, slug).id))
            except Exception:  # noqa: BLE001 - a missing community just doesn't qualify records
                pass
        current_cache.set(key, ids, timeout=86400)
    return set(ids)


def water_panel(record_ui):
    """{"wkt", "county", "date"} for a record that should show the panel, else None."""
    cf = record_ui.get("custom_fields") or {}
    wkt = cf.get("nmbgmr:region_of_interest")
    if not wkt:
        return None
    ids = set(((record_ui.get("parent") or {}).get("communities") or {}).get("ids") or [])
    if not ids & _water_community_ids():
        return None
    date = ((record_ui.get("metadata") or {}).get("publication_date") or "").split("/")[0]
    if not date[:4].isdigit():
        return None
    return {"wkt": wkt, "county": cf.get("nmbgmr:region_precision") == "county", "date": date}
