#!/usr/bin/env python3
"""Seed InvenioRDM with NMBGMR publications from GeoInfo, organized into communities.

Crawls https://geoinfo.nmt.edu (index + detail pages) for these series:

    ofr        Open-file Reports         /publications/openfile/
    bulletin   Bulletins                 /publications/monographs/bulletins/
    circular   Circulars                 /publications/monographs/circulars/
    ofgm       Open-file Geologic Maps   /publications/maps/geologic/ofgm/
    memoir     Memoirs                   /publications/monographs/memoirs/
    gm         Geologic Maps (GM series) /publications/maps/geologic/gm/
    nmg        New Mexico Geology        /publications/periodicals/nmg/backissues/
               (the journal: one record per article with a DOI, number = DOI suffix)
    hr gw hs rm  water reports, Resource Maps; ar  Open-file Argon Reports
    lg em      Lite Geology, New Mexico Earth Matters (one record per issue)
    st dm      Scenic Trips, Decision-Makers Field Guides (bookstore lists)
    nmms       New Mexico Mineral Symposium abstracts (number = DOI suffix "2010.350")
    iw         Isochron/West (one record per paper, number = issue.first page)

samples each series evenly across its number range (1940s to today), maps every
publication to InvenioRDM metadata (title, authors, year, abstract, NMBGMR DOI, link back
to GeoInfo), fills the NMBGMR custom fields (series, number, counties, quadrangles, scale,
physical description, revision date, region of interest, print editions), plus ISBNs,
supersedes/companion relations, volume authors, co-publishers, STATEMAP funding and file
captions (README "Sample data from GeoInfo"), uploads its files, publishes it,
and adds it to communities: an umbrella "NMBGMR Publications" community plus topic
communities chosen by keywords.

Geologic maps get their footprint polygon (region of interest + metadata.locations),
quadrangle and counties from the NMBGMR map portal (maps.nmt.edu ArcGIS services). Other
series get counties and quadrangles detected in their title/abstract, and the outline of
those counties (from the same portal) as a rough, county-level region of interest
(nmbgmr:region_precision = "county") so map search covers them too.

The text of each PDF is extracted (pdftotext if installed, else pypdf) and sent to the
instance's full-text endpoint (PUT /api/nmbgmr/fulltext/<id>) so searches match words inside
the publications, page by page (so search results can open the PDF at the matching page).
--fulltext does the same for already-imported records that have no text yet, or text stored
without page numbers by an older import, downloading their PDFs from Invenio.

Standard library only (plus pypdf when pdftotext isn't installed). Polite: one request per second to geoinfo.nmt.edu.

    # Preview (writes nothing)
    python3 scripts/seed_geoinfo.py --series ofr,bulletin,circular --count 20 --dry-run

    # For real (token from Invenio: user menu > Applications > Personal access tokens)
    export INVENIO_URL=https://136-81-238-209.sslip.io
    export INVENIO_TOKEN=...
    python3 scripts/seed_geoinfo.py --series ofr,bulletin,circular --count 20

    # Only create communities and file already-imported records into them
    python3 scripts/seed_geoinfo.py --communities-only

    # Backfill: county-level regions (metadata refresh) and PDF text for everything imported
    python3 scripts/seed_geoinfo.py --update --fulltext --count 10000

Re-running is safe: publications already imported (matched on the GeoInfo URL stored as an
identifier) are not duplicated. Ones imported without files get a new version with files,
--update refreshes metadata/custom fields of already-imported records in place, and every
imported record is (re)checked for community membership.
"""

from __future__ import annotations

import argparse
import collections
import html
import http.client as http_client
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

GEOINFO = "https://geoinfo.nmt.edu"
PUBLISHER = "New Mexico Bureau of Geology and Mineral Resources"
# Rights for Bureau publications and GeoInfo datasets, from GeoInfo's copyright and
# permissions pages (publications/about/copyright.html, permissions.html): copyrighted, all
# rights reserved, unlimited educational copies allowed. rightsstatements.org's
# "In Copyright - Educational Use Permitted" says exactly that, in a form harvesters know.
BUREAU_RIGHTS = {
    "title": {"en": "In Copyright - Educational Use Permitted"},
    "description": {"en": "© New Mexico Bureau of Geology and Mineral Resources or the listed copyright holder; "
                          "all rights reserved. Unlimited copies may be made for educational use without prior "
                          "permission. If properly cited, small portions may be reproduced for non-commercial "
                          "scholarship or research (fair use). All other uses, including commercial use, need "
                          "prior permission from the Bureau: see "
                          "https://geoinfo.nmt.edu/publications/about/permissions.html"},
    "link": "https://rightsstatements.org/vocab/InC-EDU/1.0/",
}
# The repository drops usage events from this agent (image/site/nmbgmr_site/stats.py,
# OWN_AGENTS): fetching PDFs back for covers and full text isn't a download. Keep the
# "invenio-infra-seed/" prefix.
USER_AGENT = "invenio-infra-seed/0.4 (InvenioRDM importer)"
CRAWL_DELAY = 1.0

SERIES = {
    "ofr": {
        "name": "Open-file Report",
        "index": GEOINFO + "/publications/openfile/home.cfml?ListBy=Number&From={start}",
        "link": r'details\.cfml\?Volume=([^"&\'>\s]+)',
        "details": GEOINFO + "/publications/openfile/details.cfml?Volume={number}",
        "resource_type": "publication-report",
        "cf_series": "Open-file Report",
    },
    "bulletin": {
        "name": "Bulletin",
        "index": GEOINFO + "/publications/monographs/bulletins/home.cfm?show=ByNumber&From={start}",
        "link": r'href="/publications/monographs/bulletins/(\d+[A-Za-z]?)/"',
        "details": GEOINFO + "/publications/monographs/bulletins/{number}/",
        "resource_type": "publication-book",
        "cf_series": "Bulletin",
    },
    "circular": {
        "name": "Circular",
        "index": GEOINFO + "/publications/monographs/circulars/home.cfm?show=ByNumber&From={start}",
        "link": r'href="/publications/monographs/circulars/(\d+[A-Za-z]?)/"',
        "details": GEOINFO + "/publications/monographs/circulars/{number}/",
        "resource_type": "publication-report",
        "cf_series": "Circular",
    },
    "ofgm": {
        "name": "Open-file Geologic Map",
        "index": GEOINFO + "/publications/maps/geologic/ofgm/home.cfml?ListBy=Number&From={start}",
        "link": r'details\.cfml\?volume=(\d+[A-Za-z]?)',
        "details": GEOINFO + "/publications/maps/geologic/ofgm/details.cfml?volume={number}",
        "resource_type": "image-map",
        "cf_series": "Open-file Geologic Map",
        "footprint_type": "OF-GM",
    },
    "memoir": {
        "name": "Memoir",
        "index": GEOINFO + "/publications/monographs/memoirs/home.cfm?show=ByNumber&From={start}",
        "step": 10,
        # Lettered volumes of a set have their own pages under the set's: /memoirs/50/A/
        # (number "50A"). See details_url.
        "link": r'href="/publications/monographs/memoirs/(\d+(?:/?[A-Za-z])?)/"',
        "details": GEOINFO + "/publications/monographs/memoirs/{number}/",
        "lettered": True,
        "resource_type": "publication-book",
        "cf_series": "Memoir",
    },
    "gm": {
        "name": "Geologic Map",
        # The default index shows only the newest maps; "List By Number" pages through all.
        "index": GEOINFO + "/publications/maps/geologic/gm/home.cfm?show=ByNumber&From={start}",
        "step": 10,
        "link": r'href="/publications/maps/geologic/gm/(\d+)/',
        "details": GEOINFO + "/publications/maps/geologic/gm/{number}/",
        "resource_type": "image-map",
        "cf_series": "Geologic Map",
        "footprint_type": "GM",
    },
    # Water reports: one list page each, a detail page per report (title, authors, year, DOI,
    # downloads; no abstract). Groundwater Reports were superseded by Hydrologic Reports;
    # Hydrogeologic Sheets are 1:62,500 maps with a hydrogeologic focus.
    "hr": {
        "name": "Hydrologic Report",
        "index": GEOINFO + "/publications/water/hr/home.cfml",
        "paged": False,
        "link": r'href="/publications/water/hr/home\.cfml\?volume=(\d+[A-Za-z]?)"',
        "details": GEOINFO + "/publications/water/hr/home.cfml?volume={number}",
        "resource_type": "publication-report",
        "cf_series": "Hydrologic Report",
        "parser": "water",
    },
    "gw": {
        "name": "Groundwater Report",
        "index": GEOINFO + "/publications/water/gw/home.cfml",
        "paged": False,
        "link": r'href="/publications/water/gw/home\.cfml\?volume=(\d+[A-Za-z]?)"',
        "details": GEOINFO + "/publications/water/gw/home.cfml?volume={number}",
        "resource_type": "publication-report",
        "cf_series": "Groundwater Report",
        "parser": "water",
    },
    "hs": {
        "name": "Hydrogeologic Sheet",
        "index": GEOINFO + "/publications/water/hs/home.cfml",
        "paged": False,
        "link": r'href="/publications/water/hs/home\.cfml\?volume=(\d+[A-Za-z]?)"',
        "details": GEOINFO + "/publications/water/hs/home.cfml?volume={number}",
        "resource_type": "image-map",
        "cf_series": "Hydrogeologic Sheet",
        "parser": "water",
    },
    # Resource Maps: statewide and regional resource maps, pages laid out like the monographs.
    # Six (RM-1, 3, 13, 14, 16, 17) have no page or download, only a bookstore line.
    "rm": {
        "name": "Resource Map",
        "index": GEOINFO + "/publications/maps/resource/home.cfml",
        "paged": False,
        "link": r'href="/publications/maps/resource/(\d+[A-Za-z]?)/"',
        "details": GEOINFO + "/publications/maps/resource/{number}/",
        "resource_type": "image-map",
        "cf_series": "Resource Map",
    },
    # 40Ar/39Ar lab reports of the New Mexico Geochronology Research Laboratory: list + detail
    # pages (title in the heading, authors, year, downloads; no DOI or abstract).
    "ar": {
        "name": "Open-file Argon Report",
        "index": GEOINFO + "/publications/openfile/argon/home.cfml",
        "paged": False,
        "link": r'href="/publications/openfile/argon/details\.cfml\?volume=(\d+[A-Za-z]?)"',
        "details": GEOINFO + "/publications/openfile/argon/details.cfml?volume={number}",
        "resource_type": "publication-report",
        "cf_series": "Open-file Argon Report",
        "parser": "argon",
    },
    # The Bureau's magazines, from their back-issue lists (no detail pages, one PDF an issue).
    # Lite Geology: one record per issue (for teachers; articles with authors and pages).
    "lg": {
        "name": "Lite Geology",
        "resource_type": "publication-journal",
        "cf_series": "Lite Geology",
        "magazine": True,
        "plural": "Lite Geology issues",
    },
    # New Mexico Earth Matters: each issue is one feature article; number "v18n1".
    "em": {
        "name": "New Mexico Earth Matters",
        "resource_type": "publication-article",
        "cf_series": "New Mexico Earth Matters",
        "magazine": True,
        "plural": "New Mexico Earth Matters issues",
    },
    # Guidebooks: one bookstore list each (no paging), a detail page per book like the
    # Bulletins'. Scenic Trips are road logs (ST-1 ... ST-21); the Decision-Makers Field
    # Guides go with the 2001-2009 field conferences and are numbered by year.
    "st": {
        "name": "Scenic Trip", "index": GEOINFO + "/publications/guides/scenictrips/home.cfm", "paged": False,
        "link": r'href="/publications/guides/scenictrips/(\d+[A-Za-z]?)/"',
        "details": GEOINFO + "/publications/guides/scenictrips/{number}/",
        "resource_type": "publication-book", "cf_series": "Scenic Trip", "index_titles": True,
    },
    "dm": {
        "name": "Decision-Makers Field Guide", "index": GEOINFO + "/publications/guides/decisionmakers/home.cfm",
        "paged": False,
        "link": r'href="/publications/guides/decisionmakers/(\d{4})/"',
        "details": GEOINFO + "/publications/guides/decisionmakers/{number}/",
        "resource_type": "publication-book", "cf_series": "Decision-Makers Field Guide", "index_titles": True,
    },
    # Isochron/West (1971-1996, with the Nevada Bureau of Mines and Geology): isotopic ages of
    # rocks and minerals. One record per paper, from the all-issues list; no DOIs. The number
    # is issue and first page from the PDF's name (iw_v63_p03.pdf -> "63.3").
    "iw": {
        "name": "Isochron/West",
        "resource_type": "publication-article",
        "cf_series": "Isochron/West",
        "journal": True,
        "plural": "Isochron/West papers",
    },
    # New Mexico Mineral Symposium (the Mineral Museum's annual meeting, since 1979): one
    # record per abstract, from the abstracts database's year lists. Each has a Bureau DOI
    # (10.58799/NMMS-2010.350); the number is its suffix ("2010.350": year, abstract id).
    "nmms": {
        "name": "New Mexico Mineral Symposium",
        "resource_type": "publication-conferencepaper",
        "cf_series": "New Mexico Mineral Symposium",
        "journal": True,
        "topics": ["nm-mining-minerals"],
        "plural": "New Mexico Mineral Symposium abstracts",
    },
    # One record per Mineral Symposium meeting: its Program and Abstracts volume, the
    # container its abstracts are "part of" (they point at its PDF, or its DOI from 2021 on).
    # The number is the year. Same cf_series as the abstracts, so they share series pages.
    "nmmsv": {
        "name": "New Mexico Mineral Symposium",
        "resource_type": "publication-conferenceproceeding",
        "cf_series": "New Mexico Mineral Symposium",
        "journal": True,
        "container_of": "nmms",
        "topics": ["nm-mining-minerals"],
        "plural": "New Mexico Mineral Symposium volumes",
    },
    # The Bureau's journal: one record per article with a DOI (10.58799/NMG-v44n1.1), from
    # the back-issue list. The number is the DOI's suffix ("v44n1.1"); see nmg_articles().
    "nmg": {
        "name": "New Mexico Geology",
        "resource_type": "publication-article",
        "cf_series": "New Mexico Geology",
        "journal": True,
        "plural": "New Mexico Geology articles",
    },
}
MAP_SERIES = ("ofgm", "gm")
JOURNAL_SERIES = ("nmg",)


def plural(series_key):
    return SERIES[series_key].get("plural") or SERIES[series_key]["name"] + "s"
# Containers share their items' cf_series; the name means the items' series.
SERIES_BY_NAME = {v["cf_series"]: k for k, v in SERIES.items() if not v.get("container_of")}
# Volume sets: lettered numbers are volumes of the base number's publication (Memoir 50A-F
# of Memoir 50, at /memoirs/50/A/), so each gets "is part of" the base.
VOLUME_SETS = {"memoir": {"50"}}


def details_url(series_key, number):
    """The GeoInfo page of a publication: Memoir 50A is at /memoirs/50/A/."""
    number = str(number)
    if SERIES[series_key].get("lettered"):
        number = re.sub(r"^(\d+)([A-Za-z])$", r"\1/\2", number)
    return SERIES[series_key]["details"].format(number=number)


def volume_set_parent(series_key, number):
    """The GeoInfo page of the set a volume belongs to (Memoir 50A -> Memoir 50), or None."""
    m = re.fullmatch(r"(\d+)[A-Za-z]", str(number))
    if m and m.group(1) in VOLUME_SETS.get(series_key, ()):
        return details_url(series_key, m.group(1))
    return None
# Geologic maps were imported as "image" before the "image-map" resource type existed
# (image/app_data/vocabularies/resource_types.yaml); --tidy-metadata retypes them.
MAP_RESOURCE_TYPE = "image-map"

# Errors on GeoInfo pages, corrected on import (and in place by --tidy-metadata), keyed by
# (series, number). Each says how it was checked; report them to GeoInfo too.
SOURCE_CORRECTIONS = {
    ("nmg", "v30n1.3"): {
        # The back-issue list reads "Williamson, Thomas E.l Nichols, Douglas J. and Anne Weil"
        # ("E.l" for "E.;"), which lost the co-author Douglas J. Nichols.
        "authors": "Thomas E. Williamson, Douglas J. Nichols, and Anne Weil",
    },
    # Isochron/West list bylines: an apostrophe for a semicolon, "A,H." for "A.H.", a suffix
    # in capitals, and a byline in "Last, I." form without separators.
    ("iw", "12.5"): {"authors": "Taggart, J.E.; Brookins, D.G."},
    ("iw", "47.12"): {"authors": "Dethier, D.P.; Aldrich, M.J., Jr.; Shafiqullah, M."},
    ("iw", "51.19"): {"authors": "E. Farrar, A.H. Clark, D.A. Archibald, and D.C. Way"},
    ("iw", "56.21"): {"authors": "Sheriff, S.D.; Gunderson, J.A."},
    # Bylines naming people and companies together, read as one organization.
    ("ofr", "347"): {"creators": [
        {"person_or_org": {"type": "personal", "family_name": "Keal", "given_name": "J. E., Jr.", "name": "Keal, J. E., Jr."}},
        {"person_or_org": {"type": "personal", "family_name": "Dow", "given_name": "W. G.", "name": "Dow, W. G."}},
        {"person_or_org": {"type": "organizational", "name": "Robertson Research (U.S.) Inc."}}]},
    ("ofr", "275"): {"creators": [
        {"person_or_org": {"type": "organizational", "name": "GeoChem Laboratories, Inc."}},
        {"person_or_org": {"type": "organizational", "name": "Core Laboratories, Inc."}}]},
    # Mineral Symposium list byline "W. W., Jr Atkinson and Sherman P. Marsh" (suffix inside).
    ("nmms", "2012.468"): {"authors": "Atkinson, W. W., Jr.; Marsh, Sherman P."},
    ("st", "16"): {
        # The bookstore list reads "Lozinsky. R. P.; Harrison, ..." (a period for the comma).
        "authors": "Lozinsky, R. P.; Harrison, R. W.; Lekson, S. H.",
    },
    ("rm", "12"): {
        # GeoInfo's byline reads "Scale 1:1,000,00"; the Landsat photomap of the state is
        # 1:1,000,000 like the other statewide Resource Maps.
        "scale": 1000000,
    },
    ("ofgm", "139"): {
        # GeoInfo's title says Cibola County; the map's own report ("Rogers Ruins Quadrangle,
        # Otero County") and the portal footprint (Timberon, Sacramento Mountains) say Otero.
        "title": "Geologic map of the Rogers Ruins 7.5-minute quadrangle map, Otero County, New Mexico",
    },
}

ARCGIS = "https://maps.nmt.edu/server/rest/services"
MAPS_LAYER = ARCGIS + "/Hosted/Large_Scale_1_24_000_Geologic_Maps/FeatureServer/1"
# Footprints of the Bureau's maps at other scales (older GM maps at 1:48,000 to 1:126,720,
# 1x2-degree sheets), and of other 1:24,000 maps the hosted layer above lacks.
OTHER_MAPS_LAYERS = [ARCGIS + "/Geology/Geologic_Resources/MapServer/141",
                     ARCGIS + "/Geology/Geologic_Resources/MapServer/138"]
QUADS_75_LAYER = ARCGIS + "/Boundaries/Geographic_Resources/MapServer/5"  # USGS 7.5' cells, NAME + MRC
COUNTIES_LAYER = ARCGIS + "/Boundaries/Geographic_Resources/MapServer/4"

NM_COUNTIES = [
    "Bernalillo", "Catron", "Chaves", "Cibola", "Colfax", "Curry", "De Baca", "Doña Ana",
    "Eddy", "Grant", "Guadalupe", "Harding", "Hidalgo", "Lea", "Lincoln", "Los Alamos",
    "Luna", "McKinley", "Mora", "Otero", "Quay", "Rio Arriba", "Roosevelt", "San Juan",
    "San Miguel", "Sandoval", "Santa Fe", "Sierra", "Socorro", "Taos", "Torrance", "Union",
    "Valencia",
]  # must match NM_COUNTIES in envs/prod/app/instance/invenio.cfg

# Community presentation: shared by all communities (see ensure_community).
LOGO_DIR = Path(os.environ.get("NMBGMR_LOGO_DIR")  # <slug>.png
                or Path(__file__).resolve().parent / "community_logos")
COMMUNITY_WEBSITE = "https://geoinfo.nmt.edu/"
COMMUNITY_ACCESS = {
    "visibility": "public",
    "members_visibility": "public",
    "member_policy": "closed",              # curators invite members
    "record_submission_policy": "open",     # any signed-in user can submit for review
    # "Review all submissions": nothing is published without a curator's review, and the
    # four-eyes rule (nmbgmr_site/review.py) applies. The importers accept their own
    # inclusion requests, which that rule allows. Reruns set it again (set_review_policy.py
    # changes it for every community).
    "review_policy": "closed",
}
CURATION_POLICY = """<p>Submissions are reviewed by the community's curators, who check that the record:</p>
<ul>
  <li>is about the geology, water, energy or mineral resources of New Mexico, in line with this community's scope;</li>
  <li>has a clear title, creators, publication date and description, and an open file format where possible;</li>
  <li>gives its New Mexico counties and, where it applies, a region of interest so it shows up in
      <a href="/map-search">Map search</a>.</li>
</ul>
<p>Curators may ask for changes before accepting a submission. See also the
<a href="/policies/deposit">deposit policy</a>.</p>"""

# Communities. Every record joins the umbrella; topic membership is by keyword match on
# title + abstract (word-prefix match, case-insensitive). A record can join several topics.
UMBRELLA = {
    "slug": "nmbgmr",
    "title": "NMBGMR Publications",
    "type": "organization",
    "description": "Publications of the New Mexico Bureau of Geology and Mineral Resources, "
                   "imported from GeoInfo (geoinfo.nmt.edu).",
    "page": """<p>Every publication in the repository from the <strong>New Mexico Bureau of Geology and
Mineral Resources</strong>, the state geological survey and a research and service division of New Mexico Tech.</p>
<p>It brings together the Bureau's series, Open-file Reports, Bulletins, Circulars and Open-file Geologic
Maps, with their DOIs, files and mapped regions. Use the filters to narrow by series, county or year, or
explore by location with <a href="/map-search">Map search</a>.</p>
<p>Topic collections: <a href="/communities/nm-hydrogeology">Hydrogeology &amp; Water Resources</a>,
<a href="/communities/nm-petroleum-energy">Petroleum &amp; Energy</a>,
<a href="/communities/nm-mining-minerals">Mining &amp; Mineral Resources</a>,
<a href="/communities/nm-geologic-mapping">Geologic Mapping &amp; Stratigraphy</a> and
<a href="/communities/nm-geothermal">Geothermal</a>.</p>""",
}
# Data: the Bureau's live data services (APIs) and the datasets that supplement publications.
DATA_COMMUNITY = {
    "slug": "nmbgmr-data",
    "title": "Data & Web Services",
    "type": "topic",
    "description": "Bureau data: live water and geoscience data services (APIs) and datasets "
                   "that supplement its publications.",
    "page": """<p>Data from the <strong>New Mexico Bureau of Geology and Mineral Resources</strong> and the
New Mexico Water Data Initiative:</p>
<ul>
<li><strong>Live data services</strong>: public OGC API&nbsp;-&nbsp;Features services you can query from
scripts or add to ArcGIS Pro and QGIS: the <em>Ocotillo OGC API</em> (Bureau groundwater, geochemistry,
monitoring and geothermal data) and the <em>Weaver API</em> (water levels and water quality integrated
from twelve agencies).</li>
<li><strong>Supplemental datasets</strong>: data tables and appendices published with Bureau reports,
from the GeoInfo Data Repository, each linked to its publication.</li>
</ul>
<p>Questions: <a href="mailto:data-services-nmbg@nmt.edu">data-services-nmbg@nmt.edu</a>.</p>""",
}

TOPICS = [
    {"slug": "nm-hydrogeology", "title": "Hydrogeology & Water Resources", "type": "topic",
     "description": "Groundwater, aquifers, springs, water quality and water resources of New Mexico.",
     "keywords": ["groundwater", "ground water", "ground-water", "aquifer", "hydrogeolog", "hydrolog",
                  "spring", "water level", "water-level", "water quality", "watershed", "recharge",
                  "well inventory", "water resource", "water-resource"],
     "page": "<p>Groundwater, aquifers, springs, water levels and water quality across New Mexico, including Aquifer Mapping Program studies of basins and watersheds.</p>\n<p>Records are added to this collection based on their subject; they also appear in <a href='/communities/nmbgmr'>NMBGMR Publications</a>. Explore by location with <a href='/map-search'>Map search</a>.</p>"},
    {"slug": "nm-petroleum-energy", "title": "Petroleum & Energy", "type": "topic",
     "description": "Oil, gas, coal, uranium and other energy resources of New Mexico.",
     "keywords": ["oil", "petroleum", "hydrocarbon", "source-rock", "source rock", "natural gas", "energy",
                  "gas potential", "coal", "co2", "carbon dioxide", "helium", "uranium"],
     "page": "<p>Oil and gas, source-rock evaluations, coal, uranium, carbon dioxide and helium: the energy resources of New Mexico and the wells and basins that hold them.</p>\n<p>Records are added to this collection based on their subject; they also appear in <a href='/communities/nmbgmr'>NMBGMR Publications</a>. Explore by location with <a href='/map-search'>Map search</a>.</p>"},
    {"slug": "nm-mining-minerals", "title": "Mining & Mineral Resources", "type": "topic",
     "description": "Mines, mining districts, ore deposits and industrial minerals of New Mexico.",
     "keywords": ["mine", "mines", "mining", "mineral", "ore ", "ore deposit", "gold", "silver",
                  "copper", "lead-zinc", "uranium", "potash", "turquoise", "fluorspar"],
     "page": "<p>Mining districts, ore deposits, industrial minerals and mine inventories, from potash and copper to turquoise.</p>\n<p>Records are added to this collection based on their subject; they also appear in <a href='/communities/nmbgmr'>NMBGMR Publications</a>. Explore by location with <a href='/map-search'>Map search</a>.</p>"},
    {"slug": "nm-geologic-mapping", "title": "Geologic Mapping & Stratigraphy", "type": "topic",
     "description": "Geologic maps, quadrangle studies, stratigraphy and structure of New Mexico.",
     "keywords": ["geology of", "geologic map", "quadrangle", "stratigraph", "formation",
                  "structure", "tectonic", "fault", "precambrian", "volcanic", "basin"],
     "page": "<p>Geologic maps, quadrangle studies, stratigraphy and structure, from STATEMAP 7.5-minute quadrangles to regional syntheses.</p>\n<p>Records are added to this collection based on their subject; they also appear in <a href='/communities/nmbgmr'>NMBGMR Publications</a>. Explore by location with <a href='/map-search'>Map search</a>.</p>"},
    {"slug": "nm-geothermal", "title": "Geothermal", "type": "topic",
     "description": "Geothermal resources, hot springs and heat flow in New Mexico.",
     "keywords": ["geothermal", "hot spring", "hot-spring", "heat flow"],
     "page": "<p>Geothermal resources, hot springs and heat flow in New Mexico.</p>\n<p>Records are added to this collection based on their subject; they also appear in <a href='/communities/nmbgmr'>NMBGMR Publications</a>. Explore by location with <a href='/map-search'>Map search</a>.</p>"},
]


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


FETCH_RETRIES = 4  # GeoInfo resets connections under sustained crawling


def fetch_page(url):
    """GET a GeoInfo page, one request per CRAWL_DELAY. Dropped connections, timeouts and
    5xx/429 answers are retried with a growing pause (5, 10, 20 s); other HTTP errors (404)
    are raised at once."""
    global _last_fetch
    for attempt in range(FETCH_RETRIES):
        wait = CRAWL_DELAY - (time.monotonic() - _last_fetch)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == FETCH_RETRIES - 1:
                raise
        except (urllib.error.URLError, OSError, http_client.HTTPException):
            if attempt == FETCH_RETRIES - 1:
                raise
        finally:
            _last_fetch = time.monotonic()
        time.sleep(5 * 2 ** attempt)


def text(fragment):
    """HTML fragment -> plain text with collapsed whitespace."""
    fragment = re.sub(r"(?s)<(script|style).*?</\1>", "", fragment)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# --------------------------------------------------------------------------- crawling


_INDEX_YEARS = {}  # series key -> {number: year} from the series index pages
_INDEX_AUTHORS = {}  # series key -> {number: "A; B; C"} from the same pages
_INDEX_TITLES = {}   # series key -> {number: (title, edition)} for series with "index_titles"


