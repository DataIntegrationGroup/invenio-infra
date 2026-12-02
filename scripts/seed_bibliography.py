#!/usr/bin/env python3
"""The Bibliography of New Mexico Geology in InvenioRDM (proof of concept).

GeoInfo's Geologic Information Center keeps a bibliography of New Mexico geology, whoever
published it (https://geoinfo.nmt.edu/search/bibliography/home.cfml). This script copies it
into the repository so it can be searched, filtered and curated beside the catalog:

    harvest   read GeoInfo's bibliography search into a JSON Lines file, one citation a line
    import    file every citation in the "Bibliography of New Mexico Geology" community:
              - a Bureau publication the catalog already has (same DOI or GeoInfo page) is
                added to the community as it is;
              - anything else becomes a metadata-only, citation-only record carrying
                nmbgmr:bibliography (the citation, its GIC library copy, links), so the
                catalog's own pages can leave it out (nmbgmr_site.catalog.catalog_filter).

The two steps are separate so a harvest can be checked (and a database export from GeoInfo,
converted to the same JSON Lines, can replace it) before anything is written.

    # A year range, or one author's entries
    python3 scripts/seed_bibliography.py harvest --from-year 2020 --to-year 2025 -o bib.jsonl
    python3 scripts/seed_bibliography.py harvest --author "Kelley, Shari A." -o kelley.jsonl

    # Preview, then for real (token: user menu > Applications > Personal access tokens)
    python3 scripts/seed_bibliography.py import bib.jsonl --dry-run
    cp .env.example .env    # then set INVENIO_URL and INVENIO_TOKEN in it (or export them)
    python3 scripts/seed_bibliography.py import bib.jsonl

Re-running is safe: citations are matched on their key (nmbgmr:bibliography.key), and
existing ones are skipped (--update refreshes their metadata).

The harvest's limit: GeoInfo lists at most 500 results per search. A year over that is split
by publisher (NMBGMR, USGS, NMGS, Other), but citations with no publisher fall in none of
those, so in the busiest years (1980 onwards) some can't be reached through the form. The
harvest reports each such year; a complete copy needs an export of GeoInfo's database
(docs/nm-geology-bibliography.md).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:  # the instance image has the site package installed; a checkout has it in image/site
    from nmbgmr_site import bibliography as bib
except ImportError:
    sys.path.insert(0, str(HERE.parent / "image" / "site"))
    from nmbgmr_site import bibliography as bib

import seed_geoinfo as sg  # noqa: E402 - HTTP, polite GeoInfo fetches, the Invenio client

COMMUNITY = {
    "slug": "nm-geology-bibliography",
    "title": "Bibliography of New Mexico Geology",
    "type": "topic",
    "description": "Everything published on the geology of New Mexico, whoever published it: "
                   "the Geologic Information Center's bibliography, with Bureau publications "
                   "linked to their records here.",
    "page": """<p>The <strong>Bibliography of New Mexico Geology</strong> is kept by the Bureau's
