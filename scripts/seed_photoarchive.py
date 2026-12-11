#!/usr/bin/env python3
"""Import the NMBGMR Photo & Document Archive (photoarchive.nmt.edu, ResourceSpace) into
InvenioRDM. The field mapping and the decisions behind it: docs/photoarchive-migration.md.

Scope: the archive's Photo and Document resources (about 7,500 and 3,100). Its Samples
resources (core, cuttings, thin sections, hand samples: depth intervals and box numbers on
a well) belong in Ocotillo's Thing/Sample model and are skipped here, as are the two
PubVisuals/PubMaps test records.

Metadata comes from the archive's own "CSV Export - metadata" (search results > Actions,
with "Include data from all accessible fields" ticked), one file per resource type or one
for everything. Files come from one of:

  --rs-url + RS_USER/RS_KEY   the ResourceSpace API, with a key from an archive admin (the
                              admin's user > API key). Fetches originals, open or restricted,
                              plus alternative files and the "pre" preview used as the
                              search-result thumbnail.
  --files-dir DIR             originals already copied off the archive server, matched on the
                              export's "Original filename" (or <resource id>.<ext>).
  --no-files                  metadata only.

The archive answers a first visit with a JavaScript browser check, so the API host has to
let this importer through (an allow rule for its address or User-Agent on the archive
server); the importer does not try to get past the check.

Standard library only (plus pypdf/pypdfium2 when present, for PDF text and covers, through
seed_geoinfo.py, which must sit next to this script).

    # What the export maps to, and what doesn't map cleanly (writes nothing, no network)
    python3 scripts/seed_photoarchive.py --export photo.csv --export document.csv --stats

    # Preview a few records as InvenioRDM JSON
    python3 scripts/seed_photoarchive.py --export photo.csv --refs 1,25,983 --dry-run

    # For real
    export INVENIO_URL=https://... INVENIO_TOKEN=...
    export RS_USER=... RS_KEY=...
    python3 scripts/seed_photoarchive.py --export photo.csv --export document.csv \\
        --rs-url https://photoarchive.nmt.edu --map-out photoarchive-map.csv

Re-running is safe: resources already imported (matched on the archive URL stored as an
identifier, https://photoarchive.nmt.edu/pages/view.php?ref=<id>) are skipped, or refreshed
in place with --update. --map-out writes archive ID -> record ID, the table the redirects
from the old site are built from.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import csv
import gzip
import hashlib
import html
import io
import json
import os
import re
import sys
import threading
import urllib.parse
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed_geoinfo as geo  # noqa: E402  (shared Invenio client, name parsing, PDF text)

ARCHIVE = "https://photoarchive.nmt.edu"
VIEW_URL = ARCHIVE + "/pages/view.php?ref={ref}"
PUBLISHER = geo.PUBLISHER
ARCHIVE_NAME = "NMBGMR Photo & Document Archive"
# A hand-picked sample (open access, dated, mapped) with the files the archive offers
# anonymously, for a demo import without an API key: --demo.
DEMO_DIR = Path(__file__).resolve().parent / "photoarchive_demo"

# Before the earliest dated item in the archive (~1872); the end is the year the item was
# entered. Used when the archive gives no usable date ("Unknown", "Pre 1998", blank).
UNKNOWN_START = 1850

# ~55 m either side of a catalogued point: map search matches regions, not points.
POINT_HALF_DEG = 0.0005

# Rough New Mexico bounds with a margin, to catch swapped or unsigned coordinates.
NM_BBOX = (-109.3, 31.1, -102.8, 37.2)  # west, south, east, north

KINDS = {
    "Photo": {"key": "photo", "community": "nmbgmr-photo-archive"},
    "Document": {"key": "document", "community": "nmbgmr-document-archive"},
}

COMMUNITIES = [
    {"slug": "nmbgmr-photo-archive", "title": "Photo Archive", "type": "organization",
     "description": "Historic photographs of New Mexico mining, coal, fieldwork and landscapes "
                    "from the Bureau's Photo & Document Archive.",
     "page": "<p>Photographs from the <strong>New Mexico Bureau of Geology and Mineral Resources</strong> "
             "Photo &amp; Document Archive: historic mining and coal photographs (about 1880 to 1960) from "
             "the Bureau's Mining, Coal and Geologic Information Center archives, donor collections, "
             "fieldwork and publication photographs.</p>\n<p>Filter by county, commodity or mining "
             "district, or explore by location with <a href='/map-search'>Map search</a>. Each record "
             "gives the credit line to use when you reproduce the photograph.</p>"},
    {"slug": "nmbgmr-document-archive", "title": "Historic Document Archive", "type": "organization",
     "description": "Historic maps, reports, field notes and correspondence from the Bureau's "
                    "mining, coal and Geologic Information Center archives.",
     "page": "<p>Documents from the <strong>New Mexico Bureau of Geology and Mineral Resources</strong> "
             "Photo &amp; Document Archive: mine maps and sketch maps, consultant and Bureau reports, "
             "field notes, assays, correspondence and newspaper clippings, mostly about New Mexico "
             "mines and mining districts.</p>\n<p>Filter by county, commodity or mining district, or "
             "explore by location with <a href='/map-search'>Map search</a>.</p>"},
]

# Rights by the archive's "Copyright code". The archive's codes say how to use an item more
# than who holds it, so these are deliberately cautious; the archivist should confirm them
# (docs/photoarchive-migration.md, "Rights").
RIGHTS = {
    "nmbgmr": geo.BUREAU_RIGHTS,
    "please use citation included with item.": {
        "title": {"en": "Use with credit"},
        "description": {"en": "Reproduce only with the credit line given. For publication or commercial "
                              "use, contact the New Mexico Bureau of Geology and Mineral Resources."},
    },
    "educational use only. contact nmbgmr.": {
        "title": {"en": "In Copyright - Educational Use Permitted"},
        "description": {"en": "Educational use only. Contact the New Mexico Bureau of Geology and "
                              "Mineral Resources for any other use."},
        "link": "https://rightsstatements.org/vocab/InC-EDU/1.0/",
    },
    "copyright unknown.": {
        "title": {"en": "Copyright Undetermined"},
        "description": {"en": "The copyright status of this item has not been determined."},
        "link": "https://rightsstatements.org/vocab/UND/1.0/",
    },
    "usgs": {
        "title": {"en": "No Copyright - United States"},
        "description": {"en": "A U.S. Geological Survey work, in the public domain in the United States."},
        "link": "https://rightsstatements.org/vocab/NoC-US/1.0/",
    },
    "blm": {
        "title": {"en": "No Copyright - United States"},
        "description": {"en": "A Bureau of Land Management work, in the public domain in the United States."},
        "link": "https://rightsstatements.org/vocab/NoC-US/1.0/",
    },
    "all rights reserved.": {
        "title": {"en": "In Copyright"},
        "description": {"en": "All rights reserved. Contact the New Mexico Bureau of Geology and "
                              "Mineral Resources about permission to reuse."},
        "link": "https://rightsstatements.org/vocab/InC/1.0/",
    },
    "nmgs": {
        "title": {"en": "In Copyright"},
        "description": {"en": "© New Mexico Geological Society."},
        "link": "https://rightsstatements.org/vocab/InC/1.0/",
    },
}
RIGHTS_NOT_EVALUATED = {
    "title": {"en": "Copyright Not Evaluated"},
    "description": {"en": "The copyright status of this item has not been evaluated."},
    "link": "https://rightsstatements.org/vocab/CNE/1.0/",
}

NGGDPP = "National Geological and Geophysical Data Preservation Program (NGGDPP)"
USGS_AWARD = re.compile(r"\bG\d{2}[A-Z]{2}\d{5}\b")

COUNTY_FIX = {"dona ana": "Doña Ana", "debaca": "De Baca", "de baca": "De Baca"}
NM_COUNTIES = {c.lower(): c for c in geo.NM_COUNTIES}
MINE_ID = re.compile(r"\bNM[A-Z]{2}\d{4}\b")

# Document genre columns -> InvenioRDM resource type (first match wins, in this order).
PUBLISHED_TYPES = {
    "newspaper article": "publication-article", "journal/magazine article": "publication-article",
    "newsletter": "publication-article", "book": "publication-book", "guidebook": "publication-book",
    "excerpt of printed matter": "publication-section", "bulletin": "publication-report",
    "circular": "publication-report",
}
GENRE_COLUMNS = ["Document Type", "PublishedDocType", "Unpublished", "Correspondence",
                 "Field Data", "GovernmentDoc", "Artifact_Documents", "OtherDocument"]

# Columns shown as "Technical information" on the record: (column, label).
TECH_COLUMNS = [
    ("Original filename", "Original filename"),
    ("Media", "Original medium"),
    ("Print Color", "Color"),
    ("Source", "Digitized from"),
    ("dpi", "Scan resolution (dpi)"),
    ("Scan date (yyyy-mm-dd)", "Scanned"),
    ("Camera make / model", "Camera"),
    ("Negative No.", "Negative number"),
    ("Slide No.", "Slide number"),
    ("DocumentQuality", "Archive copy"),
    ("MapNo", "Map number"),
    ("Map Type", "Map type"),
    ("RoomLocated", "Shelved in"),
    ("Folders", "Folder"),
    ("NMBGMRCollectionID", "Archive series"),
    ("Historic mine ID", "Historic mines database ID"),
    ("HistoricExplanation", "Provenance"),
]


# --------------------------------------------------------------------------- export


def read_export(path):
    """Rows of a ResourceSpace CSV export (plain or .gz), keys and values stripped."""
    raw = Path(path).read_bytes()
    if path.endswith(".gz"):
        raw = gzip.decompress(raw)
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]


def clean(value):
    return re.sub(r"\s+", " ", (value or "").replace("\u200b", "")).strip()


def split_list(value):
    """A list field: ';'-separated when it has semicolons, otherwise ','-separated."""
    value = clean(value)
    if not value:
        return []
    parts = value.split(";") if ";" in value else value.split(",")
    return [p.strip(" .") for p in parts if p.strip(" .")]


def tree_values(value):
    """ResourceSpace tree/category fields: '"Volcanic/Intrusive-Made from lava","Veins"'."""
    return [v for v in re.findall(r'"([^"]*)"', value or "") if v] or ([clean(value)] if clean(value) else [])


def dedupe(items):
    seen, out = set(), []
    for item in items:
        k = item.lower()
        if item and k not in seen:
            seen.add(k)
            out.append(item)
    return out


# --------------------------------------------------------------------------- dates

_FUZZY = re.compile(r"~|\bca\.?\s|\bcirca\b|\bc\.\s|\bearly\b|\bmid\b|\blate\b|\bsummer\b|\bspring\b"
                    r"|\bfall\b|\bwinter\b|\bapprox", re.I)
_YEAR = re.compile(r"(?<!\d)(1[789]\d\d|20\d\d)('?s)?(?!\d)")
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _ymd(y, m=None, d=None):
    """EDTF for a calendar date (or month / year); None if it isn't one."""
    try:
        y = int(y)
        if not 1700 <= y <= date.today().year:
            return None
        if m is None:
            return f"{y:04d}"
        m = int(m)
        if d is None:
            return f"{y:04d}-{m:02d}" if 1 <= m <= 12 else None
        return date(y, m, int(d)).isoformat()
    except (TypeError, ValueError):
        return None


