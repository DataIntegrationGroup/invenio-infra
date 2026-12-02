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
import html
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


def also_printed(citations):
    """The record's note on a work's other printings (an "other" additional description)."""
    items = "".join(f"<li>{html.escape(c)}</li>" for c in citations if c)
    return {"type": {"id": "other"}, "description": f"<p>{ALSO_PRINTED}</p><ul>{items}</ul>"}


ALSO_PRINTED = "Also printed in:"


def to_invenio(e, today=None, others=()):
    """A citation-only record for a bibliography entry, or None for one without a year
    (InvenioRDM needs a publication date). ``others``: other printings of the same work
    (bibliography.group_printings), listed on the record with their DOIs and links."""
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
    for o in others:
        for value, scheme in ((o.get("doi"), "doi"), (o.get("url"), "url")):
            if value and {"identifier": value, "scheme": scheme} not in identifiers:
                identifiers.append({"identifier": value, "scheme": scheme})
    if identifiers:
        meta["identifiers"] = identifiers
    editors = [_person(f, g, "editor") for f, g in bib.split_authors(e.get("editors")) if f]
    if editors:
        meta["contributors"] = editors
    if others:
        meta["additional_descriptions"] = [also_printed(o.get("citation") for o in others)]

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
        groups = bib.group_printings(entries)
        print(f"{len(groups)} works: {len(entries) - len(groups)} citations are another printing of a work "
              "and go on its record")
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
    counts = {"filed": 0, "created": 0, "updated": 0, "exists": 0, "no year": 0, "failed": 0,
              "not in catalog": 0, "printings merged": 0, "duplicates left": 0}
    groups = bib.group_printings(entries)
    for i, group in enumerate(groups, 1):
        e, others = group[0], group[1:]
        label = f"[{i}/{len(groups)}] {e['year']} {e['title'][:70]}" + (f" (+{len(others)} printing)" if others else "")
        counts["printings merged"] += len(others)
        try:
            catalog = None
            for b in (x for x in group if bib.is_bureau(x)):
                found = inv.find_imported(b["url"], b["doi"] or None)
                # A citation-only record made on an earlier run carries the same URL: that
                # is not a catalog record.
                if found and not _is_citation_only(found):
                    catalog = found
                    break
            # Citation-only records already made for any printing of this work.
            made = {}
            for x in group:
                h = find_citation(inv, x)
                if h:
                    made.setdefault(h["id"], h)
            if catalog:
                inv.add_to_communities(catalog["id"], [COMMUNITY["slug"]])
                counts["filed"] += 1
                print(f"{label}: catalog record {catalog['id']}")
                extra = list(made.values())
                if extra:
                    counts["duplicates left"] += len(extra)
                    print(f"    citation-only copies of it: {', '.join(made)} (scripts/seed_bibliography.py dedupe)")
                continue
            if any(bib.is_bureau(x) for x in group):
                counts["not in catalog"] += 1  # a Bureau publication not imported yet: cite it
            record = to_invenio(e, others=others)
            if record is None:
                counts["no year"] += 1
                print(f"{label}: no year, skipped")
                continue
            if made:
                keep = sorted(made.values(), key=lambda h: h["created"])[0]
                if len(made) > 1:
                    counts["duplicates left"] += len(made) - 1
                    print(f"    printings imported separately: {', '.join(made)} (scripts/seed_bibliography.py dedupe)")
                if args.update:
                    inv.update_metadata(keep, record)
                    counts["updated"] += 1
                    print(f"{label}: updated {keep['id']}")
                else:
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


def _record_work_key(h):
    md = h.get("metadata") or {}
    first = ((md.get("creators") or [{}])[0].get("person_or_org") or {})
    family = first.get("family_name") or (first.get("name") or "").split(",")[0]
    return bib.work_key_of(family, md.get("publication_date"), md.get("title"))


