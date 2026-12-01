#!/usr/bin/env python3
"""Progress and time left for a batch of in-place record edits (seed_geoinfo.py
--tidy-metadata, --set-rights, --normalize-authors, --update).

Every --interval seconds it counts the published records updated since --since (when the
run started) and fits a straight line through the samples of the last --window minutes:
the slope is the current rate, and the records left divided by it is the time left. The
estimate firms up after a few samples and follows the run if it speeds up or slows down.

    python3 scripts/edit_progress.py --since 2026-11-22T22:00:00Z --total 1169

--total is how many records the run edits: the "N records to edit" from its --dry-run.
--since is a UTC time shortly before the run started; records updated earlier don't count.
Standard library only. Ctrl-C to stop; it stops by itself when the count reaches --total.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone


def updated_since(base, since):
    q = urllib.parse.quote(f"updated:[{since} TO *]")
    req = urllib.request.Request(f"{base}/api/records?size=1&q={q}",
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)["hits"]["total"]


def slope(samples):
    """Least-squares records per second through (seconds, count) samples."""
    n = len(samples)
    mt = sum(t for t, _ in samples) / n
    mc = sum(c for _, c in samples) / n
    var = sum((t - mt) ** 2 for t, _ in samples)
    return sum((t - mt) * (c - mc) for t, c in samples) / var if var else 0.0


def duration(seconds):
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{s:02d}s"


def main():
    try:  # INVENIO_URL/INVENIO_TOKEN from <repo>/.env (scripts/envfile.py; absent in the import job)
        import envfile
        envfile.load()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", required=True, help="UTC start of the run, e.g. 2026-11-22T22:00:00Z")
    ap.add_argument("--total", type=int, required=True, help="records the run edits (from its --dry-run)")
    ap.add_argument("--url", default=os.environ.get("INVENIO_URL", "https://136-81-238-209.sslip.io"))
    ap.add_argument("--interval", type=int, default=30, help="seconds between samples (default 30)")
    ap.add_argument("--window", type=float, default=10, help="minutes of samples the rate uses (default 10)")
    args = ap.parse_args()

    since = args.since.rstrip("Z")
    base = args.url.rstrip("/")
    samples = []  # (monotonic seconds, count)
    print(f"{'time':8}  {'done':>11}  {'%':>5}  {'per min':>7}  {'left':>8}  finishes")
    while True:
        try:
            count = updated_since(base, since)
        except Exception as e:  # noqa: BLE001 - keep sampling through a dropped request
            print(f"{datetime.now():%H:%M:%S}  ! {e.__class__.__name__}: {e}", file=sys.stderr)
            time.sleep(args.interval)
            continue
        now = time.monotonic()
        samples.append((now, count))
        samples = [s for s in samples if now - s[0] <= args.window * 60]
        rate = slope(samples) if len(samples) >= 3 else 0.0
        left = max(args.total - count, 0)
        line = f"{datetime.now():%H:%M:%S}  {count:>5}/{args.total:<5}  {100 * count / args.total:5.1f}"
        if left == 0:
            print(line + "  done")
            return
        if rate > 0:
            secs = left / rate
            finish = datetime.now() + timedelta(seconds=secs)
            line += f"  {rate * 60:7.1f}  {duration(secs):>8}  {finish:%H:%M}"
        else:
            line += f"  {'…':>7}  {'…':>8}  (needs {max(3 - len(samples), 1)} more sample(s), or the count isn't moving)"
        print(line, flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