def _two_digit_year(yy):
    yy = int(yy)
    return 2000 + yy if yy <= date.today().year % 100 else 1900 + yy


def parse_date(raw):
    """The archive's "Historic date" -> (EDTF date or interval, approximate?).

    The field is free text: 1905, 1938-09, 1939-04-28, 2025/09/25, 12/31/2021, 07-20-2022,
    11-19-91, ~1890, 1990s, 1950's/1960's, 1890/1910, ~1930-1950, late 1920s ; early 1930s,
    June 1979. Returns (None, False) for blanks, "Unknown" and open-ended "Pre 1998"."""
    s = clean(raw)
    if not s or re.fullmatch(r"(?i)unknown|n/?a|none|\?+", s) or re.match(r"(?i)pre\b|before\b", s):
        return None, False
    approx = bool(_FUZZY.search(s))
    t = re.sub(r"^[~\s]+|(?i:\b(?:ca\.?|circa|c\.)\s*)", "", s).strip()
    # ISO-like: 1905 / 1938-09 / 1939-04-28 / 2019-11-7 / 2025/09/25
    m = re.fullmatch(r"(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?", t)
    if m and (m.group(2) is None or int(m.group(2)) <= 12):
        v = _ymd(*m.groups())
        if v:
            return v, approx
    # US order: 12/31/2021, 07-20-2022, 7/13/23, 11-19-91
    m = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{2}|\d{4})", t)
    if m:
        mm, dd, yy = m.groups()
        v = _ymd(_two_digit_year(yy) if len(yy) == 2 else yy, mm, dd)
        if v:
            return v, approx
    # Month intervals: 1989-01/1989-02
    m = re.fullmatch(r"(\d{4})-(\d{2})/(\d{4})-(\d{2})", t)
    if m:
        a, b = _ymd(m.group(1), m.group(2)), _ymd(m.group(3), m.group(4))
        if a and b and a <= b:
            return f"{a}/{b}", approx
    # "June 1979", "May,75"
    m = re.fullmatch(r"([A-Za-z]{3})[a-z]*[ ,.]+(\d{2}|\d{4})", t)
    if m and m.group(1).lower() in _MONTHS:
        yy = m.group(2)
        v = _ymd(_two_digit_year(yy) if len(yy) == 2 else yy, _MONTHS[m.group(1).lower()])
        if v:
            return v, approx
    # Anything else with years in it: a year, a decade, or the span of all years named.
    years = []
    for y, decade in _YEAR.findall(t):
        y = int(y)
        if decade:
            years += [y, y + 9]
        else:
            years.append(y)
    years = [y for y in years if 1700 <= y <= date.today().year]
    if not years:
        return None, False
    lo, hi = min(years), max(years)
    return (f"{lo}" if lo == hi else f"{lo}/{hi}"), approx


