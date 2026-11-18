#!/usr/bin/env python3
"""Seed InvenioRDM with a representative sample of NMBGMR Open-file Reports from GeoInfo.

Crawls https://geoinfo.nmt.edu/publications/openfile/ (index pages + report detail pages),
samples reports evenly across the report-number range (which spans ~1946 to today),
maps each to InvenioRDM metadata (title, authors, year, abstract, NMBGMR DOI, link back
to GeoInfo), uploads the report files and publishes.

Standard library only. Polite: one request per second to geoinfo.nmt.edu.

    # Preview: print the Invenio metadata that would be created; writes nothing
    python3 scripts/seed_geoinfo.py --count 25 --dry-run

    # For real (token from Invenio: user menu > Applications > Personal access tokens)
    export INVENIO_URL=https://136-81-238-209.sslip.io
    export INVENIO_TOKEN=...
    python3 scripts/seed_geoinfo.py --count 25

Re-running is safe: reports already imported (matched on the GeoInfo URL stored as an
identifier) are skipped.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GEOINFO = "https://geoinfo.nmt.edu"
OFR_INDEX = GEOINFO + "/publications/openfile/home.cfml?ListBy=Number&From={start}"
OFR_DETAILS = GEOINFO + "/publications/openfile/details.cfml?Volume={volume}"
PUBLISHER = "New Mexico Bureau of Geology and Mineral Resources"
USER_AGENT = "invenio-infra-seed/0.2 (InvenioRDM test import)"
CRAWL_DELAY = 1.0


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
            is_json = "json" in resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if raw and is_json else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")[:2000]


_last_fetch = 0.0


def fetch_page(url):
    global _last_fetch
    wait = CRAWL_DELAY - (time.monotonic() - _last_fetch)
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        _last_fetch = time.monotonic()
        return resp.read().decode("utf-8", errors="replace")


def text(fragment):
    """HTML fragment -> plain text with collapsed whitespace."""
    fragment = re.sub(r"(?s)<(script|style).*?</\1>", "", fragment)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# --------------------------------------------------------------------------- GeoInfo crawl


def list_volumes(verbose=True):
    """All open-file report volumes that have a details page, in report-number order."""
    volumes, start = [], 0
    while True:
        page = fetch_page(OFR_INDEX.format(start=start))
        found = re.findall(r'details\.cfml\?Volume=([^"&\'>\s]+)', page)
        new = [v for v in dict.fromkeys(found) if v not in volumes]
        if verbose:
            print(f"  index From={start}: {len(new)} reports", file=sys.stderr)
        if not new:
            return volumes
        volumes += new
        start += 50


def sample(volumes, count):
    if len(volumes) <= count:
        return volumes
    step = len(volumes) / count
    return [volumes[int(i * step)] for i in range(count)]


ORG_WORDS = re.compile(
    r"\b(?:Inc|LLC|Ltd|Corp(?:oration)?|Co\.|Company|Laborator(?:y|ies)|Survey|Bureau|Department|"
    r"University|Institute|Association|Society|Consultants?|Engineers?|Services)\b", re.I)
INITIALS = re.compile(r"^(?:[A-Z][a-z]?\.?\s*-?\s*)+$")  # "R. W.", "T.D.", "J", "Ch."


def parse_authors(raw):
    """Handle 'Foster, R. W., et al.', 'G. S. Bayliss and R. R. Schwarzer',
    'Alex Rinehart, Daniel J Koning, and Stacy Timmons', 'Smith, J. and Jones, K.'"""
    raw = re.sub(r",?\s*et\.?\s*al\.?", "", raw or "")
    raw = re.sub(r"[\[(]\s*(?:eds?|editors?|comp(?:iler)?s?)\.?\s*[\])]|,?\s*\b(?:editors?|compilers?)\b", "", raw, flags=re.I)
    raw = raw.strip(" ,")
    if not raw:
        return []
    if ORG_WORDS.search(raw):
        return [{"person_or_org": {"type": "organizational", "name": raw}}]
    pieces = [p.strip() for p in re.split(r",|;|\band\b|&", raw) if p.strip()]
    pieces = [p for p in pieces if p.lower().strip(".") not in ("jr", "sr", "ii", "iii")]
    # A bare surname piece ("Koning", "Foster") means the string is "Family, Given" pairs.
    pair_mode = any(" " not in p and not INITIALS.match(p) for p in pieces)
    people = []
    for p in pieces:
        if people and "given_name" not in people[-1] and (INITIALS.match(p) or pair_mode):
            people[-1]["given_name"] = p  # "Family, Given" format
        elif pair_mode and " " not in p:
            people.append({"type": "personal", "family_name": p})
        elif " " in p:
            tokens = p.split()
            people.append({"type": "personal", "family_name": tokens[-1], "given_name": " ".join(tokens[:-1])})
        else:
            people.append({"type": "personal", "family_name": p})
    return [{"person_or_org": person} for person in people]


def parse_size(num, unit):
    mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}.get(unit.upper(), 1)
    try:
        return int(float(num) * mult)
    except ValueError:
        return 0


def parse_details(volume, page):
    url = OFR_DETAILS.format(volume=volume)
    h1 = re.search(r"(?s)<h1>(.*?)</h1>", page)
    title_m = re.search(r'(?s)<em class="smallertext">(.*?)</em>', h1.group(1)) if h1 else None
    content = page[page.find('<div id="PageContent">'):]
    authors_m = re.search(r"(?s)<p>\s*<strong>(.*?)</strong>\s*</p>", content)
    year_m = re.search(r"(?s)<p>\s*<em>\s*((?:1[89]|20)\d\d)\s*</em>", content)

    # Abstract: the <div> between the cover figure / year and the DOI/price block.
    abstract = None
    after_year = content[year_m.end():] if year_m else content
    end = min([i for i in (after_year.find('<div style="padding-top:1em;">'),
                           after_year.find('<h3')) if i >= 0] or [len(after_year)])
    head = re.sub(r"(?s)<figure.*?</figure>", "", after_year[:end])
    abs_m = re.search(r"(?s)<div>(.*)</div>", head)
    if abs_m and text(abs_m.group(1)):
        abstract = abs_m.group(1).strip()  # Invenio accepts (sanitized) HTML

    doi_m = re.search(r'https://doi\.org/(10\.\d+/[^"<\s]+)', page)

    files = []
    table = re.search(r'(?s)class="DirTable">(.*?)</table>', page)
    if table:
        for href, num, unit in re.findall(
                r'(?s)<a href="([^"]+)">[^<]*</a>.*?<td[^>]*>\s*([\d.]+)\s*<span[^>]*>\s*([KMG]?B)\s*</span>',
                table.group(1)):
            files.append({"url": urllib.parse.urljoin(GEOINFO, href), "size": parse_size(num, unit)})

    return {
        "volume": volume,
        "url": url,
        "number": f"OFR-{volume}",
        "title": text(title_m.group(1)) if title_m else f"Open-file Report {volume}",
        "authors": text(authors_m.group(1)) if authors_m else "",
        "year": year_m.group(1) if year_m else None,
        "abstract": abstract,
        "doi": doi_m.group(1) if doi_m else None,
        "files": files,
    }


# --------------------------------------------------------------------------- mapping


def to_invenio(rep, with_files):
    creators = parse_authors(rep["authors"]) or [
        {"person_or_org": {"type": "organizational", "name": PUBLISHER}}]
    meta = {
        "resource_type": {"id": "publication-report"},
        "title": f"{rep['title']} (Open-file Report {rep['volume']})",
        "publication_date": rep["year"] or "1900",
        "creators": creators,
        "publisher": PUBLISHER,
        "identifiers": [{"identifier": rep["url"], "scheme": "url"}],
        "related_identifiers": [
            {"identifier": rep["url"], "scheme": "url", "relation_type": {"id": "isvariantformof"}}],
        "subjects": [{"subject": "New Mexico"}, {"subject": "Geology"},
                     {"subject": "NMBGMR Open-file Report"}],
    }
    if rep["doi"]:
        meta["identifiers"].append({"identifier": rep["doi"], "scheme": "doi"})
    if rep["abstract"]:
        meta["description"] = rep["abstract"]
    return {
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": with_files},
        "metadata": meta,
    }


def pick_files(rep, max_mb, max_files):
    files = rep["files"]
    # Newer reports offer a *_complete.zip bundling the individual files; skip the duplicate.
    if len(files) > 1:
        files = [f for f in files if not f["url"].lower().endswith("_complete.zip")] or files
    files = [f for f in files if not f["size"] or f["size"] <= max_mb * 1024 * 1024]
    files.sort(key=lambda f: not f["url"].lower().endswith(".pdf"))  # PDFs first
    return files[:max_files]


# --------------------------------------------------------------------------- Invenio side


class Invenio:
    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.token = token

    def call(self, method, path, **kw):
        return http(method, f"{self.base}/api{path}", token=self.token, **kw)

    def check(self):
        status, payload = self.call("GET", "/user/records?size=1")
        if status != 200:
            sys.exit(f"Token check failed ({status}): {payload}")

    def find_imported(self, url):
        """The published record previously imported from this GeoInfo URL, or None."""
        q = urllib.parse.quote(f'metadata.identifiers.identifier:"{url}"')
        status, payload = self.call("GET", f"/records?q={q}&size=1")
        if status == 200 and payload["hits"]["hits"]:
            return payload["hits"]["hits"][0]
        return None

    def add_files_as_new_version(self, existing, record, files):
        """Published records are immutable; publish a new version that carries the files."""
        status, draft = self.call("POST", f"/records/{existing['id']}/versions")
        if status not in (200, 201):
            raise RuntimeError(f"new version failed ({status}): {draft}")
        rid = draft["id"]
        record = dict(record, files={"enabled": True})
        s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
        if s != 200:
            raise RuntimeError(f"update new version failed ({s}): {p}")
        return self._upload_and_publish(rid, record, files, discard_if_no_files=True)

    def upload(self, rid, f):
        key = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(f["url"]).path))
        qkey = urllib.parse.quote(key)
        try:
            req = urllib.request.Request(f["url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=600) as resp:
                content = resp.read()
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"download from GeoInfo failed: {e}") from e
        s, p = self.call("POST", f"/records/{rid}/draft/files", body=[{"key": key}])
        if s not in (200, 201):
            raise RuntimeError(f"init {key} ({s}): {p}")
        try:
            s, p = self.call("PUT", f"/records/{rid}/draft/files/{qkey}/content",
                             data=content, content_type="application/octet-stream", timeout=900)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"upload to Invenio failed ({len(content) / 1e6:.1f} MB): {e}") from e
        if s not in (200, 201):
            raise RuntimeError(f"upload {key} ({s}): {p}")
        s, p = self.call("POST", f"/records/{rid}/draft/files/{qkey}/commit")
        if s not in (200, 201):
            raise RuntimeError(f"commit {key} ({s}): {p}")
        return key

    def create(self, record, files):
        status, draft = self.call("POST", "/records", body=record)
        if status not in (200, 201):
            raise RuntimeError(f"create draft failed ({status}): {draft}")
        return self._upload_and_publish(draft["id"], record, files)

    def _upload_and_publish(self, rid, record, files, discard_if_no_files=False):
        uploaded = 0
        for f in files:
            try:
                key = self.upload(rid, f)
                print(f"    file {key} ({f['size'] / 1e6:.1f} MB)")
                uploaded += 1
            except Exception as e:  # noqa: BLE001
                print(f"    ! {f['url']}: {e}")

        if discard_if_no_files and uploaded == 0:
            self.call("DELETE", f"/records/{rid}/draft")
            raise RuntimeError("no files uploaded; discarded the new version")
        if record["files"]["enabled"] and uploaded == 0:
            record["files"]["enabled"] = False  # metadata-only so it can still publish
            s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
            if s != 200:
                raise RuntimeError(f"switch to metadata-only failed ({s}): {p}")

        status, pub = self.call("POST", f"/records/{rid}/draft/actions/publish")
        if status not in (200, 202):
            raise RuntimeError(f"publish {rid} failed ({status}): {pub}")
        return rid, uploaded


# --------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=25, help="number of reports to import")
    ap.add_argument("--volumes", help="comma-separated report numbers instead of a sample, e.g. 48,300,615")
    ap.add_argument("--no-files", action="store_true", help="metadata only; don't upload files")
    ap.add_argument("--max-file-mb", type=int, default=100, help="skip files larger than this")
    ap.add_argument("--max-files", type=int, default=5, help="max files per report")
    ap.add_argument("--dry-run", action="store_true", help="print mapped records; write nothing")
    args = ap.parse_args()

    inv = None
    if not args.dry_run:
        base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
        if not base or not token:
            sys.exit("Set INVENIO_URL and INVENIO_TOKEN (or use --dry-run).")
        inv = Invenio(base, token)
        inv.check()

    if args.volumes:
        picked = [v.strip() for v in args.volumes.split(",") if v.strip()]
    else:
        print("Listing open-file reports on GeoInfo...", file=sys.stderr)
        volumes = list_volumes()
        picked = sample(volumes, args.count)
        print(f"{len(volumes)} reports found; sampled {len(picked)}: {', '.join(picked)}", file=sys.stderr)

    ok = skipped = failed = 0
    for vol in picked:
        url = OFR_DETAILS.format(volume=vol)
        existing = inv.find_imported(url) if inv else None
        if existing and (args.no_files or existing.get("files", {}).get("enabled")):
            print(f"= OFR-{vol}: already imported")
            skipped += 1
            continue
        try:
            rep = parse_details(vol, fetch_page(url))
        except Exception as e:  # noqa: BLE001
            print(f"! OFR-{vol}: could not read GeoInfo page: {e}")
            failed += 1
            continue
        files = [] if args.no_files else pick_files(rep, args.max_file_mb, args.max_files)
        record = to_invenio(rep, bool(files))

        if args.dry_run:
            print(json.dumps(record, indent=2, ensure_ascii=False)[:2500])
            print(f"  files: {[f['url'].rsplit('/', 1)[-1] for f in files]}\n")
            ok += 1
            continue
        if existing and not files:
            print(f"= OFR-{vol}: already imported (no files to add)")
            skipped += 1
            continue
        try:
            if existing:
                rid, n = inv.add_files_as_new_version(existing, record, files)
                print(f"^ OFR-{vol} -> {inv.base}/records/{rid}  (new version, {n} file{'s' if n != 1 else ''})")
            else:
                rid, n = inv.create(record, files)
                print(f"+ OFR-{vol} -> {inv.base}/records/{rid}  ({n} file{'s' if n != 1 else ''})")
            ok += 1
        except RuntimeError as e:
            print(f"! OFR-{vol}: {e}")
            failed += 1

    verb = "previewed" if args.dry_run else "created"
    print(f"\ndone: {ok} {verb}, {skipped} skipped, {failed} failed")


if __name__ == "__main__":
    main()