<a href="https://geoinfo.nmt.edu/libraries/gic/home.html">Geologic Information Center</a> (GIC): the twelve
printed bibliographies of New Mexico geology through 1987, and everything since compiled directly, from
journal articles and USGS reports to New Mexico Geological Society guidebooks, abstracts and theses.</p>
<p>Bureau publications in this collection are the full records, with their files. Everything else is a
<em>citation-only</em> record: the reference, links to the publisher or DOI where there is one, and whether
the GIC library has a copy you can consult.</p>
<p>Suggestions for additions: the Geological Archives Coordinator at the Geologic Information Center.</p>""",
}

# resource type ids (image/app_data/vocabularies/resource_types.yaml)
_ABSTRACT = re.compile(r"\(abs\.?\)|abstracts? with programs|expanded abstracts|search and discovery|"
                       r"annual (?:spring )?meeting|symposium|meeting transactions|proceedings", re.I)
_THESIS = re.compile(r"\b(?:thesis|dissertation)\b", re.I)
_REPORT = re.compile(r"open-file|report|circular|professional paper|water-supply|data series|fact sheet|"
                     r"scientific investigations|bulletin of the u\.?s\.?|map series|department|"
                     r"laboratory bulletin|technical (?:report|completion)", re.I)
_REPORT_NUMBER = re.compile(r"^(?:TR|MR|OF|OFR|WRRI|TCR)[- ]?\d", re.I)  # "TR-376", "MR-33"
_EDITED = re.compile(r"ed\(s\)", re.I)
_VOLUME = re.compile(r"guidebook|field conference|special publication|special paper", re.I)
_DATA = re.compile(r"^(?:digital )?data\b|\bdata (?:for|release)\b|\bdatabase\b|^water-level data", re.I)
_MAP = re.compile(r"\bmap\b", re.I)
# A source that is only a place ("Dallas, TX", "Socorro, NM"): the citation lost its
# publisher, so there is nothing to type it by.
_PLACE = re.compile(r"^[A-Z][\w .'-]*,\s*(?:[A-Z]{2}|New Mexico|Texas|Colorado|Arizona|Utah|Oklahoma|"
                    r"California|Nevada|Wyoming|USA|Mexico)\.?$")


def resource_type(e):
    title, source, container = e.get("title") or "", e.get("source") or "", e.get("container") or ""
    where = " ".join((container, source))
    if _THESIS.search(where):
        return "publication-dissertation"
    if _ABSTRACT.search(title) or _ABSTRACT.search(where):
        return "publication-conferencepaper"
    if _MAP.search(title) and not container:
        return "image-map"
    if _DATA.search(title) or "data repository" in source.lower():
        return "dataset"
    if container:
        return "publication-section"
    # A whole edited volume ("Geology of the Jemez Region II, Kues, Barry S.; ..., ed(s)"), or
    # a whole guidebook or special publication: its pages start at 1 ("pp. 1-418") or aren't
    # given. Pages further in ("pp. 285-297") are a chapter of one.
    pages = e.get("pages") or ""
    if _EDITED.search(source) or (_VOLUME.search(source) and (not pages or pages.startswith("1-"))):
        return "publication-book"
    if _VOLUME.search(source):
        return "publication-section"
    if _REPORT.search(source) or _REPORT_NUMBER.match(e.get("volume") or ""):
        return "publication-report"
    # Anything else with a source is a journal article ("Geosphere, v. 11, no. 2"; "Lithosphere").
    if source and not _PLACE.match(source) and (e.get("volume") or e.get("issue") or e.get("pages")
                                                 or "," not in source):
        return "publication-article"
    return "publication"


def _person(family, given, role=None):
    p = {"person_or_org": {"type": "personal", "family_name": family, **({"given_name": given} if given else {})}}
    if role:
        p["role"] = {"id": role}
    return p


def to_invenio(e, today=None):
    """A citation-only record for a bibliography entry, or None for one without a year
    (InvenioRDM needs a publication date)."""
    if not e.get("year"):
        return None
    creators = [_person(f, g) for f, g in e.get("creators") or [] if f]
    if not creators:
        creators = [{"person_or_org": {"type": "organizational", "name": "Unknown author"}}]
    rtype = resource_type(e)
    meta = {
        "resource_type": {"id": rtype},
        "title": e.get("title") or e.get("citation"),
        "publication_date": e["year"],
        "creators": creators,
        "publisher": e.get("source") or e.get("container") or "Unknown publisher",
        "description": "Citation from the Bibliography of New Mexico Geology (New Mexico Bureau of Geology "
                       "and Mineral Resources, Geologic Information Center). This repository has no files "
                       "for it: " + e.get("citation", ""),
    }
    identifiers = []
    # DOIs go in identifiers rather than pids: the record isn't the DOI's landing page, and
    # the bibliography lists some works twice (one DOI, two citations).
    if e.get("doi"):
        identifiers.append({"identifier": e["doi"], "scheme": "doi"})
    if e.get("url"):
        identifiers.append({"identifier": e["url"], "scheme": "url"})
    if e.get("isbn") and sg.valid_isbn(e["isbn"]):
        identifiers.append({"identifier": e["isbn"], "scheme": "isbn"})
    if identifiers:
        meta["identifiers"] = identifiers
    editors = [_person(f, g, "editor") for f, g in bib.split_authors(e.get("editors")) if f]
    if editors:
        meta["contributors"] = editors

    record_bib = {k: e.get(k) for k in ("key", "citation", "container", "editors", "source", "volume",
                                        "issue", "pages", "in_gic", "abstract_url", "purchase_url")}
    record_bib["harvested"] = e.get("harvested") or (today or date.today()).isoformat()
    cf = {"nmbgmr:bibliography": {k: v for k, v in record_bib.items() if v not in (None, "")}}
    counties = sg.counties_in_text(e.get("title") or "")
    if counties:
        cf["nmbgmr:counties"] = counties
    if rtype == "publication-article":
        cf["journal:journal"] = {k: v for k, v in {"title": e["source"], "volume": e.get("volume"),
                                                   "issue": e.get("issue"), "pages": e.get("pages")}.items() if v}
    return {
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": False},
        "metadata": meta,
        "custom_fields": cf,
    }


# ---------------------------------------------------------------------------- harvest

def _search_all(log, **query):
    """Every citation one search returns (up to bib.SEARCH_CAP), and the total found."""
    page = sg.fetch_page(bib.search_url(**query))
    total, rows = bib.parse_page(page)
    for start in range(1 + bib.PAGE_SIZE, min(total, bib.SEARCH_CAP) + 1, bib.PAGE_SIZE):
        rows += bib.parse_page(sg.fetch_page(bib.search_url(start=start, **query)))[1]
    log(f"  {query}: {total} found, {len(rows)} read")
    return total, rows


def harvest_year(year, log=print):
    """(citations, note): a year's citations; the note says what couldn't be reached.

    A year over the 500-result cap is read three ways and combined (harvest() drops repeats
    by key): its first 500 citations (sorted by author, so they include citations with no
    publisher, which no publisher search returns), then each publisher's."""
    total, rows = _search_all(log, year=year)
    if total < bib.SEARCH_CAP:
        return rows, None
    for publisher in bib.PUBLISHERS:
        n, more = _search_all(log, year=year, publisher=publisher)
        rows += more
        if n >= bib.SEARCH_CAP:
            log(f"  ! {year} {publisher}: over {bib.SEARCH_CAP}; only the first {bib.SEARCH_CAP} read")
    unique = len({e["key"] for e in rows})
    return rows, (f"{year}: over {bib.SEARCH_CAP} citations; read {unique} (the first {bib.SEARCH_CAP} by author, "
                  "then by publisher). Citations with no publisher after the first 500 are not reachable "
                  "through the search form.")