def _index_years_from(series_key, page):
    """Index entries read "<title>, <authors>, 2006, 36 pages": the year after each link."""
    years = _INDEX_YEARS.setdefault(series_key, {})
    links = list(re.finditer(SERIES[series_key]["link"], page))
    for i, m in enumerate(links):
        chunk = text(page[m.end():links[i + 1].start() if i + 1 < len(links) else m.end() + 2000])
        y = re.search(r",\s*((?:1[89]|20)\d\d)\s*(?:[,.]|$)", chunk)
        if y and _plausible_year(y.group(1)):
            years.setdefault(m.group(1), y.group(1))
            # "<title> , <authors>, 1989, 340 pages": authors sit between " , " and the year
            head = chunk[:y.start()]
            if " , " in head:
                _INDEX_AUTHORS.setdefault(series_key, {}).setdefault(m.group(1), head.split(" , ", 1)[1].strip())
            # The guidebook lists title their books better than the detail pages do ("Santa
            # Fe" vs "Scenic Trips to the Geologic Past # 1 Santa Fe") and give the edition.
            t = re.match(r'[^>]*>(.*?)</a>\s*</strong>', page[m.end():m.end() + 1000], re.S)
            if t and SERIES[series_key].get("index_titles"):
                ed = re.match(r"\s*(\d+(?:st|nd|rd|th)\s+edition)", chunk[y.end():], re.I)
                _INDEX_TITLES.setdefault(series_key, {}).setdefault(
                    m.group(1), (text(t.group(1)).strip(), ed.group(1).replace("edition", "Edition") if ed else None))


def index_year(series_key, number):
    """Publication year as listed on the series index (crawled once per series)."""
    if series_key not in _INDEX_YEARS:
        try:
            list_numbers(series_key, quiet=True)
        except Exception:  # noqa: BLE001
            _INDEX_YEARS.setdefault(series_key, {})
    return _INDEX_YEARS.get(series_key, {}).get(str(number))


def index_authors(series_key, number):
    index_year(series_key, number)  # crawls the index once
    return _INDEX_AUTHORS.get(series_key, {}).get(str(number))


def list_numbers(series_key, quiet=False):
    if series_key == "nmg":
        return list(nmg_articles())
    if series_key == "iw":
        return list(iw_articles())
    if series_key == "nmms":
        return list(nmms_abstracts())
    if series_key == "nmmsv":
        return list(nmms_volumes())
    if SERIES[series_key].get("magazine"):
        return list(magazine_issues(series_key))
    s = SERIES[series_key]
    numbers, start = [], 0
    while True:
        page = fetch_page(s["index"].format(start=start))
        _index_years_from(series_key, page)
        new = [n for n in dict.fromkeys(m.replace("/", "") for m in re.findall(s["link"], page))
               if n not in numbers]
        if not quiet:
            print(f"  {series_key} index From={start}: {len(new)}", file=sys.stderr)
        if not new:
            return numbers
        numbers += new
        if s.get("paged", True) is False:
            return numbers
        start += s.get("step", 50)


def sample(items, count):
    if len(items) <= count:
        return items
    step = len(items) / count
    return [items[int(i * step)] for i in range(count)]


ORG_WORDS = re.compile(
    r"\b(?:Inc|LLC|Ltd|Corp(?:oration)?|Co\.|Company|Laborator(?:y|ies)|Survey|Bureau|Department|"
    r"University|Institute|Association|Society|Consultants?|Engineers?|Services?|Division|Office|Program|Agency|Commission)\b", re.I)
INITIALS = re.compile(r"^(?:[A-Z][a-z]?\.?\s*-?\s*)+$")  # "R. W.", "T.D.", "J", "Ch."


# Bylines on GeoInfo carry labels and role words around the names: "Contributing Authors:",
# "Notes:", "edited by", "by:", "compiled by", "(with commentary by ...)", "in cooperation
# with 83 authors". Strip them before splitting into people.
BYLINE_NOISE = re.compile(
    r"\((?:with\s+)?commentary\s+by[^)]*\)?"            # "(with commentary by S. Thompson, III)"
    r"|\bin\s+cooperation\s+with\s+\d+\s+authors?\b"   # "in cooperation with 83 authors"
    r"|\b(?:contributing\s+)?authors?\s*:"              # "Contributing Authors:", "Authors:"
    r"|\bnotes?\s*:"                                     # "Notes:"
    r"|\b(?:edited|compiled|prepared|written)\s+by\b:?"  # "edited by"
    r"|(?:^|(?<=[,;:]))\s*by\s*:?\s",                    # "by: A. R. Sanford", ", by A. B."
    re.I)


def parse_authors(raw):
    """Handle 'Foster, R. W., et al.', 'G. S. Bayliss and R. R. Schwarzer',
    'Alex Rinehart, Daniel J Koning, and Stacy Timmons', 'Koning, Daniel J. and Timmons, Stacy',
    'Aby Scott B., Kempter, Kirt A.' (family name first, no comma), labels and role words
    ('Contributing Authors:', 'edited by', 'by:'), colons used as separators, organizations
    and editor markers."""
    raw = re.sub(r",?\s*et\.?\s*al\.?", "", raw or "")
    raw = re.sub(r"[\[(]\s*(?:eds?|editors?|comp(?:iler)?s?)\.?\s*[\])]|,?\s*\b(?:editors?|compilers?)\b",
                 "", raw, flags=re.I)
    raw = BYLINE_NOISE.sub(" ", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" ,;:")
    if not raw:
        return []
    if ORG_WORDS.search(raw):
        # People and an organization in one byline: "T.A. Mueller, M.W. Wooldridge, and staff of
        # the New Mexico Bureau of Mines and Mineral Resources". Split on commas only ("Mines
        # and Mineral" is one name), and only when every other piece reads as a person's name.
        pieces = [p.strip(" .") for p in re.split(r"\s*,\s*(?:and\s+)?", re.sub(r"\s*\([^)]*\)", "", raw)) if p.strip(" .")]
        orgs = [p for p in pieces if ORG_WORDS.search(p)]
        people = [p for p in pieces if not ORG_WORDS.search(p)]
        if orgs and people and all(len(p.split()) >= 2 for p in people):
            names = [re.sub(r"(?i)^(?:the\s+)?(?:staff|members?)\s+of\s+(?:the\s+)?", "", o).strip() for o in orgs]
            return parse_authors(", ".join(people)) + [
                {"person_or_org": {"type": "organizational", "name": n}} for n in names if n]
        return [{"person_or_org": {"type": "organizational", "name": raw}}]
    # Alternate spellings in parentheses ("F. L. Misaqi (Missaghi)") and nicknames ("(Jack)").
    raw = re.sub(r"\s*\([^)]*\)", "", raw)
    pieces = [p.strip(" .:") if p.strip().endswith(":") else p.strip(" :")
              for p in re.split(r",|;|:|\band\b|&", raw)]
    # Name suffixes, alone ("Baker, D. H., Jr.") or inside a piece ("S. Thompson III"), are
    # dropped: otherwise "III" reads as the family name.
    suffix = re.compile(r"\s+(?:Jr|Sr|II|III|IV)\.?$")
    pieces = [suffix.sub("", p) for p in pieces if p and p.lower().strip(".") not in ("jr", "sr", "ii", "iii", "iv")]
    # A bare surname piece ("Koning", "Foster") means the string is "Family, Given" pairs.
    pair_mode = any(" " not in p and not INITIALS.match(p) for p in pieces)
    people = []
    for p in pieces:
        tokens = p.split()
        if people and "given_name" not in people[-1] and (INITIALS.match(p) or pair_mode):
            people[-1]["given_name"] = p
        elif pair_mode and " " not in p:
            people.append({"type": "personal", "family_name": p})
        elif len(tokens) > 1 and INITIALS.match(tokens[-1]) and not INITIALS.match(tokens[0]) \
                and not any(INITIALS.match(t) for t in tokens[1:-1]) and len(tokens[0].rstrip(".")) > 2:
            # "Aby Scott B.", "Zeigler. Kate E.", "Lueth V.": family name first, initial last.
            people.append({"type": "personal", "family_name": tokens[0].rstrip("."), "given_name": " ".join(tokens[1:])})
        elif " " in p:
            people.append({"type": "personal", "family_name": tokens[-1], "given_name": " ".join(tokens[:-1])})
        else:
            people.append({"type": "personal", "family_name": p})
    return [{"person_or_org": person} for person in people]


# ---------------------------------------------------------------------------- author names

def _given_tokens(given):
    """'Paul W.' -> ('paul', 'w'); 'P.W.' -> ('p', 'w'); 'Paul.' -> ('paul',)."""
    return tuple(t.strip(".,:;()").casefold() for t in (given or "").replace(".", ". ").split() if t.strip(".,:;()"))


def _fits(short, full):
    """Whether a given name could be a shorter way of writing another: part by part, the
    same word or its initial ('p' fits 'paul'), with parts allowed missing at the end
    ('paul' fits 'paul w')."""
    return len(short) <= len(full) and all(a == b or (len(a) == 1 and b.startswith(a)) for a, b in zip(short, full))


def _format_given(tokens, sample):
    """Given-name tokens in the spelling of `sample` (capitals), initials as 'P.'."""
    words = {t.strip(".,:;()").casefold(): t.strip(".,:;()") for t in sample.replace(".", ". ").split()}
    return " ".join(f"{words.get(t, t).upper()}." if len(t) == 1 else words.get(t, t) for t in tokens)


# Spellings author_name_map can't settle alone (a typo, a nickname, a mis-split name, or two
# full forms of one person), decided from how often each form appears and where. Applied
# before the automatic merge, which then maps the abbreviations ("Koning, D. J.") once one
# full form is left. Keys and targets are (family, given); keys match ignoring case and dots.
NAME_ALIASES = {
    # Bruce R. Van Allen (New Mexico Geology 1984, 1986), split as "Allen, Bruce R. Van";
    # not Bruce D. Allen (22 records, 1996 on).
    ("Allen", "Bruce R. Van"): ("Van Allen", "Bruce R."),
    ("Arkell", "Brian M."): ("Arkell", "Brian W."),            # 1 vs 2, same year (1984)
    ("Cather", "Steve M."): ("Cather", "Steven M."),           # Steven M.: 21
    ("Cather", "Steve"): ("Cather", "Steven M."),
    ("Cather", "Steven J. M."): ("Cather", "Steven M."),
    ("Clemons", "Russel E."): ("Clemons", "Russell E."),       # typo (1 vs 6)
    ("Eggleston", "Theodore L."): ("Eggleston", "Ted L."),     # Ted L.: 4
    ("Frechette", "Jebediah D."): ("Frechette", "Jedediah D."),  # typo
    ("Frechette", "Jed"): ("Frechette", "Jedediah D."),
    ("Frost", "Steve J."): ("Frost", "Stephen J."),            # Stephen J.: 3
    # Second pass over the author A-Z list: nicknames and short forms of a fuller name.
    ("Broadhead", "Ron"): ("Broadhead", "Ronald F."),
    ("Jochems", "Andy P."): ("Jochems", "Andrew P."),
    ("Lavery", "Dan"): ("Lavery", "Daniel J."),
    ("McCraw", "Dave"): ("McCraw", "David J."),
    ("McIntosh", "Bill"): ("McIntosh", "William C."),
    ("Rampey", "Mike"): ("Rampey", "Michael"),
    ("Rawling", "Geoff C."): ("Rawling", "Geoffrey C."),
    ("Skotnicki", "Steve J."): ("Skotnicki", "Steven J."),           # Steven J.: 21
    ("Ralser", "Steve"): ("Ralser", "Steven"),
    # Initials and a first name that each lack something: Allan L. Gutjahr; James C. Ratté.
    ("Gutjahr", "A. L."): ("Gutjahr", "Allan L."),
    ("Gutjahr", "Allan"): ("Gutjahr", "Allan L."),
    ("Ratte", "Jim"): ("Ratté", "James C."),
    ("Ratte", "James C."): ("Ratté", "James C."),
    ("Ratté", "J. C."): ("Ratté", "James C."),
    # Given-name typos.
    ("DuChene", "Harvet R."): ("DuChene", "Harvey R."),
    ("Pearthree", "Kristen"): ("Pearthree", "Kristin S."),
    # Surname typos (the spelling on most records, or the person's own).
    ("Cikowski", "Colin T."): ("Cikoski", "Colin T."),                # 1 vs 33
    ("Andronicus", "Chris"): ("Andronicos", "Chris"),
    ("Ayakway", "G."): ("Ayakwah", "Gertrude F."),                    # OFR 517 / 523, 2009
    ("Blagborough", "John W."): ("Blagbrough", "John W."),
    ("Boakue", "K."): ("Boakye", "Kwaku"),                            # OFR 517 / 523, 2009
    ("Gutieerez", "L."): ("Gutierrez", "Luiz A. F."),                 # OFR 517 / 523, 2009
    ("Hallet", "Ben"): ("Hallett", "Benjamin"),
    ("Kelly", "V. C."): ("Kelley", "Vincent C."),
    ("Sandford", "A. R."): ("Sanford", "Allan R."),
    ("Shoemaker", "John W."): ("Shomaker", "John W."),
    ("Watrus", "James M."): ("Watrous", "James M."),
    ("Watrous", "Jim"): ("Watrous", "James M."),
    # GeoInfo's RM-11 (1983) byline misspells Stephen J. Frost (RM-10, 1978) as "S.J. Froost".
    ("Froost", "S. J."): ("Frost", "Stephen J."),
    ("Hallett", "B."): ("Hallett", "Benjamin"),                # OF-GM 153 (2007), with his 2006-07 maps
    ("Hallett", "Bruce"): ("Hallett", "R. Bruce"),             # OF-GM 21 (1998) / "R.B." OF-GM 41 (2002)
    ("Hallett", "R. B."): ("Hallett", "R. Bruce"),
    # Two Heizlers at the Bureau: Lynn (L.) and Matthew T. (Matt, M.; the argon lab). Lisa
    # Peters, also of the argon lab, is always Lisa Peters: never merge her into either.
    ("Heizler", "L."): ("Heizler", "Lynn"),
    ("Heizler", "Matt"): ("Heizler", "Matthew T."),
    ("Heizler", "M."): ("Heizler", "Matthew T."),
    ("Heizler", "M. T."): ("Heizler", "Matthew T."),
    # Third pass (2026-11): nicknames, initials and one-letter slips, best guesses.
    ("Aster", "Richard"): ("Aster", "Richard C."),
    ("Aster", "Rick C."): ("Aster", "Richard C."),
    ("Aubele", "J. C."): ("Aubele", "Jayne C."),
    ("Aubele", "Jayne"): ("Aubele", "Jayne C."),
    ("Goble", "Ronald G."): ("Goble", "Ronald J."),            # Ronald J.: 4
    ("Gysi", "Alex"): ("Gysi", "Alexander P."),
    ("Ilg", "Brad R."): ("Ilg", "Bradley R."),
    ("Jackson", "Meghan I."): ("Jackson", "Meghan J."),        # OFR 459 / 461, one each
    ("Jochems", "A."): ("Jochems", "Andrew P."),
    ("Jochems", "Andy"): ("Jochems", "Andrew P."),
    ("Marvin", "R. H."): ("Marvin", "Richard F."),             # USGS K-Ar lab; Richard F.: 25
    ("Marvin", "Richard E."): ("Marvin", "Richard F."),
    ("Merritt", "V. M."): ("Merritt", "Violet M."),
    ("Merritt", "Violet"): ("Merritt", "Violet M."),
    ("Morton", "Cris"): ("Morton", "Cristopher"),
    ("Naeser", "Charles"): ("Naeser", "Charles W."),
    ("Naeser", "C. W."): ("Naeser", "Charles W."),
    ("Newton", "Brad P."): ("Newton", "B. Talon"),             # OFR 503 (2007), hydraulic heads
    ("Paul", "Patricia B. Jackson"): ("Jackson-Paul", "Patricia B."),  # double surname split
    ("Paul", "Patricia D. Jackson"): ("Jackson-Paul", "Patricia B."),
    ("Rawling", "Geoff"): ("Rawling", "Geoffrey C."),
    ("Sullivan", "Robert N."): ("Sullivan", "Robert M."),
    ("Taggart", "J. E."): ("Taggart", "James E."),
    ("Taggart", "James"): ("Taggart", "James E."),
    ("Tingley", "S. L. Nichols"): ("Tingley", "S. L."),       # Isochron/West editor
    ("Trauger", "Federick D."): ("Trauger", "Frederick D."),
    ("Turrin", "B. T."): ("Turrin", "B. D."),
    ("Waters", "Laurie"): ("Waters", "Laura E."),
    ("Welch", "S."): ("Welch", "Susan J."),
    ("Welch", "Susie"): ("Welch", "Susan J."),
    ("Williamson", "Tom"): ("Williamson", "Thomas E."),
    ("Zimmerer", "M."): ("Zimmerer", "Matthew J."),
    ("Zimmerer", "Matt"): ("Zimmerer", "Matthew J."),
    ("Heynekamp", "Michael H."): ("Heynekamp", "Michael R."),  # "M. R." twice
    ("Hitchcock", "Chris"): ("Hitchcock", "Christopher"),
    ("Hook", "Steven C."): ("Hook", "Stephen C."),             # Stephen C.: 12
    ("Jones", "Glen R."): ("Jones", "Glen E."),                # Glen E.: 9
    ("Kelley", "R."): ("Kelley", "Richard E."),                # New Mexico Geology 2016, Richard E.'s years
    ("Kelley", "S."): ("Kelley", "Shari A."),                  # Shari A.: 52; Scott Kelley appears once
    ("Kempter", "Kurt A."): ("Kempter", "Kirt A."),            # typo (Kirt: 14)
    ("Koning", "Dan J."): ("Koning", "Daniel J."),             # Daniel J.: 60
    ("Koning", "Dan"): ("Koning", "Daniel J."),
    ("Koning", "Daniel H."): ("Koning", "Daniel J."),          # 1 vs 60
    ("Land", "Lewis B."): ("Land", "Lewis A."),                # 1 vs 4
    ("Love", "Dave W."): ("Love", "David W."),                 # David W.: 25
    ("Love", "Dave"): ("Love", "David W."),
    ("McLemore", "Virgina T."): ("McLemore", "Virginia T."),   # typo (1 vs 87)
    ("Nyman", "Matt"): ("Nyman", "Matthew W."),
    # Glenn Robert Osburn, who signs G. Robert ("Bob").
    ("Osburn", "Glenn R."): ("Osburn", "G. Robert"),
    ("Osburn", "Glen R."): ("Osburn", "G. Robert"),
    ("Osburn", "Bob"): ("Osburn", "G. Robert"),
    ("Riesterer", "Jim"): ("Riesterer", "James"),
    ("Robinson-Cook", "S. E."): ("Robinson-Cook", "Sylveen E."),
    ("Robinson-Cook", "Sylveen"): ("Robinson-Cook", "Sylveen E."),
    ("Schwarzer", "Rudolph R."): ("Schwarzer", "Rudy R."),     # Rudy R.: 23
    ("Timmons", "Stacy W."): ("Timmons", "Stacy S."),          # 1 vs 5
    ("Timmons", "Mike"): ("Timmons", "J. Michael"),
    # The automatic merge takes the fullest form, which is wrong when that form is garbled
    # or a one-off: "Thomas E.l Nichols" is Thomas E. Williamson run into a co-author
    # (L. Nichols); "John Rick" (1 record) vs John R. Lawrence (10); LeMone's capital M.
    ("Williamson", "Thomas E. L. Nichols"): ("Williamson", "Thomas E."),
    ("Williamson", "Thomas E.l Nichols"): ("Williamson", "Thomas E."),
    ("Lawrence", "John Rick"): ("Lawrence", "John R."),
    ("LeMone", "David V."): ("LeMone", "David V."),
    # Donald G. Van Delinder, split like Van Allen above.
    ("Delinder", "Donald G. Van"): ("Van Delinder", "Donald G."),
    ("Delinder", "D. G. Van"): ("Van Delinder", "Donald G."),
}


def _alias_key(family, given):
    return family.strip(" .,").casefold(), _given_tokens(given)


_ALIASES = {_alias_key(*k): v for k, v in NAME_ALIASES.items()}


def apply_aliases(names):
    """{(family, given): n} -> (counts with the aliased names merged into their targets,
    {original: target} for the names an alias renamed)."""
    merged, renamed = collections.Counter(), {}
    for key, n in names.items():
        target = _ALIASES.get(_alias_key(*key))
        if target and target != key:
            renamed[key] = target
        merged[target or key] += n
    return merged, renamed


def author_name_map(names, ambiguous=None):
    """{(family, given): count} -> {(family, given): (family, given)} for the names to change.
    Names left alone because they fit more than one full form are added to `ambiguous`
    (a dict, if given) with those forms, for someone to review.

    Per family name, the fullest given names (the ones no other given name extends) are the
    canonical forms. A name merges into one only if it fits exactly one of them: "Bauer, P.
    W.", "Bauer, P.W.", "Bauer, Paul" and "Bauer, Paul." all fit only "Bauer, Paul W.". A
    name that fits two ("Allen, B." with both "Allen, Bruce D." and "Allen, Bruce K.") is
    left alone, and so are names that conflict ("Allen, J. E." / "Allen, John R.")."""
    families = {}
    for (family, given), n in names.items():
        families.setdefault(family.strip(" .,").casefold(), []).append((family, given, n))
    out = {}
    for entries in families.values():
        by_tokens = {}
        for family, given, n in entries:
            by_tokens.setdefault(_given_tokens(given), []).append((n, family, given))
        forms = list(by_tokens)
        fullest = [f for f in forms if f and not any(g != f and _fits(f, g) for g in forms)]
        for tokens, spellings in by_tokens.items():
            targets = [f for f in fullest if _fits(tokens, f)]
            if len(targets) > 1 and ambiguous is not None:
                for _, fam, giv in spellings:
                    ambiguous[(fam, giv)] = sorted(
                        (max(by_tokens[t])[1], _format_given(t, max(by_tokens[t])[2])) for t in targets)
            if len(targets) != 1:
                continue
            n, family, given = max(by_tokens[targets[0]])  # the most used spelling of the full form
            canonical = (family, _format_given(targets[0], given))
            for _, fam, giv in spellings:
                if (fam, giv) != canonical:
                    out[(fam, giv)] = canonical
    return out


def parse_size(num, unit):
    mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}.get(unit.upper(), 1)
    try:
        return int(float(num) * mult)
    except ValueError:
        return 0


def parse_files(page):
    """The page's download table: URL, size, the table's Last Modified date and, when the page
    also lists the file with a caption ("Map sheet with shaded relief -- includes map legend
    and cross sections"), that caption as the file's description."""
    files = []
    captions = file_captions(page)
    table = re.search(r'(?s)class="DirTable">(.*?)</table>', page)
    if table:
        for href, num, unit, stamp in re.findall(
                r'(?s)<a href="([^"]+)">[^<]*</a>.*?<td[^>]*>\s*([\d.]+)\s*<span[^>]*>\s*([KMG]?B)\s*</span>'
                r'(?:\s*</td>\s*<td[^>]*>\s*(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d\d(?::\d\d)?\s*[AP]M)\s*</td>)?',
                table.group(1)):
            url = urllib.parse.urljoin(GEOINFO, href)
            f = {"url": url, "size": parse_size(num, unit)}
            modified = parse_stamp(stamp)
            if modified:
                f["modified"] = modified
            if captions.get(url):
                f["description"] = captions[url]
            files.append(f)
    return files


def own_volume_files(number, files):
    """Drop a sibling volume's files from a lettered volume. GeoInfo's page for Open-file
    Report 444H lists ofr_444a.pdf to ofr_444e.pdf: a file named for the same number with
    another letter belongs to that volume, not this one. Unlettered numbers keep everything."""
    m = re.fullmatch(r"(\d+)([A-Za-z])", str(number))
    if not m:
        return files
    other = re.compile(rf"(?<!\d){m.group(1)}([a-z])(?![a-z])")
    keep = []
    for f in files:
        name = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(f["url"]).path)).lower()
        hit = other.search(name)
        if hit and hit.group(1) != m.group(2).lower():
            continue
        keep.append(f)
    return keep


def parse_stamp(stamp):
    """GeoInfo's "01/17/2025 08:22:47 AM" -> "2025-01-17T08:22:47" (local time, as shown)."""
    if not stamp:
        return None
    stamp = re.sub(r"\s+", " ", stamp.strip())
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p"):
        try:
            return datetime.strptime(stamp, fmt).isoformat()
        except ValueError:
            pass
    return None


def file_captions(page):
    """Download links captioned in words rather than by file name, e.g. GM pages'
    '<li><a href="...GM80_MtTaylor.pdf">Map sheet with shaded relief</a> &mdash; includes map
    legend and cross sections <em>(27.00 MB PDF)</em></li>': {absolute URL: caption}."""
    out = {}
    for href, inner in re.findall(r'(?s)<li[^>]*>\s*<a href="([^"]+)"[^>]*>(.*?)</li>', page):
        url = urllib.parse.urljoin(GEOINFO, href)
        name = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(url).path))
        if "/downloads/" not in url and "/docs/" not in url and not re.search(r"\.\w{2,4}$", name):
            continue
        caption = re.sub(r"\(\s*[\d.]+\s*[KMG]?B\b[^)]*\)", "", text(inner)).strip(" -—–,;")
        if caption and caption.lower() != name.lower() and not re.fullmatch(r"(?i)download\w*", caption):
            out[url] = caption
    return out


def parse_doi(page):
    m = re.search(r'https://doi\.org/(10\.\d+/[^"<\s]+)', page)
    return m.group(1) if m else None


def _pub_description(content):
    """The publication description block of a GeoInfo detail page (byline, abstract)."""
    start = content.find('name="PubDescription"')
    if start < 0:
        return content[:4000]
    end = content.find("InstanceEndEditable", start)
    return content[start:end if end > 0 else start + 8000]


def _plausible_year(year):
    return 1880 <= int(year) <= datetime.now().year


def year_in_description(content):
    """Last-resort year from the description text, e.g. "..., 2000, CDROM" or "1974, 52 p."."""
    t = text(_pub_description(content))
    for m in re.finditer(r"\b((?:1[89]|20)\d\d)\s*,\s*(?:\d+\s*(?:p\b|pp\b|pages)|CD|DVD|scale|\d+\s*sheets?)", t, re.I):
        if _plausible_year(m.group(1)):
            return m.group(1)
    return None