def upper_bound(raw):
    """The year in an open-ended "Pre 1998" / "before 1920", or None."""
    m = re.match(r"(?i)\s*(?:pre|before)\b\D*(\d{4})", raw or "")
    return int(m.group(1)) if m else None


def entered_year(row):
    m = re.match(r"(\d{4})", row.get("Date entered (yyyy-mm-dd)", ""))
    return int(m.group(1)) if m else date.today().year


# --------------------------------------------------------------------------- mapping


def kind_of(row):
    return KINDS.get(row.get("Resource type", ""))


def record_url(row):
    return VIEW_URL.format(ref=row["Resource ID(s)"])


def creators_for(row):
    raw = clean(row.get("Creator"))
    raw = re.sub(r"(?i)\b(?:dr|prof)\.?\s+|\bcourtesy of\s+|\bphoto(?:graph)?\s+by\s+", "", raw)
    people = geo.parse_authors(raw) if raw else []
    if not people:
        # The archive often doesn't know who took a photo or wrote a document. Invenio needs
        # a creator; "Unknown" says so rather than crediting the Bureau with the work.
        people = [{"person_or_org": {"type": "organizational", "name": "Unknown"}}]
    return people


def counties_for(row):
    state = clean(row.get("State"))
    if state and state.lower() != "new mexico":
        return []
    out = []
    for c in split_list(row.get("County")):
        c = COUNTY_FIX.get(c.lower(), c)
        if c.lower() in NM_COUNTIES:
            out.append(NM_COUNTIES[c.lower()])
    return dedupe(out)


def point_for(row):
    """(lon, lat, note) from the catalogued coordinates, or None. A New Mexico item whose
    longitude lost its sign is fixed; one that still falls outside New Mexico is dropped."""
    try:
        lat = float(row.get("Latitude (decimal)") or "nan")
        lon = float(row.get("Longitude (decimal)") or "nan")
    except ValueError:
        return None
    if lat != lat or lon != lon or (lat == 0 and lon == 0) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    note = None
    state = clean(row.get("State")).lower()
    if state in ("", "new mexico"):
        w, s, e, n = NM_BBOX
        if lon > 0 and w <= -lon <= e and s <= lat <= n:
            lon, note = -lon, "longitude sign corrected"
        if not (w <= lon <= e and s <= lat <= n):
            return None if state == "new mexico" else (lon, lat, note)
    return lon, lat, note


