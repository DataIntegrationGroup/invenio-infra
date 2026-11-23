# NMBGMR Data Repository: feature overview

What the repository can do, for a team walkthrough. Part 1 covers what comes with
InvenioRDM 14 out of the box and whether we use it. Part 2 covers what we built on top of it.
Part 3 lists the gaps and decisions still open.

Status labels used below:

- **On**: in use on the site.
- **Changed**: stock feature, configured or extended by us.
- **Off**: shipped with InvenioRDM but not turned on yet.

Numbers come from the live site on 2026-11-20 (see `docs/demo-presentation-outline.md`).
Check them again before presenting.

| At a glance | |
|---|---|
| Records | 735: 729 Bureau publications imported from GeoInfo plus 6 supplemental datasets |
| By series | Open-file Reports 200, Open-file Geologic Maps 198, Circulars 162, Bulletins 112, Memoirs 51, Geologic Maps 6 |
| On the map | 568 records (78%): 194 exact map footprints, the rest located by county |
| DOIs | 690 records carry the Bureau's existing DOIs (10.58799/...) |
| Communities | 6: NMBGMR Publications, plus Hydrogeology & Water, Petroleum & Energy, Mining & Minerals, Geologic Mapping & Stratigraphy, Geothermal; a Data & Web Services community holds datasets and service records |
| Platform | InvenioRDM 14 on Google Cloud (GKE Autopilot, Cloud SQL, Memorystore, Cloud Storage), all defined in Terraform |

---

## Part 1. InvenioRDM features

InvenioRDM is the open-source repository platform CERN built and runs Zenodo on. Everything in
this part is upstream code; we configure it, we don't maintain it.

### 1.1 Records, drafts and files

| Feature | Status | Notes |
|---|---|---|
| Deposit form (drafts, save, preview, publish) | On | Includes our custom fields (Part 2.6) and the region-of-interest map widget |
| DataCite-based metadata: creators with ORCID/affiliations, contributors and roles, dates, subjects, languages, funding, related works, locations, rights | On | Importer fills identifiers, related works, funding, contributor roles and rights from GeoInfo |
| Metadata-only records | On | Used for the live data services (Ocotillo OGC API, Weaver API) |
| File upload and storage | Changed | Files in Cloud Storage through its S3 API; downloads use signed URLs; uploads up to 1 GiB per request |
| File previewers (PDF via pdf.js, images, CSV, ZIP listing, Markdown, JSON/XML) | On | PDF previewer can open at a given page (used by our full-text links) |
| *Download all* as ZIP | On | |
| Versioning: new versions with fresh files, all versions listed on the record | On | Staff workflow for revised editions is in guide section 6 |
| Access control per record: public, restricted, embargoed files or metadata | On | Everything published so far is public |
| Sharing: share a record with users or groups; access links (view / preview / edit) | On | Not part of our workflows yet |
| Record deletion with a tombstone page that keeps the citation resolving; restore from *Deleted* | On | Administrators only |

### 1.2 Communities and review

| Feature | Status | Notes |
|---|---|---|
| Communities with logo, description, about page, curation policy, website | On | Six topic communities plus Data & Web Services, set up by the importer |
| Member roles: reader, curator, manager, owner | On | Set from each community's Members tab |
| Submission review: depositor submits, curator accepts or declines, with a comment thread | On | No e-mail notifications yet, so curators check their requests by hand |
| Records in several communities; inclusion requests for published records | On | |
| Community invitations | On | Without e-mail, invitations are only seen in the app |
| Browse communities menu entry | On | |
| Subcommunities | Off | Available in InvenioRDM 14; not used |

### 1.3 Search and discovery

| Feature | Status | Notes |
|---|---|---|
| Records search (OpenSearch) with query syntax: fields, phrases, boolean, wildcards | Changed | Also searches the PDF text (Part 2.1) |
| Facets | Changed | Ours first: Series and County (all 33); then publication date, resource type, file type, access status |
| Sort options | Changed | Best match, Newest/Oldest **by publication date** (stock sorts by date added), series number ascending/descending, most viewed, most downloaded |
| Per-community search | Changed | Same sorts as the main search |
| Google Scholar meta tags on record pages | On | Include DOI, publication date, series and number |
| FAIR Signposting (machine-readable links in HTTP headers) | On | |

### 1.4 Identifiers, citations, exports, interoperability