def datacite_year(doi):
    """publicationYear registered for the DOI (NMBGMR DOIs are DataCite DOIs)."""
    if not doi:
        return None
    try:
        req = urllib.request.Request(f"https://api.datacite.org/dois/{urllib.parse.quote(doi)}",
                                     headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.api+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            year = json.loads(resp.read())["data"]["attributes"].get("publicationYear")
        return str(year) if year and _plausible_year(str(year)) else None
    except Exception:  # noqa: BLE001
        return None


# No year anywhere: the span of the Bureau's publishing (founded 1927), as an EDTF interval,
# rather than a made-up single year.
UNKNOWN_YEAR = f"1927/{datetime.now().year}"


def parse_ofr(number, page):
    h1 = re.search(r"(?s)<h1>(.*?)</h1>", page)
    title_m = re.search(r'(?s)<em class="smallertext">(.*?)</em>', h1.group(1)) if h1 else None
    content = page[page.find('<div id="PageContent">'):]
    authors_m = re.search(r"(?s)<p>\s*<strong>(.*?)</strong>\s*</p>", content)
    year_m = re.search(r"(?s)<p>\s*<em>\s*((?:1[89]|20)\d\d)\s*</em>", content)

    abstract = None
    after_year = content[year_m.end():] if year_m else content
    end = min([i for i in (after_year.find('<div style="padding-top:1em;">'), after_year.find("<h3"))
               if i >= 0] or [len(after_year)])
    head = re.sub(r"(?s)<figure.*?</figure>", "", after_year[:end])
    abs_m = re.search(r"(?s)<div>(.*)</div>", head)
    if abs_m and text(abs_m.group(1)):
        abstract = abs_m.group(1).strip()

    revised = None
    rev_m = re.search(r"last revised:\s*(\d{1,2})-([A-Za-z]+)-(\d{4})", content)
    if rev_m:
        try:
            revised = time.strftime("%Y-%m-%d", time.strptime(" ".join(rev_m.groups()), "%d %B %Y"))
        except ValueError:
            pass
    scale_m = re.search(r"scale\s*1\s*:\s*([\d,]+)", content, re.I)

    return {
        "title": text(title_m.group(1)) if title_m else None,
        "authors": text(authors_m.group(1)) if authors_m else "",
        "year": year_m.group(1) if year_m else None,
        "abstract": abstract,
        "revised": revised,
        "scale": int(scale_m.group(1).replace(",", "")) if scale_m else None,
    }


def parse_monograph(number, page):
    """Bulletins and Circulars: '<h1>Bulletin 29&#8212;Title</h1>', byline 'By A, B, 1949, 79 pp.'"""
    h1 = re.search(r"(?s)<h1[^>]*>(.*?)</h1>", page)
    title = None
    if h1:
        t = text(h1.group(1))
        parts = re.split(r"\s*[—\u0097]\s*", t, maxsplit=1)  # em dash (&#8212; or cp1252 &#151;)
        title = parts[1] if len(parts) > 1 else t
        # "Bulletin-162 Lifetime Projections ..." (no dash), "Circular 209: New Mexico ..."
        title = re.sub(r"^(?:Bulletin|Circular|Memoir|Geologic Map|GM|Resource Map|RM)[\s-]*\d+[A-Z]?\s*[:.\-]?\s*", "", title,
                       flags=re.I).strip() or None
    content = page[page.find('<div id="PageContent">'):]
    desc = _pub_description(content)
    if not title:
        # "<h1>Memoir 23</h1>" with the real title(s) in the description's <h2>s
        heads = [text(h) for h in re.findall(r"(?s)<h2[^>]*>(.*?)</h2>", desc)]
        heads = [h for h in heads if h and not re.match(r"(?i)download|supplemental", h)]
        title = "; ".join(heads) or None
    # Bylines: "By A, B, 1949, 79 pp." (Bulletins/Circulars), "Compiled by ...",
    # "<strong>By: </strong><strong>A; B, 2026, scale 1:24,000</strong>" (GM maps), or no
    # prefix at all: "A, B, and C [eds], 2017" (Memoirs).
    by_m = re.search(r"(?s)<p(?:\s[^>]*)?>\s*(?:<strong>\s*By:?\s*</strong>\s*)?<strong>\s*"
                     r"(?:(?:Compiled|Edited)\s+)?(?:by:?\b)?(.*?)</strong>", content, re.I)
    authors, year, physical, parts = "", None, None, []
    if by_m:
        byline = text(by_m.group(1))
        ym = re.search(r",?\s*\b((?:1[89]|20)\d\d)\b", byline)
        if ym:
            year = ym.group(1)
            authors = byline[:ym.start()].strip(" ,")
            physical = byline[ym.end():].strip(" ,.") or None  # "79 pp., 7 figs., 10 plates"
            if physical and re.fullmatch(r"(?i)scale\s*1\s*:\s*[\d,]+", physical):
                physical = None  # GM bylines end in the map scale, captured separately
        else:
            authors = byline.strip(" ,.")  # "By A, B, C, D." (no year in the byline)
        # "A and B, 1:1,000,000, 1989" / "A and B, scale 1:1,000,000.": the scale isn't a name
        authors = re.sub(r",?\s*(?:scale\s*:?\s*)?1\s*:\s*[\d,]{4,}\.?", "", authors).strip(" ,.")
    if not year:
        # Year in a later bold block: "<strong>By A</strong>, <strong>2018, 52 pages</strong>",
        # or Memoir-style "<p><strong>by A</strong></p> ... <p><strong>1970, 82 pp., ...</strong>"
        for strong in re.findall(r"(?s)<strong[^>]*>(.*?)</strong>", desc):
            m = re.match(r"\s*,?\s*((?:1[89]|20)\d\d)\b\s*,?\s*(.*)$", text(strong))
            if m and _plausible_year(m.group(1)):
                year = m.group(1)
                physical = physical or (m.group(2).strip(" ,.") or None)
                break
    abstract = None
    if by_m:
        rest = content[by_m.end():]
        end = min([i for i in (rest.find('<div class="smallertext"'), rest.find("<h2"),
                               rest.find("https://doi.org/"), rest.find('class="DirTable"'))
                   if i >= 0] or [len(rest)])
        body = re.sub(r"(?s)<figure.*?</figure>|<img[^>]*>", "", rest[:end])
        paras = re.findall(r"(?s)<p[^>]*>(.*?)</p>", body)
        paras = [p.strip() for p in paras if text(p)]
        # A second byline for one part (Circular 209's "With an additional special emphasis
        # on: <title>, <authors>, 2000, CDROM.") is a part with its authors, not abstract text.
        for p in list(paras):
            part = parse_part_byline(p)
            if part:
                parts.append(part)
                paras.remove(p)
                year = year or part["year"]
                physical = physical or part["physical"]
        if paras:
            abstract = "".join(f"<p>{p}</p>" for p in paras)
    scale_m = re.search(r"scale\s*1\s*:\s*([\d,]+)", text(by_m.group(1)) if by_m else "", re.I)
    # Resource Maps: "Compiled by ..., 1969, 1:1,000,000" (no "scale"), or "One map sheet:
    # 24" x 28", scale 1:1,000,000" in the description.
    scale_m = scale_m or re.search(r"(?:^|,|scale)\s*1\s*:\s*([\d,]{5,})", physical or "", re.I) \
        or re.search(r"scale\s*:?\s*1\s*:\s*([\d,]{5,})", text(desc), re.I)
    if physical and re.fullmatch(r"(?i)(?:scale\s*)?1\s*:\s*[\d,]+", physical):
        physical = None
    physical = clean_physical(physical)
    return {"title": title, "authors": authors, "year": year, "abstract": abstract,
            "physical": physical, "parts": parts,
            # "Edited by ..." (the prefix is dropped from the authors); "[eds]" stays in them.
            "edited": bool(by_m and re.search(r"(?i)\bedited\b", by_m.group(0))),
            "scale": int(scale_m.group(1).replace(",", "")) if scale_m else None}


def parse_water(number, page):
    """Water reports (Hydrologic, Groundwater, Hydrogeologic Sheet): "<h2><em>Title</em></h2>
    <p><strong>Authors</strong></p><p><em>1971</em></p>", then a stock "Availability"
    paragraph (not an abstract; the description is generated). Sheets state their scale there."""
    content = page[page.find('<div id="PageContent">'):]
    title_m = re.search(r"(?s)<h2[^>]*>\s*<em[^>]*>(.*?)</em>", content)
    authors_m = re.search(r"(?s)<p>\s*<strong>(.*?)</strong>\s*</p>", content)
    year_m = re.search(r"(?s)<p>\s*<em>\s*((?:1[89]|20)\d\d)\s*</em>", content)
    scale_m = re.search(r"scale\s+of\s+1\s*:\s*([\d,]+)", text(content[:6000]), re.I)
    pages_m = re.search(r"\b(\d+)\s+pages\b", text(content[:6000]))
    return {
        "title": text(title_m.group(1)) if title_m else None,
        "authors": text(authors_m.group(1)) if authors_m else "",
        "year": year_m.group(1) if year_m else None,
        "abstract": None,
        "physical": f"{pages_m.group(1)} pages" if pages_m else None,
        "scale": int(scale_m.group(1).replace(",", "")) if scale_m else None,
    }


def parse_argon(number, page):
    """Open-file Argon Reports: "<h1>Open-file Argon Report &mdash; 15 <title></h1>",
    "<p><strong>Peters, L.</strong></p><p><em>2003</em></p>", then the downloads."""
    h1 = re.search(r"(?s)<h1[^>]*>(.*?)</h1>", page)
    title = None
    if h1:
        # "<sup>40</sup>Ar/<sup>39</sup>Ar" -> "40Ar/39Ar" (text() would space the tags apart)
        t = text(re.sub(r"(?is)<sup>\s*(\d+)\s*</sup>\s*", r"\1", h1.group(1)))
        title = re.sub(r"^Open-file Argon Report\s*[\u2014\u2013-]\s*\d+[A-Za-z]?\s*", "", t).strip() or None
        title = re.sub(r"\b(\d+)\s*AR\b", r"\1Ar", title) if title else title  # "39 AR" typo
    content = page[page.find('<div id="PageContent">'):]
    authors_m = re.search(r"(?s)<p>\s*<strong>(.*?)</strong>\s*</p>", content)
    year_m = re.search(r"(?s)<p>\s*<em>\s*((?:1[89]|20)\d\d)\s*</em>", content)
    byline = re.sub(r"(?i)^\s*prepared\s+by\s+", "", text(authors_m.group(1)) if authors_m else "")
    # "prepared by <lab staff> for <requesters>": the requesters are contributors, not authors
    authors, _, requesters = byline.partition(" for ")
    return {"title": title, "authors": authors.strip(" ;,"), "requesters": requesters.strip(" ;,") or None,
            "year": year_m.group(1) if year_m else None, "abstract": None, "physical": None, "scale": None}


def parse_cover(page, page_url):
    """Cover or map thumbnail image URL: OFR covers use backslash paths, circulars absolute
    paths, maps a relative MapImage.gif."""
    for pat in (r'<img[^>]+alt="(?:cover|coverimage|Map Thumbnail)"[^>]*src="([^"]+)"',
                r'<img[^>]+src="([^"]+)"[^>]*alt="(?:cover|coverimage|Map Thumbnail)"',
                r'<img[^>]+src="([^"]*MapImage[^"]*)"',
                r'<img[^>]+src="([^"]*/cover_[^"]+)"'):  # Decision-Makers: ../images/cover_2002.jpg
        m = re.search(pat, page, re.I)
        if m:
            return urllib.parse.urljoin(page_url, m.group(1).replace("\\", "/"))
    return None


def parse_guide_downloads(page, page_url):
    """Decision-Makers guide pages have no download table: a link to the whole guidebook ("PDF
    of the entire guidebook", "Entire guidebook") and one per chapter. -> (files, chapters):
    the whole book if offered, else every chapter PDF; chapter titles for the contents."""
    content = page_content(page)
    # A link's text ends at the next link too: 2002's introduction link is never closed.
    found = re.findall(r'(?s)<a href="([^"]+\.pdf)"[^>]*>((?:(?!<a\s).)*?)</a>', content, re.I)
    titles = {}  # URL -> its link texts joined ("Table of Contents" + "including Introduction")
    for h, t in found:
        u, t = urllib.parse.urljoin(page_url, html.unescape(h)), text(t).strip()
        if t and t.lower() != "only":
            titles[u] = f"{titles[u]} {t}" if u in titles and t not in titles[u] else titles.get(u, t)
    whole = [u for u, t in titles.items() if re.search(r"(?i)entire|complete", t) or "complete" in u.lower()]
    parts = [u for u in titles if u not in whole]
    chapters = [titles[u] for u in parts]
    files = [{"url": u, "size": 0} for u in (whole[:1] or parts)]
    return files, chapters


def parse_order_url(page):
    """Link to the NMBGMR bookstore cart for a printed / CD copy, if the item is sold."""
    m = re.search(r'href="(/publications/cart/home\.cfml\?Code=[^"]+)"', page)
    return urllib.parse.urljoin(GEOINFO, html.unescape(m.group(1))) if m else None


# ---------------------------------------------------------------- more page metadata

# An ISBN left in a byline's extent ("104 p. ISBN 1-883905-37-8", sometimes with en dashes
# or the "ISBN" lost): it belongs in identifiers, not in the citation.
_ISBN_IN_TEXT = re.compile(r"[\s,;.\-\u2013\u2014]*(?:ISBN(?:-1[03])?\s*:?)?[\s\-\u2013\u2014]*"
                           r"(?<![\d.])\d(?:[\s\-\u2013\u2014]?[\dXx]){9}(?:(?:[\s\-\u2013\u2014]?\d){3})?(?![\dXx])")


def clean_physical(physical):
    """The extent without ISBNs, or None when nothing else is left."""
    if not physical:
        return physical
    return _ISBN_IN_TEXT.sub("", physical).strip(" ,;.\u2013\u2014-") or None


ISBN_RE = re.compile(r"ISBN(?:-1[03])?\s*:?\s*((?:97[89][\s-]?)?\d[\d\s-]{7,14}[\dXx])")


def valid_isbn(raw):
    """Checksum test, so a typo on a page doesn't make Invenio reject the whole record."""
    d = re.sub(r"[\s-]", "", raw).upper()
    if len(d) == 10 and re.fullmatch(r"\d{9}[\dX]", d):
        return sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(d)) % 11 == 0
    if len(d) == 13 and d.isdigit():
        return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(d)) % 10 == 0
    return False


def parse_isbns(page):
    """ISBNs printed with the bookstore items (GM 80 lists the same one per format): unique,
    as printed (hyphenated), checksum-valid only."""
    out = {}
    for raw in ISBN_RE.findall(page_content(page)):
        isbn = re.sub(r"\s+", "", raw).strip("-")
        if valid_isbn(isbn):
            out.setdefault(re.sub(r"-", "", isbn).upper(), isbn)
    return list(out.values())


def page_content(page):
    """The publication part of a page: PageContent up to the site-wide sidebar boxes."""
    start = page.find('<div id="PageContent">')
    content = page[start:] if start >= 0 else page
    for marker in ("Job Openings", "Postcards from the Field", "<footer"):
        end = content.find(marker)
        if end > 0:
            content = content[:end]
    return content


def _product_region(page):
    """The bookstore block under the description: from the end of the PubDescription (or the
    start of the page content) up to the downloads."""
    content = page_content(page)
    desc = content.find('name="PubDescription"')
    start = content.find("InstanceEndEditable", desc) if desc >= 0 else 0
    region = content[max(start, 0):]
    ends = [i for i in (region.find("Also available"), region.find('class="DirTable"'),
                        region.find('name="download'), region.find('id="download'))
            if i > 0]
    return region[:min(ends)] if ends else region


def parse_editions(page):
    """Formats sold by the bookstore, one per cart link: [{code, isbn, price, format}].
    GM 80: GM00080F "One 62\" x 44\" folded sheet + 66 page booklet" and GM00080R (rolled);
    B-162: B00162, $10.00, "CD or DVD-ROM format". The price is GeoInfo's at import time."""
    region = _product_region(page)
    links = list(re.finditer(r'href="/publications/cart/home\.cfml\?Code=([^"&]+)"', region))
    editions = []
    for i, m in enumerate(links):
        before = region[links[i - 1].end() if i else 0:m.start()]
        after = region[m.end():links[i + 1].start() if i + 1 < len(links) else len(region)]
        if i + 1 < len(links):  # the next item's own heading ("<strong>GM00080R</strong>")
            nxt = after.rfind('<div class="smallertext"')
            after = after[:nxt] if nxt >= 0 else after
            nxt = after.rfind("<div><strong>")
            after = after[:nxt] if nxt >= 0 else after
        price_m = list(re.finditer(r"<strong>\s*\$\s*([\d,]+(?:\.\d\d)?)\s*</strong>", before[-600:]))
        isbns = [i_ for i_ in ISBN_RE.findall(before) if valid_isbn(i_)]
        formats = [html.unescape(t) for t in re.findall(r'<img[^>]+title="([^"]*format[^"]*)"', after, re.I)]
        for em in re.findall(r"(?s)<em>(.*?)</em>", after):
            note = text(em)
            if note and not re.search(r"(?i)supersed|also available|free download", note):
                formats.append(note)
        edition = {
            "code": urllib.parse.unquote(html.unescape(m.group(1))).strip(),
            "isbn": re.sub(r"\s+", "", isbns[-1]) if isbns else None,
            "price": price_m[-1].group(1).replace(",", "") if price_m else None,
            "format": "; ".join(dict.fromkeys(formats)) or None,
        }
        editions.append({k: v for k, v in edition.items() if v})
    return editions


# References to other Bureau publications: "OFR-591", "Bulletin-162", "Memoirs 46 and 47",
# "B-162". Single letters only with a hyphen ("B-162", not the "C" in "C. E. Chapin 1989").
_SERIES_REF = re.compile(
    r"\b(Open[- ]file\s+Reports?|OFR|OF-GM|Open[- ]file\s+Geologic\s+Maps?|Bulletins?|Circulars?|"
    r"Memoirs?|GM|[BCM](?=-\d))[\s-]*(?:no\.\s*)?(\d+[A-Z]?(?:\s*(?:,|and|&)\s*\d+[A-Z]?)*)\b")
_SERIES_WORD = {"open-file report": "ofr", "open file report": "ofr", "ofr": "ofr", "of-gm": "ofgm",
                "open-file geologic map": "ofgm", "open file geologic map": "ofgm", "bulletin": "bulletin",
                "b": "bulletin", "circular": "circular", "c": "circular", "memoir": "memoir", "m": "memoir",
                "gm": "gm"}
_RELATION_CUES = [  # (sentence pattern, relation from this record's side)
    (re.compile(r"(?i)\bsuperseded\s+by\b"), "isobsoletedby"),
    (re.compile(r"(?i)\bsupersedes\b|\breplaces\b"), "obsoletes"),
    (re.compile(r"(?i)\bcompanion\b|\bare a set\b|\bset includes\b|\bpart of (?:a|the) set\b"), "other"),
]


def pub_url(series_key, number):
    if series_key == "nmg":
        return nmg_article(number)["url"]
    if series_key == "iw":
        return iw_articles()[number]["pdf"]
    if series_key == "nmms":
        return nmms_abstracts()[number]["url"]
    if series_key == "nmmsv":
        return nmms_volume_url(nmms_volumes()[number])
    if SERIES[series_key].get("magazine"):
        return magazine_issues(series_key)[number]["pdf"]
    return details_url(series_key, number)


def _pub_from_href(href):
    """GeoInfo publication link -> (series key, number), or None."""
    path = urllib.parse.urlparse(urllib.parse.urljoin(GEOINFO, html.unescape(href)))
    if path.netloc and path.netloc != urllib.parse.urlparse(GEOINFO).netloc:
        return None
    full = path.path + ("?" + path.query if path.query else "")
    m = re.search(r"/openfile/details\.cfml\?Volume=([\w-]+)", full, re.I)
    if m and "/ofgm/" not in full:
        return "ofr", m.group(1)
    m = re.search(r"/ofgm/details\.cfml\?volume=(\d+[A-Za-z]?)", full, re.I)
    if m:
        return "ofgm", m.group(1)
    m = re.search(r"/(?:monographs/(bulletins|circulars|memoirs)|maps/geologic/(gm))/(\d+[A-Za-z]?)/", full)
    if m:
        return {"bulletins": "bulletin", "circulars": "circular", "memoirs": "memoir"}.get(m.group(1), "gm"), m.group(3)
    return None


def _pubs_in_text(sentence):
    out = []
    for word, nums in _SERIES_REF.findall(sentence):
        key = _SERIES_WORD.get(re.sub(r"\s+", " ", word.lower()).rstrip("s").replace("open file", "open-file"))
        key = key or _SERIES_WORD.get(re.sub(r"\s+", " ", word.lower()))
        if key:
            out += [(key, n) for n in re.findall(r"\d+[A-Z]?", nums)]
    return out


def parse_relations(page, series_key, number):
    """Supersedes / superseded by / companion and set relations to other Bureau publications,
    from links and series references in the sentences that state them:
    B-162 "Supersedes OFR-591" -> [("obsoletes", <OFR 591 URL>)], OFR 591 "Superseded by
    Bulletin-162" -> isobsoletedby, M-46 "This set includes Bulletin 131, and Memoirs 46 and 47.
    Bulletin 134 is a companion to this set." -> other."""
    content = re.sub(r"(?s)<(script|style).*?</\1>|<!--.*?-->", "", page_content(page))
    self_key = (series_key, str(number).lstrip("0") or "0")
    found = {}
    for block in re.split(r"(?i)</p>|</div>|</li>|<br\s*/?>|</h\d>", content):
        if not re.search(r"(?i)supersed|replaces|companion|\bset\b", text(block)):
            continue
        for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z<])", block):
            plain = text(sentence)
            relation = next((rel for pat, rel in _RELATION_CUES if pat.search(plain)), None)
            if not relation:
                continue
            refs = [_pub_from_href(h) for h in re.findall(r'href="([^"]+)"', sentence)]
            refs = [r for r in refs if r] + _pubs_in_text(plain)
            for key, num in refs:
                if (key, num.lstrip("0") or "0") == self_key:
                    continue
                found.setdefault(pub_url(key, num), relation)
    return [(rel, url) for url, rel in found.items()]


BUREAU_NAME = re.compile(r"(?i)bureau of (?:geology|mines)|\bNMBGMR\b|\bNMBMMR\b")
# Series of other publishers a Bureau publication also appears in: "NMBGMR, Memoir 50 and NMGS
# Special Publication 13".
_CO_SERIES = re.compile(
    r"\b(NMGS|New Mexico Geological Society|USGS|U\.\s?S\. Geological Survey)\s+"
    r"(Special Publication|Guidebook|Professional Paper|Bulletin|Open-File Report|Circular)\s+(?:no\.\s*)?([\w.-]*\d[\w.-]*)")


def parse_copublication(page):
    """Co-publishers ("published jointly by the New Mexico Bureau of Geology & Mineral
    Resources and the New Mexico Geological Society") and other series numbers ("NMGS Special
    Publication 13"): (publishers other than the Bureau, ["NMGS Special Publication 13"])."""
    plain = text(_pub_description(page_content(page)))
    publishers = []
    for m in re.finditer(r"(?i)\b(?:(?:co-?)?published|produced)\s+jointly\s+(?:by|with)\s+(.+?)(?:\.(?:\s|$)|$)|"
                         r"\bco-?published\s+(?:by|with)\s+(.+?)(?:\.(?:\s|$)|$)", plain):
        names = re.split(r",\s*(?:and\s+)?|\s+and\s+(?=the\b|[A-Z])", m.group(1) or m.group(2))
        for name in names:
            name = re.sub(r"(?i)^the\s+", "", name.strip(" ,.;"))
            if name and not BUREAU_NAME.search(name) and name not in publishers:
                publishers.append(name)
    series = []
    for org, kind, num in _CO_SERIES.findall(plain):
        org = "NMGS" if org.startswith("New Mexico") else ("USGS" if org.startswith("U") else org)
        label = f"{org} {kind} {num.rstrip('.')}"
        if label not in series:
            series.append(label)
    return publishers, series


def _split_title_authors(entry):
    """'Petroleum Geology — Ronald F. Broadhead' -> ("Petroleum Geology", "Ronald F. Broadhead")."""
    parts = re.split(r"\s+[—–\u0097]\s+|\s+--\s+", entry, maxsplit=1)
    if len(parts) != 2:
        return None
    title, authors = (p.strip(" ,.;") for p in parts)
    people = parse_authors(authors)
    # Every name has a given name or initials: rules out "Title — a subtitle" lists.
    if not title or not people or any(p["person_or_org"].get("type") != "personal"
                                      or not p["person_or_org"].get("given_name") for p in people):
        return None
    return title, authors


PUB_CODE = re.compile(r"[A-Z]{1,5}-?\s?\d+[A-Z]?")  # "GM-1", "OFR-591", "B-162"


def related_in_lists(page):
    """Cross-references listed in the description, e.g. the GM 30-minute maps' "Related
    30-minute geologic maps: <li><a href=".../gm/1/">GM-1</a> &mdash; Hillsboro Peak</li>":
    the GeoInfo URLs of those publications."""
    urls = []
    for li in re.findall(r"(?s)<li[^>]*>(.*?)</li>", _pub_description(page_content(page))):
        head = text(li).split("\u2014")[0].split(" - ")[0].strip()
        href = re.search(r'href="([^"]+)"', li)
        target = _pub_from_href(href.group(1)) if href else None
        if target and PUB_CODE.fullmatch(head) and target[0] in SERIES:
            urls.append(pub_url(*target))
    return list(dict.fromkeys(urls))


def parse_contents(page):
    """Volumes or chapters listed with their authors in the description, e.g. Memoir 50's
    '<ol style="list-style:upper-alpha;"><li><strong>Petroleum Geology</strong> &mdash;
    <em>Ronald F. Broadhead</em></li>...': [{label, title, authors}]. Items titled with a
    publication code ("GM-1 &mdash; Hillsboro Peak") are cross-references, not parts
    (related_in_lists)."""
    desc = _pub_description(page_content(page))
    contents = []
    for ol in re.finditer(r"(?s)<(ol|ul)([^>]*)>(.*?)</\1>", desc):
        alpha = "alpha" in ol.group(2)
        items = []
        for i, li in enumerate(re.findall(r"(?s)<li[^>]*>(.*?)</li>", ol.group(3))):
            parsed = _split_title_authors(text(li))
            if parsed and PUB_CODE.fullmatch(parsed[0].strip()):
                continue
            if parsed:
                label = (chr(ord("A") + i) if "upper" in ol.group(2) else chr(ord("a") + i)) if alpha else None
                items.append({"label": label, "title": parsed[0], "authors": parsed[1]})
        if len(items) >= 2:  # a list of parts, not one stray dash
            contents += items
    return contents


def parse_part_byline(para_html):
    """A second byline for a part of the publication, as on Circular 209: "With an additional
    special emphasis on: The Morrow Play, Adam Rewis and Brian S. Brister, 2000, CDROM.
    (see documentation)" -> {"title", "authors", "year", "physical"} or None."""
    t = re.sub(r"\(\s*see [^)]*\)", "", text(para_html)).strip()
    m = re.match(r"(?i)^with\s+(?:an?\s+)?(?:additional\s+)?(?:special\s+)?"
                 r"(?:emphasis|section|chapter|part|contribution|appendix)\w*\b[^:]*:\s*(.+)$", t)
    if not m:
        return None
    rest = m.group(1).strip(" .")
    year = physical = None
    ym = re.search(r",\s*((?:1[89]|20)\d\d)\b\s*,?\s*(.*)$", rest)
    if ym and _plausible_year(ym.group(1)):
        year, physical = ym.group(1), ym.group(2).strip(" ,.") or None
        rest = rest[:ym.start()]
    title, _, authors = rest.partition(", ")
    if not authors or not parse_authors(authors):
        return None
    return {"title": title.strip(), "authors": authors.strip(), "year": year, "physical": physical}


STATEMAP_FUNDING = {
    "funder": {"name": "U.S. Geological Survey"},
    "award": {"title": {"en": "STATEMAP (National Cooperative Geologic Mapping Program)"}},
}
GIS_EXTENSIONS = {".mpk": "ArcGIS map package", ".ppkx": "ArcGIS Pro project package",
                  ".lpk": "ArcGIS layer package", ".lpkx": "ArcGIS Pro layer package",
                  ".gdb": "file geodatabase", ".kmz": "Google Earth KMZ", ".shp": "shapefile"}


def parse_notes(page, series_key, files):
    """Statements on the page that apply to this publication: STATEMAP funding ("cooperatively
    funded by the USGS through the STATEMAP program"), the open-file peer-review caveat and the
    GIS formats (with GeoInfo's GeMS data-model note when the map ships GIS data)."""
    plain = text(page_content(page))
    funded = bool(re.search(r"(?i)funded\b[^.]{0,120}\bSTATEMAP\b", plain))
    review = None
    if series_key == "ofgm" and re.search(r"(?i)not undergone the highest level of external peer review", plain):
        review = ("This is an Open-file Geologic Map: it has not undergone the highest level of external "
                  "peer review, so that the geologic information is available as soon as possible. "
                  "It is presented \"as is\".")
    gis = []
    for f in files:
        name = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(f["url"]).path)).lower()
        ext = ".gdb" if re.search(r"\.gdb(?:\.zip)?$|gdb\.zip$", name) else os.path.splitext(name)[1]
        if ext in GIS_EXTENSIONS and GIS_EXTENSIONS[ext] not in gis:
            gis.append(GIS_EXTENSIONS[ext])
    gems = bool(gis) and bool(re.search(r"(?i)GeMS compliant geodatabase", plain))
    return {"statemap": funded, "review": review, "gis": gis, "gems": gems}


