"""Usage dashboard for managers: ``/usage`` (signed-in users), ``/usage.csv``.

How much the repository is used, for reports and decisions:

- views and downloads per month (the daily aggregates invenio-stats keeps in the
  ``stats-record-view-*`` / ``stats-file-download-*`` indices: ``unique_count`` per record per
  day, the same numbers the record pages show);
- totals by series and by county, and the most viewed / downloaded publications (all time from
  the records index's ``stats.all_versions``, last 30 days from the daily aggregates);
- questions asked of "Ask the library" per day (ask.py keeps a counter), and, for
  administrators only, the latest questions (text and time, no user; 30 days).

The CSV is one row per publication with its all-time views and downloads, for annual reports.
Previews in the record page and the importer's own fetches are not counted (stats.py).
"""

import csv
import io
from datetime import date, datetime, timedelta, timezone

from flask import Response, current_app, g, redirect, render_template, request, url_for
from flask_login import current_user
from invenio_access import Permission
from invenio_access.permissions import superuser_access
from invenio_rdm_records.proxies import current_rdm_records_service
from invenio_search.engine import dsl
from invenio_search.proxies import current_search_client

from . import ask, catalog

MONTHS = 24
TOP = 12
KINDS = {"views": "record-view", "downloads": "file-download"}
V, D = "stats.all_versions.unique_views", "stats.all_versions.unique_downloads"


def _login_first():
    return redirect(url_for("security.login", next=request.full_path.rstrip("?")))


def _index(kind):
    return current_app.config.get("SEARCH_INDEX_PREFIX", "") + "stats-" + KINDS[kind] + "-*"


def _agg_search(kind, body):
    """A search on the daily aggregates; empty when the index doesn't exist yet."""
    try:
        return current_search_client.search(index=_index(kind), body=body, ignore_unavailable=True,
                                            allow_no_indices=True)
    except Exception:  # noqa: BLE001 - no statistics is not an error page
        current_app.logger.exception("usage: %s aggregates unavailable", kind)
        return {"aggregations": {}}


def _monthly(kind, since):
    r = _agg_search(kind, {
        "size": 0, "query": {"range": {"timestamp": {"gte": since.isoformat()}}},
        "aggs": {"m": {"date_histogram": {"field": "timestamp", "calendar_interval": "month", "format": "yyyy-MM"},
                       "aggs": {"n": {"sum": {"field": "unique_count"}}}}}})
    return {b["key_as_string"]: int(b["n"]["value"]) for b in r.get("aggregations", {}).get("m", {}).get("buckets", [])}


def _window_total(kind, start, end):
    r = _agg_search(kind, {"size": 0, "query": {"range": {"timestamp": {"gte": start.isoformat(), "lt": end.isoformat()}}},
                           "aggs": {"n": {"sum": {"field": "unique_count"}}}})
    return int(((r.get("aggregations") or {}).get("n") or {}).get("value") or 0)


def _top_recent(kind, since, size=TOP):
    r = _agg_search(kind, {
        "size": 0, "query": {"range": {"timestamp": {"gte": since.isoformat()}}},
        "aggs": {"r": {"terms": {"field": "recid", "size": size, "order": {"n": "desc"}},
                       "aggs": {"n": {"sum": {"field": "unique_count"}}}}}})
    return [(b["key"], int(b["n"]["value"])) for b in r.get("aggregations", {}).get("r", {}).get("buckets", [])]


def _records_search(extra_filter=None):
    """Published records as the public sees them (latest versions), as a dsl Search."""
    return current_rdm_records_service._search(
        "search", catalog.public_identity(), {"q": "", "page": 1, "size": 1}, None,
        extra_filter=extra_filter, permission_action="read_deleted")


def _totals_by(field, size):
    s = _records_search().extra(size=0)
    s.aggs.bucket("b", "terms", field=field, size=size, order=[{"d": "desc"}, {"v": "desc"}]) \
        .metric("d", "sum", field=D).metric("v", "sum", field=V)
    s.aggs.metric("d", "sum", field=D)
    s.aggs.metric("v", "sum", field=V)
    r = s.execute()
    rows = [{"key": b.key, "records": b.doc_count, "downloads": int(b.d.value), "views": int(b.v.value)}
            for b in r.aggregations.b.buckets]
    total = r.hits.total
    return rows, (total.value if hasattr(total, "value") else total), int(r.aggregations.d.value), int(r.aggregations.v.value)


def _top_all_time(field, size=TOP):
    _, hits = catalog.search(extra_filter=dsl.Q("range", **{field: {"gt": 0}}), size=size,
                             fields=catalog.LIST_FIELDS + [V, D], sort=[{field: "desc"}],
                             identity=catalog.public_identity())
    return [_row(h) for h in hits]


