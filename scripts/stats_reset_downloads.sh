#!/usr/bin/env bash
# Clear the file-download counts: every stored download event, the daily download
# aggregates and their bookmarks, then reindex all records so they show 0.
#
# Why: until the image with nmbgmr_site/stats.py and RDM_STATS_EXCLUDE_PREVIEW_FILE_DOWNLOAD_EVENTS
# was deployed, opening a record page (the previewer loads the file through the download
# URL) and the importer fetching PDFs back for covers and full text were both counted as
# downloads. Stored events no longer carry the user agent, so the spurious ones can't be
# picked out afterwards: this removes all of them. Only reasonable before real visitors
# arrive; real downloads are lost too. Views are not touched.
#
# Deploy the image first, or new spurious downloads start piling up again right away.
#
# Usage:  scripts/stats_reset_downloads.sh            # counts only
#         scripts/stats_reset_downloads.sh --apply
set -euo pipefail
cd "$(dirname "$0")/.."
NS=${NS:-invenio}
APPLY=${1:-}

kubectl -n "$NS" exec -i deploy/invenio-worker -- env APPLY="$APPLY" python - <<'PY' 2>&1 | grep -v -E "Warning|warn\("
import os
from invenio_app.factory import create_api

app = create_api()
with app.app_context():
    from invenio_access.permissions import system_identity
    from invenio_rdm_records.proxies import current_rdm_records_service as records
    from invenio_search.proxies import current_search_client as es
    from invenio_stats.proxies import current_stats

    prefix = app.config.get("SEARCH_INDEX_PREFIX", "") or ""
    events = prefix + "events-stats-file-download-*"

    def count(index, query=None):
        try:
            return es.count(index=index, body={"query": query or {"match_all": {}}})["count"]
        except Exception as e:  # noqa: BLE001 - no such index
            return f"? ({e.__class__.__name__})"

    print(f"download events: {count(events)} "
          f"(through the API, mostly the importer: {count(events, {'term': {'via_api': True}})}; "
          f"through the website, mostly previews: {count(events, {'term': {'via_api': False}})})")
    print(f"daily download aggregates: {count(prefix + 'stats-file-download-*')}")

    if os.environ.get("APPLY") != "--apply":
        print("\nCounts only. scripts/stats_reset_downloads.sh --apply removes them all and reindexes the records.")
        raise SystemExit(0)

    r = es.delete_by_query(index=events, body={"query": {"match_all": {}}}, refresh=True, conflicts="proceed")
    print(f"deleted {r.get('deleted')} download events")
    for name, cfg in current_stats.aggregations.items():
        if cfg.params.get("event") == "file-download":
            cfg.cls(name=cfg.name, **cfg.params).delete()  # aggregates and bookmarks
            print(f"deleted aggregation {name} and its bookmarks")
    records.rebuild_index(system_identity)
    print("queued a reindex of all records; the indexer works through it within a few minutes")
    print("then: scripts/stats_check.sh   (records index totals: downloads 0)")
PY