def fetch_publication(series_key, number):
    if series_key == "nmg":
        return fetch_nmg_article(number)
    if series_key == "iw":
        return fetch_iw_article(number)
    if series_key == "nmms":
        return fetch_nmms_abstract(number)
    if series_key == "nmmsv":
        return fetch_nmms_volume(number)
    if SERIES[series_key].get("magazine"):
        return fetch_magazine_issue(series_key, number)
    s = SERIES[series_key]
    url = details_url(series_key, number)
    page = fetch_page(url)
    parser = {"water": parse_water, "argon": parse_argon}.get(s.get("parser"))
    parsed = (parser or (parse_ofr if series_key in ("ofr", "ofgm") else parse_monograph))(number, page)
    requesters = parsed.get("requesters")
    cover = parse_cover(page, url)
    pub = {
        "series": series_key,
        "number": number,
        "url": url,
        "title": parsed["title"] or f"{s['name']} {number}",
        "authors": parsed["authors"],
        "year": parsed["year"],
        "abstract": parsed["abstract"],
        "doi": parse_doi(page),
        # Supplemental data in the GeoInfo Data Repository ("rid" links on the page)
        "supplements": sorted(set(re.findall(r"repository/index\.cfml\?rid=(\d+)", page))),
        "files": own_volume_files(number, parse_files(page))
        or (parse_guide_downloads(page, url)[0] if series_key == "dm" else []),
        "physical": parsed.get("physical"),
        "revised": parsed.get("revised"),
        "scale": parsed.get("scale"),
        "footprint": None,
        "cover": cover,
        "order_url": parse_order_url(page),
        "isbns": parse_isbns(page),
        "editions": parse_editions(page),
        "relations": parse_relations(page, series_key, number),
        "related": related_in_lists(page),
        "edited": parsed.get("edited", False),
        # Volumes / chapters with their own authors: listed ones (Memoir 50), then a part with
        # a byline of its own (Circular 209).
        "contents": parse_contents(page) + [
            {"label": None, "title": p_["title"], "authors": p_["authors"]} for p_ in parsed.get("parts") or []],
    }
    pub["copublishers"], pub["co_series"] = parse_copublication(page)
    pub["requesters"] = requesters
    # Related publications listed on the page, as relation "other" (unless already related).
    have = {u for _, u in pub["relations"]} | {url}
    parent = volume_set_parent(series_key, number)
    if parent and parent not in have:
        pub["relations"].append(("ispartof", parent))
        have.add(parent)
    pub["relations"] += [("other", u) for u in pub.pop("related") if u not in have]
    pub["notes"] = parse_notes(page, series_key, pub["files"])
    # A bold note mistaken for the byline ("Bulletin 131 and Memoirs 46 and 47 are a set"):
    # take the authors from the series index instead.
    if re.search(r"(?i)\b(?:bulletins?|memoirs?|circulars?)\s+\d|\bare a set\b|\bcompanion\b", pub["authors"] or ""):
        pub["authors"] = index_authors(series_key, number) or ""
    if series_key == "dm" and not pub["contents"]:
        pub["contents"] = [{"title": t, "authors": ""} for t in parse_guide_downloads(page, url)[1]]
    if s.get("index_titles"):
        index_year(series_key, number)  # crawls the list once
        title, edition = _INDEX_TITLES.get(series_key, {}).get(str(number), (None, None))
        pub["title"] = title or pub["title"]
        pub["edition"] = edition
        listed = index_authors(series_key, number)
        if listed:
            pub["edited"] = pub["edited"] or bool(re.search(r"(?i)\(editors?\)|\[eds?\.?\]", listed))
            pub["authors"] = re.sub(r"(?i)\s*(?:\(editors?\)|,?\s*\[eds?\.?\])", "", listed).strip(" ,")
        pub["year"] = index_year(series_key, number) or pub["year"]
    if not pub["year"]:
        content = page[page.find('<div id="PageContent">'):]
        pub["year"] = (index_year(series_key, number) or year_in_description(content)
                       or datacite_year(pub["doi"]))
        if not pub["year"]:
            print(f"    ! {s['name']} {number}: no publication year found; using {UNKNOWN_YEAR}",
                  file=sys.stderr)
    fix = SOURCE_CORRECTIONS.get((series_key, str(number)), {})
    pub.update({k: v for k, v in fix.items() if k in pub or k == "creators"})
    text_blob = f"{pub['title']} {text(pub['abstract'] or '')}"
    pub["counties"] = counties_in_text(text_blob)
    pub["quadrangles"] = quadrangles_in_title(pub["title"])
    if series_key == "rm":
        pub["footprint"] = statewide_footprint(pub)
    if series_key in MAP_SERIES:
        try:
            fp = find_footprint(series_key, number, pub)
        except Exception as e:  # noqa: BLE001
            print(f"    ! map portal lookup failed for {s['name']} {number}: {e}", file=sys.stderr)
            fp = None
        if fp:
            pub["footprint"] = fp
            # Portal names are authoritative, but rows can lack one; add title names that
            # aren't fragments of a portal name ("Ready Hills" from "Rough and Ready Hills").
            extra = [q for q in pub["quadrangles"] if not any(q.lower() in p.lower() for p in fp["quads"])]
            pub["quadrangles"] = list(dict.fromkeys(fp["quads"] + extra))
            pub["scale"] = pub["scale"] or fp.get("scale")
            named = counties_in_text(pub["title"])
            try:
                pub["counties"] = counties_for_rings(fp["rings"]) or pub["counties"]
            except Exception as e:  # noqa: BLE001
                print(f"    ! county lookup failed for OF-GM {number}: {e}", file=sys.stderr)
            # The title names counties the footprint doesn't touch: one source is wrong (OF-GM
            # 139's title was). Check the map, then add it to SOURCE_CORRECTIONS.
            if named and not set(named) & set(pub["counties"]):
                print(f"    ! {s['name']} {number}: title names {', '.join(named)} County but the "
                      f"footprint lies in {', '.join(pub['counties']) or 'no county'}; check and add "
                      "a SOURCE_CORRECTIONS entry", file=sys.stderr)
    return pub


# --------------------------------------------------------------------------- New Mexico Geology

NMG_BASE = GEOINFO + "/publications/periodicals/nmg"
NMG_LIST = NMG_BASE + "/backissues/home.cfml?FromYear=1979&ToYear={year}&Submit=Search"
NMG_COUNTY_LIST = NMG_LIST + "&NMcounty={county}"
# "Print ISSN: 0196-948X (prior to 2015)  Online ISSN: 2837-6420" (back-issue page)
NMG_ISSN_PRINT, NMG_ISSN_ONLINE, NMG_ONLINE_FROM = "0196-948X", "2837-6420", 2015
_NMG = {}            # number ("v44n1.1") -> article, from the back-issue list
_NMG_COUNTIES = None  # DOI -> [counties], from the list filtered by county


def parse_nmg_list(page, doi_from_pdf=None):
    """The back-issue list: every volume ("<h3>Volume: 44, <em>2023</em>"), number
    ("<h4>Number: 1") and article (<li>: title linked to its PDF, size, pages, an optional
    abstract page, "&mdash; authors", Data Repository links, DOI). Only articles with a DOI
    are kept: covers, columns and abstract digests have none. -> {number: article}

    The newest volumes are listed before GeoInfo shows their DOIs (45-47 in 2026), though the
    PDFs print them. In a volume with no DOI on the list, an entry with authors and pages is
    an article: doi_from_pdf(pdf_url) reads its DOI from the PDF (None skips them)."""
    content = page_content(page)
    out = {}
    vols = list(re.finditer(r"<h3>\s*Volume:\s*(\d+)\s*,\s*<em>\s*((?:19|20)\d\d)\s*</em>", content))
    for vi, vm in enumerate(vols):
        vol_html = content[vm.end():vols[vi + 1].start() if vi + 1 < len(vols) else len(content)]
        vol_has_dois = "doi.org/10.58799/NMG-" in vol_html
        nums = list(re.finditer(r"<h4[^>]*>\s*Number:\s*(\d+)", vol_html))
        for ni, nm in enumerate(nums):
            issue_html = vol_html[nm.end():nums[ni + 1].start() if ni + 1 < len(nums) else len(vol_html)]
            for li in re.findall(r"(?s)<li>(.*?)</li>", issue_html):
                doi_m = re.search(r"doi\.org/(10\.58799/NMG-v\d+n\d+\.\d+)", li)
                link = re.search(r'(?s)<strong>\s*<a href="([^"]+\.pdf)"[^>]*>(.*?)</a>', li, re.I)
                # "Gallery of Geology ... [only available in print]": a DOI but no PDF.
                bare = None if link else re.search(r"(?s)<strong>(.*?)</strong>", li)
                if not (link or bare):
                    continue
                authors_m = re.search(r"(?s)&mdash;(.*?)</div>", li)
                pdf = urllib.parse.urljoin(GEOINFO, html.unescape(link.group(1))) if link else None
                doi = doi_m.group(1) if doi_m else None
                if (not doi and not vol_has_dois and doi_from_pdf and pdf and authors_m
                        and "[Cover]" not in li and re.search(r"\bpp?\.\s*\d", text(li))):
                    doi = doi_from_pdf(pdf)
                    if doi and not re.fullmatch(rf"10\.58799/NMG-v{vm.group(1)}n{nm.group(1)}\.\d+", doi):
                        doi = None  # a DOI cited in the text, not the article's own
                if not doi:
                    continue
                number = doi.split("NMG-", 1)[1]
                size_m = re.search(r"\(\s*([\d.]+)\s*([KMG]?B)\s*PDF\s*\)", li)
                # "pp. 1-23.", "p. 24.", and split articles: "pp. 1, 3-6.", "pp. 1-3,13-15."
                pages_m = re.search(r"\bpp?\.\s*([0-9A-Za-z]+(?:\s*[-\u2013,]+\s*[0-9A-Za-z]+)*)\s*\.", text(li))
                details = re.search(r'href="(/publications/periodicals/nmg/details\.cfml\?id=\d+)"', li)
                pages = None
                if pages_m:
                    pages = re.sub(r"\s*,\s*", ", ", re.sub(r"\s*[-\u2013]+\s*", "-", pages_m.group(1)))
                details_url = urllib.parse.urljoin(GEOINFO, html.unescape(details.group(1))) if details else None
                out[number] = {
                    "doi": doi,
                    "volume": vm.group(1), "year": vm.group(2), "issue": nm.group(1),
                    "title": text((link or bare).group(2 if link else 1)).rstrip(" ,."),
                    "authors": text(re.sub(r"(?s)<span.*?</span>", "", authors_m.group(1))) if authors_m else "",
                    "pages": pages,
                    "pdf": pdf,
                    "size": parse_size(*size_m.groups()) if size_m else 0,
                    "details": details_url,
                    "supplements": sorted(set(re.findall(r"repository/index\.cfml?\?rid=(\d+)", li))),
                    "cover": "[Cover]" in li,
                    "print_only": bool(re.search(r"(?i)only available in print", li)),
                    # The GeoInfo page for the article: its abstract page, else its PDF, else
                    # (print-only) its issue in the back-issue list. Each is unique per article.
                    "url": details_url or pdf or (
                        f"{NMG_BASE}/backissues/home.cfml?Volume={vm.group(1)}&Number={nm.group(1)}#NMG-{number}"),
                }
    return out


def nmg_doi_from_pdf(pdf_url):
    """The article's own DOI as printed on its first pages (10.58799/NMG-v46n1.1), or None."""
    try:
        pages = pdf_pages(download(pdf_url), budget_s=60) or []
    except Exception as e:  # noqa: BLE001
        print(f"    ! New Mexico Geology {pdf_url.rsplit('/', 1)[-1]}: PDF for its DOI: {e}", file=sys.stderr)
        return None
    found = re.findall(r"10\.58799/NMG-v\d+n\d+\.\d+", " ".join(pages[:2]))
    return found[0] if found else None


def nmg_articles():
    if not _NMG:
        _NMG.update(parse_nmg_list(fetch_page(NMG_LIST.format(year=datetime.now().year)),
                                   doi_from_pdf=nmg_doi_from_pdf))
        if not _NMG:
            raise RuntimeError("no articles found in the New Mexico Geology back-issue list")
    return _NMG


def nmg_article(number):
    return nmg_articles()[number]


def nmg_counties():
    """GeoInfo indexes articles by county; the back-issue search filters by it. One list
    per county (33 requests, once per run) -> {DOI: [counties]}."""
    global _NMG_COUNTIES
    if _NMG_COUNTIES is None:
        found = {}
        for county in NM_COUNTIES:
            try:
                page = fetch_page(NMG_COUNTY_LIST.format(year=datetime.now().year,
                                                          county=urllib.parse.quote(fold(county))))
            except Exception as e:  # noqa: BLE001
                print(f"    ! New Mexico Geology county list for {county}: {e}", file=sys.stderr)
                continue
            for doi in set(re.findall(r"doi\.org/(10\.58799/NMG-v\d+n\d+\.\d+)", page_content(page))):
                found.setdefault(doi, []).append(county)
        _NMG_COUNTIES = found
    return _NMG_COUNTIES


def parse_nmg_abstract(page):
    """'<h3>Abstract:</h3> <div>...</div>' (or 'Summary:') on an article's page."""
    m = re.search(r"(?s)<h3[^>]*>\s*(?:Abstract|Summary)\s*:?\s*</h3>\s*<div>(.*?)</div>\s*<p", page_content(page))
    return m.group(1).strip() if m and text(m.group(1)) else None


def fetch_nmg_article(number):
    a = nmg_article(number)
    abstract = None
    if a["details"]:
        try:
            abstract = parse_nmg_abstract(fetch_page(a["details"]))
        except Exception as e:  # noqa: BLE001
            print(f"    ! New Mexico Geology {number}: abstract page: {e}", file=sys.stderr)
    year = int(a["year"])
    pub = {
        "series": "nmg", "number": number, "url": a["url"],
        "title": a["title"], "authors": a["authors"], "year": a["year"], "abstract": abstract,
        "doi": a["doi"], "supplements": a["supplements"],
        "files": [{"url": a["pdf"], "size": a["size"]}] if a["pdf"] else [],
        "physical": None, "revised": None, "scale": None, "footprint": None, "cover": None,
        # Print-only articles: GeoInfo links back issues to its subscription page.
        "order_url": GEOINFO + "/publications/subscribe/home.cfml" if a.get("print_only") else None,
        "isbns": [], "editions": [], "relations": [], "edited": False,
        "contents": [], "copublishers": [], "co_series": [], "notes": {},
        "journal": {"title": "New Mexico Geology", "volume": a["volume"], "issue": a["issue"],
                    **({"pages": a["pages"]} if a.get("pages") else {}),
                    "issn": NMG_ISSN_ONLINE if year >= NMG_ONLINE_FROM else NMG_ISSN_PRINT},
    }
    fix = SOURCE_CORRECTIONS.get(("nmg", number), {})
    pub.update({k: v for k, v in fix.items() if k in pub or k == "creators"})
    named = counties_in_text(f"{pub['title']} {text(abstract or '')}")
    indexed = nmg_counties().get(a["doi"], [])
    pub["counties"] = [c for c in NM_COUNTIES if c in set(named) | set(indexed)]
    pub["quadrangles"] = quadrangles_in_title(pub["title"])
    return pub


# --------------------------------------------------------------------------- Isochron/West
IW_BASE = GEOINFO + "/publications/periodicals/isochronwest"
IW_LIST = IW_BASE + "/home.cfml?FromYear=1971&ToYear=1996"
IW_SPONSOR = "Nevada Bureau of Mines and Geology"
_IW = {}  # "63.3" -> paper


def parse_iw_list(page):
    """The all-issues list: "<h3>Issue: 63, <em>1996</em></h3>", then a <li> per paper (title
    linked to its PDF, size, "pp. 3-9.", "&mdash; authors") and one for the whole issue
    ("Isochron/West, A Bulletin of Isotopic Geochronology", its editors). -> {number: paper}"""
    out = {}
    issues = list(re.finditer(r"<h3>\s*Issue:\s*(\d+)\s*,\s*<em>\s*((?:19|20)\d\d)\s*</em>", page))
    for i, m in enumerate(issues):
        body = page[m.end():issues[i + 1].start() if i + 1 < len(issues) else len(page)]
        papers, editors = [], ""
        for li in re.findall(r"(?s)<li>(.*?)</li>", body):
            link = re.search(r'(?s)<strong>\s*<a href="([^"]+\.pdf)"[^>]*>(.*?)</a>', li, re.I)
            bare = re.search(r"(?s)<strong>(.*?)</strong>", li)
            authors_m = re.search(r"(?s)&mdash;(.*?)</div>", li)
            authors = text(authors_m.group(1)) if authors_m else ""
            title = text((link or bare).group(2 if link else 1)).rstrip(" ,.") if (link or bare) else ""
            if title.startswith("Isochron/West, A Bulletin"):
                editors = re.sub(r",?\s*\[eds?\.?\]\s*$", "", authors).strip(" ,")
                continue
            fname = re.search(r"iw_v(\d+)_p0*(\d+)", link.group(1)) if link else None
            if not fname:
                continue
            size_m = re.search(r"\(\s*([\d.]+)\s*([KMG]?B)\s*PDF\s*\)", li)
            pages_m = re.search(r"\bpp?\.\s*([0-9A-Za-z]+(?:\s*[-\u2013,]+\s*[0-9A-Za-z]+)*)\s*\.", text(li))
            pdf = urllib.parse.urljoin(GEOINFO, html.unescape(link.group(1)))
            papers.append({
                "number": f"{int(fname.group(1))}.{int(fname.group(2))}",
                "issue": m.group(1), "year": m.group(2), "title": title, "authors": authors,
                "pages": re.sub(r"\s*[-\u2013]+\s*", "-", pages_m.group(1)) if pages_m else None,
                "pdf": pdf, "url": pdf, "size": parse_size(*size_m.groups()) if size_m else 0,
            })
        for paper in papers:
            paper["editors"] = editors
            out.setdefault(paper["number"], paper)
    return out


def iw_articles():
    if not _IW:
        _IW.update(parse_iw_list(page_content(fetch_page(IW_LIST))))
        if not _IW:
            raise RuntimeError("no papers found in the Isochron/West list")
    return _IW


def fetch_iw_article(number):
    a = iw_articles()[number]
    pub = {
        "series": "iw", "number": number, "url": a["url"],
        "title": a["title"], "authors": a["authors"], "year": a["year"], "abstract": None,
        "doi": None, "supplements": [],
        "files": [{"url": a["pdf"], "size": a["size"]}],
        "physical": None, "revised": None, "scale": None, "footprint": None, "cover": None,
        "order_url": None, "isbns": [], "editions": [], "relations": [], "edited": False,
        "contents": [], "copublishers": [IW_SPONSOR], "co_series": [], "notes": {},
        "editors": a["editors"],
        "journal": {"title": "Isochron/West", "issue": a["issue"],
                    **({"pages": a["pages"]} if a.get("pages") else {})},
    }
    fix = SOURCE_CORRECTIONS.get(("iw", number), {})
    pub.update({k: v for k, v in fix.items() if k in pub or k == "creators"})
    # Most papers are about other western states, whose county names ("Lincoln County,
    # Nevada", "Sierra Nevada") would read as New Mexico's: only titles naming New Mexico.
    nm = re.search(r"(?i)New Mexico|\bN\.\s?M(?:ex)?\.", pub["title"])
    pub["counties"] = counties_in_text(pub["title"]) if nm else []
    pub["quadrangles"] = quadrangles_in_title(pub["title"]) if nm else []
    return pub


# --------------------------------------------------------------------------- Mineral Symposium
NMMS_BASE = GEOINFO + "/museum/nmms/abstracts"
NMMS_FIRST_YEAR = 1979
# "Print ISSN: 2836-7294 / Online ISSN: 2836-7308" (the Program and Abstracts volumes)
NMMS_ISSN = "2836-7308"
_NMMS = {}  # "2010.350" -> abstract


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


US_STATES_NOT_NM = "|".join([
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware", "Florida",
    "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine",
    "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska",
    "Nevada", "New Hampshire", "New Jersey", "New York", "North Carolina", "North Dakota", "Ohio", "Oklahoma",
    "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah",
    "Vermont", "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming", "Ariz", "Colo", "Nev", "Tex"])


def parse_nmms_year(page, year):
    """One year of the abstracts database (home.cfml?yr=2010): the meeting ("New Mexico
    Mineral Symposium", "November 13-14, 2010, Socorro, NM"), its Program and Abstracts PDF
    and volume number ("31st New Mexico Mineral Symposium: Program and Abstracts"), a volume
    DOI if any, then per abstract its title (view.cfm?aid=350), authors, pages and DOI."""
    content = page_content(page)
    head = re.search(r"(?s)<p class=\"smallertext\"\s*>\s*<em>\s*<strong>(.*?)</strong>\s*</em>(.*?)</p>", content)
    name = text(head.group(1)) if head else "New Mexico Mineral Symposium"
    when = text(head.group(2)) if head else ""
    dates, _, place = when.partition(f"{year},")
    program = re.search(r'href="(/museum/nmms/program/[^"]+\.pdf)"[^>]*>(.*?)</a>', content, re.S)
    volume = re.search(r"(\d+)\s*(?:<sup>)?\s*(?:st|nd|rd|th)", program.group(2)) if program else None
    volume_doi = re.search(r"doi\.org/(10\.58799/NMMS-\d{4})(?![.\d])", content)
    meeting = {"title": name, "acronym": "NMMS",
               "dates": f"{dates.strip(' ,')}, {year}" if dates.strip(" ,") else str(year),
               "place": place.strip(" ,") or None,
               "url": GEOINFO + "/museum/nmms/home.cfml"}
    out = {}
    for block in re.findall(r'(?s)<div style="margin-bottom:1em;">(.*?)(?=<div style="margin-bottom:1em;">|$)', content):
        link = re.search(r'(?s)<a href="view\.cfm\?aid=(\d+)">(.*?)</a>', block)
        doi = re.search(r"doi\.org/(10\.58799/NMMS-(\d{4})\.(\d+))", block)
        if not link or not doi:
            continue
        authors = re.search(r'(?s)font-size:0\.8em"\s*>(.*?)<div class="smallertext">', block)
        pages = re.search(r"\bpp?\.\s*([0-9A-Za-z]+(?:\s*[-\u2013]\s*[0-9A-Za-z]+)?)\s*\.", text(block))
        number = f"{doi.group(2)}.{doi.group(3)}"
        out[number] = {
            "aid": link.group(1), "doi": doi.group(1), "year": doi.group(2),
            "title": text(link.group(2)).strip(" ."),
            "authors": text(authors.group(1)).strip() if authors else "",
            "pages": re.sub(r"\s*[-\u2013]\s*", "-", pages.group(1)) if pages else None,
            "url": f"{NMMS_BASE}/view.cfm?aid={link.group(1)}",
            "pdf": f"{NMMS_BASE}/viewPDF.cfm?aid={link.group(1)}",
            "meeting": {k: v for k, v in meeting.items() if v},
            "program": urllib.parse.urljoin(GEOINFO, program.group(1)) if program else None,
            "volume": volume.group(1) if volume else None,
            "volume_doi": volume_doi.group(1) if volume_doi else None,
        }
    return out


def nmms_abstracts():
    if not _NMMS:
        for year in range(NMMS_FIRST_YEAR, datetime.now().year + 1):
            try:
                _NMMS.update(parse_nmms_year(fetch_page(f"{NMMS_BASE}/home.cfml?yr={year}"), year))
            except Exception as e:  # noqa: BLE001
                print(f"    ! Mineral Symposium {year}: {e}", file=sys.stderr)
        if not _NMMS:
            raise RuntimeError("no abstracts found in the New Mexico Mineral Symposium database")
    return _NMMS


def nmms_volumes_from(abstracts):
    """{year: volume} from the abstracts: one Program and Abstracts per meeting, with its PDF,
    volume number, DOI and meeting, and how many abstracts it holds. Years with neither a
    PDF nor a DOI have nothing to point at, so they're left out."""
    out = {}
    for a in abstracts.values():
        v = out.setdefault(a["year"], {"year": a["year"], "program": a.get("program"), "volume": a.get("volume"),
                                        "volume_doi": a.get("volume_doi"), "meeting": a.get("meeting") or {},
                                        "abstracts": 0})
        v["abstracts"] += 1
        for k in ("program", "volume", "volume_doi"):
            v[k] = v[k] or a.get(k)
    return {y: v for y, v in sorted(out.items()) if v["program"] or v["volume_doi"]}


def nmms_volumes():
    return nmms_volumes_from(nmms_abstracts())


def nmms_volume_url(v):
    """Where a volume is found: its Program and Abstracts PDF, else its DOI."""
    return v.get("program") or "https://doi.org/" + v["volume_doi"]


def _ordinal(n):
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def nmms_volume_pub(year, v):
    """The pub dict (to_invenio's input) for one Mineral Symposium volume."""
    title = (f"{_ordinal(v['volume'])} New Mexico Mineral Symposium: Program and Abstracts" if v.get("volume")
             else f"New Mexico Mineral Symposium {year}: Program and Abstracts")
    # Abstracts point at the volume's PDF (its url, kept as an identifier) or its DOI (pids).
    return {
        "series": "nmmsv", "number": str(year), "url": nmms_volume_url(v),
        "title": title, "authors": "", "year": str(year), "abstract": None,
        "doi": v.get("volume_doi"), "supplements": [],
        "files": [{"url": v["program"], "size": 0, "key": f"NMMS-{year}-program.pdf"}] if v.get("program") else [],
        "physical": None, "revised": None, "scale": None, "footprint": None, "cover": None,
        "order_url": None, "isbns": [], "editions": [], "relations": [], "edited": False,
        "contents": [], "copublishers": [], "co_series": [], "notes": {},
        "meeting": v.get("meeting") or {},
        "journal": {"title": "New Mexico Mineral Symposium: Program and Abstracts",
                    **({"volume": v["volume"]} if v.get("volume") else {}), "issn": NMMS_ISSN},
        "creators": [{"person_or_org": {"type": "organizational", "name": PUBLISHER}}],
        "counties": [], "quadrangles": [], "volume_abstracts": v.get("abstracts", 0),
    }


def fetch_nmms_volume(year):
    return nmms_volume_pub(year, nmms_volumes()[str(year)])


ABSTRACT_TAGS = re.compile(r"(?i)</?(?!(?:p|br|b|i|em|strong|sub|sup|ul|ol|li)\b)[a-z][^>]*>")


def parse_nmms_abstract(page, page_url):
    """The abstract page (view.cfm): -> (abstract HTML, PDF URL). The text follows the PDF
    link ("[view as PDF]" to the generated viewPDF.cfm, or, for recent years, "View PDF" to
    the author's own PDF, ./2023/2023-NMMS_p34.pdf); figures and their pop-ups are dropped
    and only simple formatting tags kept."""
    content = page_content(page)
    pdf = re.search(r'href="([^"]+\.pdf)"[^>]*>\s*View PDF', content, re.I)
    pdf_url = urllib.parse.urljoin(page_url, html.unescape(pdf.group(1))) if pdf else None
    m = re.search(r'(?s)(?:viewPDF\.cfm\?aid=\d+"|View PDF).*?</p>\s*<div[^>]*>(.*)', content)
    if not m:
        return None, pdf_url
    body = m.group(1).split("<!-- InstanceEndEditable")[0]
    # The page footer follows the text: "pp. 15-18", then the meeting and its ISSNs.
    body = re.split(r'(?i)<div style="font-size:0\.8em; clear:both; padding-top:2em;">|<hr style="clear:both"', body)[0]
    body = re.sub(r"(?is)<h[1-6][^>]*>(.*?)</h[1-6]>", r"<p><strong>\1</strong></p>", body)  # "References:"
    body = re.sub(r"(?s)<(script|style)\b.*?</\1>", "", body)
    body = re.sub(r'(?s)<div id="modal-\d+".*?</figure>\s*</div>\s*</div>', "", body)
    body = re.sub(r"(?s)<figure\b.*?</figure>", "", body)
    body = ABSTRACT_TAGS.sub("", body)
    body = re.sub(r"(?:&raquo;|&laquo;|&times;)\s*", "", body).strip()
    return (body if text(body) else None), pdf_url


def fetch_nmms_abstract(number):
    a = nmms_abstracts()[number]
    abstract, own_pdf = None, None
    try:
        abstract, own_pdf = parse_nmms_abstract(fetch_page(a["url"]), a["url"])
    except Exception as e:  # noqa: BLE001
        print(f"    ! Mineral Symposium {number}: abstract page: {e}", file=sys.stderr)
    relations = []
    if a.get("program"):
        relations.append(("ispartof", a["program"]))
    if a.get("volume_doi"):
        relations.append(("ispartof", "https://doi.org/" + a["volume_doi"]))
    pub = {
        "series": "nmms", "number": number, "url": a["url"],
        "title": a["title"], "authors": a["authors"], "year": a["year"], "abstract": abstract,
        "doi": a["doi"], "supplements": [],
        # The authors' PDF where the page links one (recent years), else the one the site
        # makes from the abstract (viewPDF.cfm), under a real file name.
        "files": [{"url": own_pdf or a["pdf"], "size": 0, "key": f"NMMS-{number}.pdf"}],
        "physical": None, "revised": None, "scale": None, "footprint": None, "cover": None,
        "order_url": None, "isbns": [], "editions": [], "relations": relations, "edited": False,
        "contents": [], "copublishers": [], "co_series": [], "notes": {},
        "meeting": a["meeting"],
        "journal": {"title": "New Mexico Mineral Symposium: Program and Abstracts",
                    **({"volume": a["volume"]} if a.get("volume") else {}),
                    **({"pages": a["pages"]} if a.get("pages") else {}), "issn": NMMS_ISSN},
    }
    fix = SOURCE_CORRECTIONS.get(("nmms", number), {})
    pub.update({k: v for k, v in fix.items() if k in pub or k == "creators"})
    # Many abstracts are about other states, which have their own Lincoln, Grant, Sierra,
    # Union ... counties: drop a county named with another state ("Lincoln County, Nevada").
    blob = fold(f"{pub['title']} {text(abstract or '')}")
    # Strict forms only ("Taos County", "Grant and Luna counties"): abstracts are long, and the
    # loose match read "the Harding pegmatite, Taos County" as Harding County.
    # The list form only chains other county names, so it can't backtrack (a loose "[A-Z][a-z]+"
    # chain hung for good on 2005.290's long abstract).
    names = "|".join(re.escape(fold(n)) for n in NM_COUNTIES)
    strict = [c for c in counties_in_text(blob)
              if re.search(rf"\b{re.escape(fold(c))}\s+County\b"
                           rf"|\b{re.escape(fold(c))}(?:\s*,\s*(?:and\s+)?(?:{names})|\s+and\s+(?:{names}))*,?\s+[Cc]ounties",
                           blob)]
    pub["counties"] = [c for c in strict
                       if not re.search(rf"\b{re.escape(fold(c))}\s+County,?\s+(?:{US_STATES_NOT_NM})\b", blob)]
    pub["quadrangles"] = []
    return pub