def harvest(args):
    out = Path(args.out)
    seen = set()
    if out.exists() and not args.overwrite:
        seen = {json.loads(line)["key"] for line in out.read_text().splitlines() if line.strip()}
    notes, written = [], 0
    with out.open("w" if args.overwrite else "a") as fh:
        def keep(rows):
            nonlocal written
            for e in bib.best_copies(rows):  # repeated citations: the copy with the DOI
                if e["key"] in seen:
                    continue
                seen.add(e["key"])
                e["harvested"] = date.today().isoformat()
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
                written += 1

        if args.author:
            _, rows = _search_all(print, author=bib.query_name(args.author))
            keep(bib.pick_entries(rows, args.author))
        else:
            for year in range(args.from_year, args.to_year + 1):
                print(f"{year}")
                rows, note = harvest_year(year)
                before = written
                keep(rows)
                print(f"  {year}: {written - before} new citations")
                fh.flush()
                if note:
                    notes.append(note)
    print(f"\n{written} new citations written to {out} ({len(seen)} in the file)")
    for n in notes:
        print("  gap:", n)


# ---------------------------------------------------------------------------- import

def _search_one(inv, q):
    status, payload = inv._call_retry("GET", f"/records?q={urllib.parse.quote(q)}&size=5")
    if status != 200:
        raise sg.LookupFailed(f"search failed ({status}): {str(payload)[:200]}")
    return payload["hits"]["hits"]