def _row(hit, n=None):
    c = catalog.card(hit)
    st = ((hit.get("stats") or {}).get("all_versions") or {})
    label = f"{c['series']} {c['number'] or ''}".strip() if c["series"] else ""
    return {"id": c["id"], "url": c["url"], "title": c["title"], "label": label, "year": c["year"],
            "views": int(st.get("unique_views") or 0), "downloads": int(st.get("unique_downloads") or 0), "n": n}


def _titles(pairs):
    """[(recid, n)] from the aggregates -> rows with titles (records the public can see)."""
    if not pairs:
        return []
    _, hits = catalog.search(extra_filter=dsl.Q("terms", id=[p[0] for p in pairs]), size=len(pairs),
                             fields=catalog.LIST_FIELDS + [V, D], identity=catalog.public_identity())
    by_id = {h["id"]: h for h in hits}
    return [_row(by_id[r], n) for r, n in pairs if r in by_id]


def usage_page():
    if not current_user.is_authenticated:
        return _login_first()
    today = datetime.now(timezone.utc).date()
    months, y, m = [], today.year, today.month
    for _ in range(MONTHS):  # this month and the MONTHS - 1 before it, oldest first
        months.insert(0, f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    since = date(int(months[0][:4]), int(months[0][5:]), 1)
    views, downloads = _monthly("views", since), _monthly("downloads", since)
    monthly = [{"month": k, "views": views.get(k, 0), "downloads": downloads.get(k, 0)} for k in months]

    d30, d60 = today - timedelta(days=29), today - timedelta(days=59)
    tomorrow = today + timedelta(days=1)
    windows = {k: (_window_total(k, d30, tomorrow), _window_total(k, d60, d30)) for k in KINDS}
    # All-time totals from the same daily aggregates as the 30-day figures, so the tiles agree
    # (the records index's per-record stats, used for the breakdowns, lag by up to an hour).
    all_v, all_d = _window_total("views", date(2000, 1, 1), tomorrow), _window_total("downloads", date(2000, 1, 1), tomorrow)

    series, n_records, _, _ = _totals_by("custom_fields.nmbgmr:series", 20)
    counties, _, _, _ = _totals_by("custom_fields.nmbgmr:counties", 15)
    asked = ask.asked_per_day(30)
    is_admin = Permission(superuser_access).allows(g.identity)
    return render_template(
        "nmbgmr_site/usage.html",
        n_records=n_records, all_views=all_v, all_downloads=all_d, windows=windows,
        monthly=monthly, series=series, counties=counties,
        top_downloads_30=_titles(_top_recent("downloads", d30)), top_views_30=_titles(_top_recent("views", d30)),
        top_downloads=_top_all_time(D), top_views=_top_all_time(V),
        asked=[{"day": d.isoformat(), "n": n} for d, n in asked], asked_30=sum(n for _, n in asked),
        ask_enabled=bool(current_app.config.get("NMBGMR_ASK_ENABLED")),
        recent_questions=ask.recent_questions()[:40] if is_admin else None,
        today=today.isoformat())


def usage_csv():
    if not current_user.is_authenticated:
        return _login_first()
    fields = ["id", "metadata.title", "metadata.publication_date", "custom_fields.nmbgmr:series",
              "custom_fields.nmbgmr:number", "pids.doi.identifier", "stats"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["record", "title", "series", "number", "published", "doi", "unique_views", "unique_downloads",
                "views", "downloads", "url"])
    base = request.url_root.rstrip("/")
    rows = []
    # scan() pages through every record but ignores sort: sort here, most downloaded first.
    for h in _records_search().source(includes=fields).params(size=1000).scan():
        h = h.to_dict()
        md, cf = h.get("metadata") or {}, h.get("custom_fields") or {}
        st = {k: int(v or 0) for k, v in ((h.get("stats") or {}).get("all_versions") or {}).items() if k != "data_volume"}
        rows.append([h["id"], md.get("title", ""), cf.get("nmbgmr:series", ""), cf.get("nmbgmr:number", ""),
                     md.get("publication_date", ""), ((h.get("pids") or {}).get("doi") or {}).get("identifier", ""),
                     st.get("unique_views", 0), st.get("unique_downloads", 0), st.get("views", 0), st.get("downloads", 0),
                     f"{base}/records/{h['id']}"])
    rows.sort(key=lambda r: (-r[7], -r[6], r[1]))
    w.writerows(rows)
    name = f"nmbgmr-repository-usage-{datetime.now(timezone.utc).date().isoformat()}.csv"
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