# --------------------------------------------------------------------------- magazines

MAGAZINE_LISTS = {
    "lg": GEOINFO + "/publications/periodicals/litegeology/backissues/home.cfml?FromYear=1990&ToYear={year}&Submit=Search",
    "em": GEOINFO + "/publications/periodicals/earthmatters/backissues/home.cfml?FromYear=2000&ToYear={year}&Submit=Search",
}
_MAGAZINES = {}  # series key -> {number: issue}


def _articles(block):
    """'<strong>Title</strong>, pp. 2-3<br> &mdash; <em>A. Author</em>' -> [{title, pages, authors}]."""
    out = []
    for m in re.finditer(r"(?s)<strong>(.*?)</strong>(.*?)&mdash;\s*<em>(.*?)</em>", block):
        pages = re.search(r"\bpp?\.\s*([\dA-Za-z]+(?:\s*[-\u2013]\s*[\dA-Za-z]+)?)", text(m.group(2)))
        out.append({"title": text(m.group(1)).rstrip(" ,."), "authors": text(m.group(3)).strip(" ,."),
                    "pages": re.sub(r"\s*[-\u2013]\s*", "-", pages.group(1)) if pages else None})
    return out


def parse_lite_geology(page):
    """Lite Geology back issues: "<h3>1992</h3>" years, then per issue "<h3>Issue: 40 &mdash;
    <em>Dikes</em></h3>" (the theme, from 2016), its PDF and its articles. -> {number: issue}."""
    content = page_content(page)
    out, year = {}, None
    marks = list(re.finditer(r"<h3>\s*((?:19|20)\d\d)\s*</h3>|<h3>\s*Issue:\s*(\d+)\s*(?:&mdash;\s*<em[^>]*>(.*?)</em>)?\s*</h3>", content))
    for i, m in enumerate(marks):
        if m.group(1):
            year = m.group(1)
            continue
        block = content[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(content)]
        pdf = re.search(r'href="([^"]+\.pdf)"[^>]*>\s*Free Download', block)
        if not pdf:
            continue
        size = re.search(r"Free Download</a>\s*<span[^>]*>\s*([\d.]+)\s*([KMG]?B)", block)
        out[m.group(2)] = {"number": m.group(2), "year": year, "theme": text(m.group(3) or "") or None,
                           "pdf": urllib.parse.urljoin(GEOINFO, html.unescape(pdf.group(1))),
                           "size": parse_size(*size.groups()) if size else 0, "articles": _articles(block)}
    return out


def parse_earth_matters(page):
    """Earth Matters back issues: per issue a PDF link labelled "Vol. 1, No. 1, Winter 2001"
    and its feature article ("<strong>Title</strong><br> &mdash; <em>Author</em>"). Number
    "v1n1". -> {number: issue}."""
    content = page_content(page)
    out = {}
    links = list(re.finditer(r'(?s)<a href="([^"]+\.pdf)"[^>]*>\s*Vol\.\s*(\d+),\s*No\.\s*(\d+),\s*([^<]*?)\s*</a>'
                             r'\s*(?:<span[^>]*>\s*([\d.]+)\s*([KMG]?B)\s*</span>)?', content))
    for i, m in enumerate(links):
        block = content[m.end():links[i + 1].start() if i + 1 < len(links) else m.end() + 3000]
        number = f"v{m.group(2)}n{m.group(3)}"
        year = re.search(r"((?:19|20)\d\d)", m.group(4))
        out[number] = {"number": number, "volume": m.group(2), "issue": m.group(3), "issued": text(m.group(4)),
                       "year": year.group(1) if year else None,
                       "pdf": urllib.parse.urljoin(GEOINFO, html.unescape(m.group(1))),
                       "size": parse_size(m.group(5), m.group(6)) if m.group(5) else 0,
                       "articles": _articles(block)[:1]}
    return out


def magazine_issues(series_key):
    if series_key not in _MAGAZINES:
        page = fetch_page(MAGAZINE_LISTS[series_key].format(year=datetime.now().year))
        _MAGAZINES[series_key] = (parse_lite_geology if series_key == "lg" else parse_earth_matters)(page)
        if not _MAGAZINES[series_key]:
            raise RuntimeError(f"no issues found in the {SERIES[series_key]['name']} back-issue list")
    return _MAGAZINES[series_key]


def fetch_magazine_issue(series_key, number):
    a = magazine_issues(series_key)[number]
    articles = a["articles"]
    if series_key == "lg":
        title = f"Lite Geology {number}" + (f": {a['theme']}" if a.get("theme") else "")
        authors = list(dict.fromkeys(x["authors"] for x in articles if x["authors"]))
        contents = [{"label": None, "title": x["title"] + (f" (p. {x['pages']})" if x.get("pages") else ""),
                     "authors": x["authors"]} for x in articles]
        journal = {"title": "Lite Geology", "issue": number}
    else:
        feature = articles[0] if articles else {"title": f"New Mexico Earth Matters, {a['issued']}", "authors": ""}
        title, authors, contents = feature["title"], [feature["authors"]] if feature["authors"] else [], []
        journal = {"title": "New Mexico Earth Matters", "volume": a["volume"], "issue": a["issue"]}
    pub = {
        "series": series_key, "number": number, "url": a["pdf"],
        "title": title, "authors": "; ".join(authors), "year": a.get("year"), "abstract": None,
        "doi": None, "supplements": [], "files": [{"url": a["pdf"], "size": a["size"]}],
        "physical": None, "revised": None, "scale": None, "footprint": None, "cover": None,
        "order_url": None, "isbns": [], "editions": [], "relations": [], "edited": False,
        "contents": contents, "copublishers": [], "co_series": [], "notes": {},
        "journal": journal, "issue": a,
    }
    # One creator per person across the issue's articles ("V. Lueth" and "Virgil W. Lueth"):
    # same family name and first initial, keeping the fullest given name.
    people = {}
    for name in authors:
        for c in parse_authors(name):
            p = c["person_or_org"]
            if p["type"] == "organizational" and re.search(r"(?i)\bBureau\b", p["name"]):
                # "(and other) staff of the New Mexico Bureau of Mines and MIneral Resources"
                c = {"person_or_org": {"type": "organizational", "name": (
                    "New Mexico Bureau of Mines and Mineral Resources" if re.search(r"(?i)\bMines\b", p["name"])
                    else PUBLISHER)}}
                p = c["person_or_org"]
            key = (fold(p.get("family_name") or p.get("name") or "").casefold(), fold(p.get("given_name") or "")[:1].casefold())
            if key not in people or len(p.get("given_name") or "") > len(people[key]["person_or_org"].get("given_name") or ""):
                people[key] = c
    pub["creators"] = list(people.values())
    blob = " ".join([title] + [x["title"] for x in articles])
    pub["counties"] = counties_in_text(blob)
    pub["quadrangles"] = []
    return pub


# --------------------------------------------------------------------------- geography


def fold(s):
    """Strip accents: 'Doña Ana' -> 'Dona Ana'."""
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


_COUNTY_BY_KEY = {fold(c).upper(): c for c in NM_COUNTIES}


def counties_in_text(blob):
    """Counties named as '<Name> County' or in lists like 'Bernalillo and Sandoval counties'."""
    hay = fold(blob)
    found = []
    for c in NM_COUNTIES:
        if re.search(rf"\b{re.escape(fold(c))}\b[^.;:()]{{0,40}}?\b[Cc]ount(?:y|ies)\b", hay):
            found.append(c)
    return found


def quadrangles_in_title(title):
    # "Caballo and Apache Gap quadrangles" / "the X, Y and Z 7.5-minute quadrangles"
    plural = re.search(r"((?:[A-Z][\w'.-]*\s+)*[A-Z][\w'.-]*(?:\s*,\s*(?:[A-Z][\w'.-]*\s+)*[A-Z][\w'.-]*)*)"
                       r",?\s+and\s+((?:[A-Z][\w'.-]*\s+)*[A-Z][\w'.-]*)\s+(?:7\.5-?\s*[Mm]inute\s+)?[Qq]uadrangles",
                       title)
    if plural:
        firsts = [n.strip() for n in plural.group(1).split(",") if n.strip()]
        return list(dict.fromkeys(firsts + [plural.group(2).strip()]))
    names = re.findall(
        r"((?:[A-Z][\w'.-]*\s+)*[A-Z][\w'.-]*)\s+(?:7\.5|15|30)?-?\s*(?:[Mm]inute\s+)?[Qq]uadrangle", title)
    # "Hillsboro Peak Thirty-minute Quadrangle", "Playas Fifteen-minute Quadrangle"
    names = [re.sub(r"(?i)\s+(?:thirty|fifteen)-?$|\s+(?:thirty|fifteen)[- ]minute$", "", n.strip()) for n in names]
    return list(dict.fromkeys(n for n in names if n))


def arcgis_query(layer, **params):
    # POST: a footprint polygon sent as the query geometry overflows a GET URL (HTTP 404).
    params.setdefault("f", "json")
    for attempt in range(3):  # the portal drops connections now and then
        req = urllib.request.Request(f"{layer}/query", data=urllib.parse.urlencode(params).encode(),
                                     headers={"User-Agent": USER_AGENT,
                                              "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (urllib.error.URLError, OSError, http_client.HTTPException):
            if attempt == 2:
                raise
        time.sleep(3 * 2 ** attempt)
    if "error" in data:
        raise RuntimeError(data["error"])
    return data.get("features", [])


def map_footprint(publication_type, number):
    """Map footprint (WGS84 rings), quadrangle(s) and scale from the map portal.
    A GM map can cover several quadrangles: one feature each."""
    feats = arcgis_query(
        MAPS_LAYER,
        where=f"publication_type='{publication_type}' AND seriesno='{int(number)}'",
        outFields="quad,scale,seriesno",
        outSR=4326,
        geometryPrecision=5,
        returnGeometry="true",
    )
    if not feats or not feats[0].get("geometry", {}).get("rings"):
        return None
    attrs = feats[0]["attributes"]
    rings = [r for f in feats for r in f["geometry"]["rings"]]
    scale = attrs.get("scale")
    quads = list(dict.fromkeys(f["attributes"].get("quad") for f in feats if f["attributes"].get("quad")))
    return {"rings": rings, "quad": ", ".join(quads) or None, "quads": quads,
            "scale": int(scale) if scale and str(scale).isdigit() else None}


# Map extents read from the map sheets themselves (keyed (series, number); (west, south,
# east, north), degrees): maps no other source places, and corrections to the portal. They
# take precedence over every source but the 1:24,000 layer. Each was checked on the sheet's
# corner labels; the quarter-state maps' interior edges were scaled from their labelled
# parallels (the southern sheets reach 34 deg 07 min N, overlapping the northern ones).
SHEET_EXTENTS = {
    # The portal's other-scales layer has two rows for GM 13; one is the Virden cell (GM 15).
    ("gm", "13"): ((-108.5, 33.0, -108.0, 33.5), "corner labels 108°30'-108°W, 33°-33°30'N"),
    ("gm", "3"): ((-108.5, 34.0, -108.0, 34.5), "corner labels 108°30'-108°W, 34°-34°30'N"),
    ("gm", "6"): ((-109.0, 34.0, -108.5, 34.5), "corner labels 109°-108°30'W, 34°-34°30'N"),
    ("gm", "15"): ((-109.0, 32.5, -108.5, 33.0), "corner labels 109°-108°30'W, 32°30'-33°N"),
    ("gm", "17"): ((-108.8333, 31.3333, -108.5333, 31.75), "corner labels 108°50'-108°32'W, 31°20'-31°45'N"),
    ("gm", "18"): ((-106.5, 35.0, -106.125, 35.375), "corner labels 106°30'-106°07'30\"W, 35°-35°22'30\"N"),
    ("gm", "40"): ((-106.0, 34.0, -103.0, 37.0), "northeast New Mexico: 106°W to the state line, 34°-37°N"),
    ("gm", "41"): ((-106.0, 32.0, -103.0, 34.12), "southeast New Mexico: 106°W to the state line, 32°-34°07'N"),
    ("gm", "42"): ((-109.05, 31.33, -106.0, 34.12), "southwest New Mexico: 109°-106°W, the border to 34°07'N"),
    ("gm", "43"): ((-109.05, 34.0, -106.0, 37.0), "northwest New Mexico: 109°-106°W, 34°-37°N"),
    # The extent of the map's geology in the portal's Valles Caldera 1:50,000 layer.
    ("gm", "79"): ((-106.6833, 35.783, -106.375, 36.0333), "map portal Valles Caldera 1:50,000 layer"),
}


def _bbox_rings(w, s, e, n):
    """A box as an ArcGIS ring (outer rings clockwise)."""
    return [[[w, s], [w, n], [e, n], [e, s], [w, s]]]


def _dms(text_):
    """"33°30'" / "107°05'00\"" / "108°" -> decimal degrees."""
    m = re.match(r"\s*(\d{2,3})\s*°\s*(?:(\d{1,2})\s*['′])?\s*(?:(\d{1,2}(?:\.\d+)?)\s*[\"″])?", text_)
    if not m:
        return None
    return int(m.group(1)) + int(m.group(2) or 0) / 60 + float(m.group(3) or 0) / 3600


def byline_extent(physical):
    """"lat 33°30' to 34°, long 108° to 108°30'" (GM 23), "lat approx. 35°30'00\" to 35°55'00\",
    long approx. 107°05'00\" to 107°30'00\"" (GM 49) -> (w, s, e, n), west longitudes."""
    m = re.search(r"lat\.?\s*(?:approx\.?)?\s*([\d°'′\"″ .]+?)\s+to\s+([\d°'′\"″ .]+?)\s*,\s*"
                  r"long\.?\s*(?:approx\.?)?\s*([\d°'′\"″ .]+?)\s+to\s+([\d°'′\"″ .]+?)(?:,|$)", physical or "")
    if not m:
        return None
    lats, lons = [_dms(m.group(1)), _dms(m.group(2))], [_dms(m.group(3)), _dms(m.group(4))]
    if None in lats + lons or not (31 <= min(lats) and max(lats) <= 37.1 and 103 <= min(lons) and max(lons) <= 109.1):
        return None
    return -max(lons), min(lats), -min(lons), max(lats)


def other_scale_footprint(publication_type, number):
    """Footprint from the portal's other-scales and 1:24,000-publications layers."""
    rings, title = [], None
    for layer in OTHER_MAPS_LAYERS:
        feats = arcgis_query(layer, where=f"Publication_type='{publication_type}' AND SeriesNo='{int(number)}'",
                             outFields="Map_Title,Scale", outSR=4326, geometryPrecision=5, returnGeometry="true")
        rings += [r for f in feats for r in (f.get("geometry") or {}).get("rings") or []]
        title = title or next((f["attributes"].get("Map_Title") for f in feats), None)
        if rings:
            break
    return rings or None


def historic_quad_footprint(title):
    """A 15- or 30-minute quadrangle ("Hillsboro Peak Thirty-minute Quadrangle"): the cell of
    that size holding the 7.5-minute quadrangle of the same name (USGS cells nest). Checked
    against the portal's footprints of GM 10, 11 and 12 and GM 23's stated extent."""
    m = re.search(r"((?:[A-Z][\w'.ñ-]*\s+)*[A-Z][\w'.ñ-]*)\s+((?i:thirty|fifteen))[- ](?i:minute)\s+(?i:quadrangle)",
                  title or "")
    if not m or re.search(r"(?i)\b(?:east|west|north|south)\s+half\b", title):
        return None
    name, minutes = fold(m.group(1)).strip(), 30 if m.group(2).lower() == "thirty" else 15
    feats = arcgis_query(QUADS_75_LAYER, where=f"UPPER(NAME)='{name.upper().replace(chr(39), chr(39) * 2)}'",
                         outFields="NAME,LAT,LONG", returnGeometry="false")
    if len(feats) != 1:
        return None
    lat, lon = float(feats[0]["attributes"]["LAT"]), float(feats[0]["attributes"]["LONG"])  # SE corner
    step = minutes / 60
    s = math.floor((lat + 0.0625) / step) * step
    w = math.floor((lon - 0.0625) / step) * step
    return _bbox_rings(round(w, 4), round(s, 4), round(w + step, 4), round(s + step, 4))


# New Mexico's outline (WGS84, outer ring clockwise), for statewide maps: the 37th parallel,
# the 103rd meridian (103.06 W south of 36.5 N), 32 N, the Rio Grande stretch near El Paso
# approximated, the bootheel and the 109th meridian (109.05 W).
NM_OUTLINE = [[-109.05, 31.333], [-109.05, 37.0], [-103.002, 37.0], [-103.042, 36.5], [-103.064, 32.0],
              [-106.618, 32.0], [-106.528, 31.784], [-108.208, 31.784], [-108.208, 31.333], [-109.05, 31.333]]
_REGIONAL = re.compile(r"(?i)\b(?:north|south|east|west|central|northern|southern|eastern|western|"
                       r"northeast|northwest|southeast|southwest)\w*|\bbasins?\b|\bcount(?:y|ies)\b|"
                       r"\bquadrangles?\b|\bmountains?\b|\bvalley\b|\bplains?\b")


def statewide_footprint(pub):
    """The state outline for a map of all New Mexico ("New Mexico Energy Resources Map",
    1:1,000,000): a small-scale (or unstated-scale) map whose title names the state and no
    smaller area, and whose text names no county."""
    title = pub.get("title") or ""
    if pub.get("counties") or (pub.get("scale") and pub["scale"] < 500000):
        return None
    if not re.search(r"\bNew Mexico\b", title) or _REGIONAL.search(title):
        return None
    return {"rings": [NM_OUTLINE], "quad": None, "quads": [], "scale": None, "source": "statewide"}


def find_footprint(series_key, number, pub):
    """The map's footprint, from the best source available: the portal's 1:24,000 layer, its
    other-scales layers, the extent stated on the GeoInfo page, SHEET_EXTENTS, or the
    historic 15/30-minute quadrangle grid (SHEET_EXTENTS first after the 1:24,000 layer: it
    holds corrections). -> map_footprint()-style dict, or None."""
    s = SERIES[series_key]
    fp = map_footprint(s["footprint_type"], number)
    if fp:
        return fp
    rings, source = None, None
    if (series_key, str(number)) in SHEET_EXTENTS:
        box, note = SHEET_EXTENTS[(series_key, str(number))]
        rings, source = _bbox_rings(*box), f"map sheet ({note})"
    if not rings:
        try:
            rings = other_scale_footprint(s["footprint_type"], number)
            source = "map portal (other scales)" if rings else None
        except Exception as e:  # noqa: BLE001
            print(f"    ! map portal (other scales) lookup failed for {s['name']} {number}: {e}", file=sys.stderr)
    if not rings and byline_extent(pub.get("physical")):
        rings, source = _bbox_rings(*byline_extent(pub["physical"])), "extent stated on GeoInfo"
    if not rings:
        try:
            rings = historic_quad_footprint(pub.get("title"))
            source = "USGS quadrangle grid" if rings else None
        except Exception as e:  # noqa: BLE001
            print(f"    ! quadrangle lookup failed for {s['name']} {number}: {e}", file=sys.stderr)
    if not rings:
        return None
    print(f"    footprint: {source}", file=sys.stderr)
    return {"rings": rings, "quad": None, "quads": [], "scale": None, "source": source}


def counties_for_rings(rings):
    """Counties whose interiors intersect the footprint (not ones it merely touches)."""
    geom = json.dumps({"rings": rings, "spatialReference": {"wkid": 4326}})
    feats = arcgis_query(
        COUNTIES_LAYER, geometry=geom, geometryType="esriGeometryPolygon", inSR=4326,
        spatialRel="esriSpatialRelRelation", relationParam="T********",
        outFields="NAME", returnGeometry="false",
    )
    names = [_COUNTY_BY_KEY.get(fold(f["attributes"]["NAME"]).upper()) for f in feats]
    return sorted({n for n in names if n})  # a county can come back as several parts


_COUNTY_SHAPES = None


def county_shapes():
    """County outlines (WGS84, generalized to ~500 m), by county name. Fetched once."""
    global _COUNTY_SHAPES
    if _COUNTY_SHAPES is None:
        feats = arcgis_query(
            COUNTIES_LAYER, where="1=1", outFields="NAME", outSR=4326, geometryPrecision=4,
            maxAllowableOffset=0.005, returnGeometry="true",
        )
        shapes = {}
        for f in feats:
            name = _COUNTY_BY_KEY.get(fold(f["attributes"].get("NAME") or "").upper())
            rings = (f.get("geometry") or {}).get("rings")
            if name and rings:
                shapes.setdefault(name, []).extend(rings_to_polygons(rings))
        _COUNTY_SHAPES = shapes
    return _COUNTY_SHAPES


def county_region(counties):
    """Polygons outlining the named counties: a rough region of interest for publications
    without a mapped footprint. A county outline that generalization left self-intersecting
    (the search index would reject it) is replaced by its bounding box."""
    polygons = []
    for name in counties or []:
        for poly in county_shapes().get(name, []):
            polygons.append(poly if all(_is_simple(r) for r in poly) else [_bbox_ring(poly[0])])
    return polygons or None


def _bbox_ring(ring):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    w, e, s_, n = min(xs), max(xs), min(ys), max(ys)
    return [[w, s_], [e, s_], [e, n], [w, n], [w, s_]]


def _orient(a, b, c):
    v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return (v > 0) - (v < 0)


def _on_segment(a, b, c):
    return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= c[1] <= max(a[1], b[1])


def _segments_meet(p1, p2, p3, p4):
    o1, o2, o3, o4 = _orient(p1, p2, p3), _orient(p1, p2, p4), _orient(p3, p4, p1), _orient(p3, p4, p2)
    if o1 != o2 and o3 != o4:
        return True
    return ((o1 == 0 and _on_segment(p1, p2, p3)) or (o2 == 0 and _on_segment(p1, p2, p4))
            or (o3 == 0 and _on_segment(p3, p4, p1)) or (o4 == 0 and _on_segment(p3, p4, p2)))


def _is_simple(ring):
    """True if a closed ring has no repeated vertices and no crossing/touching edges."""
    pts = [tuple(p) for p in (ring[:-1] if list(ring[0]) == list(ring[-1]) else ring)]
    n = len(pts)
    if n < 3 or len(set(pts)) != n:
        return False
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # adjacent through the closing point
            if _segments_meet(a, b, pts[j], pts[(j + 1) % n]):
                return False
    return True


def _signed_area(ring):
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:])) / 2


def rings_to_polygons(rings):
    """ArcGIS rings (outer clockwise, holes counter-clockwise) -> GeoJSON-style polygons with
    outer rings counter-clockwise (right-hand rule)."""
    polygons = []
    for ring in rings:
        ring = [list(p) for p in ring]
        if _signed_area(ring) < 0:  # clockwise -> outer ring
            polygons.append([ring[::-1]])
        elif polygons:  # counter-clockwise -> hole of the preceding outer ring
            polygons[-1].append(ring[::-1])
        else:
            polygons.append([ring])
    return polygons


def to_wkt(polygons):
    def ring(r):
        return "(" + ", ".join(f"{x} {y}" for x, y in r) + ")"

    def poly(p):
        return "(" + ", ".join(ring(r) for r in p) + ")"

    if len(polygons) == 1:
        return "POLYGON" + poly(polygons[0])
    return "MULTIPOLYGON(" + ", ".join(poly(p) for p in polygons) + ")"


def to_geojson(polygons):
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


# --------------------------------------------------------------------------- mapping


def topics_for(pub):
    fixed = SERIES[pub["series"]].get("topics")
    if fixed is not None:  # long, wide-ranging abstracts: keywords in them mislead
        return list(fixed)
    hay = f" {pub['title']} {text(pub['abstract'] or '')} ".lower()
    return [t["slug"] for t in TOPICS
            if any(re.search(r"(?<![a-z])" + re.escape(k), hay) for k in t["keywords"])]


def subjects_for(series_name, counties, topic_titles):
    """Keywords: place, discipline, series, then the counties and topic collections, so a
    search for "Eddy County" or "geothermal" matches the record's subjects too."""
    words = ["New Mexico", "Geology", f"NMBGMR {series_name}"]
    words += [f"{c} County" for c in counties or []] + list(topic_titles or [])
    return [{"subject": w} for w in dict.fromkeys(words)]


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def generated_description(pub):
    """A factual one-paragraph description from catalog metadata, for records whose GeoInfo
    page has no abstract (most geologic maps)."""
    s = SERIES[pub["series"]]
    counties = pub.get("counties") or []
    where = (f"{_join(counties)} {'County' if len(counties) == 1 else 'counties'}, New Mexico"
             if counties else "New Mexico")
    if pub["series"] == "lg":
        a = pub.get("issue") or {}
        n = len(a.get("articles") or [])
        text_ = f"Issue {pub['number']} of Lite Geology, the Bureau's magazine for teachers and the public"
        text_ += f" ({pub['year']})" if pub.get("year") else ""
        text_ += f", on {a['theme'].lower() if a['theme'].isupper() else a['theme']}" if a.get("theme") else ""
        text_ += f": {n} articles" if n else ""
        text_ += f", covering {where}." if counties else "."
        return f"<p>{html.escape(text_)}</p>"
    if pub["series"] == "em":
        a = pub.get("issue") or {}
        text_ = f"New Mexico Earth Matters, Vol. {a.get('volume')}, No. {a.get('issue')}, {a.get('issued')}: "
        text_ += pub["title"] + (f", by {pub['authors']}" if pub.get("authors") else "")
        text_ += ". Earth Matters is the Bureau's newsletter on geologic issues facing New Mexico."
        return f"<p>{html.escape(text_)}</p>"
    if pub["series"] == "nmmsv":
        m = pub.get("meeting") or {}
        text_ = f"Program and abstracts of the {m.get('title', s['name'])}"
        text_ += f", {m['dates']}" if m.get("dates") else f", {pub['number']}"
        text_ += f", {m['place']}" if m.get("place") else ""
        n = pub.get("volume_abstracts")
        text_ += f". Its {n} abstracts are listed under Contents." if n else "."
        return f"<p>{html.escape(text_)}</p>"
    if pub["series"] == "nmms":
        m, j = pub.get("meeting") or {}, pub.get("journal") or {}
        text_ = f"Abstract from the {m.get('title', s['name'])}"
        text_ += f", {m['dates']}" if m.get("dates") else ""
        text_ += f", {m['place']}" if m.get("place") else ""
        text_ += f"; p. {j['pages']} of the Program and Abstracts." if j.get("pages") else "."
        return f"<p>{html.escape(text_)}</p>"
    if pub["series"] == "iw":
        j = pub.get("journal") or {}
        text_ = f"Paper in Isochron/West, no. {j.get('issue')}"
        text_ += f", p. {j['pages']}" if j.get("pages") else ""
        text_ += f" ({pub['year']})" if pub.get("year") else ""
        text_ += (", the bulletin of isotopic geochronology published by the New Mexico Bureau of Mines"
                  f" and Mineral Resources and the {IW_SPONSOR} from 1971 to 1996")
        text_ += f"; it covers {where}." if counties else "."
        return f"<p>{html.escape(text_)}</p>"
    if pub["series"] in JOURNAL_SERIES:
        j = pub.get("journal") or {}
        text_ = f"Article in {s['name']}, v. {j.get('volume')}, no. {j.get('issue')}"
        text_ += f", p. {j['pages']}" if j.get("pages") else ""
        text_ += f" ({pub['year']})" if pub.get("year") else ""
        text_ += f", covering {where}." if counties else "."
        return f"<p>{html.escape(text_)}</p>"
    if pub["series"] in MAP_SERIES:
        quads = pub.get("quadrangles") or []
        subject = (f"the {_join(quads)} 7.5-minute {'quadrangle' if len(quads) == 1 else 'quadrangles'}"
                   if quads else "an area")
        scale = f", at 1:{pub['scale']:,} scale" if pub.get("scale") else ""
        text_ = f"Geologic map of {subject}, {where}{scale}, published as {s['name']} {pub['number']}"
        text_ += f" ({pub['year']})" if pub.get("year") else ""
        text_ += f"; last revised {pub['revised']}." if pub.get("revised") else "."
    else:
        text_ = f"{s['name']} {pub['number']} of the New Mexico Bureau of Geology and Mineral Resources"
        text_ += f" ({pub['year']})" if pub.get("year") else ""
        text_ += f", {pub['physical']}" if pub.get("physical") else ""
        text_ += f", covering {where}." if counties else "."
    return f"<p>{html.escape(text_)}</p>"


