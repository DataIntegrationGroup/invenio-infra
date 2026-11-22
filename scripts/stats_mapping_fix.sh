#!/usr/bin/env bash
# Usage statistics stop when an events or aggregation index is missing fields the code
# now writes. The index mappings are strict, so OpenSearch rejects the documents
# ("strict_dynamic_mapping_exception ... dynamic introduction of [is_machine]"), and one
# rejected document aborts the whole processing run, so nothing at all gets stored.
#
# This happens when an index was created from an older template: the monthly index
# (events-stats-record-view-2026-11) predates the template the running code ships, or
# OpenSearch still holds the older template.
#
# For every stats template the running code ships (invenio_search's registered templates
# whose index patterns contain "stats"; the names come from the files, record-view-v1.0.0),
# this compares its fields with the template
# stored in OpenSearch and with every existing index it covers, and reports what's
# missing. --apply stores the current template (so next month's index is created right)
# and adds the missing fields to the existing indexes. Only additions: OpenSearch can't
# change or drop a field without a reindex, and nothing here does that.
#
# Usage:  scripts/stats_mapping_fix.sh            # report only
#         scripts/stats_mapping_fix.sh --apply    # then run: scripts/stats_check.sh --fix
set -euo pipefail
cd "$(dirname "$0")/.."
NS=${NS:-invenio}
APPLY=${1:-}

kubectl -n "$NS" exec -i deploy/invenio-worker -- env APPLY="$APPLY" python - <<'PY' 2>&1 | grep -v -E "Warning|warn\("
import json, os
from invenio_app.factory import create_api

app = create_api()
with app.app_context():
    from invenio_search.proxies import current_search, current_search_client as es
    from invenio_search.utils import build_alias_name

    apply = os.environ.get("APPLY") == "--apply"
    prefix = app.config.get("SEARCH_INDEX_PREFIX", "") or ""
    changed = 0

    def missing(want, have, path=""):
        """Fields in the wanted properties that the existing ones lack (recursing into objects)."""
        out = {}
        for name, spec in want.items():
            if name not in have:
                out[name] = spec
            elif "properties" in spec and "properties" in have[name]:
                sub = missing(spec["properties"], have[name]["properties"], f"{path}{name}.")
                if sub:
                    out[name] = {**{k: v for k, v in spec.items() if k != "properties"}, "properties": sub}
        return out

    seen = 0
    for name, path in sorted(current_search.templates.items()):
        with open(path) as fp:
            body = json.loads(fp.read().replace("__SEARCH_INDEX_PREFIX__", prefix))
        if not any("stats" in p for p in body.get("index_patterns", [])):
            continue
        seen += 1
        want = body.get("mappings", {}).get("properties", {})
        full = build_alias_name(name, app=app)
        print(f"\n== {name}  ({', '.join(body.get('index_patterns', []))})")

        try:
            stored = es.indices.get_template(name=full).get(full, {})
            stored_props = stored.get("mappings", {}).get("properties", {})
            gap = missing(want, stored_props)
            print(f"   stored template: {'up to date' if not gap else 'missing ' + ', '.join(sorted(gap))}")
        except Exception as e:  # noqa: BLE001 - not stored at all
            gap = want
            print(f"   stored template: none ({e.__class__.__name__})")
        if gap and apply:
            es.indices.put_template(name=full, body=body)
            print("   -> stored the current template")
            changed += 1

        for pattern in body.get("index_patterns", []):
            try:
                mappings = es.indices.get_mapping(index=pattern)
            except Exception:  # noqa: BLE001 - no index matches yet
                continue
            for index, m in sorted(mappings.items()):
                gap = missing(want, m.get("mappings", {}).get("properties", {}))
                print(f"   {index}: {'up to date' if not gap else 'missing ' + ', '.join(sorted(gap))}")
                if gap and apply:
                    es.indices.put_mapping(index=index, body={"properties": gap})
                    print("   -> added")
                    changed += 1

    if not seen:
        print("!! no stats templates among the registered templates "
              f"({len(current_search.templates)}: {', '.join(sorted(current_search.templates)[:8])} ...); "
              "nothing checked")

    # Composable index templates win over the legacy ones above when both match: an old one
    # left behind would keep creating indexes without the new fields. Reported, not changed.
    try:
        others = [t["name"] for t in es.indices.get_index_template().get("index_templates", [])
                  if "stats" in t["name"]]
    except Exception:  # noqa: BLE001
        others = []
    if others:
        print(f"\n!! composable index templates that also match stats indexes: {', '.join(others)}")

    if apply:
        print(f"\n{changed} templates/indexes updated. Now run: scripts/stats_check.sh --fix")
    else:
        print("\nReport only. scripts/stats_mapping_fix.sh --apply adds the missing fields.")
PY
