#!/usr/bin/env python3
"""Set the review policy of every community (default: "Review all submissions").

Records are published through a community, and the four-eyes rule (nmbgmr_site/review.py)
only applies when the community reviews submissions. New communities used to start with
"open" (curators and owners publish without review), and changing it meant opening each
community's Settings > Review policy by hand. This sets it on all of them:

    python3 scripts/set_review_policy.py --dry-run
    python3 scripts/set_review_policy.py

Policies (invenio-communities ReviewPolicyEnum): closed = "Review all submissions",
open = curators, managers and owners publish without review, members = all members do.
INVENIO_URL and INVENIO_TOKEN come from .env or the environment, as for the importers; the
token's user must be an owner or manager of each community (an administrator is).
"""

import argparse
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed_geoinfo as sg  # noqa: E402 - the Invenio client the importers use

POLICIES = ("closed", "open", "members")


def update_body(community, policy):
    """The PUT body that changes only access.review_policy of a community (API dump)."""
    body = {k: community[k] for k in ("slug", "access", "metadata", "custom_fields") if k in community}
    body["access"] = {**(community.get("access") or {}), "review_policy": policy}
    return body


def all_communities(inv):
    out, page = [], 1
    while True:
        s, p = inv.call("GET", f"/communities?size=100&page={page}&sort=newest")
        if s != 200:
            sys.exit(f"listing communities failed ({s}): {str(p)[:200]}")
        hits = p.get("hits", {}).get("hits", [])
        out += hits
        if len(hits) < 100:
            return out
        page += 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--policy", choices=POLICIES, default="closed")
    ap.add_argument("--slugs", help="comma-separated communities (default: all)")
    ap.add_argument("--dry-run", action="store_true", help="list what would change; change nothing")
    args = ap.parse_args(argv)
    try:  # INVENIO_URL/INVENIO_TOKEN from <repo>/.env
        import envfile
        envfile.load()
    except ImportError:
        pass
    base, token = sg.os.environ.get("INVENIO_URL"), sg.os.environ.get("INVENIO_TOKEN")
    if not base or not token:
        sys.exit("Set INVENIO_URL and INVENIO_TOKEN (in .env or the environment).")
    inv = sg.Invenio(base, token, fulltext=False)
    inv.check()
    wanted = set(args.slugs.split(",")) if args.slugs else None
    changed = failed = 0
    for c in all_communities(inv):
        if wanted is not None and c["slug"] not in wanted:
            continue
        now = (c.get("access") or {}).get("review_policy")
        if now == args.policy:
            print(f"{c['slug']}: already {now}")
            continue
        if args.dry_run:
            print(f"{c['slug']}: {now} -> {args.policy} (dry run)")
            continue
        s, p = inv.call("PUT", f"/communities/{urllib.parse.quote(c['id'])}", body=update_body(c, args.policy))
        if s == 200:
            changed += 1
            print(f"{c['slug']}: {now} -> {args.policy}")
        else:
            failed += 1
            print(f"{c['slug']}: ! failed ({s}): {str(p)[:200]}")
    print(f"done: {changed} changed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