def to_invenio(pub, with_files):
    s = SERIES[pub["series"]]
    creators = pub.get("creators") or parse_authors(pub["authors"]) or [
        {"person_or_org": {"type": "organizational", "name": PUBLISHER}}]
    meta = {
        "resource_type": {"id": s["resource_type"]},
        # Article titles stand alone; the journal citation is in journal:journal.
        "title": pub["title"] if (s.get("journal") or s.get("magazine")) else f"{pub['title']} ({s['name']} {pub['number']})",
        "publication_date": pub["year"] or UNKNOWN_YEAR,
        **({"version": pub["edition"]} if pub.get("edition") else {}),
        "creators": creators,
        "publisher": PUBLISHER,
        "identifiers": [{"identifier": pub["url"], "scheme": "url"}],
        # The GeoInfo URL is the identifier; repeating it as "is variant form of" showed the
        # same link twice on the record page.
        "related_identifiers": [
            {"identifier": u, "scheme": "url", "relation_type": {"id": "issupplementedby"},
             "resource_type": {"id": "dataset"}} for u in pub.get("supplement_urls") or []],
        "subjects": subjects_for(s["name"], pub.get("counties"),
                                 [t["title"] for t in TOPICS if t["slug"] in topics_for(pub)]),
        "rights": [BUREAU_RIGHTS],
    }
    meta["identifiers"] += [{"identifier": i, "scheme": "isbn"} for i in pub.get("isbns") or []]
    meta["related_identifiers"] += [
        {"identifier": u, "scheme": "url", "relation_type": {"id": rel},
         "resource_type": {"id": SERIES[k]["resource_type"]} if (k := _series_of_url(u)) else None}
        for rel, u in pub.get("relations") or []]
    meta["related_identifiers"] = [{k: v for k, v in r.items() if v} for r in meta["related_identifiers"]]
    if pub.get("edited") or re.search(r"[\[(]\s*eds?\.?\s*[\])]|\beditors?\b", pub.get("authors") or "", re.I):
        for c in creators:
            if c["person_or_org"].get("type") == "personal":
                c["role"] = {"id": "editor"}
    contributors = contributors_for(pub, creators)
    if contributors:
        meta["contributors"] = contributors
    extra = additional_descriptions(pub)
    if extra:
        meta["additional_descriptions"] = extra
    if (pub.get("notes") or {}).get("statemap"):
        meta["funding"] = [STATEMAP_FUNDING]
    # The NMBGMR DOI (10.58799/...) becomes the record's DOI, registered externally (by the
    # Bureau with DataCite), so Invenio shows it, cites it and exports it; nothing is minted.
    meta["description"] = pub["abstract"] or generated_description(pub)

    cf = {
        "nmbgmr:series": s["cf_series"],
        "nmbgmr:number": pub["number"],
        "nmbgmr:physical_description": pub.get("physical"),
        "nmbgmr:revision_date": pub.get("revised"),
        "nmbgmr:counties": pub.get("counties") or None,
        "nmbgmr:quadrangles": pub.get("quadrangles") or None,
        "nmbgmr:scale": pub.get("scale"),
        "nmbgmr:print_order_url": pub.get("order_url"),
        "nmbgmr:print_editions": pub.get("editions") or None,
        "journal:journal": pub.get("journal"),
        "meeting:meeting": pub.get("meeting"),
    }
    fp = pub.get("footprint")
    if fp:
        polygons = rings_to_polygons(fp["rings"])
        cf["nmbgmr:region_of_interest"] = to_wkt(polygons)
        place = f"{fp['quad']} quadrangle, New Mexico" if fp.get("quad") else "New Mexico"
        # metadata.locations only accepts Polygon (not MultiPolygon): one feature per part.
        meta["locations"] = {"features": [
            {"geometry": {"type": "Polygon", "coordinates": p}, "place": place} for p in polygons]}
        cf["nmbgmr:region_precision"] = "footprint"
    elif pub.get("counties"):
        # No mapped footprint: outline the counties it covers (approximate, flagged as such;
        # not added to metadata.locations, which readers would take as precise).
        try:
            polygons = county_region(pub["counties"])
        except Exception as e:  # noqa: BLE001
            print(f"    ! county outline lookup failed: {e}", file=sys.stderr)
            polygons = None
        if polygons:
            cf["nmbgmr:region_of_interest"] = to_wkt(polygons)
            cf["nmbgmr:region_precision"] = "county"

    # GeoInfo publications predate April 2027: published as historical, unchecked
    # (image/site/nmbgmr_site/accessibility.py); required before a record with files publishes.
    cf["nmbgmr:accessibility"] = "historical"
    pids = {"doi": {"identifier": pub["doi"], "provider": "external"}} if pub.get("doi") else {}
    return {
        "pids": pids,
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": with_files},
        "metadata": meta,
        "custom_fields": {k: v for k, v in cf.items() if v not in (None, "", [])},
    }


def is_citation_only(hit):
    """A citation-only record made by scripts/seed_bibliography.py."""
    return bool(((hit.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("key"))


def _series_of_url(url):
    for key in SERIES:
        if "details" in SERIES[key] and re.fullmatch(re.escape(SERIES[key]["details"]).replace(r"\{number\}", r"[\w-]+(?:/[A-Za-z])?"), url):
            return key
    return None


def _person_key(person):
    p = person["person_or_org"]
    return (fold(p.get("family_name") or p.get("name") or "").lower(),
            fold((p.get("given_name") or "")[:1]).lower())


def contributors_for(pub, creators):
    """Authors of volumes / parts who aren't already creators, and co-publishers. Invenio's
    roles have no "chapter author" or "co-publisher", so both carry the role "other"; the
    table of contents (additional_descriptions) says who wrote what."""
    seen = {_person_key(c) for c in creators}
    out = []
    for part in pub.get("contents") or []:
        for person in parse_authors(part["authors"]):
            key = _person_key(person)
            if key not in seen:
                seen.add(key)
                out.append({**person, "role": {"id": "other"}})
    for name in pub.get("copublishers") or []:
        out.append({"person_or_org": {"type": "organizational", "name": name}, "role": {"id": "other"}})
    # Isochron/West: the issue's editors.
    for person in parse_authors(pub.get("editors") or ""):
        key = _person_key(person)
        if key not in seen:
            seen.add(key)
            out.append({**person, "role": {"id": "editor"}})
    # Argon reports "prepared ... for" outside researchers: those researchers.
    for person in parse_authors(pub.get("requesters") or ""):
        key = _person_key(person)
        if key not in seen:
            seen.add(key)
            out.append({**person, "role": {"id": "researcher"}})
    return out


def additional_descriptions(pub):
    """Contents, series information (other series numbers, co-publishers), file captions and
    technical notes (GIS formats, GeMS), and the open-file review caveat."""
    out = []
    h = html.escape
    if pub.get("contents"):
        items = "".join(
            f"<li>{h(p['label'] + '. ') if p.get('label') else ''}<strong>{h(p['title'])}</strong>"
            f"{' &mdash; ' + h(p['authors']) if p.get('authors') else ''}</li>" for p in pub["contents"])
        out.append({"type": {"id": "table-of-contents"}, "description": f"<ul>{items}</ul>"})
    series_bits = []
    if pub.get("co_series"):
        series_bits.append(f"Also published as {_join(pub['co_series'])}.")
    if pub.get("copublishers"):
        series_bits.append(f"Published jointly by the {PUBLISHER} and the {_join(pub['copublishers'])}.")
    if series_bits:
        out.append({"type": {"id": "series-information"}, "description": "<p>" + h(" ".join(series_bits)) + "</p>"})
    notes = pub.get("notes") or {}
    tech = []
    captioned = [f for f in pub.get("files") or [] if f.get("description")]
    if captioned:
        tech.append("<p>Files:</p><ul>" + "".join(
            f"<li><code>{h(urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(f['url']).path)))}</code>"
            f" &mdash; {h(f['description'])}</li>" for f in captioned) + "</ul>")
    if notes.get("gis"):
        gis = f"<p>GIS data: {h(_join(notes['gis']))}."
        if notes.get("gems"):
            gis += (" The geodatabase follows the USGS GeMS data model, with NMBGMR's variations "
                    "(see the GeoInfo page).")
        tech.append(gis + "</p>")
    if tech:
        out.append({"type": {"id": "technical-info"}, "description": "".join(tech)})
    if notes.get("review"):
        out.append({"type": {"id": "other"}, "description": f"<p>{h(notes['review'])}</p>"})
    return out


def pick_files(pub, max_mb, max_files):
    def stem(f):
        return os.path.splitext(f["url"].rsplit("/", 1)[-1])[0].lower()

    files = pub["files"]
    pdf_stems = {stem(f) for f in files if f["url"].lower().endswith(".pdf")}
    if len(files) > 1:  # skip zip bundles that duplicate the individual files
        files = [f for f in files if not (f["url"].lower().endswith(".zip")
                                          and (stem(f).endswith("_complete") or stem(f) in pdf_stems))] or files
    files = [f for f in files if not f["size"] or f["size"] <= max_mb * 1024 * 1024]
    files.sort(key=lambda f: not f["url"].lower().endswith(".pdf"))
    # GeoInfo's file tables sometimes list the same file twice; keys must be unique per record
    seen, unique = set(), []
    for f in files:
        key = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(f["url"]).path)).lower()
        if key not in seen:
            seen.add(key); unique.append(f)
    files = unique
    return files[:max_files]


# --------------------------------------------------------------------------- data services

def _service_record(title, url, description, subjects, related, rights=None, formats=None):
    meta = {
        "resource_type": {"id": "dataset"},
        "title": title,
        "publication_date": "2026",
        "creators": [{"person_or_org": {"type": "organizational", "name": PUBLISHER}}],
        "publisher": PUBLISHER,
        "description": description,
        "identifiers": [{"identifier": url, "scheme": "url"}],
        "related_identifiers": related,
        "subjects": [{"subject": x} for x in ["New Mexico", "Web service", "OGC API - Features", *subjects]],
        "formats": formats or ["application/geo+json", "text/csv", "text/html"],
    }
    if rights:
        meta["rights"] = rights
    return {"access": {"record": "public", "files": "public"}, "files": {"enabled": False}, "metadata": meta,
            "custom_fields": {}}


def _rel(url, relation, rtype=None):
    r = {"identifier": url, "scheme": "url", "relation_type": {"id": relation}}
    if rtype:
        r["resource_type"] = {"id": rtype}
    return r


OCOTILLO_COLLECTIONS = [
    ("water_well_summary", "Water Well Summary"),
    ("actively_monitored_wells", "Actively Monitored Wells"),
    ("water_elevation_wells", "Water Elevation (Water Wells)"),
    ("depth_to_water_trend_wells", "Depth to Water Trend (Water Wells)"),
    ("well_water_column", "Water Column (Water Wells)"),
    ("latest_tds_wells", "Latest Total Dissolved Solids (Water Wells)"),
    ("major_chemistry_results", "Major Chemistry (Water Wells)"),
    ("minor_chemistry_wells", "Minor Chemistry (Water Wells)"),
    ("project_areas", "AMP Project Areas"),
    ("aem_project_areas", "AEM Project Areas"),
    ("geothermal_wells_bht", "Bottom-Hole Temperature (Geothermal Wells)"),
    ("geothermal_wells_temperature_profile", "Temperature-Depth Profile (Geothermal Wells)"),
    ("bht_measurements", "Bottom-Hole Temperature Measurements"),
    ("temp_depth_measurements", "Temperature-Depth Measurements"),
    ("heat_flow", "Heat Flow"),
    ("dst", "Drill Stem Tests"),
]
WEAVER_AGENCIES = [
    "NM Bureau of Geology and Mineral Resources (NMBGMR)", "U.S. Geological Survey (USGS)",
    "Water Quality Portal", "NM Environment Department, Drinking Water Bureau",
    "NM Office of the State Engineer", "NM Interstate Stream Commission", "U.S. Bureau of Reclamation",
    "City of Albuquerque", "Bernalillo County", "City of Roswell", "Elephant Butte Irrigation District",
    "Pecos Valley Artesian Conservancy District",
]


def data_service_records():
    """Records describing the Bureau's live data services (no files: the data is the API)."""
    oc = "https://ocotillo-api.newmexicowaterdata.org/ogcapi"
    ocotillo = _service_record(
        "Ocotillo OGC API: NMBGMR groundwater, geochemistry, monitoring and geothermal data",
        oc,
        "<p>OGC API&nbsp;-&nbsp;Features service publishing New Mexico Bureau of Geology and Mineral "
        "Resources groundwater, geochemistry, monitoring-location and geothermal data from the Bureau's "
        "Ocotillo database, including Aquifer Mapping Program (AMP) water levels and water chemistry. "
        "Released (public) records only; provided without warranty, see the service's terms of service "
        "for data limitations.</p>"
        "<p><strong>Collections</strong>:</p><ul>"
        + "".join(f"<li>{html.escape(t)} (<code>{c}</code>)</li>" for c, t in OCOTILLO_COLLECTIONS)
        + "</ul><p><strong>Use it</strong>: query <code>" + oc + "/collections/&lt;collection&gt;/items</code> "
        "(GeoJSON; <code>f=csv</code> for CSV) with <code>bbox</code>, <code>datetime</code> or CQL2 "
        "<code>filter</code>, or add the landing page to ArcGIS Pro or QGIS as an OGC API connection. "
        "Interactive documentation: <a href=\"" + oc + "/openapi?ui=swagger\">OpenAPI</a>.</p>"
        "<p>Contact: <a href=\"mailto:ocotillo-nmbg@nmt.edu\">ocotillo-nmbg@nmt.edu</a>.</p>",
        ["Groundwater", "Water levels", "Water quality", "Geochemistry", "Geothermal", "Aquifer Mapping Program"],
        [
            _rel(oc + "/openapi?ui=swagger", "isdocumentedby"),
            _rel("https://ocotillo-api.newmexicowaterdata.org/docs", "isdocumentedby"),
            _rel("https://github.com/DataIntegrationGroup/OcotilloAPI", "issupplementedby", "software"),
        ],
        rights=[{"id": "cc-by-4.0"}],
    )
    wv = "https://weaver-api.newmexicowaterdata.org"
    weaver = _service_record(
        "Weaver API: integrated New Mexico water levels and water quality (Data Integration Engine)",
        wv,
        "<p>Public OGC API&nbsp;-&nbsp;Features service of New Mexico water data integrated across agencies: "
        "monitoring sites, groundwater levels and water-quality results. It is the service behind the "
        "<a href=\"https://weaver.newmexicowaterdata.org\">Weaver</a> map of the New Mexico Water Data "
        "Initiative; no key is needed.</p>"
        "<p><strong>How the data is integrated</strong>: on a monthly schedule the Data Integration Engine "
        "gathers sites, water levels and water-quality results from each agency, harmonizes names and units "
        "into a common shape (keeping each agency's originals), and publishes the results to the Weaver API. "
        "A site's <em>source</em> is the agency that collected it and its ID is that agency's own; the "
        "agency's record is authoritative.</p>"
        "<p><strong>Agencies</strong>: " + ", ".join(html.escape(a) for a in WEAVER_AGENCIES) + ".</p>"
        "<p><strong>Collections</strong> include <code>nm_waterlevels_summary</code> (NM Unified Water Levels "
        "Summary), <code>nm_waterlevels_timeseries</code>, <code>nm_tds_summary</code> and "
        "<code>nm_arsenic_summary</code>; see the <a href=\"" + wv + "/collections\">collections list</a>. "
        "Query <code>/collections/&lt;collection&gt;/items</code> with <code>f=json</code> or <code>f=csv</code> "
        "and <code>bbox</code>, or add the landing page to ArcGIS Pro or QGIS as an OGC API connection.</p>"
        "<p>Contact: <a href=\"mailto:data-services-nmbg@nmt.edu\">data-services-nmbg@nmt.edu</a>.</p>",
        ["Groundwater", "Water levels", "Water quality", "Arsenic", "Total dissolved solids",
         "Data integration", "New Mexico Water Data Initiative"],
        [
            _rel(wv + "/collections", "isdocumentedby"),
            _rel("https://weaver.newmexicowaterdata.org", "isreferencedby"),
            _rel("https://github.com/DataIntegrationGroup/DataIntegrationEngine", "issupplementedby", "software"),
            _rel("https://github.com/DataIntegrationGroup/NewWeaver", "isreferencedby", "software"),
        ],
    )
    return [ocotillo, weaver]


def import_data_services(inv):
    """Create or refresh the data-service records and file them, and the supplemental
    datasets, into the Data & Web Services community."""
    for rec in data_service_records():
        url = rec["metadata"]["identifiers"][0]["identifier"]
        existing = inv.find_imported(url)
        try:
            if existing:
                rid = inv.update_metadata(existing, rec)
                print(f"~ {rec['metadata']['title'][:70]} -> {inv.base}/records/{rid}")
            else:
                rid, _ = inv.create(rec, [])
                print(f"+ {rec['metadata']['title'][:70]} -> {inv.base}/records/{rid}")
            inv.add_to_communities(rid, [DATA_COMMUNITY["slug"]])
        except RuntimeError as e:
            print(f"! {rec['metadata']['title'][:70]}: {e}")
    for h in inv.search_all('metadata.resource_type.id:dataset AND metadata.identifiers.identifier:"geoinfo.nmt.edu/repository"'):
        added = inv.add_to_communities(h["id"], [DATA_COMMUNITY["slug"]])
        print(f"{'+' if added else '='} dataset {h['metadata']['title'][:70]}")


# --------------------------------------------------------------------------- supplemental data

REPOSITORY = GEOINFO + "/repository/index.cfml?rid={rid}"
MAX_DATASET_FILES = 25


def fetch_dataset(rid):
    """A GeoInfo Data Repository entry: year, description (HTML) and data files."""
    url = REPOSITORY.format(rid=rid)
    page = fetch_page(url)
    i = page.find("Pub-Info")
    seg = page[i:] if i >= 0 else page
    year_m = re.search(r"</strong>\s*,\s*((?:1[89]|20)\d\d)\s*,", seg)
    desc_m = re.search(r'(?s)Data Description:\s*</h3>\s*<div class="smallertext">(.*?)</div>\s*</div>', seg)
    files, seen = [], set()
    for href, size, unit in re.findall(
            r'(?s)<a href="(/repository/data/[^"]+)">[^<]*</a>\s*</td>\s*<td[^>]*>\s*([\d.,]+)\s*<span[^>]*>\s*([KMG]?B)', seg):
        key = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        if key.lower() in seen:
            continue
        seen.add(key.lower())
        files.append({"url": GEOINFO + href, "key": key, "size": parse_size(size.replace(",", ""), unit)})
    # The publication the data supplements: "Pub-Info" link and the citation
    # ("<strong>Authors</strong>, 2017, Title, Container, v. 24, pp. 1-65. https://doi.org/...").
    pubinfo_m = re.search(r'href="([^"]+)"[^>]*>\s*&nbsp;Pub-Info', page)
    cite_m = re.search(r'(?s)<div style="padding-left:1em; text-indent:-1em;">(.*?)<br>', page)
    authors = citation = ""
    if cite_m:
        a_m = re.search(r"(?s)<strong>(.*?)</strong>", cite_m.group(1))
        authors = text(a_m.group(1)) if a_m else ""
        citation = text(re.sub(r"(?s)<strong>.*?</strong>", "", cite_m.group(1), count=1)).strip(" ,")
    doi_m = re.search(r"\b(10\.\d{4,9}/[^\s<>\"]+[^\s<>\".,;])", citation)
    return {
        "rid": rid,
        "url": url,
        "year": year_m.group(1) if year_m else None,
        "description": desc_m.group(1).strip() if desc_m else None,
        "files": files[:MAX_DATASET_FILES],
        "pubinfo": urllib.parse.urljoin(GEOINFO, html.unescape(pubinfo_m.group(1))) if pubinfo_m else None,
        "authors": authors,
        "citation": citation,  # without the authors: "2017, Mining Districts ..., v. 24, pp. 1-65. https://doi..."
        "pub_doi": doi_m.group(1) if doi_m else None,
    }


def dataset_record(ds, pub):
    """Invenio record for a supplemental dataset: the publication's authors and geography,
    linked to the publication (its DOI, else its GeoInfo page)."""
    s = SERIES[pub["series"]]
    label = f"{s['name']} {pub['number']}"
    creators = parse_authors(pub["authors"]) or [
        {"person_or_org": {"type": "organizational", "name": PUBLISHER}}]
    pub_rel = ({"identifier": pub["doi"], "scheme": "doi"} if pub.get("doi")
               else {"identifier": pub["url"], "scheme": "url"})
    meta = {
        "resource_type": {"id": "dataset"},
        "title": f"Supplemental data: {pub['title']} ({label})",
        "publication_date": ds["year"] or pub["year"] or UNKNOWN_YEAR,
        "creators": creators,
        "publisher": PUBLISHER,
        "description": (ds["description"] or "")
        + f"<p>Supplemental data for {html.escape(label)}, from the NMBGMR Data Repository (entry {ds['rid']}).</p>",
        "identifiers": [{"identifier": ds["url"], "scheme": "url"}],
        "related_identifiers": [
            {**pub_rel, "relation_type": {"id": "issupplementto"}, "resource_type": {"id": s["resource_type"]}},
            {"identifier": ds["url"], "scheme": "url", "relation_type": {"id": "isvariantformof"}},
        ],
        "subjects": [{"subject": "New Mexico"}, {"subject": "Geology"}, {"subject": "NMBGMR Data Repository"}],
        "rights": [BUREAU_RIGHTS],
    }
    # Same place as the publication, so the data shows up in map search too.
    pub_cf = to_invenio(pub, False)["custom_fields"]
    cf = {k: v for k, v in pub_cf.items()
          if k in ("nmbgmr:counties", "nmbgmr:quadrangles", "nmbgmr:region_of_interest", "nmbgmr:region_precision",
                   "nmbgmr:accessibility")}
    return {
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": bool(ds["files"])},
        "metadata": meta,
        "custom_fields": cf,
    }


def import_supplements(inv, pub, args):
    """Create (or find) the dataset records for a publication's supplemental data. Returns
    their record URLs, for the publication's "is supplemented by" links."""
    urls = []
    for rid in pub.get("supplements") or []:
        repo_url = REPOSITORY.format(rid=rid)
        try:
            existing = inv.find_imported(repo_url)
            if existing:
                urls.append(f"{inv.base}/records/{existing['id']}")
                continue
            ds = fetch_dataset(rid)
            files = [f for f in ds["files"] if not f["size"] or f["size"] <= args.max_file_mb * 1024 * 1024]
            ds["files"] = files
            rid_new, n = inv.create(dataset_record(ds, pub), files)
            print(f"    + dataset {rid} -> {inv.base}/records/{rid_new}  ({n} files)")
            inv.add_to_communities(rid_new, [UMBRELLA["slug"], DATA_COMMUNITY["slug"]] + topics_for(pub))
            urls.append(f"{inv.base}/records/{rid_new}")
        except Exception as e:  # noqa: BLE001 - the publication still imports
            print(f"    ! dataset {rid}: {e}")
    return urls


REPOSITORY_LIST = GEOINFO + "/repository/index.cfml?ListBy=Year"
# Bookstore codes (Pub-Info links "...?Code=GM00080F") and Bureau DOIs ("10.58799/RM-24") ->
# imported series.
_CODE_SERIES = {"OFR": "ofr", "OF-GM": "ofgm", "OFGM": "ofgm", "GM": "gm", "B": "bulletin",
                "C": "circular", "M": "memoir"}


def list_datasets():
    """Every entry in the Data Repository (one page lists them all), oldest first."""
    page = fetch_page(REPOSITORY_LIST)
    return sorted(set(re.findall(r"repository/index\.cfml\?rid=(\d{8})", page_content(page))))


def dataset_publication(ds):
    """(series key, number) of the imported series the dataset supplements, or None."""
    lg = re.search(r"/periodicals/litegeology/(\d+)/", ds.get("pubinfo") or "")
    if lg:
        return "lg", lg.group(1)
    em = re.search(r"/periodicals/earthmatters/(\d+)/n(\d+)/", ds.get("pubinfo") or "")
    if em:
        return "em", f"v{em.group(1)}n{em.group(2)}"
    m = re.search(r"/periodicals/nmg/(\d+)/n(\d+)/", ds.get("pubinfo") or "")
    pages = re.search(r"\bpp?\.\s*(\d+)", ds.get("citation") or "")
    if m and pages:
        return "nmg", f"v{m.group(1)}n{m.group(2)}.{pages.group(1)}"
    for raw in (urllib.parse.unquote((re.search(r"Code=([^&]+)", ds.get("pubinfo") or "") or [None, ""])[1]),
                (re.search(r"10\.58799/([A-Z-]+-\d+[A-Z]?)", ds.get("pub_doi") or "") or [None, ""])[1]):
        # Letters after the number are formats on bookstore codes (GM00080F folded, R rolled,
        # C00209CD, M00050_BoxSet); only Open-file Reports have lettered numbers (OFR-377T).
        cm = re.fullmatch(r"(OF-GM|OFGM|OFR|GM|B|C|M)-?0*(\d+)([A-Z]*)(?:_\w+)?", raw or "", re.I)
        if cm:
            key = _CODE_SERIES[cm.group(1).upper()]
            letter = cm.group(3).upper() if key == "ofr" and len(cm.group(3)) == 1 else ""
            return key, cm.group(2) + letter
    return None


def _citation_title(citation):
    """'2016, Class Room Activity: ..., in: Dikes, Welch, Susan, ed(s), Lite Geology, v. 40'
    -> 'Class Room Activity: ...'. Best effort: up to the container."""
    rest = re.sub(r"^\s*(?:1[89]|20)\d\d\s*,\s*", "", citation or "")
    m = re.search(r",\s*(?=in:|New Mexico (?:Earth Matters|Geology|Bureau)|Lite Geology|NMBGMR|"
                  r"Geologic Map|Resource Map|Open[- ]file|Bulletin|Circular|Memoir)", rest)
    return (rest[:m.start()] if m else rest.split(",")[0]).strip(" ,.") or None


def standalone_dataset_record(ds):
    """A dataset whose publication isn't in the repository (Lite Geology, Earth Matters, the
    Resource Maps): titled after the publication, its authors, linked to it by DOI or GeoInfo
    link, and placed by the counties the citation and description name."""
    title = _citation_title(ds["citation"])
    creators = parse_authors(ds["authors"]) or [{"person_or_org": {"type": "organizational", "name": PUBLISHER}}]
    cite = html.escape(f"{ds['authors']}, {ds['citation']}".strip(" ,"))
    related = []
    if ds.get("pub_doi"):
        related.append({"identifier": ds["pub_doi"], "scheme": "doi", "relation_type": {"id": "issupplementto"},
                        "resource_type": {"id": "publication"}})
    elif ds.get("pubinfo"):
        related.append({"identifier": ds["pubinfo"], "scheme": "url", "relation_type": {"id": "issupplementto"},
                        "resource_type": {"id": "publication"}})
    meta = {
        "resource_type": {"id": "dataset"},
        "title": f"Supplemental data: {title}" if title else f"NMBGMR Data Repository {ds['rid']}",
        "publication_date": ds["year"] or UNKNOWN_YEAR,
        "creators": creators,
        "publisher": PUBLISHER,
        "description": (ds["description"] or "")
        + f"<p>Supplemental data for {cite}, from the NMBGMR Data Repository (entry {ds['rid']}).</p>",
        "identifiers": [{"identifier": ds["url"], "scheme": "url"}],
        "related_identifiers": related,
        "subjects": [{"subject": "New Mexico"}, {"subject": "Geology"}, {"subject": "NMBGMR Data Repository"}],
        "rights": [BUREAU_RIGHTS],
    }
    counties = counties_in_text(f"{title or ''} {text(ds['description'] or '')}")
    cf = {}
    if counties:
        cf["nmbgmr:counties"] = counties
        try:
            polygons = county_region(counties)
        except Exception as e:  # noqa: BLE001
            print(f"    ! county outline lookup failed: {e}", file=sys.stderr)
            polygons = None
        if polygons:
            cf["nmbgmr:region_of_interest"] = to_wkt(polygons)
            cf["nmbgmr:region_precision"] = "county"
    cf["nmbgmr:accessibility"] = "historical"  # GeoInfo data predate April 2027 (see to_invenio)
    return {"access": {"record": "public", "files": "public"}, "files": {"enabled": bool(ds["files"])},
            "metadata": meta, "custom_fields": cf}