def _rank(h):
    """Which citation-only record of a work to keep: one with a DOI, a link, then the oldest."""
    ids = (h.get("metadata") or {}).get("identifiers") or []
    return (not any(i.get("scheme") == "doi" for i in ids), not ids, h["created"])


def _type(h):
    return ((h.get("metadata") or {}).get("resource_type") or {}).get("id")


_SAME_KIND = {frozenset({"publication-section", "publication-conferencepaper"})}  # a proceedings paper


def compatible(a, b):
    """Whether two records' types allow them to be one work. A generic "publication" says
    nothing, and a proceedings paper parses as either a section or a conference paper;
    otherwise the kinds must agree: a thesis and the talk on it, or a magazine article and
    an abstract with its title, are two works."""
    return a == b or "publication" in (a, b) or frozenset({a, b}) in _SAME_KIND


def plan_dedupe(citation_only, catalog_by_work):
    """[(keep, [extra, ...], reason)]: citation-only records that are the same work as a
    catalog record (keep = the catalog record) or as each other (keep = _rank's first).

    The same work means the same first author, year and title (work_key) and compatible
    types: "Critical Minerals in New Mexico" (McLemore, 2023) is both an NMGS talk and an
    Earth Matters issue."""
    groups = {}
    for h in citation_only:
        groups.setdefault(_record_work_key(h), []).append(h)
    plan = []
    for wk, hits in groups.items():
        catalog = catalog_by_work.get(wk)
        if catalog:
            same = [h for h in hits if compatible(_type(h), _type(catalog))]
            if same:
                plan.append((catalog, same, "catalog"))
            hits = [h for h in hits if h not in same]
        hits = sorted(hits, key=_rank)
        while len(hits) > 1:
            keep, rest = hits[0], hits[1:]
            same = [h for h in rest if compatible(_type(h), _type(keep))]
            if same:
                plan.append((keep, same, "printing"))
            hits = [h for h in rest if h not in same]
    return plan


def _printed_in(h):
    """The citations listed in a record's "Also printed in:" note."""
    for d in (h.get("metadata") or {}).get("additional_descriptions") or []:
        if ALSO_PRINTED in (d.get("description") or ""):
            return [html.unescape(c) for c in re.findall(r"<li>(.*?)</li>", d["description"], re.S)]
    return []