def square_wkt(lon, lat, half=POINT_HALF_DEG):
    w, e, s, n = round(lon - half, 6), round(lon + half, 6), round(lat - half, 6), round(lat + half, 6)
    return f"POLYGON(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))"


def place_for(row):
    bits = [clean(row.get("Location"))]
    if not bits[0]:
        county, state = clean(row.get("County")), clean(row.get("State"))
        bits = [f"{county} County" if county else "", state]
    return ", ".join(b for b in bits if b) or None


def resource_type_for(row, kind):
    if kind["key"] == "photo":
        return "image-photo"
    published = [v.lower() for v in split_list(row.get("PublishedDocType"))]
    for p in published:
        if p in PUBLISHED_TYPES:
            return PUBLISHED_TYPES[p]
    unpublished = [v.lower() for v in split_list(row.get("Unpublished"))]
    if "thesis" in unpublished:
        return "publication-dissertation"
    doc_types = [v.lower() for v in split_list(row.get("Document Type"))]
    if "report" in doc_types or {"other report", "consultant reports"} & set(unpublished):
        return "publication-report"
    keywords = {v.lower() for v in split_list(row.get("Keywords - Subject"))}
    if clean(row.get("Map Type")) or {"sketch maps", "maps", "mine locations"} & set(doc_types) \
            or {"map", "maps"} & keywords:
        return "image-map"
    return "publication-other"


def subjects_for(row, counties, commodities):
    words = ["New Mexico"] if not clean(row.get("State")) or clean(row.get("State")).lower() == "new mexico" else []
    for col in ("Keywords - Main", "Keywords - Subject", "Keywords - Other"):
        words += split_list(row.get(col))
    for col in GENRE_COLUMNS:
        words += split_list(row.get(col))
    for path in tree_values(row.get("RockTypeTree")):
        words += [seg.split("-")[0].strip() for seg in path.split("/")]
    words += [f"{c} County" for c in counties] + commodities
    return [{"subject": w} for w in dedupe(w for w in words if 1 < len(w) <= 250)]


def rights_for(row):
    code = clean(row.get("Copyright code")).lower()
    base = RIGHTS.get(code, RIGHTS_NOT_EVALUATED)
    credit = clean(row.get("Credit"))
    rights = json.loads(json.dumps(base))  # a copy: the description is per record
    if credit:
        rights["description"]["en"] = f"Credit: {credit}. " + rights["description"]["en"]
    return [rights]


def funding_for(row):
    grant = clean(row.get("GrantFund"))
    out = []
    for award in dedupe(USGS_AWARD.findall(grant)):
        out.append({"funder": {"name": "U.S. Geological Survey"},
                    "award": {"title": {"en": NGGDPP}, "number": award}})
    if re.search(r"(?i)healy foundation", grant):
        out.append({"funder": {"name": "Healy Foundation"}})
    return out


def mine_ids_for(row):
    ids = MINE_ID.findall(row.get("Mines database ID") or "")
    if "mines dbase" in (row.get("Database_CategoryTree") or "").lower():
        ids += MINE_ID.findall(row.get("Database_RecordID") or "")
    return dedupe(ids)


def published_in(row):
    title = clean(row.get("PublicationTitle"))
    if not title:
        return None
    bits = [title]
    for col, label in (("Volume", "v."), ("Issue", "no."), ("PageRange", "p.")):
        if clean(row.get(col)):
            bits.append(f"{label} {clean(row[col])}")
    publisher = clean(row.get("Publisher"))
    return ", ".join(bits) + (f" ({publisher})" if publisher else "")


def technical_info(row, raw_date, edtf, point_note):
    h = html.escape
    items = [("Archive resource ID", row["Resource ID(s)"])]
    if raw_date and raw_date != edtf:
        items.append(("Date as catalogued", raw_date))
    pub = published_in(row)
    if pub:
        items.append(("Published in", pub))
    for col, label in TECH_COLUMNS:
        v = clean(row.get(col))
        if col == "NMBGMRCollectionID":
            v = "; ".join(tree_values(row.get(col)))
        if v:
            items.append((label, v))
    db = "; ".join(tree_values(row.get("Database_CategoryTree")))
    rid = clean(row.get("Database_RecordID"))
    if db and db.upper() not in ("NA", "UNKNOWN") and rid and rid not in ("0", "NA"):
        items.append(("Source database record", f"{db}: {rid}"))
    loc = [clean(row.get("datumcoord")), clean(row.get("LocationSource"))]
    if any(loc) or point_note:
        items.append(("Coordinates", ", ".join(filter(None, [
            f"datum {loc[0]}" if loc[0] else "", f"located from {loc[1]}" if loc[1] else "",
            point_note or ""]))))
    grant = clean(row.get("GrantFund"))
    if grant and not USGS_AWARD.search(grant) and "healy" not in grant.lower():
        items.append(("Grant or project", grant))
    lis = "".join(f"<li><strong>{h(k)}:</strong> {h(v)}</li>" for k, v in items)
    return f"<p>From the {h(ARCHIVE_NAME)}.</p><ul>{lis}</ul>"


def related_for(row):
    out = []
    for value in split_list(row.get("URL-DOI")):
        doi = re.search(r"\b(10\.\d{4,9}/\S+)", value)
        if doi:
            out.append({"identifier": doi.group(1).rstrip("."), "scheme": "doi"})
        elif re.match(r"https?://", value):
            out.append({"identifier": value, "scheme": "url"})
    # The archive copy is a scan of the cited publication.
    return [dict(r, relation_type={"id": "isderivedfrom"}) for r in out]


