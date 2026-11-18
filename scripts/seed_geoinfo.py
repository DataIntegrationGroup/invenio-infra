#!/usr/bin/env python3
"""Seed InvenioRDM with a representative sample of NMBGMR (GeoInfo) publications.

Source: the New Mexico Water Data CKAN catalog (catalog.newmexicowaterdata.org), which
mirrors New Mexico Bureau of Geology and Mineral Resources reports with structured
metadata and links to the PDFs on geoinfo.nmt.edu.

Standard library only. Typical use:

    # 1. See which CKAN organizations exist and pick the NMBGMR one
    python3 scripts/seed_geoinfo.py --list-orgs

    # 2. Dry run: print the Invenio metadata that would be created
    python3 scripts/seed_geoinfo.py --org <org-name> --count 25 --dry-run

    # 3. For real (token from Invenio: user menu > Applications > Personal access tokens)
    export INVENIO_URL=https://136-81-238-209.sslip.io
    export INVENIO_TOKEN=...
    python3 scripts/seed_geoinfo.py --org <org-name> --count 25

Re-running is safe: records already imported (matched on the CKAN dataset URL stored
as an identifier) are skipped.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

CKAN = "https://catalog.newmexicowaterdata.org"
PUBLISHER = "New Mexico Bureau of Geology and Mineral Resources"
USER_AGENT = "invenio-infra-seed/0.1"

# CKAN license_id -> InvenioRDM licenses vocabulary id (loaded by `invenio rdm fixtures`).
LICENSES = {
    "cc-by": "cc-by-4.0",
    "cc-by-4.0": "cc-by-4.0",
    "cc-by-sa": "cc-by-sa-4.0",
    "cc-zero": "cc0-1.0",
    "cc0-1.0": "cc0-1.0",
    "odc-by": "odc-by-1.0",
    "odc-odbl": "odbl-1.0",
    "odc-pddl": "pddl-1.0",
}


# --------------------------------------------------------------------------- HTTP


def http(method, url, *, token=None, body=None, data=None, content_type=None, timeout=120):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw and b"json" in resp.headers.get("Content-Type", "").encode() else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")[:2000]


def ckan(action, **params):
    url = f"{CKAN}/api/3/action/{action}?{urllib.parse.urlencode(params)}"
    status, payload = http("GET", url)
    if status != 200 or not isinstance(payload, dict) or not payload.get("success"):
        sys.exit(f"CKAN {action} failed ({status}): {payload}")
    return payload["result"]


# --------------------------------------------------------------------------- CKAN side


def list_orgs():
    for org in ckan("organization_list", all_fields="true", include_dataset_count="true"):
        print(f"{org['name']:50} {org.get('package_count', '?'):>5}  {org.get('title', '')}")


def fetch_datasets(org, query):
    fq = f"organization:{org}" if org else ""
    results, start = [], 0
    while True:
        page = ckan("package_search", q=query or "*:*", fq=fq, rows=500, start=start)
        results += page["results"]
        start += 500
        if start >= page["count"]:
            return results


def extras(pkg):
    return {e["key"].lower(): e["value"] for e in pkg.get("extras") or []}


def pub_date(pkg):
    """Best-effort EDTF date: explicit extras first, then a year in the title, then created date."""
    ex = extras(pkg)
    for key in ("publication_date", "publication date", "issued", "date", "year", "temporal"):
        m = re.search(r"\b(1[89]\d\d|20\d\d)(-\d\d(-\d\d)?)?\b", ex.get(key, ""))
        if m:
            return m.group(0)
    m = re.search(r"\b(1[89]\d\d|20\d\d)\b", pkg.get("title", ""))
    if m:
        return m.group(1)
    return (pkg.get("metadata_created") or "")[:10] or None


def sample(datasets, count):
    """Spread the sample across publication years rather than taking the first N."""
    dated = sorted(datasets, key=lambda p: pub_date(p) or "")
    if len(dated) <= count:
        return dated
    step = len(dated) / count
    return [dated[int(i * step)] for i in range(count)]


# --------------------------------------------------------------------------- mapping


def parse_creators(author):
    if not author or not author.strip():
        return [{"person_or_org": {"type": "organizational", "name": PUBLISHER}}]
    parts = re.split(r";|\band\b|&", author)
    if len(parts) == 1 and author.count(",") >= 2:
        # "Smith, J., Jones, K." -> pair up family/given
        bits = [b.strip() for b in author.split(",") if b.strip()]
        parts = [f"{bits[i]}, {bits[i + 1]}" if i + 1 < len(bits) else bits[i] for i in range(0, len(bits), 2)]
    creators = []
    for p in (x.strip(" ,") for x in parts):
        if not p:
            continue
        if "," in p:
            family, given = (s.strip() for s in p.split(",", 1))
        else:
            tokens = p.split()
            family, given = tokens[-1], " ".join(tokens[:-1])
        person = {"type": "personal", "family_name": family}
        if given:
            person["given_name"] = given
        creators.append({"person_or_org": person})
    return creators or [{"person_or_org": {"type": "organizational", "name": PUBLISHER}}]


def resource_type(pkg):
    if any(r.get("format", "").lower() in ("csv", "xlsx", "xls", "json", "geojson", "shp", "zip") for r in pkg.get("resources") or []) \
            and not any(r.get("format", "").lower() == "pdf" for r in pkg.get("resources") or []):
        return "dataset"
    return "publication-report"


def locations(pkg):
    spatial = extras(pkg).get("spatial")
    if not spatial:
        return None
    try:
        geom = json.loads(spatial)
    except ValueError:
        return None
    if geom.get("type") not in ("Point", "Polygon", "MultiPolygon", "LineString"):
        return None
    return {"features": [{"geometry": geom}]}


def to_invenio(pkg, with_files):
    dataset_url = f"{CKAN}/dataset/{pkg['name']}"
    meta = {
        "resource_type": {"id": resource_type(pkg)},
        "title": pkg["title"].strip(),
        "publication_date": pub_date(pkg),
        "creators": parse_creators(pkg.get("author")),
        "publisher": PUBLISHER,
        "identifiers": [{"identifier": dataset_url, "scheme": "url"}],
    }
    if pkg.get("notes"):
        meta["description"] = pkg["notes"].strip()
    subjects = [{"subject": t["display_name"]} for t in pkg.get("tags") or [] if t.get("display_name")]
    if subjects:
        meta["subjects"] = subjects
    if pkg.get("license_id") in LICENSES:
        meta["rights"] = [{"id": LICENSES[pkg["license_id"]]}]
    loc = locations(pkg)
    if loc:
        meta["locations"] = loc
    related = []
    for r in pkg.get("resources") or []:
        if r.get("url"):
            related.append({"identifier": r["url"], "scheme": "url",
                            "relation_type": {"id": "isderivedfrom"}})
    if pkg.get("url"):
        related.insert(0, {"identifier": pkg["url"], "scheme": "url", "relation_type": {"id": "isderivedfrom"}})
    if related:
        meta["related_identifiers"] = related[:10]
    return {
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": with_files},
        "metadata": meta,
    }


def pdf_resources(pkg, max_mb):
    out = []
    for r in pkg.get("resources") or []:
        url = r.get("url") or ""
        if r.get("format", "").lower() == "pdf" or url.lower().endswith(".pdf"):
            size = r.get("size") or 0
            if size and int(size) > max_mb * 1024 * 1024:
                continue
            out.append(url)
    return out


# --------------------------------------------------------------------------- Invenio side


class Invenio:
    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token

    def call(self, method, path, **kw):
        return http(method, f"{self.base}/api{path}", token=self.token, **kw)

    def already_imported(self, dataset_url):
        q = urllib.parse.quote(f'metadata.identifiers.identifier:"{dataset_url}"')
        status, payload = self.call("GET", f"/records?q={q}&size=1")
        return status == 200 and payload["hits"]["total"] > 0

    def create(self, record, pdf_urls, max_mb):
        status, draft = self.call("POST", "/records", body=record)
        if status == 400 and "locations" in record["metadata"]:
            record["metadata"].pop("locations")  # geometry rejected; retry without it
            status, draft = self.call("POST", "/records", body=record)
        if status not in (200, 201):
            raise RuntimeError(f"create draft failed ({status}): {draft}")
        rid = draft["id"]

        uploaded = 0
        for url in pdf_urls:
            key = os.path.basename(urllib.parse.urlparse(url).path) or "report.pdf"
            try:
                content = download(url, max_mb)
            except Exception as e:  # noqa: BLE001
                print(f"    ! could not download {url}: {e}")
                continue
            self.call("POST", f"/records/{rid}/draft/files", body=[{"key": key}])
            s, p = self.call("PUT", f"/records/{rid}/draft/files/{urllib.parse.quote(key)}/content",
                             data=content, content_type="application/octet-stream", timeout=600)
            if s not in (200, 201):
                print(f"    ! upload {key} failed ({s}): {p}")
                continue
            self.call("POST", f"/records/{rid}/draft/files/{urllib.parse.quote(key)}/commit")
            uploaded += 1

        if record["files"]["enabled"] and uploaded == 0:
            # No file made it; switch to metadata-only so the record can publish.
            record["files"]["enabled"] = False
            s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
            if s != 200:
                raise RuntimeError(f"update draft to metadata-only failed ({s}): {p}")

        status, pub = self.call("POST", f"/records/{rid}/draft/actions/publish")
        if status not in (200, 202):
            raise RuntimeError(f"publish {rid} failed ({status}): {pub}")
        return rid, uploaded


def download(url, max_mb):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as resp:
        length = int(resp.headers.get("Content-Length") or 0)
        if length > max_mb * 1024 * 1024:
            raise RuntimeError(f"{length / 1e6:.0f} MB exceeds --max-file-mb")
        with tempfile.SpooledTemporaryFile(max_size=50 * 1024 * 1024) as buf:
            total = 0
            while chunk := resp.read(1024 * 1024):
                total += len(chunk)
                if total > max_mb * 1024 * 1024:
                    raise RuntimeError("exceeds --max-file-mb")
                buf.write(chunk)
            buf.seek(0)
            return buf.read()


# --------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list-orgs", action="store_true", help="list CKAN organizations and exit")
    ap.add_argument("--org", help="CKAN organization name (see --list-orgs)")
    ap.add_argument("--query", default="", help="extra CKAN search query, e.g. 'open-file report'")
    ap.add_argument("--count", type=int, default=25, help="number of records to import")
    ap.add_argument("--no-files", action="store_true", help="metadata only; don't upload PDFs")
    ap.add_argument("--max-file-mb", type=int, default=100, help="skip PDFs larger than this")
    ap.add_argument("--dry-run", action="store_true", help="print mapped records; write nothing")
    args = ap.parse_args()

    if args.list_orgs:
        list_orgs()
        return
    if not args.org and not args.query:
        sys.exit("Pass --org (see --list-orgs) and/or --query.")

    datasets = fetch_datasets(args.org, args.query)
    print(f"{len(datasets)} matching CKAN datasets; sampling {min(args.count, len(datasets))}")
    picked = sample(datasets, args.count)

    if args.dry_run:
        for pkg in picked:
            rec = to_invenio(pkg, not args.no_files)
            print(json.dumps(rec, indent=2)[:3000])
            print(f"  PDFs: {pdf_resources(pkg, args.max_file_mb)}\n")
        return

    base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
    if not base or not token:
        sys.exit("Set INVENIO_URL and INVENIO_TOKEN.")
    inv = Invenio(base, token)

    ok = skipped = failed = 0
    for pkg in picked:
        dataset_url = f"{CKAN}/dataset/{pkg['name']}"
        if inv.already_imported(dataset_url):
            print(f"= skip (exists): {pkg['title'][:90]}")
            skipped += 1
            continue
        pdfs = [] if args.no_files else pdf_resources(pkg, args.max_file_mb)
        record = to_invenio(pkg, bool(pdfs))
        try:
            rid, n = inv.create(record, pdfs, args.max_file_mb)
            print(f"+ {rid}  ({n} file{'s' if n != 1 else ''})  {pkg['title'][:80]}")
            ok += 1
        except RuntimeError as e:
            print(f"! FAILED: {pkg['title'][:80]}\n    {e}")
            failed += 1
    print(f"\ndone: {ok} created, {skipped} skipped, {failed} failed")


if __name__ == "__main__":
    main()