def plan_listed(citation_only, planned=()):
    """[(keep, [extra, ...], "listed")]: records with the same citation as another, or whose
    exact citation another record already lists under "Also printed in:". The import grouped them as one work; a later title fix
    can make their titles differ, so work_key no longer pairs them, but the citation as
    GeoInfo prints it is the same. ``planned``: ids already in another plan."""
    by_citation = {}
    for h in citation_only:
        c = ((h.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("citation")
        if c:
            by_citation.setdefault(c, []).append(h)
    taken, plan = set(planned), []
    # The same citation on two records (one created twice): keep the one that lists other
    # printings, else _rank's first. The types can differ if only one was retyped since.
    for c, hits in by_citation.items():
        hits = [h for h in hits if h["id"] not in taken]
        if len(hits) > 1:
            hits = sorted(hits, key=lambda h: (not _printed_in(h), _rank(h)))
            plan.append((hits[0], hits[1:], "listed"))
            taken.update(h["id"] for h in hits)
    for keep in citation_only:
        if keep["id"] in taken:
            continue
        extras = [x for c in _printed_in(keep) for x in by_citation.get(c, [])
                  if x["id"] != keep["id"] and x["id"] not in taken]
        if extras:
            plan.append((keep, extras, "listed"))
            taken.update(x["id"] for x in extras)
            taken.add(keep["id"])
    return plan


def _catalog_match(inv, h):
    """A catalog record (not citation-only) of the same work as citation-only record h."""
    title = (h["metadata"].get("title") or "").replace("\\", "\\\\").replace('"', '\\"')
    q = f'metadata.title:"{title}" AND NOT _exists_:custom_fields.nmbgmr\\:bibliography.key'
    for c in _search_one(inv, q):
        if _record_work_key(c) == _record_work_key(h):
            return c
    return None


def dedupe(args):
    """Merge citation-only records that are the same work (printings of one abstract), and
    remove those duplicating a catalog record: the kept record lists the other printings,
    the others are deleted with a tombstone (removal reason "duplicate") pointing at it."""
    base, token = sg.os.environ.get("INVENIO_URL"), sg.os.environ.get("INVENIO_TOKEN")
    if not base or not (token or args.dry_run):
        sys.exit("set INVENIO_URL and INVENIO_TOKEN in .env or the environment")
    inv = sg.Invenio(base, token, fulltext=False)
    records = inv.search_all("_exists_:custom_fields.nmbgmr\\:bibliography.key")
    print(f"{len(records)} citation-only records")
    catalog = {}
    for i, h in enumerate(records, 1):
        if i % 200 == 0:
            print(f"  checked {i} against the catalog", flush=True)
        try:
            c = _catalog_match(inv, h)
        except sg.LookupFailed as e:  # a title the search can't take: leave the record as it is
            print(f"  ! catalog check of {h['id']} failed, skipped: {str(e)[:120]}")
            continue
        if c:
            catalog[_record_work_key(h)] = c
    plan = plan_dedupe(records, catalog)
    planned = {h["id"] for k, xs, _ in plan for h in [k, *xs]}
    plan += plan_listed(records, planned)
    extra = sum(len(x) for _, x, _ in plan)
    print(f"{len(plan)} works with duplicates: {extra} records to remove "
          f"({sum(len(x) for _, x, r in plan if r == 'catalog')} duplicating a catalog record)")
    removed = 0
    for keep, extras, reason in plan:
        print(f"keep {keep['id']}  {keep['metadata']['title'][:70]}")
        for x in extras:
            print(f"    remove {x['id']}  {(x['custom_fields']['nmbgmr:bibliography'].get('citation') or '')[:110]}")
        if args.dry_run:
            continue
        if reason == "printing":  # "listed": the kept record names them already
            cites = [(x["custom_fields"]["nmbgmr:bibliography"].get("citation")) for x in extras]
            ids = [i for x in extras for i in (x["metadata"].get("identifiers") or [])]

            def mutate(draft, cites=cites, ids=ids):
                md = draft["metadata"]
                descs = [d for d in md.get("additional_descriptions") or []
                         if ALSO_PRINTED not in (d.get("description") or "")]
                old = re.findall(r"<li>(.*?)</li>", next((d["description"] for d in md.get("additional_descriptions") or []
                                                          if ALSO_PRINTED in (d.get("description") or "")), ""))
                md["additional_descriptions"] = descs + [also_printed(
                    list(dict.fromkeys([html.unescape(c) for c in old] + [c for c in cites if c])))]
                have = md.get("identifiers") or []
                md["identifiers"] = have + [i for i in ids if i not in have]

            ok, msg = inv._edit_in_place(keep["id"], mutate)
            if not ok:
                print(f"    ! could not add the printings to {keep['id']}: {msg}; nothing removed")
                continue
        for x in extras:
            st, p = inv.call("DELETE", f"/records/{x['id']}/delete", body={
                "removal_reason": {"id": "duplicate"},
                "note": f"Same work as {keep['id']} (Bibliography of New Mexico Geology).",
                "is_visible": True,
            })
            if st in (200, 202, 204):
                removed += 1
            else:
                print(f"    ! delete {x['id']} failed ({st}): {str(p)[:200]}")
    print(f"\n{'would remove' if args.dry_run else 'removed'} {extra if args.dry_run else removed} records")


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
    d = sub.add_parser("dedupe", help="merge citation-only records of the same work; remove copies of catalog records")
    d.add_argument("--dry-run", action="store_true", help="list what would be merged and removed; change nothing")
    args = ap.parse_args(argv)
    if args.command == "harvest":
        harvest(args)
    elif args.command == "dedupe":
        dedupe(args)
    else:
        import_file(args)


if __name__ == "__main__":
    main()