def to_invenio(row, with_files=True):
    """One archive row -> an InvenioRDM record (pids, access, files, metadata, custom_fields)."""
    kind = kind_of(row)
    raw_date = clean(row.get("Historic date (YYYY-MM-DD)"))
    edtf, approx = parse_date(raw_date)
    entered = entered_year(row)
    counties = counties_for(row)
    commodities = dedupe(c.lower() for c in split_list(row.get("Commodity")))
    point = point_for(row)
    title = clean(row.get("Title")) or f"{row.get('Resource type', 'Item')} {row['Resource ID(s)']} " \
                                       f"({clean(row.get('Original filename'))})"
    meta = {
        "resource_type": {"id": resource_type_for(row, kind)},
        "title": title,
        "publication_date": edtf or f"{UNKNOWN_START}/{max(upper_bound(raw_date) or entered, UNKNOWN_START)}",
        "creators": creators_for(row),
        "publisher": PUBLISHER,
        "identifiers": [{"identifier": record_url(row), "scheme": "url"}],
        "subjects": subjects_for(row, counties, commodities),
        "rights": rights_for(row),
        "additional_descriptions": [{"type": {"id": "technical-info"},
                                     "description": technical_info(row, raw_date, edtf, point and point[2])}],
    }
    comments = clean(row.get("Comments"))
    if comments:
        meta["description"] = f"<p>{html.escape(comments)}</p>"
    dates = []
    if edtf:
        dates.append({"date": edtf, "type": {"id": "created"},
                      "description": ("Approximate; " if approx else "") + f"catalogued as \"{raw_date}\""})
    m = re.match(r"\d{4}-\d{2}-\d{2}", row.get("Date entered (yyyy-mm-dd)", ""))
    if m:
        dates.append({"date": m.group(0), "type": {"id": "available"},
                      "description": f"Entered in the {ARCHIVE_NAME}"})
    if dates:
        meta["dates"] = dates
    funding = funding_for(row)
    if funding:
        meta["funding"] = funding
    related = related_for(row)
    if related:
        meta["related_identifiers"] = related
    if point:
        lon, lat, _ = point
        feature = {"geometry": {"type": "Point", "coordinates": [lon, lat]}}
        if place_for(row):
            feature["place"] = place_for(row)
        meta["locations"] = {"features": [feature]}

    cf = {
        "nmbgmr:counties": counties,
        "nmbgmr:commodities": commodities,
        "nmbgmr:mining_districts": dedupe(clean(d) for d in (row.get("Mining District") or "").split(";")),
        "nmbgmr:archive_collection": clean(row.get("Collection or Project name")),
        "nmbgmr:mine_ids": mine_ids_for(row),
        # Archive items predate April 2027: historical, unchecked (nmbgmr_site/accessibility.py).
        "nmbgmr:accessibility": "historical",
    }
    if point:
        cf["nmbgmr:region_of_interest"] = square_wkt(point[0], point[1])
        cf["nmbgmr:region_precision"] = "point"
    restricted = row.get("Access", "").lower() == "restricted"
    return {
        "access": {"record": "public", "files": "restricted" if restricted else "public"},
        "files": {"enabled": with_files},
        "metadata": meta,
        "custom_fields": {k: v for k, v in cf.items() if v not in (None, "", [])},
    }


# --------------------------------------------------------------------------- files


class ResourceSpace:
    """The archive's API: GET <base>/api/?user=U&function=F&param1=...&sign=S, where S is
    sha256(private key + query string). Positional paramN arguments, which every
    ResourceSpace version since 8 accepts. Check against the archive (SVN 10.7) before a
    full run: --check-files does."""

    def __init__(self, base, user, key):
        self.base, self.user, self.key = base.rstrip("/"), user, key

    def call(self, function, *params):
        query = urllib.parse.urlencode(
            [("user", self.user), ("function", function)] + [(f"param{i}", p) for i, p in enumerate(params, 1)])
        sign = hashlib.sha256((self.key + query).encode()).hexdigest()
        status, payload = geo.http("GET", f"{self.base}/api/?{query}&sign={sign}", timeout=120)
        if status != 200:
            raise RuntimeError(f"ResourceSpace {function} failed ({status}): {str(payload)[:200]}")
        if isinstance(payload, (bytes, str)):
            text = payload.decode() if isinstance(payload, bytes) else payload
            try:
                payload = json.loads(text)
            except ValueError:
                payload = text.strip().strip('"')
        return payload

    def path(self, ref, ext, size="", alternative=-1):
        """URL of a resource's file: the original (size ""), or a preview size ("pre", "scr")."""
        # get_resource_path(ref, getfilepath, size, generate, extension, page, watermarked, alternative)
        url = self.call("get_resource_path", ref, 0, size, 1, ext, 1, 0, alternative)
        if not isinstance(url, str) or not url.startswith("http"):
            raise RuntimeError(f"no file URL for {ref} ({size or 'original'}): {str(url)[:200]}")
        return url

    def alternatives(self, ref):
        rows = self.call("get_alternative_files", ref)
        return rows if isinstance(rows, list) else []

    def fetch(self, url):
        return geo.download(url)


class LocalFiles:
    """Originals copied off the archive server, found by original filename or resource ID."""

    def __init__(self, root):
        self.by_name, self.by_ref = {}, {}
        for p in Path(root).rglob("*"):
            if p.is_file():
                self.by_name.setdefault(p.name.lower(), p)
                m = re.match(r"(\d+)(?:[._]|$)", p.name)
                if m:
                    self.by_ref.setdefault(m.group(1), p)

    def find(self, row):
        name = clean(row.get("Original filename")).lower()
        return self.by_name.get(name) or self.by_ref.get(row["Resource ID(s)"])


