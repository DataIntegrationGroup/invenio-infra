#!/usr/bin/env python3
"""Parity check: GeoInfo publications vs the Invenio repository, as an interactive HTML report.

Lists every publication GeoInfo has in each series the importer covers: the numbered series
from their indexes (Open-file Reports, Bulletins, Circulars, Memoirs, Open-file and GM
Geologic Maps, water reports, Resource Maps, Argon reports, Scenic Trips, Decision-Makers
guides), and the rest from the importer's own lists (New Mexico Geology articles, Lite
Geology and Earth Matters issues, Isochron/West papers, Mineral Symposium abstracts). It
reads every record from the Invenio REST API, matches them (GeoInfo URL stored as an
identifier, else series + number) and checks:

    missing      on GeoInfo, not in Invenio
    duplicate    more than one Invenio record for one publication
    extra        Invenio record from GeoInfo whose number isn't in the GeoInfo index
    title        titles differ (after normalizing case, punctuation, "(Bulletin 29)")
    year         publication years differ; "undated" when Invenio has a year range
    authors      different author surnames
    no_files     GeoInfo offers a download, Invenio has no files
    doi          DOI on GeoInfo missing or different in Invenio (--deep; always for the
                 journal and symposium, whose lists carry the DOI)
    unlisted     a Bulletin, Circular or Memoir page GeoInfo has but its index omits (out of
                 print, no download), and whether Invenio has it            (--unlisted)
    files        number of files differs (GeoInfo vs Invenio, not counting covers) (--deep)
    no_region    not on the map (no region of interest); informational

Quick mode reads only the series index pages (~30 requests). --deep also reads each
publication's page (one request per second, ~25 minutes for the full catalog) and caches
them in --cache, so later runs only fetch what's new.

    python3 scripts/parity_check.py                       # quick, report in parity-report.html
    python3 scripts/parity_check.py --deep                # + DOIs and file lists
    python3 scripts/parity_check.py --series ofr,bulletin --out /tmp/parity.html

Standard library only. INVENIO_URL (default: the Terraform output or the live site) and
optionally INVENIO_TOKEN (to include records only an admin can see).
"""

import argparse
import datetime
import difflib
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seed_geoinfo as geo  # noqa: E402  (series config, polite fetching, page parsers)

DEFAULT_URL = "https://136-81-238-209.sslip.io"
SERIES_BY_NAME = {v["cf_series"]: k for k, v in geo.SERIES.items()}

# ---------------------------------------------------------------------------- GeoInfo


def fetch(url, tries=4):
    """geo.fetch_page (polite: one request a second) with retries for dropped connections."""
    for attempt in range(tries):
        try:
            return geo.fetch_page(url)
        except Exception as e:  # noqa: BLE001
            if attempt == tries - 1:
                raise
            wait = 5 * (attempt + 1)
            print(f"    ! {url}: {e}; retrying in {wait} s", file=sys.stderr)
            time.sleep(wait)


def crawl_index(series_key):
    """Every publication in a series index: {number: {title, authors, year, free, url}}."""
    s = geo.SERIES[series_key]
    link = re.compile(s["link"])
    out, start = {}, 0
    while True:
        page = fetch(s["index"].format(start=start))
        rows = re.split(r"(?i)<tr\b", page)
        new = 0
        for row in rows:
            title_m = None
            for m in re.finditer(r'(?s)<strong>\s*<a href="([^"]+)"[^>]*>(.*?)</a>\s*</strong>(.*)', row):
                if link.search(f'href="{m.group(1)}"'):  # monograph patterns include href="..."
                    title_m = m
                    break
            numbers = [n for n in dict.fromkeys(link.findall(row))]
            if not numbers:
                continue
            number = link.search(f'href="{title_m.group(1)}"').group(1) if title_m else numbers[0]
            if number in out:
                continue
            rest = geo.text(title_m.group(3)) if title_m else geo.text(row)
            year = re.search(r",\s*((?:1[89]|20)\d\d)\s*(?:[,.]|$)", rest)
            authors = rest[:year.start()].strip(" ,") if year else ""
            out[number] = {
                "number": number,
                "title": geo.text(title_m.group(2)) if title_m else "",
                "authors": authors,
                "year": year.group(1) if year else None,
                "free": "free download" in row.lower(),
                "url": s["details"].format(number=number),
            }
            new += 1
        print(f"  {series_key} index From={start}: {new}", file=sys.stderr)
        if not new or s.get("paged", True) is False:
            return out
        start += s.get("step", 50)


def list_source(series_key):
    """Series without a numbered index (journal, magazines, Isochron/West, Mineral Symposium):
    every item from the importer's own list, in the shape crawl_index returns, plus its DOI
    where the list has one."""
    if series_key == "nmg":
        items = geo.nmg_articles()
    elif series_key == "iw":
        items = geo.iw_articles()
    elif series_key == "nmms":
        items = geo.nmms_abstracts()
    elif geo.SERIES[series_key].get("magazine"):
        # The issue's title and authors are put together from its articles, as on import.
        items = {n: geo.fetch_magazine_issue(series_key, n) for n in geo.magazine_issues(series_key)}
    else:
        raise ValueError(f"{series_key}: no list")
    out = {}
    for number, a in items.items():
        url = a.get("url") or a.get("pdf")
        out[number] = {"number": number, "title": a.get("title") or "", "authors": a.get("authors") or "",
                       "year": a.get("year"), "free": bool(a.get("pdf") or a.get("files")), "url": url,
                       "doi": a.get("doi")}
    print(f"  {series_key} list: {len(out)}", file=sys.stderr)
    return out


def source_index(series_key):
    return crawl_index(series_key) if geo.SERIES[series_key].get("index") else list_source(series_key)


# Series whose GeoInfo index lists only what's for sale or downloadable: their out-of-print
# numbers still have a page at the details URL (Bulletin 1, 1909: "Out of Print").
UNLISTED_SERIES = ("bulletin", "circular", "memoir")


def unlisted_pages(series_key, index):
    """Numbers from 1 to the index's highest that the index omits but GeoInfo has a page for:
    {number: index-shaped entry}. One request a number (a 404 means no such publication)."""
    nums = [int(m.group()) for n in index for m in [re.match(r"\d+", n)] if m]
    out = {}
    for n in range(1, max(nums or [0]) + 1):
        if str(n) in index:
            continue
        url = geo.SERIES[series_key]["details"].format(number=n)
        try:
            page = geo.fetch_page(url)
        except Exception:  # noqa: BLE001 - 404: no publication with this number
            continue
        parsed = geo.parse_monograph(str(n), page)
        out[str(n)] = {"number": str(n), "title": parsed.get("title") or "", "authors": parsed.get("authors") or "",
                       "year": parsed.get("year"), "free": bool(geo.parse_files(page)), "url": url,
                       "unlisted": True}
    print(f"  {series_key}: {len(out)} pages not in the index", file=sys.stderr)
    return out


def load_cache(path):
    try:
        with open(path) as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return {}


def save_cache(path, cache):
    tmp = path + ".tmp"
    with open(tmp, "w") as fp:
        json.dump(cache, fp)
    os.replace(tmp, path)