| Feature | Status | Notes |
|---|---|---|
| DOIs | Changed | The Bureau mints its DOIs in DataCite Fabrica; records carry them as externally managed DOIs. Nothing is minted from the repository (`DATACITE_ENABLED = False`), and the DOI is optional in the form |
| Citation box with CSL styles (APA, Chicago, IEEE, Harvard, ...) | Changed | Moved near the top of the record page |
| Exports: JSON, JSON-LD (Schema.org), DataCite JSON/XML, Dublin Core, MARCXML, BibTeX, CSL JSON, GeoJSON, DCAT-AP | On | |
| OAI-PMH server (`/oai2d`) with custom sets | On | Repository name, ID prefix `nmbgmr` and harvester contact configured |
| REST API (records, files, communities, requests, vocabularies) | On | CORS enabled; documented for users at `/help/api` |
| Personal access tokens | On | Used by the importer and parity check |
| Controlled vocabularies: resource types, languages, licenses, subjects, affiliations (ROR), funders, names (ORCID) | Changed | We added a *Map* resource type |

### 1.5 Usage statistics

| Feature | Status | Notes |
|---|---|---|
| Views and downloads per record and across versions, with unique counts | Changed | PDF previews and our own importer's file fetches no longer count as downloads |
| Most viewed / most downloaded sorts | On | |

### 1.6 Accounts and administration

| Feature | Status | Notes |
|---|---|---|
| Local accounts, password change, profile | On | Administrators create accounts with the CLI for now |
| Self-registration with e-mail confirmation | Off | No outgoing e-mail configured |
| External login (OAuth/OpenID: ORCID, Microsoft Entra ID, SAML) | Off | Needs NMT IT; see Part 3 |
| E-mail notifications (requests, comments, invitations) | Off | Needs an SMTP or relay service |
| Administration panel: banners, static pages, users (block, suspend, deactivate), records, drafts, communities, OAI-PMH sets | On | Banners are our way to post announcements without a deploy |
| Audit logs (who created, edited, published or deleted what) | On | Turned on in our config |
| Static pages managed in the database | Changed | Source files live in git (`image/app_data/pages/`) and are loaded on deploy |
| Theming and translations | Changed | Bureau header, footer, front page and LESS theme; English only |

---

## Part 2. What we added

Most of this lives in the `nmbgmr_site` package (`image/site/nmbgmr_site/`), the templates in
`image/templates/`, the config in `image/invenio.cfg`, and the scripts in `scripts/`.

### 2.1 Finding publications

**Front page** (`/`). Everything on one 1440x900 screen without scrolling: a search box, a
numbers strip (records, share on the map, PDFs searchable by full text, years covered), and
three panels: series with counts (plus Map search, "Look up a place" and a county filter),
topics with descriptions (plus a Data & live data services entry), and recently published
with covers. Numbers are rendered on the server and cached for 10 minutes; the page still
loads, without numbers, if search is down. Redesigned from a staff reviewer's comments.

**Full-text search.** The importer extracts each PDF's text page by page and stores it
compressed beside the files. Search queries it at a lower weight than title and abstract, so
reports *about* a term rank above ones that only mention it. Results show the matching
passage ("In the PDF: ...") and clicking it opens the PDF at that page
(`/nmbgmr/goto/<id>`). A search for "Abo Formation" finds 160 records, most of which only
mention it inside the report.

**Map search** (`/map-search`). Draw an area or use the current view, optionally with
keywords. Records whose region touches or lies within it are listed and outlined, colored by
series; series chips act as legend and filter, with a year range. Overlays from the Bureau's
map portal: state geologic map (1:500,000), counties, 7.5' quadrangles; satellite and topo
basemaps. Reports located only by county are labeled "approximate" and outlined on hover.
Answers in under a second. Backed by a public API, `GET /api/nmbgmr/map-search`
(bbox, intersects/within, keywords, series, years, precision, paging up to 500).

**What do we know about this place?** (`/place?lat=..&lon=..`). For any point: the geologic
unit at the surface, county and quadrangle, the nearest wells within 10 km with the latest
depth to water and a hydrograph (from the NM Water Data Initiative's Weaver API), the maps
covering the spot and the reports about the area. Reached from map search, the front page,
and every record's region map. `/place/report` is a printable one-page version (letter size,
save as PDF).

**Ask the library** (`/ask`, signed-in users). Plain-language questions answered by Google
Gemini on Vertex AI, inside the Bureau's own Google Cloud project, with no outside AI account
or API key. Gemini plans a search, the normal records search runs it (same permissions as the
site), and Gemini answers from the best passages only, citing each statement as [n]; each
citation opens the PDF at its page. It says so when the passages don't answer the question.
Capped at 500 questions/day site-wide and 30/hour per account. Questions are logged without
the user's identity.

