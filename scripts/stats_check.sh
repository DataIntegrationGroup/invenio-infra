#!/usr/bin/env bash
# Usage statistics (record views, file downloads): find where they stop, and optionally
# push everything through.
#
# How a view becomes the number on a record page:
#   1. the record page emits a "record-view" event onto a RabbitMQ queue
#   2. celery beat, at :25 and :55, runs "stats-process-events": queue -> events-stats-* index
#   3. on the hour, "stats-aggregate-events": events -> stats-* (per record per day)
#   4. every 10 minutes, "reindex-stats": stats -> the record's search document (what the
#      site and API show)
# Downloads take the same path, so "downloads counted, views zero" points at the
# view-specific steps.
#
# Usage:  scripts/stats_check.sh          # checks only
#         scripts/stats_check.sh --fix    # also: one test view, then run steps 2-4 now
set -euo pipefail
cd "$(dirname "$0")/.."
NS=${NS:-invenio}
FIX=${1:-}

echo "== Pods (worker-beat schedules the stats tasks; the worker runs them)"
kubectl -n "$NS" get pods -o wide | grep -E "NAME|worker" || true

echo; echo "== Recent stats lines from worker-beat and worker"
kubectl -n "$NS" logs deploy/invenio-worker-beat --tail=400 2>/dev/null | grep -iE "stats|error" | tail -8 || echo "(no worker-beat logs)"
kubectl -n "$NS" logs deploy/invenio-worker --tail=2000 2>/dev/null | grep -iE "stats|record-view|Traceback|Error" | tail -12 || true

if [ "$FIX" = "--fix" ]; then
  URL=$(cd envs/prod/app && terraform output -raw url 2>/dev/null || echo "https://136-81-238-209.sslip.io")
  REC=$(curl -s "$URL/api/records?size=1&sort=newest" | python3 -c 'import json,sys; print(json.load(sys.stdin)["hits"]["hits"][0]["id"])')
  echo; echo "== Test view of $URL/records/$REC as a normal browser"
  curl -s -o /dev/null -w "HTTP %{http_code}\n" -A "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36" "$URL/records/$REC"
  export STATS_TEST_RECORD=$REC
fi

echo; echo "== Queues, event and aggregation indexes, record counts"
kubectl -n "$NS" exec -i deploy/invenio-worker -- env FIX="$FIX" STATS_TEST_RECORD="${STATS_TEST_RECORD:-}" python - <<'PY' 2>&1 | grep -v -E "Warning|warn\("
import os, json
from invenio_app.factory import create_api
app = create_api()
with app.app_context():
    from flask import current_app
    from invenio_search.proxies import current_search_client as es
    from invenio_queues.proxies import current_queues
    prefix = current_app.config.get("SEARCH_INDEX_PREFIX", "")

    def queue_waiting(name):
        try:
            q = current_queues.queues[name]
            return q.queue.queue_declare(passive=True).message_count
        except Exception as e:  # noqa: BLE001
            return f"? ({e.__class__.__name__}: {str(e)[:80]})"

    def count(pattern, body=None):
        try:
            return es.count(index=prefix + pattern, body=body or {"query": {"match_all": {}}})["count"]
        except Exception as e:  # noqa: BLE001
            return f"? ({e.__class__.__name__}: {str(e)[:120]})"

    def latest(pattern):
        try:
            r = es.search(index=prefix + pattern, body={"size": 1, "sort": [{"timestamp": "desc"}],
                                                         "_source": ["timestamp", "is_robot", "via_api"]})
            hits = r["hits"]["hits"]
            return hits[0]["_source"] if hits else None
        except Exception as e:  # noqa: BLE001
            return f"? ({e.__class__.__name__}: {str(e)[:120]})"

    def report(title):
        print(f"\n-- {title}")
        for kind in ("record-view", "file-download"):
            print(f"{kind:14} queue waiting: {queue_waiting('stats-' + kind)}")
            print(f"{'':14} events stored: {count('events-stats-' + kind + '*')}"
                  f" (robots: {count('events-stats-' + kind + '*', {'query': {'term': {'is_robot': True}}})}),"
                  f" latest: {latest('events-stats-' + kind + '*')}")
            print(f"{'':14} daily aggregates: {count('stats-' + kind + '*')}")
        try:
            r = es.search(index=prefix + "rdmrecords-records", body={
                "size": 0, "aggs": {"views": {"sum": {"field": "stats.all_versions.views"}},
                                    "downloads": {"sum": {"field": "stats.all_versions.downloads"}}}})
            print(f"records index totals: views {r['aggregations']['views']['value']:.0f}, "
                  f"downloads {r['aggregations']['downloads']['value']:.0f}")
        except Exception as e:  # noqa: BLE001
            print("records index totals: ?", e)
        try:
            ix = es.indices.get(index=prefix + "*stats*")
            print("stats indexes:", ", ".join(sorted(k[len(prefix):] for k in ix))[:600])
        except Exception as e:  # noqa: BLE001
            print("stats indexes: ?", e)

    report("before")
    if os.environ.get("FIX") == "--fix":
        from invenio_stats.tasks import process_events, aggregate_events
        from invenio_rdm_records.services.tasks import reindex_stats
        print("\n-- running: process events, aggregate, reindex record stats")
        print("processed:", process_events(["record-view", "file-download"]))
        es.indices.refresh(index=prefix + "events-stats-*")
        aggs = list(current_app.config.get("STATS_AGGREGATIONS", {}).keys())
        print("aggregated:", aggs, aggregate_events(aggs, update_bookmark=True))
        es.indices.refresh(index=prefix + "stats-*")
        print("reindexed:", reindex_stats(["stats-record-view", "stats-file-download"]))
        es.indices.refresh(index=prefix + "rdmrecords-records")
        report("after")
        rec = os.environ.get("STATS_TEST_RECORD")
        if rec:
            from invenio_rdm_records.proxies import current_rdm_records_service as svc
            from invenio_access.permissions import system_identity
            print(f"\ntest record {rec} stats:", svc.read(system_identity, rec).to_dict().get("stats"))
PY