def deep_details(series_key, pub, cache, refresh, cache_path):
    """Title, year, authors, DOI and file list from the publication's own page (cached)."""
    url = pub["url"]
    if not geo.SERIES[series_key].get("index"):
        # Listed series: the list is the source; their URLs are often PDFs, not pages.
        return {"title": pub["title"], "year": pub["year"], "authors": pub["authors"], "doi": pub.get("doi"),
                "files": []}
    if url in cache and not refresh:
        return cache[url]
    try:
        page = fetch(url)
        parser = {"water": geo.parse_water, "argon": geo.parse_argon}.get(geo.SERIES[series_key].get("parser"))
        parsed = (parser or (geo.parse_ofr if series_key in ("ofr", "ofgm") else geo.parse_monograph))(pub["number"], page)
        d = {
            "title": parsed.get("title"),
            "year": parsed.get("year"),
            "authors": parsed.get("authors"),
            "doi": geo.parse_doi(page),
            "files": [{"name": urllib.parse.unquote(f["url"].rsplit("/", 1)[-1]), "size": f["size"], "url": f["url"]}
                      for f in geo.parse_files(page)],
            "fetched": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        }
    except Exception as e:  # noqa: BLE001 - report it, keep going
        d = {"error": f"{e.__class__.__name__}: {e}"[:300]}
    cache[url] = d
    if len(cache) % 25 == 0:
        save_cache(cache_path, cache)
    return d


# ---------------------------------------------------------------------------- Invenio


