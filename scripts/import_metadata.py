#!/usr/bin/env python3
"""Create InvenioRDM drafts from DOIs (DataCite metadata) or MARCXML, in bulk.

The site's "Import metadata" page (+ > Import metadata, /uploads/import) does the same for one
DOI or one MARCXML file at a time; this script is for lists and large catalog exports. The
mapping is shared: image/site/nmbgmr_site/metadata_import.py.

    # Preview: print the drafts as JSON, write nothing (no token needed)
    python3 scripts/import_metadata.py --dry-run 10.58799/OFR-437
    python3 scripts/import_metadata.py --dry-run catalog-export.xml

    # Create drafts and file them for a community's review
    python3 scripts/import_metadata.py --community nmbgmr 10.5066/P9ABCDEF https://doi.org/10.1130/GES01234.1
    python3 scripts/import_metadata.py --community nmbgmr --dois-file dois.txt
    python3 scripts/import_metadata.py --community nm-geology-bibliography catalog-export.xml

A source is a DOI (bare or as a doi.org link), a MARCXML file, or an http(s) URL of a MARCXML
document (an OAI-PMH ListRecords page with metadataPrefix=marcxml works). INVENIO_URL and
INVENIO_TOKEN come from the environment or <repo>/.env (scripts/envfile.py).

Drafts are never published here. With --community they are filed for that community's
review; --submit also submits them, which needs every required field (and files, unless
--metadata-only) to be valid. A DOI that a published record already has is skipped.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
try:  # the instance image has the site package installed; a checkout has it in image/site
    from nmbgmr_site import metadata_import as mi
except ImportError:
    sys.path.insert(0, str(REPO / "image" / "site"))
    from nmbgmr_site import metadata_import as mi

USER_AGENT = "nmbgmr-invenio-import-metadata/1.0"


def cfg_lists(path=REPO / "image" / "invenio.cfg"):
    """NMBGMR_SERIES and NM_COUNTIES from invenio.cfg (plain literals), without importing it."""
    out = {"NMBGMR_SERIES": [], "NM_COUNTIES": []}
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return out
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], "id", None) in out:
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return out


def classify(source):
    """'doi', 'file' or 'url' for a command-line source."""
    if Path(source).is_file():
        return "file"
    if mi.normalize_doi(source) and (source.strip().startswith("10.") or "doi.org/" in source
                                     or source.lower().startswith("doi:")):
        return "doi"
    if source.startswith(("http://", "https://")):
        return "url"
    raise SystemExit(f"Not a DOI, a file or a URL: {source}")


def read_dois(path):
    """DOIs from a text file, one per line; blank lines and lines starting with # skipped."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(mi.MAX_XML_BYTES + 1)


def drafts_for(sources, kw, log=print):
    """[(source label, draft)] for every source; failures are logged and skipped."""
    out = []
    for src in sources:
        kind = classify(src)
        try:
            if kind == "doi":
                out.append((src, mi.from_datacite(mi.fetch_doi(src), **kw)))
            else:
                data = Path(src).read_bytes() if kind == "file" else fetch(src)
                recs = mi.from_marcxml(data, **kw)
                out += [(f"{src} #{i + 1}", d) for i, d in enumerate(recs)]
                if not recs:
                    log(f"  ! {src}: no MARC records")
        except mi.NotFound:
            log(f"  ! {src}: no DataCite or Crossref metadata")
        except (urllib.error.URLError, OSError, ValueError, SyntaxError) as e:
            log(f"  ! {src}: {e}")
    return out


class Api:
    def __init__(self, base, token):
        self.base, self.token = base.rstrip("/"), token

    def call(self, method, path, body=None):
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Authorization": f"Bearer {self.token}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}/api{path}", data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw.decode(errors="replace")[:500]

    def existing(self, doi):
        q = urllib.parse.quote('pids.doi.identifier:"{}"'.format(doi.replace('"', '\\"')))
        status, p = self.call("GET", f"/records?q={q}&size=1")
        hits = p.get("hits", {}).get("hits", []) if status == 200 else []
        return hits[0]["id"] if hits else None

    def community_id(self, slug):
        status, p = self.call("GET", f"/communities/{urllib.parse.quote(slug)}")
        if status != 200:
            raise SystemExit(f"Community {slug!r} not found ({status}): {p}")
        return p["id"]


def run(args):
    lists = cfg_lists()
    kw = {"series": lists["NMBGMR_SERIES"], "counties": lists["NM_COUNTIES"], "metadata_only": args.metadata_only}
    sources = list(args.sources) + (read_dois(args.dois_file) if args.dois_file else [])
    if not sources:
        raise SystemExit("Nothing to import: give DOIs, MARCXML files or URLs (or --dois-file).")
    drafts = drafts_for(sources, kw)
    if args.dry_run:
        for label, d in drafts:
            print(f"# {label}")
            print(json.dumps(d, indent=2, ensure_ascii=False))
        print(f"{len(drafts)} drafts (dry run, nothing written)", file=sys.stderr)
        return 0
    base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
    if not (base and token):
        raise SystemExit("Set INVENIO_URL and INVENIO_TOKEN (or use --dry-run).")
    api = Api(base, token)
    cid = api.community_id(args.community) if args.community else None
    created = skipped = failed = 0
    for label, d in drafts:
        title = d["metadata"].get("title", "(no title)")[:80]
        doi = (d["pids"].get("doi") or {}).get("identifier")
        if doi and (rid := api.existing(doi)):
            print(f"  = {label}: {doi} is already {base}/records/{rid}")
            skipped += 1
            continue
        status, p = api.call("POST", "/records", d)
        if status not in (200, 201):
            print(f"  ! {label}: create failed ({status}): {p}")
            failed += 1
            continue
        rid = p["id"]
        note = [f"{base}/uploads/{rid}"]
        if p.get("errors"):
            note.append("check: " + ", ".join(sorted({e.get("field", "?") for e in p["errors"]})))
        if cid:
            s2, p2 = api.call("PUT", f"/records/{rid}/draft/review",
                              {"receiver": {"community": cid}, "type": "community-submission"})
            note.append(f"filed for {args.community}" if s2 in (200, 201) else f"review request failed ({s2}): {p2}")
            if args.submit and s2 in (200, 201):
                s3, p3 = api.call("POST", f"/records/{rid}/draft/actions/submit-review",
                                  {"payload": {"content": f"Imported from {label}.", "format": "html"}})
                note.append("submitted" if s3 in (200, 202) else f"submit failed ({s3}): {p3}")
        print(f"  + {title}: " + "; ".join(note))
        created += 1
    print(f"{created} created, {skipped} already present, {failed} failed")
    return 1 if failed else 0


def main(argv=None):
    try:  # INVENIO_URL/INVENIO_TOKEN from <repo>/.env
        import envfile
        envfile.load()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", help="DOIs, MARCXML files or MARCXML URLs")
    ap.add_argument("--dois-file", help="a text file of DOIs, one per line")
    ap.add_argument("--community", help="community slug to file the drafts for review in")
    ap.add_argument("--submit", action="store_true", help="also submit each draft for review (needs --community)")
    ap.add_argument("--with-files", dest="metadata_only", action="store_false",
                    help="drafts expect files (default: metadata-only, so they save and submit without)")
    ap.add_argument("--dry-run", action="store_true", help="print the drafts as JSON; write nothing")
    args = ap.parse_args(argv)
    if args.submit and not args.community:
        ap.error("--submit needs --community")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
