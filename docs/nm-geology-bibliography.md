# Author pages and the Bibliography of New Mexico Geology (proof of concept)

Two linked features:

1. **Author pages list everything an author published**, wherever it appeared: the catalog's
   own records as covers, then a "Published elsewhere" list with links.
2. **The Bureau's bibliography of New Mexico geology lives in the repository**, so staff can
   search, filter and curate it beside the catalog.

Both read the same source.

## The source

GeoInfo's Geologic Information Center (GIC) keeps the *Bibliography of New Mexico Geologic
Publications*: the twelve printed bibliographies of New Mexico through 1987, and everything
since entered directly. It covers whoever published the work: the Bureau, USGS, NMGS, journals,
meeting abstracts and theses. It is indexed by keyword, county, formation and time period, and
it records whether the GIC library has a copy.

It has no API. The only way in is the search form
(<https://geoinfo.nmt.edu/search/bibliography/home.cfml>), whose result pages print one
citation per table row. `image/site/nmbgmr_site/bibliography.py` parses those rows into
fields. It is standard library only, so the site and the importer share it.

Each row has these fields:

| Field | From the row |
|---|---|
| `authors`, `creators` | the bold author list. Its formats include `Family, Given; ...`, `Family, G., Family, G.` and `Given Family and Given Family` |
| `year`, `title`, `url` | the year; the title, linked to a GeoInfo, NMGS or publisher page when there is one |
| `container`, `editors` | for "in:" entries, the book, guidebook or proceedings, and its editors (before `ed(s)`) |
| `source` | publisher and series as printed, e.g. `American Association Petroleum Geologists, Bulletin` |
| `volume`, `issue`, `pages` | `v.`, `no.`, `pp.` |
| `doi`, `isbn`, `issn`, `abstract_url`, `purchase_url` | links and numbers |
| `in_gic` | the `[In GIC]` flag: a copy is in the GIC library |
| `key` | `entry_key`: a hash of the first author, year, title and venue. GeoInfo has no IDs |

### What the form allows

- **500 results per search at most**, 50 per page.
- **The author box is a substring match.** `Kelley, S` finds Shari, Scott and Sam Kelley.
  `author_matches` narrows the results to one person: the family names must match, and the
  given names must be compatible (`S. A.` matches `Shari A.`, `Shari` matches `S.`). A citation
  that gives only an initial still can't tell Shari from Scott.
- **Publisher splits are incomplete.** The publisher filter has NMBGMR, USGS, NMGS and Other.
  Citations with no publisher fall in none of them; in 1960, the four together cover 185 of
  373. Every year from about 1980 has more than 500 citations, so `harvest` can't read those
  years completely through the form, and it reports each such year as a gap.
- **The source has duplicates.** Some abstracts are entered two or three times. The venue is
  part of the key, so the same abstract printed in NMGS's spring meeting volume and in *New
  Mexico Geology* stays as two citations; exact repeats collapse into one.

**A complete copy needs an export from GeoInfo's database.** The form can't provide it. The
bibliography is the Bureau's own system, so ask the Geological Archives Coordinator for a dump
(CSV or SQL) with the entry ID, keywords, counties, formations and time periods. A dump also
carries the indexing the result pages never show. Convert it to the same JSON Lines format and
`seed_bibliography.py import` needs no changes; the database's own ID can then replace
`entry_key`.

## 1. Author pages: "Published elsewhere"

`/authors/<name>` (`catalog.author_page`) still shows the catalog's records as a cover grid.
Under it, the page loads `GET /api/nmbgmr/author-works?name=` (`catalog.author_works`), which
returns the following, newest first:

1. the author's **citation-only records** (see 2), linking to their record page and their DOI
   or publisher page;
2. the author's **GeoInfo bibliography entries**, looked up live and cached for a day per
   author (`bibliography_for`), **minus anything the page already shows**. An entry is dropped
   when its DOI, its GeoInfo/NMGS URL, its bibliography key or its normalized title matches one
   of the author's records (`bibliography.not_held`).

Each line links to the DOI, else the title link, else the GeoInfo abstract. It also shows the
container or publisher, volume and pages, "Order" when the Bureau sells it, and "In GIC
library" when the library has a copy.

The first visit to an author asks GeoInfo for up to ten result pages, three at a time; Shari
Kelley's 267 results take a few seconds. Later visits use the cache. When GeoInfo is down, the
page says so and keeps the rest; failures are cached for five minutes, so GeoInfo isn't asked
again on every view.

![Published elsewhere on an author page](mockups/author-published-elsewhere.png)

*The section rendered from live GeoInfo data, with the cover grid stubbed (`mockups/`).*

Tested against live GeoInfo with Shari Kelley: 267 results, 262 hers, 91 of them Bureau
publications the catalog holds. That leaves 170 "published elsewhere" lines: NMGS guidebook
chapters and abstracts, AGU, AAPG and GSA papers, and theses.

### Next steps

- **Beyond New Mexico geology.** The bibliography covers only that subject. For an author's
  other work, add OpenAlex (by ORCID when the record has one, else by name and affiliation) or
  ORCID's public API as a second source behind the same `author-works` response. Both are free;
  neither could be reached from the development sandbox, so neither is wired in.
- **Author identity.** Names are matched by spelling. ORCIDs on creators, which the upload
  form already accepts, would make both the catalog query and an OpenAlex lookup exact.

## 2. The bibliography in the repository

`scripts/seed_bibliography.py` does the import in two steps:

```bash
# harvest: GeoInfo -> JSON Lines (a year range, or one author's entries)
python3 scripts/seed_bibliography.py harvest --from-year 2020 --to-year 2025 -o bib.jsonl
python3 scripts/seed_bibliography.py harvest --author "Kelley, Shari A." -o kelley.jsonl

# import: JSON Lines -> InvenioRDM
python3 scripts/seed_bibliography.py import bib.jsonl --dry-run
python3 scripts/seed_bibliography.py import bib.jsonl   # INVENIO_URL/INVENIO_TOKEN from .env
```

The import creates the community **Bibliography of New Mexico Geology**
(`nm-geology-bibliography`) and files every citation in it:

- **Bureau publications the catalog holds** (an NMBGMR DOI `10.58799/...` or a GeoInfo
  publications page) are added to the community as they are. No duplicate is made.
- **Everything else becomes a citation-only record.** It is metadata-only (files disabled), with
  the title, year, authors and editors (editors as contributors with role `editor`), and the
  publisher. Its resource type is guessed from the citation: abstract → conference paper, "in:" →
  book section, thesis → dissertation, journal → article (plus `journal:journal`), and so on.
  Its DOI, URL and valid ISBN go in `metadata.identifiers`, not `pids`, because the record
  isn't the DOI's landing page. Counties named in the title fill `nmbgmr:counties`, and the
  citation itself is kept in `nmbgmr:bibliography` (below).

Re-running is safe: citations are matched on `nmbgmr:bibliography.key`, and `--update`
refreshes existing ones in place.

### One record per work

GeoInfo lists an abstract once for each place it was printed: the NMGS spring meeting
volume (with a DOI), then that year's *New Mexico Geology*; Mineral Symposium abstracts
likewise. Those are separate citations (different `key`s) of one work. The import groups
them by `work_key` (first author, year, title) and makes one record, from the printing with a
DOI (or the catalog record, if one printing is a Bureau publication); the others are listed
on it under "Also printed in:", with their DOIs and links.

`seed_bibliography.py dedupe` cleans up what earlier imports made: citation-only records of
the same work are merged into the one with a DOI (else the oldest), and those duplicating a
catalog record are removed, each with a "duplicate" tombstone pointing at the kept record.
Records merge only when their kinds are compatible, so a talk and a magazine article that
share a title and author ("Critical Minerals in New Mexico", 2023) stay two records. Run it
with `--dry-run` first: it lists every record it would keep and remove.

### `nmbgmr:bibliography`

An object custom field (`BibliographyCF` in `image/invenio.cfg`) with these keys: `key`,
`citation`, `container`, `editors`, `source`, `volume`, `issue`, `pages`, `in_gic`,
`abstract_url`, `purchase_url` and `harvested`. Only citation-only records have it, so its
presence tells them from the catalog:

- `nmbgmr_site.catalog.catalog_filter()` leaves them out of the front-page numbers, "recently
  published" and `/authors`. Otherwise those would list thousands of outside authors.
- Author pages list them under "Published elsewhere", not in the cover grid.
- They do appear in `/search` and in the community, with the Series and County facets, which
  is the point: the bibliography becomes searchable here.
- The record sidebar has a "Bibliography of New Mexico Geology" box: the citation, whether the
  GIC library has a copy, and links to the GeoInfo abstract and the order page.

It is not in the upload form, like `nmbgmr:print_editions`. Before the first import, deploy the
image and add the field's mapping:

```bash
invenio rdm-records custom-fields init -f nmbgmr:bibliography
```

### Tracking new publications

New publications enter the repository two ways:

- **From GeoInfo.** While the GIC keeps entering new citations in its database, a yearly or
  monthly `harvest --from-year <this year>` followed by `import` adds them. Existing keys are
  skipped.
- **Here first.** A curator adds a citation-only record through the upload form: metadata only,
  submitted to the community. The form can't set `nmbgmr:bibliography` yet, so such a record
  counts as a catalog record until it can. Adding the field to the form needs a small React
  widget; that is the main step before staff can do all the tracking here.

## What this POC does not do

- **Keyword, formation and time-period indexing.** The search form filters on them but never
  prints them, so a harvest can't read them. A database export can supply them.
- **A complete harvest.** See "What the form allows" above.
- **The map.** Citation-only records get counties but no region of interest, so they stay off
  map search. `seed_geoinfo.county_region` could add county outlines, as it does for
  publications without a footprint.
- **The in-cluster job.** `scripts/run_import_job.sh` runs only `seed_geoinfo.py`. The
  bibliography import is metadata-only and light enough to run from a workstation.