def invenio_records(base, token):
    out, page = [], 1
    while True:
        for attempt in range(5):
            try:
                status, p = geo.http("GET", f"{base}/api/records?size=100&page={page}&sort=oldest", token=token)
            except Exception as e:  # noqa: BLE001 - dropped connection
                status, p = 0, str(e)
            if status == 200 or status not in (0, 429, 500, 502, 503, 504):
                break
            print(f"    ! Invenio page {page}: {status}; retrying in {10 * (attempt + 1)} s", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
        if status != 200:
            raise SystemExit(f"Invenio search failed ({status}): {str(p)[:300]}")
        hits = p["hits"]["hits"]
        out += hits
        print(f"  invenio page {page}: {len(out)}/{p['hits']['total']}", file=sys.stderr)
        if len(hits) < 100 or len(out) >= p["hits"]["total"]:
            return out
        page += 1


def summarize_record(h, base):
    md, cf = h.get("metadata") or {}, h.get("custom_fields") or {}
    entries = (h.get("files") or {}).get("entries") or {}
    files = [{"name": k, "size": (v or {}).get("size")} for k, v in entries.items()] if isinstance(entries, dict) else []
    geo_url = next((i["identifier"] for i in md.get("identifiers") or []
                    if "geoinfo.nmt.edu" in (i.get("identifier") or "")), None)
    return {
        "id": h["id"],
        "url": f"{base}/records/{h['id']}",
        "title": md.get("title") or "",
        "date": md.get("publication_date") or "",
        "authors": [((c.get("person_or_org") or {}).get("name") or "") for c in md.get("creators") or []],
        # Contributors too: GeoInfo's bylines include people the importer files as contributors
        # (an Argon report's requesters, Isochron/West editors).
        "contributors": [((c.get("person_or_org") or {}).get("name") or "") for c in md.get("contributors") or []],
        "series": cf.get("nmbgmr:series"),
        "number": cf.get("nmbgmr:number"),
        "doi": ((h.get("pids") or {}).get("doi") or {}).get("identifier"),
        "files_enabled": bool((h.get("files") or {}).get("enabled")),
        "files": files,
        "region": bool(cf.get("nmbgmr:region_of_interest")),
        "precision": cf.get("nmbgmr:region_precision") or ("footprint" if cf.get("nmbgmr:region_of_interest") else None),
        "geoinfo_url": geo_url,
        "resource_type": ((md.get("resource_type") or {}).get("title") or {}).get("en"),
    }


# ---------------------------------------------------------------------------- comparison

# The importer appends "(Bulletin 29)" to titles; GeoInfo's own brackets ("(Superseded by
# DDS-1)") stay.
_SUFFIX = re.compile(r"\s*\((?:" + "|".join(re.escape(v["name"]) for v in geo.SERIES.values())
                     + r")\s+[^()]*\)\s*$", re.I)


def norm_title(t):
    t = html.unescape(_SUFFIX.sub("", t or "")).lower()
    t = re.sub(r"[\u2010-\u2015]", "-", t)
    return re.sub(r"[^a-z0-9]+", " ", geo.fold(t)).strip()


def _fold(s):
    return re.sub(r"[^a-z]+", " ", geo.fold(html.unescape(s or "")).lower())


def _surname(name):
    """Last name of "Broadhead, R. F." / "R. F. Broadhead"; None for organisations."""
    name = html.unescape(name or "").strip()
    if not name or re.search(r"(?i)\b(bureau|survey|company|inc|department|university|staff|commission)\b", name):
        return None
    last = name.split(",")[0] if "," in name else name.split()[-1]
    last = [w for w in _fold(last).split() if w not in _NOT_NAMES]
    return last[-1] if last and len(last[-1]) > 1 else None


# Roles and suffixes that aren't anyone's surname
_NOT_NAMES = {"al", "et", "compiler", "compilers", "compiled", "complied", "by", "editor", "editors", "ed", "eds",
              "others", "and", "jr", "sr", "ii", "iii", "iv"}


def author_gaps(geo_authors, inv_names):
    """(GeoInfo surnames not in Invenio's authors, Invenio surnames not in GeoInfo's), each
    checked as a word in the other side's full author text, so name order, particles
    ("van der Spuy") and list punctuation don't matter."""
    g_text, i_text = f" {_fold(geo_authors)} ", f" {_fold(' '.join(inv_names))} "
    g = re.sub(r"(?i),?\s*\bet\s+al\b\.?", "", html.unescape(geo_authors or ""))
    # People are separated by ";" or "and", sometimes by "," before the next "Surname, X."
    g_names = re.split(r";|\band\b|,(?=\s*[A-Z][\w'-]+,\s*[A-Z]\.)", g)
    g_sur = {x for x in (_surname(n) for n in g_names) if x}
    i_sur = {x for x in (_surname(n) for n in inv_names) if x}
    return (sorted(x for x in g_sur if f" {x} " not in i_text),
            sorted(x for x in i_sur if f" {x} " not in g_text))


def is_cover(name):
    return bool(re.match(r"(?i)cover\.(png|jpe?g|gif)$", name or ""))


def compare(series_key, gi, recs, deep):
    """Issues for one GeoInfo publication and its Invenio record(s)."""
    issues = []
    if not recs:
        if gi.get("unlisted"):
            return [{"code": "unlisted", "level": "warn",
                     "msg": "Not in Invenio; GeoInfo has a page but leaves it out of the index (out of print)"}]
        return [{"code": "missing", "level": "error", "msg": "Not in Invenio"}]
    if len(recs) > 1:
        issues.append({"code": "duplicate", "level": "error",
                       "msg": f"{len(recs)} Invenio records: " + ", ".join(r["id"] for r in recs)})
    r = recs[0]
    g_title = (deep or {}).get("title") or gi["title"]
    if g_title:
        ratio = difflib.SequenceMatcher(None, norm_title(g_title), norm_title(r["title"])).ratio()
        if ratio < 0.9:
            issues.append({"code": "title", "level": "warn", "msg": f"Titles differ ({ratio:.0%} similar)"})
    g_year = (deep or {}).get("year") or gi["year"]
    where = "publication page" if (deep or {}).get("year") else "series index"
    if "/" in r["date"]:
        issues.append({"code": "year", "level": "warn", "msg": f"Undated in Invenio ({r['date']})"
                       + (f"; GeoInfo {where} says {g_year}" if g_year else "")})
    elif g_year and r["date"][:4] != str(g_year):
        issues.append({"code": "year", "level": "warn",
                       "msg": f"Year: GeoInfo {where} {g_year}, Invenio {r['date'][:4]}"
                       + ("" if deep else " (the index can list a reprint year; --deep reads the page)")})
    miss, extra = author_gaps((deep or {}).get("authors") or gi["authors"], r["authors"])
    if miss:  # named on GeoInfo, credited in Invenio as a contributor: not a gap
        listed = f" {_fold(' '.join(r.get('contributors') or []))} "
        miss = [x for x in miss if f" {x} " not in listed]
    if (miss or extra) and (gi["authors"] or (deep or {}).get("authors")):
        issues.append({"code": "authors", "level": "warn", "msg": "Authors differ"
                       + (f"; not in Invenio: {', '.join(miss)}" if miss else "")
                       + (f"; only in Invenio: {', '.join(extra)}" if extra else "")})
    if gi.get("doi") and not deep and (r["doi"] or "").lower() != gi["doi"].lower():
        issues.append({"code": "doi", "level": "warn", "msg": f"DOI: GeoInfo {gi['doi']}, Invenio {r['doi'] or 'none'}"})
    if gi.get("unlisted"):
        issues.append({"code": "unlisted", "level": "info",
                       "msg": "GeoInfo has a page for it but leaves it out of the series index"})
    i_files = [f for f in r["files"] if not is_cover(f["name"])]
    if gi["free"] and not i_files:
        issues.append({"code": "no_files", "level": "error", "msg": "GeoInfo has a download; Invenio has no files"})
    if deep and not deep.get("error"):
        if deep.get("doi") and (r["doi"] or "").lower() != deep["doi"].lower():
            issues.append({"code": "doi", "level": "warn",
                           "msg": f"DOI: GeoInfo {deep['doi']}, Invenio {r['doi'] or 'none'}"})
        g_files = [f for f in deep.get("files") or [] if not is_cover(f["name"])]
        if g_files and i_files and len(g_files) != len(i_files):
            issues.append({"code": "files", "level": "warn",
                           "msg": f"Files: GeoInfo {len(g_files)}, Invenio {len(i_files)}"})
    elif deep and deep.get("error"):
        issues.append({"code": "fetch", "level": "info", "msg": f"GeoInfo page not read: {deep['error']}"})
    if not r["region"]:
        issues.append({"code": "no_region", "level": "info", "msg": "Not on the map (no region)"})
    return issues



# ---------------------------------------------------------------------------- reasons

# Issues whose reason needs the publication page (read even in quick mode, cached).
NEEDS_PAGE = {"title", "year", "authors", "no_files", "files", "doi"}
IMPORT_MAX_MB, IMPORT_MAX_FILES = 250, 5  # seed_geoinfo.py defaults (--max-file-mb, --max-files)

CAUSES = {
    "not_sampled": "Not imported yet (outside the --count sample)",
    "import_failed": "In the import sample but not imported",
    "imported_twice": "Imported twice",
    "not_in_index": "Number no longer in the GeoInfo index",
    "index_vs_page": "GeoInfo index and publication page disagree",
    "changed_since_import": "Differs from GeoInfo's page (edited or changed since import)",
    "title_cleaned": "Importer shortened or cleaned the title",
    "reprint_year": "Index lists a different (reprint/revision) year",
    "year_elsewhere": "Importer found the year elsewhere",
    "undated": "No year found at import",
    "byline_misread": "Importer misread the byline",
    "org_credited": "Organisation credited instead of the authors",
    "spelling": "Name spelled differently",
    "fewer_authors": "Publication page lists fewer authors than the index",
    "more_authors": "Invenio lists authors the index omits",
    "too_large": "Files over the import size limit",
    "no_file_table": "No file table on the publication page",
    "upload_failed": "Files on GeoInfo but upload failed",
    "selection_rule": "Importer's file rules (size limit, 5-file cap, bundles)",
    "doi_not_imported": "DOI not in Invenio",
    "doi_differs": "Different DOI",
    "no_footprint": "No footprint in the map portal",
    "no_place": "No county or quadrangle found to place it",
    "not_geoinfo": "Created in Invenio (not a GeoInfo series)",
    "page_unread": "GeoInfo page couldn't be read",
    "out_of_print": "Out of print: GeoInfo's index omits it, so the import never saw it",
}


def _words(t):
    return re.findall(r"[a-z0-9]+", geo.fold(html.unescape(_SUFFIX.sub("", t or ""))).lower())


def _diff_words(a, b):
    """(words only in a, words only in b), in order, for a readable 'adds ...' note."""
    wa, wb = _words(a), _words(b)
    sa, sb = set(wa), set(wb)
    only_a = " ".join(w for w in wa if w not in sb)
    only_b = " ".join(w for w in wb if w not in sa)
    return only_a, only_b


def _similar(a, b):
    return difflib.SequenceMatcher(None, norm_title(a), norm_title(b)).ratio()


def _mb(n):
    return f"{(n or 0) / 1e6:,.0f} MB"


def explain(issue, ctx):
    """Set issue["cause"] (a key of CAUSES) and issue["why"] (one or two sentences)."""
    code, gi, page, r = issue["code"], ctx["gi"] or {}, ctx["page"] or {}, ctx["rec"] or {}
    has_page = bool(page) and not page.get("error")

    def put(cause, why):
        issue["cause"], issue["why"] = cause, why

    if code == "unlisted":
        if not ctx["rec"]:
            put("out_of_print", "GeoInfo lists the series by number from its bookstore index, which leaves out "
                "out-of-print numbers with no download; the page still exists. The importer follows the index, "
                "so it never imported it. It could come in as a record without files.")
        else:
            put("out_of_print", "Imported, though GeoInfo's index leaves it out.")
    elif code == "missing":
        if ctx["number"] not in ctx["sample200"] and ctx["series_size"] > 200:
            put("not_sampled", f"Earlier imports used --count 200, which takes an evenly spaced 200 of the "
                f"{ctx['series_size']} {geo.plural(ctx['key'])}; this one wasn't among them. "
                "scripts/run_import_job.sh --count 10000 imports it.")
        else:
            put("import_failed", "It was in the import sample, so the import of this publication failed or was "
                "interrupted (the import job's log has the error). Re-running the import retries it.")
    elif code == "duplicate":
        put("imported_twice", "A later import run didn't find the first record by its GeoInfo URL (e.g. it was "
            "still being indexed) and created another. seed_geoinfo.py --dedupe keeps the oldest.")
    elif code == "extra":
        put("not_in_index", "GeoInfo's series index doesn't list this number (renumbered, withdrawn or superseded), "
            "or its series/number was edited in Invenio.")
    elif code == "invenio_only":
        put("not_geoinfo", "Created directly in Invenio (datasets, web services or staff uploads), not imported from "
            "a GeoInfo series; nothing to compare.")
    elif code == "fetch":
        put("page_unread", "The GeoInfo publication page couldn't be read during this check; run it again.")
    elif code == "title":
        page_t, idx_t, inv_t = page.get("title") or "", gi.get("title") or "", r.get("title") or ""
        g_only, i_only = _diff_words(page_t or idx_t, inv_t)
        detail = "; ".join(x for x in [f"GeoInfo has “{g_only}”" if g_only else "",
                                       f"Invenio has “{i_only}”" if i_only else ""] if x)
        if has_page and idx_t and _similar(page_t, inv_t) >= 0.9 and _similar(idx_t, inv_t) < 0.9:
            g_only, _ = _diff_words(idx_t, page_t)
            put("index_vs_page", "GeoInfo's series index and the publication page give different titles; the importer "
                "uses the publication page, which matches Invenio." + (f" The index adds “{g_only}”." if g_only else ""))
        elif inv_t and (page_t or idx_t) and norm_title(inv_t) in norm_title(page_t or idx_t):
            put("title_cleaned", "The importer kept only part of GeoInfo's title (it drops series labels such as "
                "“Bulletin 29:” and edition notes)." + (f" {detail}." if detail else ""))
        else:
            put("changed_since_import", "Invenio's title differs from GeoInfo's publication page: edited in one place "
                "after the import (seed_geoinfo.py --update refreshes Invenio from GeoInfo)." + (f" {detail}." if detail else ""))
    elif code == "year":
        inv_y, idx_y, page_y = (r.get("date") or "")[:4], gi.get("year"), page.get("year") if has_page else None
        if "/" in (r.get("date") or ""):
            put("undated", "No year was found on the GeoInfo page, its description or the DOI when it was imported, so "
                f"Invenio has a date range ({r.get('date')})."
                + (f" The series index says {idx_y}: seed_geoinfo.py --update --refresh-undated picks it up." if idx_y else ""))
        elif page_y and str(page_y) == inv_y:
            put("reprint_year", f"The series index lists {idx_y}, probably a reprint or revised edition; the publication "
                f"page says {page_y}, which the importer used.")
        elif has_page and not page_y:
            put("year_elsewhere", f"The publication page shows no year; the importer took {inv_y} from the description or "
                f"the DOI's DataCite record, while the index lists {idx_y}.")
        else:
            put("changed_since_import", f"Invenio ({inv_y}) differs from the publication page ({page_y or 'not read'}): "
                "edited in one place after import, or the year was taken from the description; --update refreshes it.")
    elif code == "authors":
        inv = r.get("authors") or []
        page_a = page.get("authors") if has_page else None
        miss, extra = author_gaps(gi.get("authors") or page_a or "", inv)
        joined = "; ".join(inv)
        if any(re.search(r":|^\W|\b(contributing|authors?|edited|by)\b", n, re.I) for n in inv) or not inv:
            put("byline_misread", f"The importer misread the publication page's byline and stored “{joined}”. "
                f"GeoInfo lists: {(gi.get('authors') or page_a or '').rstrip('.')}. Fix the record's creators in Invenio.")
        elif inv and all(_surname(n) is None for n in inv):
            put("org_credited", f"Invenio credits “{joined}” because the page's byline was missing or a note; GeoInfo "
                f"names {(gi.get('authors') or page_a or '').rstrip('.')}. Fix the record's creators in Invenio.")
        elif miss and extra and any(difflib.SequenceMatcher(None, a, b).ratio() >= 0.75 for a in miss for b in extra):
            pairs = [(a, b) for a in miss for b in extra if difflib.SequenceMatcher(None, a, b).ratio() >= 0.75]
            src = ""
            if page_a:
                in_page = all(f" {b} " in f" {_fold(page_a)} " for _, b in pairs)
                src = (" The publication page spells it as Invenio does, so the index has the variant."
                       if in_page else " The publication page agrees with the index, so Invenio was edited or imported "
                       "from an older page.")
            put("spelling", ", ".join(f"GeoInfo “{a}”, Invenio “{b}”" for a, b in pairs)
                + "." + src)
        elif miss and not extra:
            src = ""
            if page_a is not None:
                on_page = [m for m in miss if f" {m} " in f" {_fold(page_a)} "]
                src = (" The publication page lists them too, so the import dropped them (a byline cut at “and”/“with”)."
                       if on_page else " The publication page doesn't list them; the importer uses the page.")
            put("fewer_authors", f"Invenio lacks {', '.join(miss)}, which the series index lists." + src)
        else:
            put("more_authors", f"Invenio lists {', '.join(extra or miss)}, which the series index omits (the index "
                "abbreviates long author lists; the importer uses the publication page's byline).")
    elif code == "no_files":
        files = page.get("files") if has_page else None
        if files is None:
            put("upload_failed", "GeoInfo offers a download but Invenio has no files; the page wasn't read to say why.")
        elif not files:
            put("no_file_table", "The index says “free download”, but the publication page has no file table the "
                "importer can read (the download is hosted elsewhere or linked differently).")
        elif all((f.get("size") or 0) > IMPORT_MAX_MB * 1024 * 1024 for f in files):
            put("too_large", f"All {len(files)} file(s) exceed the importer's {IMPORT_MAX_MB} MB limit (largest "
                f"{_mb(max(f.get('size') or 0 for f in files))}). Import with a higher --max-file-mb.")
        else:
            put("upload_failed", f"GeoInfo lists {len(files)} file(s) ({_mb(sum(f.get('size') or 0 for f in files))}) "
                "within the size limit, but none reached Invenio: the upload failed or the record was imported "
                "metadata-only. Re-run the import for this number.")
    elif code == "files":
        files = page.get("files") or []
        expected = geo.pick_files({"files": [{"url": f.get("url") or f["name"], "size": f.get("size")} for f in files]},
                                  IMPORT_MAX_MB, IMPORT_MAX_FILES)
        expected = [f for f in expected if not is_cover(f["url"].rsplit("/", 1)[-1])]
        inv_n = len([f for f in r.get("files") or [] if not is_cover(f["name"])])
        if len(expected) == inv_n:
            big = sum(1 for f in files if (f.get("size") or 0) > IMPORT_MAX_MB * 1024 * 1024)
            notes = [f"{big} over {IMPORT_MAX_MB} MB" if big else "",
                     f"a {IMPORT_MAX_FILES}-file cap" if len(files) - big > IMPORT_MAX_FILES else "",
                     "zip bundles that repeat the PDFs" if any(f["name"].lower().endswith(".zip") for f in files) else ""]
            put("selection_rule", "Expected: the importer's file rules leave out " + (", ".join(n for n in notes if n)
                or "duplicate listings") + ".")
        else:
            put("upload_failed", f"By the importer's rules {len(expected)} file(s) should have been uploaded; Invenio "
                f"has {inv_n}. Some uploads failed; re-run the import for this number.")
    elif code == "doi":
        if not r.get("doi"):
            put("doi_not_imported", "GeoInfo shows a DOI but Invenio has none: added on GeoInfo after the import, or "
                "the import predates DOI support. seed_geoinfo.py --update adds it.")
        else:
            put("doi_differs", "Both have a DOI but they differ; check which one resolves to this publication.")
    elif code == "no_region":
        if ctx["key"] in geo.MAP_SERIES:
            put("no_footprint", "The NMBGMR map portal has no footprint for this map number, so it has no region.")
        else:
            put("no_place", "No county or quadrangle is named in its title or abstract, or often enough in the PDF "
                "text, to place it (statewide reports, lab data and scanned PDFs without text often can't be).")


# ---------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    # Every series the importer covers: numbered indexes, or the importer's lists (source_index).
    report_series = list(geo.SERIES)
    ap.add_argument("--series", default=",".join(report_series), help="comma-separated: " + ",".join(report_series))
    ap.add_argument("--deep", action="store_true", help="also read each publication page (DOIs, file lists)")
    ap.add_argument("--refresh", action="store_true", help="--deep: re-read pages already in the cache")
    ap.add_argument("--cache", default=".parity-cache.json", help="--deep page cache (default %(default)s)")
    ap.add_argument("--out", default="parity-report.html")
    ap.add_argument("--json", help="also write the raw results as JSON")
    ap.add_argument("--unlisted", action="store_true",
                    help="also look for Bulletin/Circular/Memoir pages the indexes omit (one request a number; "
                         "on with --deep)")
    args = ap.parse_args()

    base = os.environ.get("INVENIO_URL")
    if not base:
        try:
            base = subprocess.run(["terraform", "-chdir=envs/prod/app", "output", "-raw", "url"],
                                  capture_output=True, text=True, timeout=60).stdout.strip() or None
        except (OSError, subprocess.TimeoutExpired):
            base = None
    base = (base or DEFAULT_URL).rstrip("/")
    token = os.environ.get("INVENIO_TOKEN")
    series = [s.strip() for s in args.series.split(",") if s.strip() in report_series]
    started = time.monotonic()

    print(f"Invenio: {base}", file=sys.stderr)
    recs = [summarize_record(h, base) for h in invenio_records(base, token)]
    by_url, by_num, by_doi = {}, {}, {}
    for r in recs:
        if r["doi"]:
            by_doi.setdefault(r["doi"].lower(), []).append(r)
        if r["geoinfo_url"]:
            by_url.setdefault(r["geoinfo_url"].rstrip("/").lower(), []).append(r)
        key = SERIES_BY_NAME.get(r["series"])
        if key and r["number"]:
            by_num.setdefault((key, str(r["number"]).upper()), []).append(r)

    cache = load_cache(args.cache)  # publication pages: all with --deep, else only to explain differences
    pages_read = []
    rows, matched_ids, series_summary = [], set(), []
    for key in series:
        name = geo.SERIES[key]["name"]
        print(f"GeoInfo: {geo.plural(key)}", file=sys.stderr)
        index = source_index(key)
        if (args.unlisted or args.deep) and key in UNLISTED_SERIES:
            index.update(unlisted_pages(key, index))
        sample200 = set(geo.sample(list(index), 200))  # what an earlier --count 200 import took
        for i, (number, gi) in enumerate(index.items(), 1):
            hits = (by_url.get((gi["url"] or "").rstrip("/").lower()) or by_num.get((key, number.upper()))
                    or by_doi.get((gi.get("doi") or "").lower()) or [])
            # Same publication under both keys: keep each record once.
            hits = list({r["id"]: r for r in hits + by_num.get((key, number.upper()), [])}.values())
            matched_ids.update(r["id"] for r in hits)
            deep = None
            if args.deep:
                if i % 50 == 0:
                    print(f"    {name} {number} ({i}/{len(index)})", file=sys.stderr)
                deep = deep_details(key, gi, cache, args.refresh, args.cache)
            issues = compare(key, gi, hits, deep)
            page = deep
            if not page and any(x["code"] in NEEDS_PAGE for x in issues):
                page = deep_details(key, gi, cache, args.refresh, args.cache)  # cached
                pages_read.append(number)
            ctx = {"gi": gi, "page": page, "rec": hits[0] if hits else None, "number": number, "key": key,
                   "series": name, "series_size": len(index), "sample200": sample200}
            for x in issues:
                explain(x, ctx)
            rows.append({"series": name, "key": key, "number": number, "geoinfo": gi, "deep": deep,
                         "page": page if not deep else None, "invenio": hits, "issues": issues})
        # Invenio records of this series that the index doesn't list
        for (k, num), rs in by_num.items():
            if k != key:
                continue
            for r in rs:
                if r["id"] not in matched_ids:
                    matched_ids.add(r["id"])
                    rows.append({"series": name, "key": key, "number": r["number"], "geoinfo": None, "deep": None,
                                 "invenio": [r], "issues": [{"code": "extra", "level": "warn",
                                                             "msg": "In Invenio, not in the GeoInfo index"}]})
                    explain(rows[-1]["issues"][0], {"gi": None, "page": None, "rec": r, "number": num, "key": key,
                                                    "series": name, "series_size": len(index), "sample200": sample200})
        srows = [r for r in rows if r["key"] == key]
        series_summary.append({
            "key": key, "name": name,
            "geoinfo": sum(1 for r in srows if r["geoinfo"]),
            "invenio": len({x["id"] for r in srows for x in r["invenio"]}),
            "matched": sum(1 for r in srows if r["geoinfo"] and r["invenio"]),
            **{c: sum(1 for r in srows if any(i["code"] == c for i in r["issues"]))
               for c in ("missing", "duplicate", "extra", "title", "year", "authors", "no_files", "doi", "files",
                         "no_region", "unlisted")},
        })
    save_cache(args.cache, cache)

    others = [r for r in recs if r["id"] not in matched_ids]
    for r in others:  # datasets, web services, staff uploads: not GeoInfo publications
        rows.append({"series": r["series"] or "(no series)", "key": None, "number": r["number"], "geoinfo": None,
                     "deep": None, "invenio": [r],
                     "issues": [{"code": "invenio_only", "level": "info",
                                 "msg": f"Not a GeoInfo series publication ({r['resource_type'] or 'record'})"}]})
        explain(rows[-1]["issues"][0], {"gi": None, "page": None, "rec": r, "number": None, "key": None,
                                        "series": None, "series_size": 0, "sample200": set()})

    data = {
        "generated": datetime.datetime.now().astimezone().isoformat(timespec="minutes"),
        "invenio": base, "geoinfo": geo.GEOINFO, "deep": args.deep, "series": series_summary, "causes": CAUSES,
        "seconds": round(time.monotonic() - started), "invenio_total": len(recs), "rows": rows,
    }
    with open(args.out, "w") as fp:
        fp.write(render(data))
    if args.json:
        with open(args.json, "w") as fp:
            json.dump(data, fp, indent=1)
    errors = sum(1 for r in rows if any(i["level"] == "error" for i in r["issues"]))
    print(f"\nWrote {args.out}: {len(rows)} rows, {errors} with errors "
          f"({data['seconds']} s). Open it in a browser.", file=sys.stderr)


# ---------------------------------------------------------------------------- report


def render(data):
    payload = json.dumps(data).replace("</", "<\\/")
    return TEMPLATE.replace("__DATA__", payload)


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GeoInfo ↔ Invenio parity</title>
<style>
  :root { --ink:#2b211e; --muted:#7a6a64; --line:#ece2dc; --bg:#faf7f5; --teal:#1d6f75; --red:#b3261e; --amber:#8a5a00; --blue:#1f5c8a; }
  * { box-sizing: border-box; }
  body { margin: 0; font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; color: var(--ink); background: var(--bg); }
  header { padding: 1.2rem 1.5rem .6rem; background: #fff; border-bottom: 1px solid var(--line); }
  h1 { font-size: 1.35rem; margin: 0 0 .2rem; }
  .sub { color: var(--muted); font-size: .85rem; }
  .sub a { color: inherit; }
  main { padding: 1rem 1.5rem 3rem; }
  .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: .6rem; margin-bottom: 1rem; }
  .tile { background: #fff; border: 1px solid var(--line); border-radius: 6px; padding: .6rem .8rem; cursor: pointer; text-align: left; font: inherit; color: inherit; }
  .tile:hover, .tile[aria-pressed="true"] { border-color: var(--teal); box-shadow: 0 0 0 1px var(--teal) inset; }
  .tile .v { font-size: 1.6rem; font-weight: 700; line-height: 1.1; }
  .tile .l { color: var(--muted); font-size: .8rem; }
  table { border-collapse: collapse; width: 100%; background: #fff; border: 1px solid var(--line); }
  th, td { padding: .4rem .55rem; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
  th { font-size: .75rem; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); background: #fdfbfa; position: sticky; top: 0; z-index: 1; }
  th.sort { cursor: pointer; user-select: none; }
  th.sort::after { content: " ↕"; opacity: .35; }
  th[aria-sort="ascending"]::after { content: " ↑"; opacity: 1; }
  th[aria-sort="descending"]::after { content: " ↓"; opacity: 1; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .series-table { margin-bottom: 1.2rem; }
  .series-table td.zero { color: #c9bdb7; }
  .series-table a { color: var(--blue); cursor: pointer; text-decoration: none; }
  .series-table a:hover { text-decoration: underline; }
  .bar { position: relative; height: 8px; background: #f1e9e4; border-radius: 4px; overflow: hidden; min-width: 90px; margin-top: 5px; }
  .bar span { position: absolute; left: 0; top: 0; bottom: 0; background: var(--teal); border-radius: 4px; }
  .controls { display: flex; flex-wrap: wrap; gap: .5rem .8rem; align-items: center; margin: .4rem 0 .6rem; }
  .controls input[type=search] { flex: 1 1 18rem; padding: .45rem .6rem; border: 1px solid #d9c9c1; border-radius: 5px; font: inherit; }
  .controls select, .controls button { padding: .4rem .6rem; border: 1px solid #d9c9c1; border-radius: 5px; background: #fff; font: inherit; cursor: pointer; }
  .chips { display: flex; flex-wrap: wrap; gap: .3rem; }
  .chip { border: 1px solid #d9c9c1; background: #fff; border-radius: 999px; padding: .2rem .6rem; font: inherit; font-size: .82rem; cursor: pointer; color: var(--ink); }
  .chip[aria-pressed="true"] { background: var(--ink); border-color: var(--ink); color: #fff; }
  .chip .n { opacity: .65; margin-left: .25rem; }
  .count { color: var(--muted); font-size: .85rem; }
  .badge { display: inline-flex; align-items: center; gap: .25rem; border-radius: 4px; padding: .05rem .4rem; font-size: .78rem; margin: 0 .25rem .2rem 0; white-space: nowrap; border: 1px solid; }
  .badge.error { color: var(--red); border-color: #efc6c2; background: #fdf3f2; }
  .badge.warn { color: var(--amber); border-color: #ecd9b4; background: #fdf8ee; }
  .badge.info { color: var(--muted); border-color: var(--line); background: #faf7f5; }
  .badge.ok { color: var(--teal); border-color: #c4dfe0; background: #f1f8f8; }
  .badge::before { font-weight: 700; }
  .badge.error::before { content: "✕"; } .badge.warn::before { content: "!"; } .badge.info::before { content: "i"; } .badge.ok::before { content: "✓"; }
  tr.row { cursor: pointer; }
  tr.row:hover td { background: #fcf8f6; }
  tr.row.open td { background: #f6f1ee; }
  td.title { max-width: 32rem; }
  td.title .t2 { color: var(--muted); font-size: .82rem; }
  .links a { margin-right: .5rem; color: var(--blue); white-space: nowrap; }
  tr.detail td { background: #fbf9f8; padding: .8rem 1rem 1rem; }
  .cmp { width: 100%; border: 1px solid var(--line); }
  .cmp th { position: static; width: 9rem; }
  .cmp td { font-size: .88rem; width: 45%; word-break: break-word; }
  .cmp tr.diff td { background: #fff8e6; }
  .files { margin: 0; padding-left: 1rem; font-size: .82rem; color: var(--muted); }
  .issues-list { margin: 0 0 .6rem; padding-left: 1.1rem; }
  .muted { color: var(--muted); }
  footer { color: var(--muted); font-size: .8rem; margin-top: 1rem; }
  .why { display: block; color: #5c4a44; font-size: .8rem; margin: .1rem 0 .35rem; max-width: 34rem; }
  .why b { font-weight: 600; color: var(--ink); }
  .hide-why .why { display: none; }
  .causes { background: #fff; border: 1px solid var(--line); border-radius: 6px; padding: .6rem .9rem .7rem; margin-bottom: 1.1rem; }
  .causes h2 { font-size: .8rem; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); margin: 0 0 .45rem; }
  .causes ul { list-style: none; margin: 0; padding: 0; columns: 2 24rem; column-gap: 1.5rem; }
  .causes li { break-inside: avoid; padding: .15rem 0; }
  .causes button { all: unset; cursor: pointer; color: var(--blue); }
  .causes button:hover, .causes button:focus-visible { text-decoration: underline; }
  .causes button[aria-pressed="true"] { font-weight: 700; color: var(--ink); }
  .causes .n { display: inline-block; min-width: 2.6rem; text-align: right; margin-right: .5rem; font-variant-numeric: tabular-nums; color: var(--muted); }
  @media (max-width: 800px) { main { padding: .8rem; } td.title { max-width: none; } }
</style></head>
<body>
<header>
  <h1>GeoInfo ↔ Invenio parity check</h1>
  <div class="sub" id="meta"></div>
</header>
<main>
  <div class="tiles" id="tiles" role="group" aria-label="Filter by status"></div>
  <table class="series-table" id="series"></table>
  <section class="causes" id="causes"><h2>Why the differences</h2><ul></ul></section>
  <div class="controls">
    <input type="search" id="q" placeholder="Filter: title, number, author, record id…" aria-label="Filter rows">
    <select id="series-filter" aria-label="Series"></select>
    <label><input type="checkbox" id="show-why" checked> Show reasons</label>
    <button type="button" id="csv">Download CSV</button>
    <span class="count" id="count" role="status" aria-live="polite"></span>
  </div>
  <div class="chips" id="chips" role="group" aria-label="Filter by issue"></div>
  <table id="rows" style="margin-top:.6rem">
    <thead><tr>
      <th class="sort" data-k="series">Series</th><th class="sort num" data-k="number">No.</th>
      <th class="sort" data-k="title">Title</th><th class="sort num" data-k="gy">GeoInfo yr</th>
      <th class="sort num" data-k="iy">Invenio yr</th><th class="sort" data-k="sev">Issues</th><th>Links</th>
    </tr></thead>
    <tbody></tbody>
  </table>
  <footer id="foot"></footer>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
(function () {
  const D = JSON.parse(document.getElementById("data").textContent);
  const LABEL = { missing: "Missing in Invenio", duplicate: "Duplicate", extra: "Not on GeoInfo", title: "Title differs",
    year: "Year differs", authors: "Authors differ", no_files: "No files", doi: "DOI differs", files: "File count differs",
    no_region: "Not on map", fetch: "Page not read", invenio_only: "Invenio only", unlisted: "Out of print (not in index)",
    ok: "OK" };
  const ORDER = ["missing", "duplicate", "no_files", "unlisted", "extra", "title", "year", "authors", "doi", "files", "no_region", "fetch",
    "invenio_only", "ok"];
  const SEV = { error: 3, warn: 2, info: 1 };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const numKey = (n) => { const m = /^(\d+)(.*)$/.exec(String(n || "")); return m ? +m[1] + (m[2] ? 0.001 * m[2].charCodeAt(0) : 0) : 1e9; };

  // Derived fields per row
  D.rows.forEach((r, i) => {
    r.i = i;
    const inv = r.invenio[0];
    r.title = (r.deep && r.deep.title) || (r.geoinfo && r.geoinfo.title) || (inv && inv.title) || "";
    r.gy = (r.deep && r.deep.year) || (r.geoinfo && r.geoinfo.year) || "";
    r.iy = inv ? (inv.date.includes("/") ? inv.date : inv.date.slice(0, 4)) : "";
    r.codes = r.issues.length ? r.issues.map((x) => x.code) : ["ok"];
    r.sev = Math.max(0, ...r.issues.map((x) => SEV[x.level] || 0));
    r.hay = [r.series, r.number, r.title, inv && inv.title, inv && inv.id, r.geoinfo && r.geoinfo.authors, inv && inv.authors.join(" "),
             r.issues.map((x) => x.msg + " " + (x.why || "")).join(" ")].join(" ").toLowerCase();
    r.page = r.deep || r.page || null;
  });

  const state = { tile: null, codes: new Set(), cause: null, series: "", q: "", sort: { k: "sev", dir: -1 }, open: new Set() };
  const CAUSES = D.causes || {};

  // ---- header
  const gi = D.rows.filter((r) => r.geoinfo).length;
  document.getElementById("meta").innerHTML =
    `Generated ${esc(D.generated)} · <a href="${esc(D.geoinfo)}">GeoInfo</a> vs <a href="${esc(D.invenio)}">${esc(D.invenio)}</a> · ` +
    (D.deep ? "deep check (publication pages read)" : "quick check (series indexes only; run with --deep for DOIs and files)") +
    ` · ${D.seconds} s`;

  // ---- status tiles (click to filter)
  const count = (pred) => D.rows.filter(pred).length;
  const tiles = [
    { id: "all", v: D.rows.length, l: "rows", pred: () => true },
    { id: "geoinfo", v: gi, l: "GeoInfo publications", pred: (r) => !!r.geoinfo },
    { id: "matched", v: count((r) => r.geoinfo && r.invenio.length), l: `in Invenio (${gi ? Math.round(100 * count((r) => r.geoinfo && r.invenio.length) / gi) : 0}%)`, pred: (r) => r.geoinfo && r.invenio.length },
    { id: "clean", v: count((r) => r.geoinfo && r.invenio.length && r.sev < 2), l: "matched, no problems", pred: (r) => r.geoinfo && r.invenio.length && r.sev < 2 },
    { id: "errors", v: count((r) => r.sev === 3), l: "with errors", pred: (r) => r.sev === 3 },
    { id: "warnings", v: count((r) => r.sev === 2), l: "with warnings", pred: (r) => r.sev === 2 },
    { id: "invenio", v: D.invenio_total, l: "Invenio records", pred: (r) => r.invenio.length > 0 },
  ];
  const tilesEl = document.getElementById("tiles");
  tiles.forEach((t) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "tile"; b.setAttribute("aria-pressed", String(t.id === "all"));
    b.innerHTML = `<div class="v">${t.v.toLocaleString()}</div><div class="l">${esc(t.l)}</div>`;
    b.addEventListener("click", () => {
      state.tile = t.id === "all" ? null : t;
      tilesEl.querySelectorAll(".tile").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      draw();
    });
    tilesEl.appendChild(b);
  });

  // ---- per-series summary
  const cols = ["missing", "duplicate", "no_files", "unlisted", "extra", "title", "year", "authors", "doi", "files", "no_region"]
    .filter((c) => (D.deep || c !== "files") && (c !== "unlisted" || D.series.some((x) => x.unlisted))
      && (c !== "doi" || D.deep || D.series.some((x) => x.doi)));
  const st = document.getElementById("series");
  st.innerHTML = `<thead><tr><th>Series</th><th class="num">GeoInfo</th><th class="num">Invenio</th><th>Coverage</th>` +
    cols.map((c) => `<th class="num">${esc(LABEL[c])}</th>`).join("") + "</tr></thead><tbody>" +
    D.series.map((s) => {
      const pct = s.geoinfo ? s.matched / s.geoinfo : 0;
      return `<tr><td>${esc(s.name)}s</td><td class="num">${s.geoinfo}</td><td class="num">${s.invenio}</td>` +
        `<td><span class="muted">${s.matched}/${s.geoinfo} · ${Math.round(pct * 100)}%</span><div class="bar"><span style="width:${(pct * 100).toFixed(1)}%"></span></div></td>` +
        cols.map((c) => s[c] ? `<td class="num"><a data-series="${esc(s.name)}" data-code="${c}">${s[c]}</a></td>` : `<td class="num zero">0</td>`).join("") + "</tr>";
    }).join("") + "</tbody>";
  st.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-code]"); if (!a) { return; }
    state.series = a.dataset.series; sf.value = state.series;
    state.codes = new Set([a.dataset.code]); syncChips(); draw();
    document.getElementById("rows").scrollIntoView({ behavior: "smooth" });
  });

  // ---- filters
  const sf = document.getElementById("series-filter");
  sf.innerHTML = `<option value="">All series</option>` + [...new Set(D.rows.map((r) => r.series))].map((s) => `<option>${esc(s)}</option>`).join("");
  sf.addEventListener("change", () => { state.series = sf.value; draw(); });
  let qTimer; document.getElementById("q").addEventListener("input", (e) => { clearTimeout(qTimer); qTimer = setTimeout(() => { state.q = e.target.value.trim().toLowerCase(); draw(); }, 120); });
  const chipsEl = document.getElementById("chips");
  ORDER.forEach((c) => {
    const n = D.rows.filter((r) => r.codes.includes(c)).length; if (!n) { return; }
    const b = document.createElement("button");
    b.type = "button"; b.className = "chip"; b.dataset.code = c; b.setAttribute("aria-pressed", "false");
    b.innerHTML = `${esc(LABEL[c])}<span class="n">${n}</span>`;
    b.addEventListener("click", () => { state.codes.has(c) ? state.codes.delete(c) : state.codes.add(c); syncChips(); draw(); });
    chipsEl.appendChild(b);
  });
  function syncChips() { chipsEl.querySelectorAll(".chip").forEach((b) => b.setAttribute("aria-pressed", String(state.codes.has(b.dataset.code)))); }

  // ---- sorting
  document.querySelectorAll("#rows th.sort").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.k;
    state.sort = { k, dir: state.sort.k === k ? -state.sort.dir : (k === "sev" ? -1 : 1) };
    draw();
  }));
  function cmp(a, b) {
    const { k, dir } = state.sort;
    let x, y;
    if (k === "number") { x = numKey(a.number); y = numKey(b.number); }
    else if (k === "sev") { x = a.sev * 100 + a.issues.length; y = b.sev * 100 + b.issues.length; }
    else { x = String(a[k] || "").toLowerCase(); y = String(b[k] || "").toLowerCase(); }
    if (x < y) { return -dir; } if (x > y) { return dir; }
    return a.series.localeCompare(b.series) || numKey(a.number) - numKey(b.number);
  }

  // ---- rows
  function filtered() {
    return D.rows.filter((r) => (!state.tile || state.tile.pred(r)) && (!state.series || r.series === state.series) &&
      (!state.codes.size || r.codes.some((c) => state.codes.has(c))) && (!state.q || r.hay.includes(state.q)) &&
      (!state.cause || r.issues.some((x) => x.cause === state.cause)));
  }
  const badges = (r) => r.issues.length
    ? r.issues.map((x) => `<span class="badge ${x.level}" title="${esc(x.msg + (x.why ? "\nWhy: " + x.why : ""))}">${esc(LABEL[x.code] || x.code)}</span>` +
        (x.why && x.level !== "info" ? `<span class="why"><b>${esc(CAUSES[x.cause] || "")}.</b> ${esc(x.why)}</span>` : "")).join("")
    : `<span class="badge ok">OK</span>`;
  function row(r) {
    const inv = r.invenio[0];
    const links = (r.geoinfo ? `<a href="${esc(r.geoinfo.url)}" target="_blank" rel="noopener">GeoInfo</a>` : "") +
      r.invenio.map((x, i) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">Invenio${r.invenio.length > 1 ? " " + (i + 1) : ""}</a>`).join("");
    const t2 = inv && r.geoinfo && inv.title && r.title && inv.title !== r.title && r.codes.includes("title") ? `<div class="t2">Invenio: ${esc(inv.title)}</div>` : "";
    return `<tr class="row${state.open.has(r.i) ? " open" : ""}" data-i="${r.i}" tabindex="0" aria-expanded="${state.open.has(r.i)}">` +
      `<td>${esc(r.series)}</td><td class="num">${esc(r.number || "")}</td><td class="title">${esc(r.title)}${t2}</td>` +
      `<td class="num">${esc(r.gy)}</td><td class="num">${esc(r.iy)}</td><td>${badges(r)}</td><td class="links">${links}</td></tr>` +
      (state.open.has(r.i) ? `<tr class="detail"><td colspan="7">${detail(r)}</td></tr>` : "");
  }
  function fileList(files) {
    if (!files || !files.length) { return `<span class="muted">none</span>`; }
    return `<ul class="files">` + files.map((f) => `<li>${esc(f.name)}${f.size ? " · " + (f.size / 1e6).toFixed(1) + " MB" : ""}</li>`).join("") + "</ul>";
  }
  function detail(r) {
    const g = r.geoinfo || {}, d = r.page || {};
    const inv = r.invenio[0] || null;
    const line = (label, a, b, diff) => `<tr class="${diff ? "diff" : ""}"><th>${label}</th><td>${a}</td><td>${b}</td></tr>`;
    const issues = r.issues.length ? `<ul class="issues-list">${r.issues.map((x) => `<li><span class="badge ${x.level}">${esc(LABEL[x.code] || x.code)}</span>${esc(x.msg)}` +
      (x.why ? `<span class="why" style="display:block"><b>Why: ${esc(CAUSES[x.cause] || "")}.</b> ${esc(x.why)}</span>` : "") + "</li>").join("")}</ul>` : "";
    if (!inv && !r.geoinfo) { return issues; }
    const has = (c) => r.codes.includes(c);
    return issues + `<table class="cmp"><thead><tr><th></th><th>GeoInfo</th><th>Invenio${inv ? ` (${esc(inv.id)})` : ""}</th></tr></thead><tbody>` +
      (r.page && g.title && d.title && d.title !== g.title ? line("Title (index)", esc(g.title), "", false) : "") +
      line("Title", esc(d.title || g.title || ""), esc(inv ? inv.title : ""), has("title")) +
      (r.page && g.year && d.year && String(d.year) !== String(g.year) ? line("Year (index)", esc(g.year), "", false) : "") +
      line("Year / date", esc(d.year || g.year || ""), esc(inv ? inv.date : ""), has("year")) +
      line("Authors", esc(d.authors || g.authors || ""), esc(inv ? inv.authors.join("; ") : ""), has("authors")) +
      line("DOI", esc(d.doi || (r.page ? "none" : "(--deep)")), esc(inv ? inv.doi || "none" : ""), has("doi")) +
      line("Files", r.page ? fileList(d.files) : (g.free ? "free download (--deep for the list)" : `<span class="muted">${r.geoinfo ? "no free download" : ""}</span>`),
           inv ? fileList(inv.files) : "", has("files") || has("no_files")) +
      line("On the map", "", inv ? (inv.region ? esc(inv.precision === "county" ? "yes, county-level" : "yes, footprint") : "no") : "", false) +
      (r.invenio.length > 1 ? line("Duplicates", "", r.invenio.map((x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.id)}</a> (${esc(x.date)})`).join("<br>"), true) : "") +
      "</tbody></table>";
  }
  const tbody = document.querySelector("#rows tbody");
  const LIMIT = 600;
  let shown = [];
  function draw() {
    shown = filtered().sort(cmp);
    document.querySelectorAll("#rows th.sort").forEach((th) => th.setAttribute("aria-sort", th.dataset.k === state.sort.k ? (state.sort.dir > 0 ? "ascending" : "descending") : "none"));
    tbody.innerHTML = shown.slice(0, LIMIT).map(row).join("") +
      (shown.length > LIMIT ? `<tr><td colspan="7" class="muted">${shown.length - LIMIT} more rows: narrow the filter or download the CSV.</td></tr>` : "");
    document.getElementById("count").textContent = `${shown.length.toLocaleString()} of ${D.rows.length.toLocaleString()} rows`;
  }
  function toggle(tr) {
    const i = +tr.dataset.i; state.open.has(i) ? state.open.delete(i) : state.open.add(i); draw();
    const again = tbody.querySelector(`tr.row[data-i="${i}"]`); if (again) { again.focus(); }
  }
  tbody.addEventListener("click", (e) => { if (e.target.closest("a")) { return; } const tr = e.target.closest("tr.row"); if (tr) { toggle(tr); } });
  tbody.addEventListener("keydown", (e) => { const tr = e.target.closest("tr.row"); if (tr && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); toggle(tr); } });

  // ---- CSV of the filtered rows
  document.getElementById("csv").addEventListener("click", () => {
    const q = (v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
    const lines = [["series", "number", "title", "geoinfo_year", "invenio_year", "issues", "details", "causes", "why", "geoinfo_url", "invenio_ids"].join(",")];
    shown.forEach((r) => lines.push([r.series, r.number, r.title, r.gy, r.iy, r.codes.join(" "), r.issues.map((x) => x.msg).join("; "),
      r.issues.map((x) => CAUSES[x.cause] || "").join("; "), r.issues.map((x) => x.why || "").join(" | "),
      r.geoinfo ? r.geoinfo.url : "", r.invenio.map((x) => x.id).join(" ")].map(q).join(",")));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    a.download = "parity.csv"; a.click(); URL.revokeObjectURL(a.href);
  });

  // ---- why: counts per cause (click to filter)
  const causeCount = {};
  D.rows.forEach((r) => new Set(r.issues.map((x) => x.cause).filter(Boolean)).forEach((c) => { causeCount[c] = (causeCount[c] || 0) + 1; }));
  const causesUl = document.querySelector("#causes ul");
  Object.keys(causeCount).sort((a, b) => causeCount[b] - causeCount[a]).forEach((c) => {
    const li = document.createElement("li");
    li.innerHTML = `<span class="n">${causeCount[c]}</span><button type="button" aria-pressed="false" data-cause="${esc(c)}">${esc(CAUSES[c] || c)}</button>`;
    causesUl.appendChild(li);
  });
  causesUl.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-cause]"); if (!b) { return; }
    state.cause = state.cause === b.dataset.cause ? null : b.dataset.cause;
    causesUl.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.cause === state.cause)));
    draw(); document.getElementById("rows").scrollIntoView({ behavior: "smooth" });
  });
  document.getElementById("show-why").addEventListener("change", (e) => document.getElementById("rows").classList.toggle("hide-why", !e.target.checked));

  document.getElementById("foot").textContent = "Click a row for a field-by-field comparison. Matching: the GeoInfo page URL stored as an identifier on the Invenio record, else series and number.";
  draw();
})();
</script>
</body></html>
"""


if __name__ == "__main__":
    main()