**Catalog browsing.**

- `/series` and `/series/<slug>`: each series as a cover grid in number order, the way GeoInfo
  lists them.
- `/authors` (A-Z with counts, refreshed in the background) and `/authors/<name>`: an author's
  publications, years, series and co-authors. Author names everywhere link here.
- Record pages step to the previous / next number in the series.
- Sort by series number in search and community pages.

**Covers.** Publications with no cover image get one rendered from the title page of their
main PDF, stored beside the files (not as a record file). Used on series pages, search
results and the front page.

### 2.2 The record page

- **Sidebar "NMBGMR publication" box**: series and number, scale, counties and quadrangles
  (each a search link), previous/next in the series, print editions with format, code and
  ISBN, and *Order a print or CD/DVD copy* (bookstore link).
- **Region-of-interest map** (satellite/topo) with "What else do we know about this place?".
  County-level regions are drawn dashed and labeled approximate.
- **File labels in plain language**: Map sheet, Report, Plate 2, ArcGIS Pro map package.
- **View the map sheet full screen** for maps; pdf.js zooms vector maps crisply.
- **Citation box near the top** of the main column.
- **Related publications**: other records covering the same quadrangle(s), then the same
  county(ies).
- **Groundwater since publication**: on hydrogeology and data records with a region, the wells
  inside it, the median change in depth to water since the publication year, and small
  hydrographs with the publication date marked (Weaver API; loads when scrolled into view).
- Views and downloads are hidden until there are some.

### 2.3 Publications and their data

- **Supplemental datasets**: datasets that a GeoInfo publication page links in the NMBGMR
  Data Repository become their own dataset records (files, description, authors, location),
  linked both ways (*is supplement to* / *is supplemented by*). Six so far, e.g. Bulletin
  162's water-level tables.
- **Data & Web Services community**: those datasets plus metadata-only records for the
  Ocotillo OGC API and the Weaver API, so live data services are citable and findable next
  to the publications.

### 2.4 Content brought over from GeoInfo

`scripts/seed_geoinfo.py` imports the Bureau's publication catalog from GeoInfo. Re-running it
never duplicates records. Per publication it brings over:

- title, authors (editors get the *editor* role), year, abstract, DOI, series and number,
  physical description, ISBNs, files (with captions and GeoInfo's last-modified dates), the
  cover, the bookstore link and print editions;
- map footprints, quadrangles and counties from the Bureau's map portal (maps.nmt.edu);
- county-level regions for reports, from the counties they name; 167 reports were located
  from the counties their PDF text keeps naming;
- the report's own abstract from the PDF where GeoInfo had none (36 records);
- relations: *supersedes / superseded by*, companion volumes, co-publishers (e.g. NMGS),
  volume authors as contributors, STATEMAP funding;
- the rights statement "In Copyright - Educational Use Permitted", worded from GeoInfo's
  copyright page;
- the communities, with logos, about pages and curation policies.

Maintenance modes, all with `--dry-run`: refresh metadata (`--update`), backfill full text,
merge author spellings (`--normalize-authors`), tidy metadata (Map type, county subjects,
known GeoInfo errors), set rights, remove duplicates and stray drafts. The full catalog runs
inside the cluster as a Kubernetes Job (`scripts/run_import_job.sh`) that survives pod loss.

**Parity check** (`scripts/parity_check.py`): compares every GeoInfo publication with the
repository and writes an interactive HTML report: coverage per series, missing and duplicate
records, title/year/author differences, and a stated reason for every difference, with
filters, side-by-side comparison and CSV export.

### 2.5 Staff and administration tools

- **Usage dashboard** (`/usage`, signed-in users): monthly views and downloads, totals by
  series and county, most viewed and downloaded records (all time and last 30 days), and Ask
  questions per day. Administrators also see the latest questions (no user, 30 days).
  `/usage.csv` exports every publication's all-time counts.
- **Bookstore registration in Lightspeed** (`/nmbgmr/lightspeed`, administrators): register a
  publication for sale in the bookstore's Lightspeed Retail inventory from the record page,
  one item per format, SKU from series and number (`OF-GM-318`, `OF-GM-318-CD`). Existing
  items with the same SKU are linked, not duplicated, and the items are stored on the record.
  Off by default; a **demo mode** shows the whole flow without a Lightspeed account.
- **Staff guide on the site** (`/help/guide`, signed-in users): roles, workflows for
  publishing, revisions, supplemental data, curation, administration, importer and statistics,
  with screenshots regenerated by a script (`scripts/docs_screenshots.js`).
- **Static pages**: About, Deposit policy, Terms of use, Privacy policy, How to cite, API &
  data access (`/help/api`). Terms, privacy and deposit policy are drafts for Bureau review.
- **Statistics repair scripts**: `stats_check.sh` (where counts stop, `--fix`),
  `stats_mapping_fix.sh`, `stats_reset_downloads.sh`; `edit_progress.py` for the progress of
  long in-place edits.

### 2.6 Custom metadata fields

Defined in `image/invenio.cfg`; shown in the upload form and on record pages. Series and
County are search facets.

| Field | Type | What it holds |
|---|---|---|
| `nmbgmr:series` | fixed list | Open-file Report, Bulletin, Circular, Memoir, Open-file Geologic Map, ... |
| `nmbgmr:number` | keyword | Number within the series (a hidden numeric copy keeps sorting right) |
| `nmbgmr:physical_description` | text | "79 pp., 7 figs., 10 plates" |
| `nmbgmr:revision_date` | EDTF date | Last revised |
| `nmbgmr:counties` | list of the 33 NM counties | |
| `nmbgmr:quadrangles` | list | USGS 7.5' quadrangle names |
| `nmbgmr:scale` | integer | 24000 for 1:24,000 |
| `nmbgmr:region_of_interest` | geo_shape polygon | Drawn on a map in the form, or picked from quadrangles/counties; drives map search; mirrored to the standard locations so DataCite and OAI-PMH get it |
| `nmbgmr:region_precision` | keyword | `footprint` or `county` (approximate) |
| `nmbgmr:fulltext` | search index only | PDF text; never stored on the record |
| `nmbgmr:print_editions` | list | Bookstore formats, product code, ISBN |
| `nmbgmr:lightspeed_items` | list | Lightspeed items registered for the record (administrators) |

### 2.7 Infrastructure

| Piece | How it runs |
|---|---|
| Web, Celery workers, scheduler | GKE Autopilot, regional, private nodes |
| Database | Cloud SQL for PostgreSQL 16, private IP, point-in-time recovery |
| Cache and sessions | Memorystore for Redis |
| Search | OpenSearch, in-cluster |
| Queue | RabbitMQ, in-cluster |
| Files | Cloud Storage via S3 API, signed download URLs |
| HTTPS | GKE Gateway, global load balancer, Google-managed certificate |
| Secrets | Secret Manager |
| AI (Ask) | Vertex AI Gemini, called with the pods' own identity (no key) |

- Everything is Terraform in this repo, split into bootstrap, platform and app stacks.
  A throwaway test instance comes up in a fresh GCP project from Cloud Shell in about an hour
  (plus up to an hour for the HTTPS certificate).
- `scripts/deploy.sh` builds the image on Cloud Build and deploys it by tag.
- `dev/` runs the whole site locally in Docker Compose, so design changes are tried before
  they go live.
- CI runs `terraform fmt`, `validate` and `tflint` on every PR; `nmbgmr_site` has unit tests.

---

## Part 3. Gaps and open decisions

| Item | Effect today | What it needs |
|---|---|---|
| Temporary address (`*.sslip.io`) | Links and harvesters use an IP-based name | A Bureau hostname and DNS from NMT IT; then DataCite landing URLs updated |
| No single sign-on (NMT Microsoft, ORCID) | Local passwords created by an administrator | Configure external login |
| No outgoing e-mail | No sign-up confirmation, no review or comment notifications | An SMTP/relay service |
| Hand-uploaded records | No full text or generated cover | Extend extraction to uploads, or run the backfill |
| Scanned PDFs without a text layer | Not full-text searchable | OCR and publish a new version |
| 163 records without a location, 129 with a generated summary | Missing from the map; weaker descriptions | Staff metadata review |
| OpenSearch has no snapshots | A lost index is rebuilt from the database, slowly | Snapshots, or managed OpenSearch |
| Terms, privacy and deposit policies | Drafts | Bureau review |
| Lightspeed integration | Demo mode only | Lightspeed API client and a one-time connect |
| Scope at launch | | Publications only, or the rest of the GeoInfo Data Repository too? |
| Ownership and operations | | Who maintains it; backups verified; monitoring; cost from GCP billing |