def link_supplement(inv, pub_rid, dataset_url, dry_run=False):
    """Add "is supplemented by <dataset>" to an imported publication, in place."""
    def mutate(draft):
        rel = draft["metadata"].setdefault("related_identifiers", [])
        if not any(r.get("identifier") == dataset_url for r in rel):
            rel.append({"identifier": dataset_url, "scheme": "url", "relation_type": {"id": "issupplementedby"},
                        "resource_type": {"id": "dataset"}})
    if dry_run:
        return True, ""
    return inv._edit_in_place(pub_rid, mutate)


def link_existing_dataset(inv, dataset_hit, args):
    """A dataset imported before its publication was (e.g. a Lite Geology issue imported
    later): link the publication to it, once both are in."""
    ds_url = f"{inv.base}/records/{dataset_hit['id']}"
    rel = next((r for r in dataset_hit["metadata"].get("related_identifiers") or []
                if (r.get("relation_type") or {}).get("id") == "issupplementto"), None)
    if not rel:
        return
    target = dataset_publication({"pubinfo": rel["identifier"] if rel.get("scheme") == "url" else "",
                                  "citation": "", "pub_doi": rel["identifier"] if rel.get("scheme") == "doi" else None})
    if not target or target[0] not in SERIES:
        return
    try:
        url = pub_url(*target)
        doi = (nmg_article(target[1])["doi"] if target[0] == "nmg"
               else nmms_abstracts()[target[1]]["doi"] if target[0] == "nmms" else None)
        pub_hit = inv.find_imported(url, doi=doi)
    except (KeyError, LookupFailed, RuntimeError):
        return
    if not pub_hit or any(r.get("identifier") == ds_url for r in pub_hit["metadata"].get("related_identifiers") or []):
        return
    label = f"{SERIES[target[0]]['name']} {target[1]}"
    if args.dry_run:
        print(f"    would link from {label} ({inv.base}/records/{pub_hit['id']})")
        return
    ok, msg = link_supplement(inv, pub_hit["id"], ds_url)
    print(f"    linked from {label}" if ok else f"    ! link from {label}: {msg}")


def import_datasets(inv, args):
    """Every Data Repository entry not yet in the repository. A dataset of a publication in an
    imported series is linked to it (the publication is imported first if it isn't yet, which
    may bring the dataset in as its supplement); others are imported on their own."""
    totals = collections.Counter()
    for rid in list_datasets():
        url = REPOSITORY.format(rid=rid)
        try:
            existing = inv.find_imported(url) if inv else None
            if existing:
                print(f"= dataset {rid}: already imported")
                totals["already imported"] += 1
                link_existing_dataset(inv, existing, args)
                continue
            ds = fetch_dataset(rid)
        except Exception as e:  # noqa: BLE001
            print(f"! dataset {rid}: {e}")
            totals["failed"] += 1
            continue
        target = dataset_publication(ds)
        pub_hit = pub = None
        if target and target[0] in SERIES:
            key, number = target
            try:
                pub = fetch_publication(key, number)
                if inv:
                    pub_hit = inv.find_imported(pub["url"], doi=pub["doi"] if key in JOURNAL_SERIES else None)
                    if not pub_hit and not args.dry_run:
                        print(f"  dataset {rid}: importing its publication {SERIES[key]['name']} {number} first")
                        import_one(inv, key, number, args)
                        if inv.find_imported(url):  # it came in as the publication's supplement
                            print(f"+ dataset {rid}: imported with its publication")
                            totals["created"] += 1
                            continue
                        pub_hit = inv.find_imported(pub["url"], doi=pub["doi"] if key in JOURNAL_SERIES else None)
            except KeyError:
                pub = None  # not in GeoInfo's list (e.g. a journal article without a DOI yet)
            except Exception as e:  # noqa: BLE001
                print(f"! dataset {rid}: its publication {key} {number}: {e}")
                totals["failed"] += 1
                continue
        files = [f for f in ds["files"] if not f["size"] or f["size"] <= args.max_file_mb * 1024 * 1024]
        ds["files"] = files
        record = dataset_record(ds, pub) if pub else standalone_dataset_record(ds)
        label = record["metadata"]["title"][:80]
        if args.dry_run:
            linked = f"{SERIES[pub['series']]['name']} {pub['number']}" if pub else (ds.get("pub_doi") or ds.get("pubinfo"))
            print(f"- dataset {rid}: {label} | supplements: {linked} | files: {[f['key'] for f in files]}")
            print(f"    custom_fields: {list(record['custom_fields'])}")
            totals["previewed"] += 1
            continue
        try:
            new_rid, n = inv.create(record, files)
            print(f"+ dataset {rid} -> {inv.base}/records/{new_rid}  ({n} files)")
            topics = topics_for(pub or {"title": label, "abstract": ds["description"]})
            inv.add_to_communities(new_rid, [UMBRELLA["slug"], DATA_COMMUNITY["slug"]] + topics)
            totals["created"] += 1
            if pub_hit:
                ok, msg = link_supplement(inv, pub_hit["id"], f"{inv.base}/records/{new_rid}")
                print(f"    linked from {inv.base}/records/{pub_hit['id']}" if ok else f"    ! link from publication: {msg}")
        except RuntimeError as e:
            print(f"! dataset {rid}: {e}")
            totals["failed"] += 1
    print(f"\ndone: {dict(totals)}")


# --------------------------------------------------------------------------- PDF text

FULLTEXT_MAX_CHARS = 2_000_000
logging.getLogger("pypdf").setLevel(logging.ERROR)


def pdf_pages(content, budget_s=240):
    """Text layer of a PDF, page by page (cleaned), or None if it has none (scanned pages
    without OCR)."""
    raw_pages = None
    if shutil.which("pdftotext"):
        try:
            raw = subprocess.run(["pdftotext", "-q", "-enc", "UTF-8", "-", "-"], input=content,
                                 capture_output=True, timeout=budget_s).stdout.decode("utf-8", "replace")
            raw_pages = raw.split("\f")  # pdftotext ends every page with a form feed
            if raw_pages and not raw_pages[-1].strip():
                raw_pages.pop()
        except (subprocess.TimeoutExpired, OSError):
            raw_pages = None
    if raw_pages is None:
        try:
            import pypdf
        except ImportError:
            return None
        start, raw_pages, total = time.monotonic(), [], 0
        try:
            for page in pypdf.PdfReader(io.BytesIO(content)).pages:
                if time.monotonic() - start > budget_s or total > FULLTEXT_MAX_CHARS:
                    break
                try:
                    t = page.extract_text() or ""
                except Exception:  # noqa: BLE001 - one bad page shouldn't lose the rest
                    t = ""
                raw_pages.append(t)
                total += len(t)
        except Exception:  # noqa: BLE001
            if not raw_pages:
                return None
    pages = [_clean_page(t) for t in raw_pages]
    joined = "\n\n".join(pages)
    if len(re.findall(r"[A-Za-z]{3,}", joined[:50000])) < 20:  # no real text layer
        return None
    out, total = [], 0
    for p in pages:  # keep page numbering: cut at the size limit, don't drop pages in between
        if total > FULLTEXT_MAX_CHARS:
            break
        out.append(p)
        total += len(p) + 2
    return out


def pdf_text(content, budget_s=240):
    """Text layer of a PDF as one string, or None."""
    pages = pdf_pages(content, budget_s)
    return "\n\n".join(pages)[:FULLTEXT_MAX_CHARS] if pages else None


def _clean_page(raw):
    t = re.sub(r"(\w)-\n(\w)", r"\1\2", raw or "")  # re-join words hyphenated across lines
    t = re.sub(r"([.\-_·])(?:\s?\1){3,}", " ", t)  # table-of-contents leaders
    t = re.sub(r"[ \t\f\r\v]+", " ", t)
    return re.sub(r"\n[ \n]*\n", "\n\n", t).strip()


def clean_text(raw):
    t = _clean_page(raw)
    if len(re.findall(r"[A-Za-z]{3,}", t[:50000])) < 20:  # no real text layer
        return None
    return t[:FULLTEXT_MAX_CHARS]


def counties_in_fulltext(text, min_mentions=2, max_counties=6):
    """Counties a report keeps naming ("Socorro County", "Sierra and Socorro Counties"):
    at least `min_mentions` mentions and a quarter of the most-named county's count. Used
    when the title/abstract name none; the region they give is county-level (approximate)."""
    hay = fold(text)
    counts = collections.Counter()
    for c in NM_COUNTIES:
        n = len(re.findall(rf"\b{re.escape(fold(c))}\s+(?:County|Co\.)", hay))
        # "Sierra and Socorro Counties" lists
        n += len(re.findall(rf"\b{re.escape(fold(c))}\b[^.;:()\n]{{0,40}}?\bCounties\b", hay))
        if n:
            counts[c] = n
    if not counts:
        return [], counts
    top = counts.most_common(1)[0][1]
    keep = [c for c, n in counts.most_common() if n >= min_mentions and n >= 0.25 * top][:max_counties]
    return sorted(keep), counts

_HEAD = re.compile(r"(?m)^[ \t]*(ABSTRACT|Abstract)[ \t]*[:.]?[ \t]*$")
_STOP = re.compile(r"(?m)^[ \t]*(INTRODUCTION|Introduction|CONTENTS|Contents|TABLE OF CONTENTS|ACKNOWLEDGMENTS?|Acknowledgments?|Key ?words|KEY ?WORDS|[IVX]+\.\s+[A-Z]|1\.?\s+Introduction)\b")

def abstract_from_text(text, window=20000, min_chars=250, max_chars=3000):
    """The "Abstract" section from the first pages of a report's text, as HTML paragraphs,
    or None (no such heading, or too short / not prose)."""
    head = text[:window]
    m = _HEAD.search(head) or re.search(r"(?m)^[ \t]*(ABSTRACT|Abstract)[ \t]*[:.—-][ \t]*(?=\S)", head)
    if not m:
        return None
    body = head[m.end():]
    stop = _STOP.search(body)
    body = body[:stop.start()] if stop else body[:max_chars + 500]
    paras = [" ".join(p.split()) for p in re.split(r"\n[ \t]*\n", body)]
    paras = [p for p in paras if len(p) > 40 and not re.fullmatch(r"[\d\s.ivxlc-]+", p)]
    out, total = [], 0
    for p in paras:
        if total + len(p) > max_chars and out:
            break
        out.append(p); total += len(p)
    if total < min_chars or len(re.findall(r"[a-z]{3,}", " ".join(out))) < 30:
        return None
    return "".join(f"<p>{html.escape(p)}</p>" for p in out)


def enrich_from_text(pub, text):
    """Fill counties and abstract from the PDF text where GeoInfo gave none. Returns the
    names of the fields filled."""
    filled = []
    if not text:
        return filled
    if not pub.get("counties") and not pub.get("footprint"):
        found, _ = counties_in_fulltext(text)
        if found:
            pub["counties"] = found
            filled.append("counties " + ", ".join(found))
    if not pub.get("abstract"):
        abstract = abstract_from_text(text)
        if abstract:
            pub["abstract"] = abstract
            filled.append("abstract from PDF")
    return filled


def default_preview(sizes, series_name):
    """Which file a record page previews first: for maps the cover / map image (the sheet
    itself is a large PDF, opened full screen from the sidebar); for reports the main PDF
    (the largest one, so readers land in the text). Search and series pages use the cover
    as thumbnail either way."""
    keys = [k for k in sizes if k]
    cover = next((k for k in keys if re.match(r"cover\.(png|jpe?g|gif)$", k, re.I)), None)
    pdfs = sorted((k for k in keys if k.lower().endswith(".pdf")), key=lambda k: -sizes[k])
    if series_name in ("Open-file Geologic Map", "Geologic Map"):
        return cover or (pdfs[0] if pdfs else None)
    return (pdfs[0] if pdfs else None) or cover


# The sheet GeoInfo puts in front of New Mexico Geology articles: title, ISSN, "Download from:
# https://geoinfo.nmt.edu/...", the journal blurb and the Bureau logo. The same for every
# article, so the cover is the page after it.
GEOINFO_COVER_SHEET = re.compile(r"Download\s+from:\s*https?://geoinfo\.nmt\.edu", re.I)


BLANK_FILLER = re.compile(r"intentionally\s+(?:been\s+)?left\s+blank", re.I)


def cover_page_index(doc):
    """The page to show as the cover: 0, or past GeoInfo's generated cover sheet and any
    "This page is intentionally left blank" filler after it."""
    def page_text(i):
        try:
            return doc[i].get_textpage().get_text_range() or ""
        except Exception:  # noqa: BLE001
            return ""
    if len(doc) < 2 or not GEOINFO_COVER_SHEET.search(page_text(0)):
        return 0
    i = 1
    while i < len(doc) - 1 and BLANK_FILLER.search(page_text(i)) and len(page_text(i).split()) < 40:
        i += 1
    return i


def render_cover(content, width=500):
    """The title page of a PDF as a JPEG cover (bytes): page 1, or page 2 behind GeoInfo's
    cover sheet. None without pypdfium2/Pillow, or for an unreadable PDF."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    try:
        doc = pdfium.PdfDocument(content)
        page = doc[cover_page_index(doc)]
        w, _ = page.get_size()
        img = page.render(scale=min(width / w, 4)).to_pil().convert("RGB")
        img.thumbnail((width, int(width * 1.6)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80, optimize=True, progressive=True)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None


def download(url, timeout=600, tries=3):
    """GET a file (GeoInfo, or Invenio's storage). Dropped connections and 5xx/429 are retried."""
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except (urllib.error.URLError, OSError, http_client.HTTPException):
            if attempt == tries - 1:
                raise
        time.sleep(5 * 2 ** attempt)


# --------------------------------------------------------------------------- Invenio


class LookupFailed(RuntimeError):
    """The instance could not say whether a publication is imported (search error)."""


class Invenio:
    def __init__(self, base, token, fulltext=True):
        self.base = base.rstrip("/")
        self.token = token
        self.community_ids = {}
        self.fulltext = fulltext  # extract PDF text and send it to the full-text endpoint

    def call(self, method, path, **kw):
        return http(method, f"{self.base}/api{path}", token=self.token, **kw)

    def check(self):
        status, payload = self.call("GET", "/user/records?size=1")
        if status != 200:
            sys.exit(f"Token check failed ({status}): {payload}")

    # ---- communities

    def ensure_community(self, c):
        """Create or update a community: metadata, access policy, logo, featured."""
        body = {
            "slug": c["slug"],
            "access": COMMUNITY_ACCESS,
            "metadata": {
                "title": c["title"],
                "description": c["description"],
                "type": {"id": c["type"]},
                "website": COMMUNITY_WEBSITE,
                "curation_policy": CURATION_POLICY,
                "page": c.get("page", ""),
                "organizations": [{"name": PUBLISHER}],
            },
        }
        status, payload = self.call("GET", f"/communities?q=slug:{c['slug']}&size=1")
        hits = payload.get("hits", {}).get("hits", []) if status == 200 else []
        if hits:
            cid, action = hits[0]["id"], "updated"
            status, payload = self.call("PUT", f"/communities/{cid}", body=body)
        else:
            action = "created"
            status, payload = self.call("POST", "/communities", body=body)
        if status == 400 and "type" in json.dumps(payload):
            body["metadata"].pop("type")  # community-types vocabulary not loaded
            status, payload = (self.call("PUT", f"/communities/{hits[0]['id']}", body=body) if hits
                               else self.call("POST", "/communities", body=body))
        if status not in (200, 201):
            raise RuntimeError(f"{action[:-1]} community {c['slug']} failed ({status}): {payload}")
        cid = payload["id"]
        self.community_ids[c["slug"]] = cid

        notes = []
        logo = LOGO_DIR / f"{c['slug']}.png"
        if logo.exists():
            s2, p2 = self.call("PUT", f"/communities/{cid}/logo", data=logo.read_bytes(),
                               content_type="application/octet-stream")
            notes.append("logo" if s2 in (200, 201, 204) else f"logo failed ({s2}): {p2}")
        s3, p3 = self.call("GET", f"/communities/{cid}/featured")
        already = s3 == 200 and p3.get("hits", {}).get("total", 0) > 0
        if not already:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            s4, p4 = self.call("POST", f"/communities/{cid}/featured", body={"start_date": now})
            notes.append("featured" if s4 in (200, 201) else f"feature failed ({s4}): {p4}")
        return action + (f" ({', '.join(notes)})" if notes else "")

    def add_to_communities(self, record_id, slugs):
        """Request inclusion in each community and accept the request. Returns slugs added."""
        current = set()
        s, p = self._call_retry("GET", f"/records/{record_id}/communities?size=50")
        if s == 200:
            current = {h["id"] for h in p.get("hits", {}).get("hits", [])}
        wanted = [(slug, self.community_ids[slug]) for slug in slugs
                  if slug in self.community_ids and self.community_ids[slug] not in current]
        if not wanted:
            return []
        s, p = self._call_retry("POST", f"/records/{record_id}/communities",
                                body={"communities": [{"id": cid} for _, cid in wanted]})
        if s == 400 and isinstance(p, dict) and p.get("errors") and all(
                "already included" in str(e.get("message", "")) for e in p["errors"]):
            # A retried request whose first attempt went through (the gateway timed out on
            # the answer): the record is in the communities already.
            return []
        if s not in (200, 201):
            raise RuntimeError(f"community inclusion failed ({s}): {p}")
        added = []
        by_id = {cid: slug for slug, cid in wanted}
        for item in p.get("processed", []):
            slug = by_id.get(item.get("community_id") or item.get("community"), "?")
            req = item.get("request") or {}
            req_id = item.get("request_id") or req.get("id")
            if req.get("status") == "accepted" or req.get("is_closed"):
                added.append(slug)
                continue
            if req_id:
                s2, p2 = self._call_retry("POST", f"/requests/{req_id}/actions/accept",
                                   body={"payload": {"content": "Seed import", "format": "html"}})
                if s2 in (200, 201):
                    added.append(slug)
                else:
                    print(f"    ! accept into {slug} failed ({s2}): {p2}")
        for err in p.get("errors", []):
            print(f"    ! community {err.get('community')}: {err.get('message')}")
        return added

    # ---- records

    def find_imported(self, url, doi=None):
        """The published record imported from this GeoInfo page (or with this DOI), or None.
        A failed search raises LookupFailed rather than returning None: "not found" would
        make the importer create a duplicate (or --existing-only skip a record it has)."""
        queries = ([f'pids.doi.identifier:"{doi}"'] if doi else []) + [f'metadata.identifiers.identifier:"{url}"']
        for q in queries:
            status, payload = self._call_retry("GET", f"/records?q={urllib.parse.quote(q)}&size=5")
            if status != 200:
                raise LookupFailed(f"search for the existing record failed ({status}): {str(payload)[:200]}")
            # A citation-only bibliography record (seed_bibliography.py) can carry the same
            # page and DOI; it isn't an import, and updating it would leave it without files.
            hits = [h for h in payload["hits"]["hits"] if not is_citation_only(h)]
            if hits:
                return hits[0]
        return None

    def all_imported(self, progress=False):
        """Every published record that came from GeoInfo (for --communities-only)."""
        q = urllib.parse.quote('metadata.identifiers.identifier:"geoinfo.nmt.edu"')
        page, out = 1, {}
        while True:
            # A fixed sort: without one, pages can overlap and skip records.
            s, p = self._call_retry("GET", f"/records?q={q}&size=100&page={page}&sort=oldest")
            if s != 200:
                raise RuntimeError(f"search failed ({s}): {p}")
            hits = p["hits"]["hits"]
            out.update((h["id"], h) for h in hits)
            if progress:
                print(f"  read {len(out):,} of {p['hits'].get('total', '?'):,} records", file=sys.stderr, flush=True)
            if len(hits) < 100:
                return list(out.values())
            page += 1

    def search_all(self, q):
        page, out = 1, []
        while True:
            s, p = self.call("GET", f"/records?q={urllib.parse.quote(q)}&size=100&page={page}&sort=oldest")
            if s != 200:
                raise RuntimeError(f"search failed ({s}): {p}")
            hits = p["hits"]["hits"]
            out += hits
            if len(hits) < 100:
                return out
            page += 1

    def dedupe(self, dry_run=False):
        """Delete (tombstone) extra records imported twice from the same GeoInfo page, keeping
        the oldest. Returns how many were removed."""
        by_url = {}
        for h in self.search_all('metadata.identifiers.identifier:"geoinfo.nmt.edu"'):
            url = next((i["identifier"] for i in h["metadata"].get("identifiers", [])
                        if i.get("scheme") == "url" and "geoinfo.nmt.edu" in i["identifier"]), None)
            if url:
                by_url.setdefault(url, []).append(h)
        removed = 0
        for url, hits in sorted(by_url.items()):
            if len(hits) < 2:
                continue
            hits.sort(key=lambda h: h["created"])
            keep, extra = hits[0], hits[1:]
            for h in extra:
                print(f"duplicate of {keep['id']}: {h['id']}  {h['metadata']['title'][:60]}")
                if dry_run:
                    continue
                # DELETE /api/records/<id>/delete with the tombstone as the body
                st, p = self.call("DELETE", f"/records/{h['id']}/delete", body={
                    "removal_reason": {"id": "duplicate"},
                    "note": f"Imported twice from {url}; kept {keep['id']}.",
                    "is_visible": True,
                })
                if st in (200, 202, 204):
                    removed += 1
                else:
                    print(f"    ! delete {h['id']} failed ({st}): {str(p)[:200]}")
        return removed

    def undated(self):
        """(series key, number) of imported records still carrying the old 1900 placeholder
        or the unknown-year interval."""
        key_by_name = {v["cf_series"]: k for k, v in SERIES.items()}
        out = []
        for q in ("metadata.publication_date:1900", f'metadata.publication_date:"{UNKNOWN_YEAR}"'):
            for h in self.search_all(q + ' AND metadata.identifiers.identifier:"geoinfo.nmt.edu"'):
                cf = h.get("custom_fields") or {}
                key = key_by_name.get(cf.get("nmbgmr:series"))
                if key and cf.get("nmbgmr:number"):
                    out.append((key, cf["nmbgmr:number"]))
        return sorted(set(out))

    def upload(self, rid, f):
        key = f.get("key") or urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(f["url"]).path))
        qkey = urllib.parse.quote(key)
        try:
            content = download(f["url"])
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"download from GeoInfo failed: {e}") from e
        # GeoInfo's caption and Last Modified date travel with the file (shown in the API's
        # file entries). Published files are locked, so only new uploads get them; the
        # captions also go in the record's technical-info description, which --update refreshes.
        meta = {k: v for k, v in (("description", f.get("description")),
                                  ("geoinfo_last_modified", f.get("modified"))) if v}
        entry = {"key": key, **({"metadata": meta} if meta else {})}
        s, p = self.call("POST", f"/records/{rid}/draft/files", body=[entry])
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
        return key, content

    # ---- full text

    def get_fulltext(self, rid):
        """The PDF text stored for a record ("" if none or not available)."""
        s, p = self.call("GET", f"/nmbgmr/fulltext/{rid}?text=1", timeout=300)
        return (p.get("text") or "") if s == 200 and isinstance(p, dict) else ""

    def ensure_cover(self, rid, max_mb=150, force=False):
        """Render a cover from the main PDF's title page for a record whose files include no
        cover image and that has none rendered yet (force: replace a rendered one). Returns
        "rendered", "has cover", "no pdf", "failed" or None (endpoint not available)."""
        s, p = self._call_retry("GET", f"/records/{rid}/files")
        if s != 200:
            raise RuntimeError(f"file list failed ({s})")
        entries = p.get("entries", []) if isinstance(p, dict) else []
        if any(re.match(r"cover\.(png|jpe?g|gif)$", e.get("key", ""), re.I) for e in entries):
            return "has cover"
        if not force:
            s, _ = self._call_retry("GET", f"/nmbgmr/cover/{rid}.jpg")
            if s == 200:
                return "has cover"
        pdfs = sorted((e for e in entries if e.get("key", "").lower().endswith(".pdf")
                       and (e.get("size") or 0) <= max_mb * 1024 * 1024), key=lambda e: -(e.get("size") or 0))
        if not pdfs:
            return "no pdf"
        jpg = render_cover(download(pdfs[0]["links"]["content"]))
        if not jpg:
            return "failed"
        s, p = self._call_retry("PUT", f"/nmbgmr/cover/{rid}", data=jpg, content_type="image/jpeg")
        if s == 404 or s == 405:
            return None
        return "rendered" if s == 200 else "failed"

    def put_fulltext(self, rid, texts):
        """Store a record's PDF text: ``texts`` is a list of (file key, pages) from
        pdf_pages(), sent page by page so search results can open the PDF at a passage."""
        files = [{"key": k, "pages": pages} for k, pages in texts if pages]
        if not files:
            return 0
        s, p = self.call("PUT", f"/nmbgmr/fulltext/{rid}", body={"files": files}, timeout=300)
        if s != 200:
            raise RuntimeError(f"full-text upload failed ({s}): {str(p)[:200]}")
        return p.get("chars", 0)

    def fulltext_status(self, rid):
        """(characters stored, has page map) for a record; None if the endpoint isn't there."""
        s, p = self.call("GET", f"/nmbgmr/fulltext/{rid}")
        if s != 200 or not isinstance(p, dict):
            return None
        return p.get("chars", 0), bool(p.get("paged"))

    def backfill_fulltext(self, rid, max_mb):
        """Extract text from a published record's PDFs (downloaded from Invenio) if it has
        none yet, or has text stored without page numbers (older imports). Returns
        characters stored, 0 if there was nothing to do, None if the instance has no
        full-text endpoint."""
        status = self.fulltext_status(rid)
        if status is None:
            return None
        if status[0] > 0 and status[1]:
            return 0
        s, p = self.call("GET", f"/records/{rid}/files")
        entries = p.get("entries", []) if s == 200 and isinstance(p, dict) else []
        texts = []
        for e in entries:
            if not e.get("key", "").lower().endswith(".pdf") or (e.get("size") or 0) > max_mb * 1024 * 1024:
                continue
            try:
                texts.append((e["key"], pdf_pages(download(e["links"]["content"]))))  # public: no token
            except Exception as ex:  # noqa: BLE001
                print(f"    ! text of {e.get('key')}: {ex}")
        return self.put_fulltext(rid, texts)

    def create(self, record, files, cover=None):
        status, draft = self.call("POST", "/records", body=record)
        if status not in (200, 201):
            raise RuntimeError(f"create draft failed ({status}): {draft}")
        try:
            return self._upload_and_publish(draft["id"], record, files, cover=cover)
        except Exception:
            # Don't leave an unpublished draft behind: re-runs only skip published records.
            self.call("DELETE", f"/records/{draft['id']}/draft")
            raise

    def cleanup_drafts(self):
        """Delete unpublished drafts left by earlier failed imports (records never published
        whose identifiers point at GeoInfo). Returns how many were deleted."""
        deleted = 0
        while True:
            q = urllib.parse.quote('is_published:false AND metadata.identifiers.identifier:"geoinfo.nmt.edu"')
            s, p = self.call("GET", f"/user/records?q={q}&size=100")
            hits = p.get("hits", {}).get("hits", []) if s == 200 else []
            if not hits:
                return deleted
            progress = False
            for h in hits:
                s2, _ = self.call("DELETE", f"/records/{h['id']}/draft")
                if s2 in (200, 204):
                    deleted += 1
                    progress = True
            if not progress:
                return deleted

    def add_files_as_new_version(self, existing, record, files, cover=None):
        status, draft = self.call("POST", f"/records/{existing['id']}/versions")
        if status not in (200, 201):
            raise RuntimeError(f"new version failed ({status}): {draft}")
        rid = draft["id"]
        record = dict(record, files={"enabled": True})
        s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
        if s != 200:
            raise RuntimeError(f"update new version failed ({s}): {p}")
        return self._upload_and_publish(rid, record, files, discard_if_no_files=True, cover=cover)

    def update_metadata(self, existing, record):
        """Edit a published record in place (no new version) with fresh metadata."""
        rid = existing["id"]
        s, p = self.call("POST", f"/records/{rid}/draft")
        if s not in (200, 201):
            raise RuntimeError(f"edit {rid} failed ({s}): {p}")
        draft_files = (p or {}).get("files") or {}
        files = {"enabled": draft_files.get("enabled", existing.get("files", {}).get("enabled", False))}
        entries = draft_files.get("entries") or {}
        sizes = ({k: (v or {}).get("size") or 0 for k, v in entries.items()} if isinstance(entries, dict)
                 else {e.get("key"): e.get("size") or 0 for e in entries})
        preview = default_preview(sizes, (record.get("custom_fields") or {}).get("nmbgmr:series"))
        if files["enabled"] and preview:
            files["default_preview"] = preview
        record = dict(record, files=files)
        # Keep identifiers the record already has (its OAI id) and add/refresh the DOI.
        record["pids"] = {**((p or {}).get("pids") or {}), **(record.get("pids") or {})}
        s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
        if s != 200:
            self.call("DELETE", f"/records/{rid}/draft")
            raise RuntimeError(f"update {rid} failed ({s}): {p}")
        s, p = self.call("POST", f"/records/{rid}/draft/actions/publish")
        if s not in (200, 202):
            raise RuntimeError(f"publish {rid} failed ({s}): {p}")
        return rid

    def _call_retry(self, method, path, tries=4, **kw):
        """call() that retries dropped connections and gateway errors (long batch runs)."""
        for attempt in range(tries):
            try:
                s, p = self.call(method, path, **kw)
            except (OSError, http_client.HTTPException) as e:  # reset, timeout, broken pipe
                s, p = 0, f"{e.__class__.__name__}: {e}"
            if s not in (0, 429, 502, 503, 504) or attempt == tries - 1:
                return s, p
            time.sleep(5 * (attempt + 1))
        return s, p

    def set_rights(self, dry_run=False):
        """Add BUREAU_RIGHTS to every record imported from GeoInfo (publications and Data
        Repository datasets) that has no rights statement yet. Edits in place, no new
        version; other records (web services, staff uploads) are left alone. Safe to re-run:
        records that already have rights are skipped."""
        done = skipped = failed = 0
        for hit in self.all_imported():
            rid = hit["id"]
            if (hit.get("metadata") or {}).get("rights"):
                skipped += 1
                continue
            if dry_run:
                print(f"  would set rights on {rid}: {hit['metadata'].get('title', '')[:70]}")
                done += 1
                continue
            # Editing returns the record's open draft if an interrupted run left one.
            s, draft = self._call_retry("POST", f"/records/{rid}/draft")
            if s not in (200, 201):
                print(f"  ! {rid}: edit failed ({s}): {str(draft)[:200]}")
                failed += 1
                continue
            draft["metadata"]["rights"] = [BUREAU_RIGHTS]
            body = {k: draft[k] for k in ("access", "files", "metadata", "custom_fields", "pids") if k in draft}
            body["files"] = {k: v for k, v in (draft.get("files") or {}).items() if k in ("enabled", "default_preview")}
            s, p = self._call_retry("PUT", f"/records/{rid}/draft", body=body)
            if s == 200:
                s, p = self._call_retry("POST", f"/records/{rid}/draft/actions/publish")
                if s == 0 or s >= 500:
                    # The publish may have gone through before the connection dropped.
                    chk, rec = self._call_retry("GET", f"/records/{rid}")
                    if chk == 200 and (rec.get("metadata") or {}).get("rights"):
                        s = 202
            if s not in (200, 202):
                print(f"  ! {rid}: {s}: {str(p)[:300]} (left as an unpublished edit; re-run to retry)")
                failed += 1
                continue
            done += 1
            if done % 50 == 0:
                print(f"  rights set on {done} records ...")
        print(f"rights: {done} {'to set' if dry_run else 'set'}, {skipped} already had rights, {failed} failed")

    def _edit_in_place(self, rid, mutate):
        """Edit a published record without a new version: open its draft (or the one an
        interrupted run left), let mutate(draft) change it, save and publish. Returns
        (ok, message)."""
        s, draft = self._call_retry("POST", f"/records/{rid}/draft")
        if s not in (200, 201):
            return False, f"edit failed ({s}): {str(draft)[:200]}"
        mutate(draft)
        body = {k: draft[k] for k in ("access", "files", "metadata", "custom_fields", "pids") if k in draft}
        body["files"] = {k: v for k, v in (draft.get("files") or {}).items() if k in ("enabled", "default_preview")}
        s, p = self._call_retry("PUT", f"/records/{rid}/draft", body=body)
        if s == 200:
            s, p = self._call_retry("POST", f"/records/{rid}/draft/actions/publish")
        if s not in (200, 202):
            return False, f"{s}: {str(p)[:300]} (left as an unpublished edit; re-run to retry)"
        return True, ""

    @staticmethod
    def tidy_changes(hit):
        """What --tidy-metadata would change on an imported record, as {field: new value}.
        Only local fixes, no GeoInfo crawl: maps typed "image-map", subjects with the
        record's counties and topic collections, the GeoInfo URL no longer repeated as a
        related identifier, county lists without duplicates, SOURCE_CORRECTIONS titles."""
        md, cf = hit.get("metadata") or {}, hit.get("custom_fields") or {}
        key = SERIES_BY_NAME.get(cf.get("nmbgmr:series"))
        if not key:  # datasets and web services keep their own metadata
            return {}
        changes = {}
        if key in MAP_SERIES and (md.get("resource_type") or {}).get("id") == "image":
            changes["resource_type"] = {"id": MAP_RESOURCE_TYPE}
        counties = cf.get("nmbgmr:counties") or []
        if len(set(counties)) != len(counties):
            counties = sorted(set(counties))
            changes["custom_fields.nmbgmr:counties"] = counties
        topic_slugs = {t["slug"] for t in TOPICS}
        topics = [c["metadata"]["title"] for c in ((hit.get("parent") or {}).get("communities") or {}).get("entries") or []
                  if c.get("slug") in topic_slugs]
        old_subjects = md.get("subjects") or []
        wanted = subjects_for(SERIES[key]["name"], counties, topics)
        have = {x.get("subject") for x in old_subjects}
        extra = [x for x in wanted if x["subject"] not in have]
        if extra:
            changes["subjects"] = old_subjects + extra  # keeps any added by hand
        ids = {i.get("identifier") for i in md.get("identifiers") or []}
        related = md.get("related_identifiers") or []
        kept = [r for r in related if not ((r.get("relation_type") or {}).get("id") == "isvariantformof"
                                           and r.get("identifier") in ids)]
        if len(kept) != len(related):
            changes["related_identifiers"] = kept
        fix = SOURCE_CORRECTIONS.get((key, str(cf.get("nmbgmr:number"))), {})
        if fix.get("title"):
            title = f"{fix['title']} ({SERIES[key]['name']} {cf.get('nmbgmr:number')})"
            if md.get("title") != title:
                changes["title"] = title
        return changes

    def tidy_metadata(self, dry_run=False):
        """Apply tidy_changes() to every imported record that needs one, in place (no new
        version). Safe to re-run: records already tidy are skipped."""
        done = skipped = failed = 0
        counts = collections.Counter()
        for hit in self.all_imported():
            changes = self.tidy_changes(hit)
            if not changes:
                skipped += 1
                continue
            counts.update(changes.keys())
            rid = hit["id"]
            if dry_run:
                print(f"  {rid}: {', '.join(changes)}  {hit['metadata'].get('title', '')[:60]}")
                done += 1
                continue

            def mutate(draft, changes=changes):
                for field, value in changes.items():
                    if field.startswith("custom_fields."):
                        draft.setdefault("custom_fields", {})[field.split(".", 1)[1]] = value
                    else:
                        draft["metadata"][field] = value

            ok, msg = self._edit_in_place(rid, mutate)
            if not ok:
                print(f"  ! {rid}: {msg}")
                failed += 1
                continue
            done += 1
            if done % 50 == 0:
                print(f"  {done} records tidied ...")
        print(f"tidy: {done} records {'to edit' if dry_run else 'edited'} ({dict(counts)}), "
              f"{skipped} already tidy, {failed} failed")

    def normalize_authors(self, dry_run=False):
        """Merge spellings of the same author name across imported records (author_name_map):
        "Bauer, P. W.", "Bauer, Paul", ... -> "Bauer, Paul W.". Creators and contributors are
        edited in place (no new version); other fields, ORCIDs and affiliations are kept.
        Prints every merge first; --dry-run stops there. Safe to re-run."""
        print("Reading the imported records (a minute or two)...", file=sys.stderr, flush=True)
        hits = self.all_imported(progress=True)
        names = collections.Counter()
        for hit in hits:
            for role in ("creators", "contributors"):
                for c in (hit.get("metadata") or {}).get(role) or []:
                    p = c.get("person_or_org") or {}
                    if p.get("type") == "personal" and p.get("family_name"):
                        names[(p["family_name"], p.get("given_name") or "")] += 1
        ambiguous = {}
        # NAME_ALIASES first (typos, nicknames, decided cases), then the automatic merge.
        aliased, renamed = apply_aliases(names)
        merged_map = author_name_map(aliased, ambiguous)
        mapping = {}
        for key in names:
            step = renamed.get(key, key)
            final = merged_map.get(step, step)
            if final != key:
                mapping[key] = final
        merged = {}
        for old, new in mapping.items():
            merged.setdefault(new, []).append(old)
        print(f"{len(names)} author names on {len(hits)} records; {len(mapping)} spellings merge into "
              f"{len(merged)} names:")
        for (fam, giv), olds in sorted(merged.items()):
            print(f"  {fam}, {giv}  <-  " + "; ".join(f"{f}, {g} ({names[(f, g)]})" for f, g in sorted(olds)))
        for (fam, giv), forms in list(ambiguous.items()):  # report ambiguity in record spellings
            if (fam, giv) not in names:
                ambiguous.pop((fam, giv))
        todo = [h for h in hits if any(
            (c.get("person_or_org") or {}).get("type") == "personal"
            and ((c["person_or_org"].get("family_name"), c["person_or_org"].get("given_name") or "") in mapping)
            for role in ("creators", "contributors") for c in (h.get("metadata") or {}).get(role) or [])]
        if ambiguous:
            print(f"Left alone, {len(ambiguous)} names that fit more than one full name (a typo, a nickname "
                  "or two people); fix these by hand:")
            for (fam, giv), forms in sorted(ambiguous.items()):
                print(f"  {fam}, {giv} ({names[(fam, giv)]})  fits  " + " | ".join(f"{f}, {g}" for f, g in forms))
        print(f"{len(todo)} records to edit")
        if dry_run:
            return
        done = failed = 0
        for hit in todo:
            rid = hit["id"]
            s, draft = self._call_retry("POST", f"/records/{rid}/draft")
            if s not in (200, 201):
                print(f"  ! {rid}: edit failed ({s}): {str(draft)[:200]}")
                failed += 1
                continue
            for role in ("creators", "contributors"):
                for c in draft["metadata"].get(role) or []:
                    p = c.get("person_or_org") or {}
                    new = mapping.get((p.get("family_name"), p.get("given_name") or ""))
                    if p.get("type") == "personal" and new:
                        p["family_name"], p["given_name"] = new
                        p.pop("name", None)  # recomputed from family and given name
            body = {k: draft[k] for k in ("access", "files", "metadata", "custom_fields", "pids") if k in draft}
            body["files"] = {k: v for k, v in (draft.get("files") or {}).items() if k in ("enabled", "default_preview")}
            s, p = self._call_retry("PUT", f"/records/{rid}/draft", body=body)
            if s == 200:
                s, p = self._call_retry("POST", f"/records/{rid}/draft/actions/publish")
            if s not in (200, 202):
                print(f"  ! {rid}: {s}: {str(p)[:300]} (left as an unpublished edit; re-run to retry)")
                failed += 1
                continue
            done += 1
            if done % 50 == 0:
                print(f"  {done} records edited ...")
        print(f"authors: {done} records edited, {failed} failed")

    def _upload_and_publish(self, rid, record, files, discard_if_no_files=False, cover=None):
        """Upload the cover and files, choose the default preview (default_preview()) and
        publish."""
        uploaded = 0
        uploaded_sizes = {}
        preview = None
        texts = []
        if cover:  # cover / map image first; it becomes the record's default preview
            try:
                preview, _ = self.upload(rid, cover)
                print(f"    cover {preview}")
            except Exception as e:  # noqa: BLE001
                print(f"    ! cover: {e}")
        for f in files:
            try:
                key, content = self.upload(rid, f)
                print(f"    file {key} ({f['size'] / 1e6:.1f} MB)")
                uploaded += 1
                uploaded_sizes[key] = len(content)
                if self.fulltext and key.lower().endswith(".pdf"):
                    texts.append((key, pdf_pages(content)))
                del content
            except Exception as e:  # noqa: BLE001
                print(f"    ! {f['url'].rsplit('/', 1)[-1]}: {e}")
        if discard_if_no_files and uploaded == 0:
            self.call("DELETE", f"/records/{rid}/draft")
            raise RuntimeError("no files uploaded; discarded the new version")
        if record["files"]["enabled"] and uploaded == 0 and not preview:
            record["files"]["enabled"] = False
            s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
            if s != 200:
                raise RuntimeError(f"switch to metadata-only failed ({s}): {p}")
        elif preview or uploaded:
            sizes = {k: sz for k, sz in uploaded_sizes.items()}
            if preview:
                sizes.setdefault(preview, 1)
            preview = default_preview(sizes, (record.get("custom_fields") or {}).get("nmbgmr:series")) or preview
            record["files"] = {"enabled": True, "default_preview": preview}
            s, p = self.call("PUT", f"/records/{rid}/draft", body=record)
            if s != 200:
                print(f"    ! setting default preview failed ({s}): {p}")
        status, pub = self.call("POST", f"/records/{rid}/draft/actions/publish")
        if status not in (200, 202):
            raise RuntimeError(f"publish {rid} failed ({status}): {pub}")
        if any(pages for _, pages in texts):
            try:
                print(f"    full text: {self.put_fulltext(rid, texts):,} characters")
            except RuntimeError as e:
                print(f"    ! {e}")
        elif texts:
            print("    full text: none (no text layer in the PDFs)")
        return rid, uploaded