def find_citation(inv, e):
    """The citation-only record for this citation: by its key, else by its exact citation
    text. A parser fix can change a citation's title or venue and so its key; the citation
    as GeoInfo prints it doesn't change, so --update still finds (and re-keys) the record
    instead of creating a second one."""
    hits = _search_one(inv, f'custom_fields.nmbgmr\\:bibliography.key:"{e["key"]}"')
    if hits:
        return hits[0]
    citation = e.get("citation") or ""
    if not citation:
        return None
    phrase = citation.replace("\\", "\\\\").replace('"', '\\"')
    for h in _search_one(inv, f'custom_fields.nmbgmr\\:bibliography.citation:"{phrase}"'):
        if ((h.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("citation") == citation:
            return h
    return None


def _is_citation_only(hit):
    return bool(((hit.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("key"))


def import_file(args):
    entries, dupes = {}, 0
    for line in Path(args.file).read_text().splitlines():
        if line.strip():
            e = json.loads(line)
            dupes += e["key"] in entries
            entries.setdefault(e["key"], e)
    entries = list(entries.values())[: args.limit or None]
    print(f"{len(entries)} citations ({dupes} repeated in the file, skipped)")

    if args.dry_run:
        kinds = {}
        for e in entries:
            rec = to_invenio(e)
            kind = "catalog (Bureau)" if bib.is_bureau(e) else (rec["metadata"]["resource_type"]["id"] if rec else "no year")
            kinds[kind] = kinds.get(kind, 0) + 1
        for k, n in sorted(kinds.items(), key=lambda kv: -kv[1]):
            print(f"  {n:6d}  {k}")
        sample = next((to_invenio(e) for e in entries if not bib.is_bureau(e) and to_invenio(e)), None)
        if sample:
            print(json.dumps(sample, indent=2, ensure_ascii=False))
        return

    base, token = sg.os.environ.get("INVENIO_URL"), sg.os.environ.get("INVENIO_TOKEN")
    if not base or not token:
        sys.exit("set INVENIO_URL and INVENIO_TOKEN in .env or the environment (or use --dry-run)")
    inv = sg.Invenio(base, token, fulltext=False)
    inv.check()
    print("community:", inv.ensure_community(COMMUNITY))
    counts = {"filed": 0, "created": 0, "updated": 0, "exists": 0, "no year": 0, "failed": 0, "not in catalog": 0}
    for i, e in enumerate(entries, 1):
        label = f"[{i}/{len(entries)}] {e['year']} {e['title'][:70]}"
        try:
            if bib.is_bureau(e):
                existing = inv.find_imported(e["url"], e["doi"] or None)
                # A citation-only record made for this Bureau publication on an earlier run
                # carries the same URL: that is not a catalog record, so update it below.
                if existing and not _is_citation_only(existing):
                    inv.add_to_communities(existing["id"], [COMMUNITY["slug"]])
                    counts["filed"] += 1
                    print(f"{label}: catalog record {existing['id']}")
                    continue
                counts["not in catalog"] += 1  # a Bureau publication not imported yet: cite it
            record = to_invenio(e)
            if record is None:
                counts["no year"] += 1
                print(f"{label}: no year, skipped")
                continue
            existing = find_citation(inv, e)
            if existing and args.update:
                inv.update_metadata(existing, record)
                counts["updated"] += 1
                print(f"{label}: updated {existing['id']}")
            elif existing:
                counts["exists"] += 1
            else:
                rid, _ = inv.create(record, [])
                inv.add_to_communities(rid, [COMMUNITY["slug"]])
                counts["created"] += 1
                print(f"{label}: created {rid}")
        except Exception as ex:  # noqa: BLE001 - one bad citation shouldn't stop the run
            counts["failed"] += 1
            print(f"{label}: ! {ex}")
    print("\n" + ", ".join(f"{k}: {v}" for k, v in counts.items()))


def main(argv=None):
    try:  # INVENIO_URL/INVENIO_TOKEN from <repo>/.env (scripts/envfile.py; absent in the import job)
        import envfile
        envfile.load()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    h = sub.add_parser("harvest", help="read GeoInfo's bibliography into a JSON Lines file")
    h.add_argument("-o", "--out", required=True)
    h.add_argument("--from-year", type=int, default=date.today().year - 1)
    h.add_argument("--to-year", type=int, default=date.today().year)
    h.add_argument("--author", help="one author's citations instead of a year range")
    h.add_argument("--overwrite", action="store_true", help="start the file over instead of adding to it")
    i = sub.add_parser("import", help="file the citations of a JSON Lines file into InvenioRDM")
    i.add_argument("file")
    i.add_argument("--dry-run", action="store_true", help="count and show a sample record; write nothing")
    i.add_argument("--update", action="store_true", help="refresh citation-only records imported earlier")
    i.add_argument("--limit", type=int, default=0, help="only the first N citations")
    args = ap.parse_args(argv)
    if args.command == "harvest":
        harvest(args)
    else:
        import_file(args)


if __name__ == "__main__":
    main()