def safe_key(name, fallback):
    key = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", clean(name)).strip(" .")
    return key or fallback


def file_ext(row):
    m = re.search(r"\.([A-Za-z0-9]{2,5})$", clean(row.get("Original filename")))
    return m.group(1).lower() if m else "jpg"


def plan_files(row, rs=None, local=None):
    """Files to upload: [{key, description, fetch, preview}], originals first, and the
    thumbnail fetcher for search results (or None)."""
    ref, ext = row["Resource ID(s)"], file_ext(row)
    key = safe_key(Path(clean(row.get("Original filename"))).name, f"{ref}.{ext}")
    files, thumb = [], None
    if local:
        p = local.find(row)
        if p:
            suffix = p.suffix.lower()
            # Demo files are named <ref>_<size>_<name> (scripts/photoarchive_demo): a screen or
            # print-size copy keeps the original's name with a suffix saying so.
            copy = re.match(rf"{ref}_(scr|lpr)_", p.name)
            name = Path(key).stem + ("_screen" if copy and copy.group(1) == "scr" else "_print" if copy else "") + suffix
            files.append({"key": safe_key(name, key),
                          "description": "Screen-size copy" if copy and copy.group(1) == "scr"
                          else "Low-resolution print copy" if copy else "Archive original",
                          "fetch": p.read_bytes, "preview": suffix not in (".tif", ".tiff")})
            if suffix in (".jpg", ".jpeg") and p.stat().st_size <= 2 * 1024 * 1024:
                thumb = p.read_bytes  # search-result thumbnail
        return files, thumb
    if not rs:
        return files, thumb
    files.append({"key": key, "description": "Archive original",
                  "fetch": lambda: rs.fetch(rs.path(ref, ext)), "preview": ext not in ("tif", "tiff")})
    if ext in ("tif", "tiff"):
        # Browsers can't show TIFF: the archive's screen-size JPEG becomes the preview.
        files.append({"key": f"{Path(key).stem}_screen.jpg", "description": "Screen-size copy (JPEG)",
                      "fetch": lambda: rs.fetch(rs.path(ref, "jpg", size="scr")), "preview": True})
    used = {f["key"].lower() for f in files}
    for alt in rs.alternatives(ref):
        alt_ext = (alt.get("file_extension") or "jpg").lower()
        alt_key = safe_key(alt.get("file_name") or alt.get("name"), f"{ref}_alt{alt.get('ref')}.{alt_ext}")
        if alt_key.lower() in used:
            alt_key = f"{Path(alt_key).stem}_alt{alt.get('ref')}{Path(alt_key).suffix}"
        used.add(alt_key.lower())
        files.append({"key": alt_key, "description": clean(alt.get("description") or alt.get("name")) or "Alternative file",
                      "fetch": (lambda a=alt, e=alt_ext: rs.fetch(rs.path(ref, e, alternative=a.get("ref")))),
                      "preview": False})
    thumb = lambda: rs.fetch(rs.path(ref, "jpg", size="pre"))  # noqa: E731
    return files, thumb


# --------------------------------------------------------------------------- Invenio


class Archive(geo.Invenio):
    """The GeoInfo importer's client, with uploads from the archive instead of GeoInfo."""

    def all_imported(self, progress=False):
        return self.search_all('metadata.identifiers.identifier:"photoarchive.nmt.edu"')

    def upload_bytes(self, rid, key, content, description=None):
        qkey = urllib.parse.quote(key)
        entry = {"key": key, **({"metadata": {"description": description}} if description else {})}
        s, p = self._call_retry("POST", f"/records/{rid}/draft/files", body=[entry])
        if s not in (200, 201):
            raise RuntimeError(f"init {key} ({s}): {p}")
        s, p = self.call("PUT", f"/records/{rid}/draft/files/{qkey}/content",
                         data=content, content_type="application/octet-stream", timeout=900)
        if s not in (200, 201):
            raise RuntimeError(f"upload {key} ({s}): {p}")
        s, p = self._call_retry("POST", f"/records/{rid}/draft/files/{qkey}/commit")
        if s not in (200, 201):
            raise RuntimeError(f"commit {key} ({s}): {p}")

    def create_from_archive(self, record, files, thumb, max_mb, log):
        s, draft = self._call_retry("POST", "/records", body=record)
        if s not in (200, 201):
            raise RuntimeError(f"create draft failed ({s}): {draft}")
        rid = draft["id"]
        try:
            uploaded, preview, texts = 0, None, []
            for f in files:
                try:
                    content = f["fetch"]()
                except Exception as e:  # noqa: BLE001
                    log(f"    ! fetch {f['key']}: {e}")
                    continue
                if len(content) > max_mb * 1024 * 1024:
                    log(f"    ! {f['key']}: {len(content) / 1e6:.0f} MB, over --max-file-mb; skipped")
                    continue
                self.upload_bytes(rid, f["key"], content, f.get("description"))
                uploaded += 1
                if f.get("preview") and not preview:
                    preview = f["key"]
                if self.fulltext and f["key"].lower().endswith(".pdf"):
                    texts.append((f["key"], geo.pdf_pages(content)))
                log(f"    file {f['key']} ({len(content) / 1e6:.1f} MB)")
                del content
            record = dict(record, files={"enabled": bool(uploaded), **({"default_preview": preview} if preview else {})})
            s, p = self._call_retry("PUT", f"/records/{rid}/draft", body=record)
            if s != 200:
                raise RuntimeError(f"update draft failed ({s}): {p}")
            s, p = self._call_retry("POST", f"/records/{rid}/draft/actions/publish")
            if s not in (200, 202):
                raise RuntimeError(f"publish failed ({s}): {p}")
        except Exception:
            self.call("DELETE", f"/records/{rid}/draft")
            raise
        if any(pages for _, pages in texts):
            try:
                self.put_fulltext(rid, texts)
            except RuntimeError as e:
                log(f"    ! {e}")
        self.put_thumbnail(rid, thumb, log)
        return rid, uploaded

    def put_thumbnail(self, rid, thumb, log):
        """Search-result thumbnail (the cover sidecar, nmbgmr_site/covers.py): the archive's
        preview image, or for PDFs without one the rendered title page."""
        try:
            if thumb:
                jpg = thumb()
                if jpg and len(jpg) <= 2 * 1024 * 1024:
                    s, _ = self._call_retry("PUT", f"/nmbgmr/cover/{rid}", data=jpg, content_type="image/jpeg")
                    if s == 200:
                        return
            self.ensure_cover(rid)
        except Exception as e:  # noqa: BLE001
            log(f"    ! thumbnail: {e}")

    def refresh(self, existing, record):
        """Edit a published record in place with fresh metadata, keeping its files and preview."""
        rid = existing["id"]
        s, p = self._call_retry("POST", f"/records/{rid}/draft")
        if s not in (200, 201):
            raise RuntimeError(f"edit {rid} failed ({s}): {p}")
        record = dict(record, files={k: v for k, v in (p.get("files") or {}).items()
                                     if k in ("enabled", "default_preview") and v is not None})
        record["pids"] = p.get("pids") or {}
        s, p = self._call_retry("PUT", f"/records/{rid}/draft", body=record)
        if s != 200:
            self.call("DELETE", f"/records/{rid}/draft")
            raise RuntimeError(f"update {rid} failed ({s}): {p}")
        s, p = self._call_retry("POST", f"/records/{rid}/draft/actions/publish")
        if s not in (200, 202):
            raise RuntimeError(f"publish {rid} failed ({s}): {p}")
        return rid