# --------------------------------------------------------------------------- main


def import_one(inv, series_key, number, args):
    """Returns 'created' | 'updated' | 'skipped' | 'failed'."""
    s = SERIES[series_key]
    label = f"{s['name']} {number}"
    try:
        url = pub_url(series_key, number)
    except KeyError:
        print(f"! {label}: not in the GeoInfo list")
        return "failed"
    lookup = inv or getattr(args, "lookup", None)  # --dry-run --existing-only: read-only lookup
    doi = (nmg_article(number)["doi"] if series_key == "nmg"
           else nmms_abstracts()[number]["doi"] if series_key == "nmms"
           else nmms_volumes()[number].get("volume_doi") if series_key == "nmmsv" else None)
    try:
        existing = lookup.find_imported(url, doi=doi) if lookup else None
    except LookupFailed as e:
        print(f"! {label}: {e}; skipped (run again)")
        return "failed"
    if args.existing_only and not existing:
        # Checked before the GeoInfo fetch: a full --update --existing-only run reads only the
        # pages of records that are in Invenio.
        print(f"- {label}: not imported; skipped (--existing-only)")
        return "not imported"
    if (existing and inv and not (args.update or args.fulltext or args.rerender_covers)
            and (args.no_files or (existing.get("files") or {}).get("enabled"))):
        # Already imported with its files and nothing asked of it: don't read GeoInfo (its
        # pages take 1-3 s each). Only fill in a missing cover, which costs two API calls.
        print(f"= {label}: already imported")
        if not args.no_covers:
            try:
                if inv.ensure_cover(existing["id"]) == "rendered":
                    print("    cover: rendered from the title page")
            except Exception as e:  # noqa: BLE001
                print(f"    ! cover: {e}")
        return "skipped"
    try:
        pub = fetch_publication(series_key, number)
    except Exception as e:  # noqa: BLE001
        print(f"! {label}: could not read GeoInfo page: {e}")
        return "failed"
    enriched = []
    if existing and args.update and inv and (not pub.get("abstract") or not pub.get("counties")):
        enriched = enrich_from_text(pub, inv.get_fulltext(existing["id"]))
    # Supplemental datasets (after the PDF text filled in counties, which they copy).
    if inv and not args.dry_run and not args.no_supplements and pub.get("supplements"):
        pub["supplement_urls"] = import_supplements(inv, pub, args)
    files = [] if args.no_files else pick_files(pub, args.max_file_mb, args.max_files)
    cover = None
    if pub.get("cover") and not args.no_files:
        ext = os.path.splitext(urllib.parse.urlparse(pub["cover"]).path)[1].lower() or ".jpg"
        cover = {"url": pub["cover"], "size": 0, "key": f"cover{ext}"}
    record = to_invenio(pub, bool(files or cover))
    slugs = [UMBRELLA["slug"]] + topics_for(pub)

    if args.dry_run:
        m = record["metadata"]
        who = "; ".join(c["person_or_org"].get("family_name") or c["person_or_org"].get("name", "")
                        for c in m["creators"])
        print(f"- {label:22} {m['publication_date']:5} {m['title'][:60]:60} | {who[:40]}")
        print(f"    communities: {', '.join(slugs)} | doi: {pub['doi']} | abstract: "
              f"{'yes' if pub['abstract'] else 'no'} | files: {[f['url'].rsplit('/', 1)[-1] for f in files]}")
        cf = dict(record["custom_fields"])
        if "nmbgmr:region_of_interest" in cf:
            cf["nmbgmr:region_of_interest"] = cf["nmbgmr:region_of_interest"][:60] + "..."
        print(f"    custom_fields: {cf}")
        if pub.get("supplements"):
            print(f"    supplemental data: {', '.join(REPOSITORY.format(rid=r) for r in pub['supplements'])}")
        extra = {"isbn": pub.get("isbns"), "relations": pub.get("relations"),
                 "contents": [p["title"] for p in pub.get("contents") or []],
                 "co-published": pub.get("copublishers"), "also as": pub.get("co_series"),
                 "funding": "STATEMAP" if m.get("funding") else None,
                 "notes": [d["type"]["id"] for d in m.get("additional_descriptions") or []]}
        extra = {k: v for k, v in extra.items() if v}
        if extra:
            print(f"    more: {extra}")
        print(f"    cover: {pub.get('cover')} | description: "
              f"{'GeoInfo abstract' if pub['abstract'] else 'generated: ' + text(record['metadata']['description'])[:110]}")
        return "created"

    result, rid = "skipped", existing["id"] if existing else None
    try:
        if existing and args.update:
            rid = inv.update_metadata(existing, record)
            print(f"~ {label} -> {inv.base}/records/{rid}  (metadata updated"
                  + (f"; {'; '.join(enriched)}" if enriched else "") + ")")
            result = "updated"
        elif existing and (args.no_files or existing.get("files", {}).get("enabled") or not files):
            print(f"= {label}: already imported")
        elif existing:
            rid, n = inv.add_files_as_new_version(existing, record, files, cover=cover)
            print(f"^ {label} -> {inv.base}/records/{rid}  (new version, {n} files)")
            result = "updated"
        else:
            rid, n = inv.create(record, files, cover=cover)
            print(f"+ {label} -> {inv.base}/records/{rid}  ({n} files)")
            result = "created"
            # Counties/abstract the GeoInfo page lacked, from the text just extracted.
            if not pub.get("abstract") or not pub.get("counties"):
                filled = enrich_from_text(pub, inv.get_fulltext(rid))
                if filled:
                    inv.update_metadata({"id": rid, "files": {"enabled": record["files"]["enabled"]}},
                                        to_invenio(pub, record["files"]["enabled"]))
                    print(f"    from PDF text: {'; '.join(filled)}")
        if existing and args.fulltext:  # a no-op when the record already has paged text
            try:
                chars = inv.backfill_fulltext(rid, args.max_file_mb)
                if chars is None:
                    print("    ! this instance has no full-text endpoint; skipping --fulltext")
                    args.fulltext = False
                elif chars:
                    print(f"    full text: {chars:,} characters")
            except RuntimeError as e:
                print(f"    ! {e}")
        if not args.no_covers:
            try:
                state = inv.ensure_cover(rid, force=args.rerender_covers)
                if state == "rendered":
                    print("    cover: rendered from the title page")
                elif state is None:
                    print("    ! this instance has no cover endpoint; skipping covers")
                    args.no_covers = True
            except Exception as e:  # noqa: BLE001
                print(f"    ! cover: {e}")
        added = inv.add_to_communities(rid, slugs)
        if added:
            print(f"    communities: +{', +'.join(added)}")
    except RuntimeError as e:
        print(f"! {label}: {e}")
        return "failed"
    return result


def main():
    try:  # INVENIO_URL/INVENIO_TOKEN from <repo>/.env (scripts/envfile.py; absent in the import job)
        import envfile
        envfile.load()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--series", default="ofr,bulletin,circular,memoir,ofgm,gm,nmg,hr,gw,hs,rm,ar,lg,em,st,dm,iw,nmms,nmmsv",
                    help=f"comma-separated series to import ({', '.join(SERIES)})")
    ap.add_argument("--count", type=int, default=20, help="publications to sample per series")
    ap.add_argument("--numbers", help="specific numbers instead of a sample (needs a single --series)")
    ap.add_argument("--no-files", action="store_true", help="metadata only; don't upload files")
    ap.add_argument("--max-file-mb", type=int, default=250, help="skip files larger than this")
    ap.add_argument("--max-files", type=int, default=5, help="max files per publication")
    ap.add_argument("--communities-only", action="store_true",
                    help="create communities and file already-imported records into them; no crawling")
    ap.add_argument("--cleanup-drafts", action="store_true",
                    help="first delete unpublished drafts left by earlier failed imports")
    ap.add_argument("--update", action="store_true",
                    help="refresh metadata and custom fields of already-imported records in place")
    ap.add_argument("--existing-only", action="store_true",
                    help="only touch publications already imported; skip (don't create) the rest. "
                         "With --update: refresh existing records without importing new ones")
    ap.add_argument("--rerender-covers", action="store_true",
                    help="render the title-page cover again for the records processed, replacing the "
                         "one rendered before (e.g. --existing-only --series nmg --rerender-covers)")
    ap.add_argument("--fulltext", action="store_true",
                    help="also extract PDF text for already-imported records that have none")
    ap.add_argument("--no-fulltext", action="store_true",
                    help="don't extract PDF text for full-text search")
    ap.add_argument("--datasets", action="store_true",
                    help="import every GeoInfo Data Repository dataset not yet imported, linked to its "
                         "publication (importing that first when it's in an imported series)")
    ap.add_argument("--data-services", action="store_true",
                    help="create/refresh the data-service records (Ocotillo, Weaver API) and the Data community")
    ap.add_argument("--no-covers", action="store_true",
                    help="don't render covers from title pages for publications without a cover image")
    ap.add_argument("--no-supplements", action="store_true",
                    help="don't import supplemental datasets from the GeoInfo Data Repository")
    ap.add_argument("--refresh-undated", action="store_true",
                    help="re-read and update only imported records without a real publication year")
    ap.add_argument("--normalize-authors", action="store_true",
                    help="merge spellings of the same author name (Bauer, P. W. / Paul / Paul W.) "
                         "on imported records, in place; --dry-run lists the merges")
    ap.add_argument("--set-rights", action="store_true",
                    help="add the Bureau's rights statement to imported records that have none (no GeoInfo crawl)")
    ap.add_argument("--tidy-metadata", action="store_true",
                    help="in place, no GeoInfo crawl: type maps as Map, add county and topic subjects, "
                         "drop the repeated GeoInfo link, apply SOURCE_CORRECTIONS; --dry-run lists edits")
    ap.add_argument("--dedupe", action="store_true",
                    help="delete records imported twice from the same GeoInfo page (keeps the oldest)")
    ap.add_argument("--dry-run", action="store_true", help="print what would happen; write nothing")
    args = ap.parse_args()

    series = [s.strip() for s in args.series.split(",") if s.strip()]
    unknown = [s for s in series if s not in SERIES]
    if unknown:
        sys.exit(f"Unknown series {unknown}; choose from {list(SERIES)}")
    if args.numbers and len(series) != 1:
        sys.exit("--numbers needs exactly one --series")

    if args.normalize_authors:
        base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
        if not base or (not token and not args.dry_run):
            sys.exit("--normalize-authors needs INVENIO_URL and INVENIO_TOKEN (INVENIO_URL alone with --dry-run)")
        Invenio(base, token).normalize_authors(dry_run=args.dry_run)
        return

    if args.tidy_metadata:
        base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
        if not base or (not token and not args.dry_run):
            sys.exit("--tidy-metadata needs INVENIO_URL and INVENIO_TOKEN (INVENIO_URL alone with --dry-run)")
        Invenio(base, token).tidy_metadata(dry_run=args.dry_run)
        return

    if args.set_rights:
        base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
        if not base or (not token and not args.dry_run):
            sys.exit("--set-rights needs INVENIO_URL and INVENIO_TOKEN (INVENIO_URL alone with --dry-run)")
        Invenio(base, token).set_rights(dry_run=args.dry_run)
        return

    inv = None
    if not args.dry_run:
        base, token = os.environ.get("INVENIO_URL"), os.environ.get("INVENIO_TOKEN")
        if not base or not token:
            sys.exit("Set INVENIO_URL and INVENIO_TOKEN (or use --dry-run).")
        inv = Invenio(base, token, fulltext=not args.no_fulltext)
        inv.check()
        if args.cleanup_drafts:
            print(f"deleted {inv.cleanup_drafts()} leftover drafts")
        for c in [UMBRELLA] + TOPICS + [DATA_COMMUNITY]:
            print(f"community {c['slug']}: {inv.ensure_community(c)}")
    elif args.existing_only:
        # A dry run writes nothing, but needs the instance to tell imported from not imported.
        base = os.environ.get("INVENIO_URL")
        if not base:
            sys.exit("--existing-only needs INVENIO_URL, also with --dry-run (to look up what is imported)")
        args.lookup = Invenio(base, os.environ.get("INVENIO_TOKEN"))

    if args.data_services:
        if not inv:
            sys.exit("--data-services needs INVENIO_URL/INVENIO_TOKEN")
        import_data_services(inv)
        return

    if args.datasets:
        if not inv and not args.dry_run:
            sys.exit("--datasets needs INVENIO_URL/INVENIO_TOKEN (or --dry-run)")
        if not inv and os.environ.get("INVENIO_URL"):  # a dry run can still look up what exists
            inv = Invenio(os.environ["INVENIO_URL"], os.environ.get("INVENIO_TOKEN"))
        import_datasets(inv, args)
        return

    if args.dedupe:
        if not inv:
            sys.exit("--dedupe needs INVENIO_URL/INVENIO_TOKEN")
        print(f"removed {inv.dedupe()} duplicate records")
        return

    if args.refresh_undated:
        if not inv:
            sys.exit("--refresh-undated needs INVENIO_URL/INVENIO_TOKEN")
        args.update = True
        todo = inv.undated()
        print(f"{len(todo)} records without a publication year")
        totals = {}
        for key, number in todo:
            r = import_one(inv, key, number, args)
            totals[r] = totals.get(r, 0) + 1
        print(f"done: {totals}")
        return

    if args.communities_only:
        if not inv:
            sys.exit("--communities-only needs INVENIO_URL/INVENIO_TOKEN")
        for hit in inv.all_imported():
            pub = {"title": hit["metadata"].get("title", ""), "abstract": hit["metadata"].get("description")}
            added = inv.add_to_communities(hit["id"], [UMBRELLA["slug"]] + topics_for(pub))
            print(f"{'+' if added else '='} {hit['metadata'].get('title', '')[:80]}"
                  + (f"  -> {', '.join(added)}" if added else ""))
        return

    totals = {}
    for key in series:
        if args.numbers:
            picked = [n.strip() for n in args.numbers.split(",") if n.strip()]
        else:
            print(f"Listing {plural(key)} on GeoInfo...", file=sys.stderr)
            numbers = list_numbers(key)
            picked = sample(numbers, args.count)
            print(f"{len(numbers)} {plural(key)}; sampled {len(picked)}: {', '.join(picked)}",
                  file=sys.stderr)
        for number in picked:
            r = import_one(inv, key, number, args)
            totals[r] = totals.get(r, 0) + 1

    verb = "previewed" if args.dry_run else "created"
    print(f"\ndone: {totals.get('created', 0)} {verb}, {totals.get('updated', 0)} updated, "
          f"{totals.get('skipped', 0)} already imported, {totals.get('failed', 0)} failed"
          + (f", {totals['not imported']} not imported (skipped)" if totals.get("not imported") else ""))


if __name__ == "__main__":
    main()