# --------------------------------------------------------------------------- main

_print_lock = threading.Lock()


def import_one(inv, row, args, rs, local):
    """Returns (status, record id): created | updated | skipped | failed."""
    kind = kind_of(row)
    ref = row["Resource ID(s)"]
    lines = []
    log = lines.append
    status, rid = "failed", ""
    try:
        record = to_invenio(row, with_files=not args.no_files)
        existing = inv.find_imported(record_url(row))
        if existing and not args.update:
            status, rid = "skipped", existing["id"]
        elif existing:
            rid, status = inv.refresh(existing, record), "updated"
        else:
            files, thumb = ([], None) if args.no_files else plan_files(row, rs, local)
            if not args.no_files and not files:
                log("    ! no file found; imported metadata only")
            rid, _ = inv.create_from_archive(record, files, thumb, args.max_file_mb, log)
            status = "created"
        inv.add_to_communities(rid, [kind["community"]])
    except Exception as e:  # noqa: BLE001
        log(f"    ! {e}")
    with _print_lock:
        print(f"[{status}] {kind['key']} {ref} -> {rid or '-'}  {clean(row.get('Title'))[:70]}", flush=True)
        for line in lines:
            print(line, flush=True)
    return status, rid


def stats(rows):
    """What the export maps to, without touching the network."""
    c = collections.defaultdict(collections.Counter)
    unparsed = collections.Counter()
    for row in rows:
        k = kind_of(row)["key"]
        rec = to_invenio(row)
        m, cf = rec["metadata"], rec["custom_fields"]
        c[k]["records"] += 1
        c[k]["restricted files"] += rec["access"]["files"] == "restricted"
        c[k]["type " + m["resource_type"]["id"]] += 1
        c[k]["dated"] += any(d["type"]["id"] == "created" for d in m.get("dates", []))
        c[k]["date unknown (fallback interval)"] += m["publication_date"].startswith(f"{UNKNOWN_START}/")
        c[k]["mapped (point)"] += "nmbgmr:region_of_interest" in cf
        c[k]["coordinates dropped (outside NM)"] += bool(clean(row.get("Latitude (decimal)"))) and \
            clean(row.get("Latitude (decimal)")) != "0" and "nmbgmr:region_of_interest" not in cf
        c[k]["longitude sign fixed"] += "longitude sign corrected" in m["additional_descriptions"][0]["description"]
        c[k]["NM county"] += bool(cf.get("nmbgmr:counties"))
        c[k]["creator unknown"] += m["creators"][0]["person_or_org"].get("name") == "Unknown"
        c[k]["funding"] += bool(m.get("funding"))
        c[k]["mine IDs"] += bool(cf.get("nmbgmr:mine_ids"))
        c[k]["rights " + m["rights"][0]["title"]["en"]] += 1
        raw = clean(row.get("Historic date (YYYY-MM-DD)"))
        if raw and not parse_date(raw)[0]:
            unparsed[raw] += 1
    for k, counter in c.items():
        print(f"\n{k}")
        for name, n in sorted(counter.items()):
            print(f"  {name:45} {n:6,}")
    print("\nDates not parsed (publication date falls back to an interval):")
    for raw, n in unparsed.most_common(25):
        print(f"  {n:5}  {raw}")


def main():
    try:  # INVENIO_URL/INVENIO_TOKEN from <repo>/.env (scripts/envfile.py; absent in the import job)
        import envfile
        envfile.load()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--export", action="append",
                    help="ResourceSpace CSV export (repeatable; .csv or .csv.gz)")
    ap.add_argument("--demo", action="store_true",
                    help=f"import the demo sample in {DEMO_DIR.relative_to(DEMO_DIR.parents[1])}: "
                         "metadata and the files the archive offers anonymously; no API key needed")
    ap.add_argument("--types", default="photo,document", help="photo,document (default both)")
    ap.add_argument("--refs", help="only these archive resource IDs, comma-separated")
    ap.add_argument("--limit", type=int, help="stop after this many resources")
    ap.add_argument("--skip-restricted", action="store_true", help="leave out resources the archive restricts")
    ap.add_argument("--rs-url", help="archive base URL for the ResourceSpace API (with RS_USER, RS_KEY)")
    ap.add_argument("--files-dir", help="directory of originals instead of the API")
    ap.add_argument("--no-files", action="store_true", help="metadata only")
    ap.add_argument("--check-files", action="store_true",
                    help="resolve the files of the first --limit resources (default 5) and stop")
    ap.add_argument("--max-file-mb", type=int, default=500, help="skip files larger than this")
    ap.add_argument("--no-fulltext", action="store_true", help="don't index PDF text")
    ap.add_argument("--update", action="store_true", help="refresh metadata of already-imported records")
    ap.add_argument("--communities-only", action="store_true",
                    help="create/update the two archive communities and file imported records into them")
    ap.add_argument("--workers", type=int, default=4, help="resources imported in parallel")
    ap.add_argument("--map-out", help="write archive ID -> Invenio record ID as CSV (for redirects)")
    ap.add_argument("--stats", action="store_true", help="summarize the mapping; no network")
    ap.add_argument("--dry-run", action="store_true", help="print the records as JSON; write nothing")
    args = ap.parse_args()

    if args.demo:
        args.export = args.export or [str(DEMO_DIR / "demo.csv")]
        if not args.no_files:
            args.files_dir = args.files_dir or str(DEMO_DIR / "files")
    if not args.export:
        ap.error("--export is required (or --demo)")
    rows = [r for path in args.export for r in read_export(path)]
    wanted = {t.strip() for t in args.types.split(",") if t.strip()}
    skipped = collections.Counter(r.get("Resource type", "?") for r in rows
                                  if not kind_of(r) or kind_of(r)["key"] not in wanted)
    rows = [r for r in rows if kind_of(r) and kind_of(r)["key"] in wanted]
    if args.refs:
        refs = {x.strip() for x in args.refs.split(",")}
        rows = [r for r in rows if r["Resource ID(s)"] in refs]
    if args.skip_restricted:
        rows = [r for r in rows if r.get("Access", "").lower() != "restricted"]
    rows.sort(key=lambda r: int(r["Resource ID(s)"]) if r["Resource ID(s)"].isdigit() else 0)
    if args.limit:
        rows = rows[:args.limit]
    print(f"{len(rows):,} resources to import" + (
        f"; not imported: {', '.join(f'{k} {n:,}' for k, n in skipped.items())}" if skipped else ""), file=sys.stderr)

    if args.stats:
        stats(rows)
        return
    if args.dry_run:
        for row in rows:
            print(json.dumps(to_invenio(row, with_files=not args.no_files), indent=2, ensure_ascii=False))
        return

    rs = local = None
    if args.files_dir:
        local = LocalFiles(args.files_dir)
    elif args.rs_url and not args.no_files:
        user, key = os.environ.get("RS_USER"), os.environ.get("RS_KEY")
        if not user or not key:
            sys.exit("--rs-url needs RS_USER and RS_KEY (an archive admin's API key)")
        rs = ResourceSpace(args.rs_url, user, key)
    elif not args.no_files:
        sys.exit("Choose where files come from: --rs-url, --files-dir, or --no-files")

    if args.check_files:
        for row in rows[:args.limit or 5]:
            files, thumb = plan_files(row, rs, local)
            print(f"{row['Resource ID(s)']}: " + (", ".join(f["key"] for f in files) or "no files"))
            for f in files[:1]:
                print(f"    original: {len(f['fetch']()):,} bytes")
        return

    base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
    if not base or not token:
        sys.exit("Set INVENIO_URL and INVENIO_TOKEN")
    inv = Archive(base, token, fulltext=not args.no_fulltext)
    inv.check()
    for c in COMMUNITIES:
        print(f"community {c['slug']}: {inv.ensure_community(c)}", file=sys.stderr)

    if args.communities_only:
        by_slug = {k["key"]: k["community"] for k in KINDS.values()}
        for hit in inv.all_imported():
            rtype = hit["metadata"]["resource_type"]["id"]
            inv.add_to_communities(hit["id"], [by_slug["photo" if rtype == "image-photo" else "document"]])
        return

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(import_one, inv, row, args, rs, local): row for row in rows}
        for fut in concurrent.futures.as_completed(futures):
            status, rid = fut.result()
            results.append((futures[fut], status, rid))
    totals = collections.Counter(s for _, s, _ in results)
    print("\n" + ", ".join(f"{k} {n:,}" for k, n in sorted(totals.items())), file=sys.stderr)

    if args.map_out:
        with open(args.map_out, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["archive_ref", "archive_url", "status", "record_id", "record_url"])
            for row, status, rid in sorted(results, key=lambda x: int(x[0]["Resource ID(s)"])):
                w.writerow([row["Resource ID(s)"], record_url(row), status, rid,
                            f"{inv.base}/records/{rid}" if rid else ""])
        print(f"wrote {args.map_out}", file=sys.stderr)
    if totals.get("failed"):
        sys.exit(1)


if __name__ == "__main__":
    main()
