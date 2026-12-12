# invenio-infra

Infrastructure as code for running [InvenioRDM](https://inveniordm.docs.cern.ch/) on Google Cloud.

Terraform provisions the GCP platform, then installs InvenioRDM with the upstream
[helm-invenio](https://github.com/inveniosoftware/helm-invenio) chart.

**Using the repository** (finding things, depositing, curating, administration, importer runs):
see the staff guide, [`image/app_data/guide/inveniordm-guide.md`](image/app_data/guide/inveniordm-guide.md),
also on the site at `/help/guide` for signed-in users (linked in the footer after login).

## Architecture

| Component | Runs on |
|---|---|
| Web (uWSGI + nginx), Celery workers, beat | GKE Autopilot (regional, private nodes) |
| PostgreSQL | Cloud SQL for PostgreSQL 16, private IP, PITR backups |
| Redis (cache, sessions) | Memorystore for Redis, private service access |
| OpenSearch | In-cluster (Bitnami subchart) |
| RabbitMQ | In-cluster (Bitnami subchart) |
| Record files | Cloud Storage bucket via its S3-compatible API (invenio-s3, HMAC key); downloads via signed URLs |
| HTTPS | GKE Gateway → global external Application LB, Certificate Manager managed cert, static IP |
| Secrets | Secret Manager (DB password) → Kubernetes Secret |
| Images | Artifact Registry (`<region>-docker.pkg.dev/<project>/invenio`) |
| Egress | Cloud NAT |
| AI answers ("Ask the library") | Vertex AI (Gemini), called by the web pods with their own identity (Workload Identity, no key) |

## Layout

```
bootstrap/            One-time: enable APIs, create the Terraform state bucket (local state)
modules/
  network/            VPC, subnet with pod/service ranges, Cloud NAT, private service access
  gke/                GKE Autopilot cluster (Gateway API, Filestore CSI)
  cloudsql/           Cloud SQL Postgres, database, user, password in Secret Manager
  memorystore/        Memorystore Redis
envs/prod/
  platform/           GCP resources (state prefix: prod/platform)
  app/                Kubernetes resources and the Helm release (state prefix: prod/app)
image/                NMBGMR InvenioRDM instance image (config, theme, templates, static pages,
                      and the nmbgmr_site package: map search, full text, catalog, Ask, place pages,
                      bookstore/Lightspeed)
scripts/
  check.sh            the one verification command (tests, fmt, validate, tflint); CI runs it
  ci_tfvars.sh        push/pull the gitignored tfvars to/from Secret Manager, where CI reads them
  ci_plan.sh          terraform plan for the CI workflows (job summary, changed=true|false)
  deploy.sh           build the image, set image_tag, terraform apply (CI does this on merge)
  build_image.sh      Cloud Build image build (prints the tag)
  seed_geoinfo.py     GeoInfo importer and maintenance modes (see Sample data from GeoInfo)
  envfile.py          loads INVENIO_URL/INVENIO_TOKEN from <repo>/.env for the scripts (.env.example)
  seed_bibliography.py  Bibliography of New Mexico Geology: harvest from GeoInfo, import as
                      citation-only records (docs/nm-geology-bibliography.md); tests in scripts/tests/
  seed_photoarchive.py  Photo & Document Archive (photoarchive.nmt.edu) importer
                      (docs/photoarchive-migration.md); tests in scripts/tests/
  import_metadata.py  drafts from DOIs (DataCite) or MARCXML, in bulk (see Metadata import)
  run_import_job.sh   run seed_geoinfo.py in the cluster as a Kubernetes Job
  parity_check.py     GeoInfo vs Invenio comparison as an interactive HTML report
  edit_progress.py    progress, rate and time left of a running in-place edit (--tidy-metadata, ...)
  stats_check.sh      where view/download counts stop; --fix pushes them through
  stats_mapping_fix.sh  stats indexes missing fields the code writes (strict_dynamic_mapping_exception); --apply adds them
  stats_reset_downloads.sh  clear all download counts (previews and importer fetches were counted); --apply
  reinit_instance.sh  wipe and re-initialize a test instance
  filestore_cleanup.sh  remove the old Filestore volume (one-off)
  community_logos/    community logo sources and PNGs
  docs_screenshots.js regenerate the guide's screenshots (image/app_data/guide/screenshots/README.md)
image/app_data/guide/ staff guide (Bureau workflows on InvenioRDM), served at /help/guide;
                      screenshots/ holds the generated images and shots.json, the list that produces them
docs/                 software-factory.md (CI/CD and the coding agent: how changes reach production);
                      demo presentation outline; photoarchive-migration.md (field mapping, plan);
                      design-system-adoption.md (DSDS vs Semantic UI); mockups/
                      authentik-login.md (log in with Authentik: provider settings, roles)
                      nm-geology-bibliography.md (author pages' "Published elsewhere", the bibliography import)
```

The platform and app layers are separate stacks on purpose: the Kubernetes and Helm
providers need a running cluster, so they shouldn't share a plan with the resources that
create it. The app stack reads platform outputs through `terraform_remote_state`.

To add another environment later, copy `envs/prod` to `envs/<name>` and change the
state prefixes and tfvars.

## Quick test deploy (Cloud Shell)

For a throwaway test you need only a GCP project with billing enabled. No DNS is needed:
the site comes up at `https://<ingress-ip-with-dashes>.sslip.io` with a real certificate.
[Cloud Shell](https://shell.cloud.google.com) has `gcloud`, `terraform` and `kubectl` preinstalled.

```bash
git clone https://github.com/DataIntegrationGroup/invenio-infra.git && cd invenio-infra
export PROJECT_ID=your-gcp-project-id
gcloud config set project $PROJECT_ID

# 1. bootstrap (APIs + state bucket)
cd bootstrap
echo "project_id = \"$PROJECT_ID\"" > terraform.tfvars
terraform init && terraform apply

# 2. platform (~20-25 min, mostly Cloud SQL + GKE)
cd ../envs/prod
echo "bucket = \"$PROJECT_ID-tfstate\"" > backend.hcl
cd platform
sed "s/your-gcp-project-id/$PROJECT_ID/" test.tfvars.example > terraform.tfvars
terraform init -backend-config=../backend.hcl && terraform apply

# 3. image (~15-25 min on Cloud Build), from the repo root; note the printed tag
cd ../../.. && scripts/build_image.sh && cd envs/prod/platform
IMAGE_TAG=...   # the tag printed above

# 4. app (first install runs the init job: tables, indices, fixtures)
cd ../app
printf 'state_bucket = "%s-tfstate"\nimage_tag = "%s"\ninvenio_init = true\n' $PROJECT_ID $IMAGE_TAG > terraform.tfvars
terraform init -backend-config=../backend.hcl && terraform apply
terraform output url
```

The certificate takes 15-60 minutes to go active after the app apply. Until then, HTTPS fails with an SSL error.

If the first install didn't complete (so the post-install init job never ran),
run the chart's init commands once from a worker pod:

```bash
kubectl -n invenio exec deploy/invenio-worker -- bash -c 'invenio db create && invenio index init && invenio index queue init purge && invenio files location --default default-location "$(invenio shell --no-term-title -c "print(app.instance_path)")/data" && invenio roles create admin && invenio access allow superuser-access role admin'
```

Load vocabularies and other fixtures (resource types, languages, ...) needed by the upload form:

```bash
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records fixtures
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm fixtures
```

The `names` vocabulary holds the repository's own authors instead, so the deposit form
suggests them as creators: `scripts/build_names_vocabulary.sh` (counts) and `--apply` add every
person credited on a published record (id `nmbgmr-<family>-<given>`, with any ORCID the records
carry); re-run it after imports, and add `--prune` to drop entries it made for people no longer
on any record. Entries added any other way are left alone.
Since December 2026 each publish also updates the entries of the record's people (a task after
the commit, `image/site/nmbgmr_site/names.py`): an ORCID or affiliation entered once is offered
on the next record. The build script is still how to backfill and prune.

### Subject vocabularies

The deposit form's *Keywords and subjects* field suggests terms from the `subjects` vocabulary,
by scheme (`image/app_data/vocabularies.yaml`):

- **NMBGMR**: the Bureau's geology and water terms, `image/app_data/vocabularies/subjects_nmbgmr.yaml`
  (curators keep it; ids never change once used).
- **LCSH**: a starter set of Library of Congress headings. `python3 scripts/lcsh_subset.py`
  fetches the headings that start with its seed terms from id.loc.gov into
  `subjects_lcsh.yaml`; review the diff, commit, then uncomment the LCSH scheme in
  `vocabularies.yaml` (a scheme loaded while its file is empty counts as loaded).

After a new image is deployed, load schemes that aren't in the database yet with
`kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records fixtures` (it skips the
ones already loaded). Commodities are a pick list in the form, not a vocabulary:
`image/app_data/vocabularies/commodities.yaml`, read when the image starts.

`image/app_data/vocabularies.yaml` keeps InvenioRDM's demo `names` vocabulary out: 6,585
sample ORCID profiles, offered as creators in the deposit form. It is created empty. On an
instance that loaded it before, `scripts/remove_demo_vocabularies.sh` (counts) and `--apply`
(deletes) remove the entries. Never use `invenio vocabularies delete --all` on a generic
vocabulary (e.g. `code:programmingLanguages`): it deletes every generic vocabulary.


Create an admin user (the init job creates an `admin` role with superuser access):

```bash
gcloud container clusters get-credentials invenio-prod --region us-west3
kubectl -n invenio exec deploy/invenio-web -c web -- invenio users create you@example.edu --password 'change-me-123' --active --confirm
kubectl -n invenio exec deploy/invenio-web -c web -- invenio roles add you@example.edu admin
```

Tear down (stop the bill):

```bash
cd envs/prod/app && terraform destroy
cd ../platform && terraform destroy
```

Running costs are mostly Cloud SQL and the GKE pods; record files in Cloud Storage cost a few cents per GB-month (no fixed-size volume).

## Instance image

The app runs the NMBGMR image built from `image/` (see `image/README.md`): InvenioRDM 14
(`pyproject.toml`/`uv.lock` from demo-inveniordm 14.1.0) plus our `invenio.cfg`, LESS theme,
templates, static pages, logos and the `nmbgmr_site` package (map search). Build it with Cloud
Build and deploy by tag:

```bash
scripts/deploy.sh      # build (~15-25 min), set image_tag in terraform.tfvars, terraform apply
```

It stops at the first failure, so a failed build leaves `terraform.tfvars` alone. By hand:
`scripts/build_image.sh` prints `image_tag = "..."`; put that in
`envs/prod/app/terraform.tfvars` and `terraform apply` in `envs/prod/app`.

After deploying a new image, load content that lives in the database:

```bash
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records custom-fields init   # new custom fields
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm pages create --force           # static pages
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records add-to-fixture resourcetypes  # image/app_data/vocabularies (the "Map" type)
python3 scripts/seed_geoinfo.py --communities-only                                          # community pages/logos
```

`--force` resets pages to the files in `image/app_data/pages/`, discarding edits made in the
administration panel.

Major InvenioRDM upgrades need each version's migration
([upgrade guides](https://inveniordm.docs.cern.ch/releases/)). On a test instance it's simpler
to wipe and re-initialize after deploying:

```bash
scripts/reinit_instance.sh you@example.edu   # prompts; DESTROYS all records/users/communities
python3 scripts/seed_geoinfo.py --count 20   # repopulate
```

## Map search

`/map-search` (in the main menu) finds records by location: draw an area or search the current
map view, optionally with keywords; records whose region of interest touches (or lies within) it
are listed and outlined. It's backed by `GET /api/nmbgmr/map-search?bbox=minLon,minLat,maxLon,maxLat`
(`relation=intersects|within`, `q`, `series`, `year_from`, `year_to`, `files=1`,
`precision=all|footprint`, `layers`, `sort`, `page`, `size` up to 500), which runs the normal
records search with an OpenSearch `geo_shape` filter, so access permissions apply as usual.
Series and layers are applied as a `post_filter`, so the response's `counts` (per series, per
layer) cover everything in the area and the Layers panel can show what a switched-off layer
would add. `counties=` narrows to records naming any of those counties. The map itself is drawn
from `GET /api/nmbgmr/map-features` (same parameters, no paging): every matching footprint and
archive point (newest first, up to 5,000) plus, for county-level records, a count per county,
so the map shows the whole result while the list pages through it 50 at a time. County-level
records appear on the map as one dashed marker per county with its count; clicking one adds a
County filter. Documented for users at `/help/api`.

The page (mocked up in `docs/mockups/map-search-controls.html`) has one toolbar: keywords, the
search area as a three-way choice (All of NM, Map view, Draw a box; touching or inside) and a
Filters popover (years with presets, county-level locations, has files). Each active filter is a
removable pill, and the whole search lives in the URL query string, so "Copy link" shares it and
the back button steps through searches. On the map: a collapsible Layers panel (series and
archive layers as swatch + count + switch, basemap thumbnails, reference overlays with an opacity
slider), a draw-box tool (key `B`, `Esc` cancels), zoom to results, a "Search this map view"
button after the user pans, and a legend. Results have sort, CSV / GeoJSON export (first 500,
built in the browser from the same API) and hover actions (zoom to, place page).

Footprints are colored by series; the series rows in the Layers panel double as legend and
filter. Only the main series get their own color (`NMBGMR_MAP_SERIES_COLORS` in `invenio.cfg`,
seven at most so the hues stay distinguishable on imagery); the rest share a warm grey and are
grouped under "More series", with one switch for the group (half-on when only some are on). Overlays from the NMBGMR map portal (state geologic map 1:500,000, counties, 7.5'
quadrangles) are drawn from its ArcGIS `export` endpoint. Reports, bulletins and circulars
have no mapped footprint, so the importer gives them a **county-level** region (the outline of
the counties they name, `nmbgmr:region_precision = county`). Map search lists those with an
"approximate" label and outlines them only on hover, statewide too (the "County-level
locations" switch in Filters alone hides them, so All of NM and an area drawn around the state
give the same count). Record
pages draw county-level regions dashed, with a note.

## Full-text search

The importer extracts the text of each PDF (pypdf in the image; pdftotext if installed) and
sends it to `PUT /api/nmbgmr/fulltext/<id>` (admins only). It's stored gzipped in the files
bucket (`nmbgmr-fulltext/<id>.txt.gz`), not in the record, and added to the record's search
document as `custom_fields.nmbgmr:fulltext` when it's indexed (`nmbgmr_site/fulltext.py`). The
records search queries it (at lower weight than title/abstract) and leaves it out of results,
so a search for a formation, well or place finds reports that only mention it inside. Scanned
PDFs without a text layer contribute nothing (no OCR).

Text is sent page by page; a page map (`nmbgmr-fulltext/<id>.pages.json`) records where each
file and page starts. The "In the PDF:" passages on search results link to
`/nmbgmr/goto/<id>?text=...`, which finds the passage's page and opens the PDF previewer there
(`#page=N`). Text imported before page maps existed is re-extracted by
`scripts/run_import_job.sh --update --fulltext` (until then the passages open the record page).

## Ask the library (Gemini on Vertex AI)

`/ask` answers plain-language questions from the publications (`nmbgmr_site/ask.py`). It is
for **signed-in users only**: anonymous visitors opening `/ask` are sent to the login page (and
back), the API answers them 401, and the menu, home-page and footer links are shown only after
login.

1. Gemini turns the question into a search plan: names that must appear ("Socorro", "Abo
   Formation") and concepts in the words reports use ("depth to water" for "how deep").
2. The records search (same permissions as the site) runs it over titles, abstracts and PDF
   text, ranking publications *about* a named place above ones that only mention it; if that
   finds too little it falls back to the question's own words. If the planned query is
   rejected, the reason is logged and the word search is used.
3. Gemini gets only the best passages, numbered, and must cite them as [n]; each citation
   opens the PDF at its page. It says so when the passages don't answer the question.

Both Gemini calls run at a low thinking level; a typical answer takes 6-15 s, and the load
balancer allows the web service 120 s (`GCPBackendPolicy` in `envs/prod/app/gateway.tf`). The pods call the Vertex AI REST API with their own identity (GKE Workload
Identity), so there is no API key: `envs/prod/app/ask.tf` enables `aiplatform.googleapis.com`
and grants the namespace's `default` Kubernetes service account `roles/aiplatform.user`.

- `ask_enabled` (default true), `ask_daily_limit` (default 500 questions/day) in
  `envs/prod/app/terraform.tfvars`; 30 questions/hour per account (`NMBGMR_ASK_HOURLY_LIMIT`).
- Models are tried in order (`NMBGMR_ASK_MODELS` in `image/invenio.cfg`, or `ask_models` in
  tfvars); the first one the project can use is kept. Pin one with
  `ask_models = ["gemini-2.5-flash"]`.
- Each question is logged (model, time split into plan/search/answer, passages, cited, token
  counts, the search plan), without the user's identity; the privacy policy says so:
  `kubectl -n invenio logs -l app.kubernetes.io/component=web --tail=-1 --prefix | grep "nmbgmr ask"`
  (all web pods), or `kubectl -n invenio logs deploy/invenio-web | grep "nmbgmr ask"` (one pod).

## What do we know about this place?

`/place?lat=..&lon=..` (`nmbgmr_site/place.py`): the geologic unit at the surface, county and
7.5' quadrangle (NMBGMR map portal), the nearest wells within 10 km with the latest depth to
water and a hydrograph (Weaver API, `nm_waterlevels_summary` / `nm_waterlevels_timeseries`),
the maps covering the spot and the reports about the area. Reached by clicking map search,
from "What else do we know about this place?" under a record's region map, or by clicking the
place map itself. The "Find a place" box above the map takes `lat, lon` (handled in the browser)
or an address / place name, geocoded by OpenStreetMap Nominatim (bounded to New Mexico; one
request per submit, never as-you-type, per Nominatim's usage policy; `connect-src` in
`invenio.cfg` allows it). Under the map: Satellite / Topographic / Shaded relief basemaps (USGS
National Map) and the geologic-map overlay; the choice is kept in `localStorage`, since every
click on the map reloads the page.

`/place/report?lat=..&lon=..` is the same as a printable one-page report (letter; save as PDF
from the print dialog, `?print=1` opens it). It is standalone HTML
(`nmbgmr_site/templates/semantic-ui/nmbgmr_site/place_report.html`), with the map drawn from
static ArcGIS `export` images rather than MapLibre, because WebGL canvases often print blank.
The water-level code it shares with record pages is `image/static/nmbgmr/water.js`.

**Groundwater since publication** (`templates/nmbgmr/water_now.html`, `nmbgmr_site/water.py`):
record pages in `nm-hydrogeology` or `nmbgmr-data` with a region of interest show the wells
inside the region (Weaver `nm_waterlevels_summary`), the median change in depth to water since
the publication year, and small hydrographs with the publication date marked. It is fetched
by the browser only when the section scrolls into view.

## Usage dashboard

`/usage` (signed-in users; footer link) for managers:
- monthly views and downloads, from the daily `stats-record-view-*` / `stats-file-download-*`
  aggregates (`unique_count`);
- totals by series and county, and the most viewed and downloaded records (all time from the
  records index's `stats.all_versions`, last 30 days from the aggregates);
- Ask questions per day, from a counter `ask.py` keeps in Redis for about 13 months.

Administrators also see the latest questions (text and time, no user, 30 days, as the privacy
policy says). `/usage.csv` exports every publication's all-time counts (`nmbgmr_site/usage.py`).

## Usage statistics, rights, policies

- **Views and downloads** go RabbitMQ queue -> event index -> daily aggregates -> the record's
  search document, driven by celery beat. `scripts/stats_check.sh` shows where they stop;
  `scripts/stats_check.sh --fix` makes a test view and runs every step at once. If that fails with
  `strict_dynamic_mapping_exception` (an index created from an older template, missing a
  field such as `is_machine`), `scripts/stats_mapping_fix.sh --apply` adds the missing fields
  and stores the current templates. Record-page previews and the importer's own PDF fetches are not counted as
  downloads (`RDM_STATS_EXCLUDE_PREVIEW_FILE_DOWNLOAD_EVENTS`, `nmbgmr_site/stats.py`);
  `scripts/stats_reset_downloads.sh --apply` clears the counts recorded before that.
- **Rights:** Bureau publications and GeoInfo datasets carry "In Copyright - Educational Use
  Permitted" (rightsstatements.org), worded from GeoInfo's copyright and permissions pages.
  New imports get it; for existing records: `python3 scripts/seed_geoinfo.py --set-rights`
  (`--dry-run` first).
- **Policies:** `/policies/terms` and `/policies/privacy` (image/app_data/pages; drafts for the
  Bureau to review). After deploying: `invenio rdm pages create --force`.

## Publication catalog

- `/series`, `/series/<slug>`: each series as a cover grid in number order (front-page series
  cards link here); record pages show previous/next in the series. `/series` groups the series
  by kind, each card fanning three of its covers: the most colorful of a sample of 24 (pictures
  and maps over typeset title pages), re-picked every 6 hours by the Celery task
  `refresh_series_fans` and cached; until it first runs the cards show each series' first covers.
- `/authors/<name>`: an author's publications, years, series and co-authors; author names
  across the site link here. Under the covers, **Published elsewhere** lists the author's
  other work from the Bureau's Bibliography of New Mexico Geology (GeoInfo, looked up live and
  cached a day; `GET /api/nmbgmr/author-works?name=`), with DOI or publisher links, minus what
  the catalog already holds (docs/nm-geology-bibliography.md).
- Search results show cover thumbnails and the matching PDF passages; record pages label
  files (map sheet, report, plate, ArcGIS package), put the citation box near the top, and
  for maps offer "View the map sheet full screen" (pdf.js zooms vector maps crisply).
- Front page: "Recently published" by publication date.
- Covers: publications without a cover image get one rendered from the title page of their
  main PDF (pypdfium2, in the import job), stored beside the record files
  (`nmbgmr-covers/<id>.jpg`, `PUT/GET /api/nmbgmr/cover/<id>`), not as a record file. Used by
  series pages, search results and the front page; `--no-covers` skips rendering.
- Supplemental data: datasets that GeoInfo publication pages link in the NMBGMR Data
  Repository become dataset records (files, description, the publication's authors and
  location), linked both ways (`issupplementto` / `issupplementedby`). The importer does this
  by default (`--no-supplements` skips it).

## Bibliography of New Mexico Geology

`scripts/seed_bibliography.py` (proof of concept) brings the Geologic Information Center's
bibliography of New Mexico geology into the repository. `harvest` reads GeoInfo's
bibliography search into a JSON Lines file, by year range or for one author. `import` creates
the **Bibliography of New Mexico Geology** community (`nm-geology-bibliography`) and files every
citation in it. Bureau publications the catalog already has are added as they are; everything
else becomes a metadata-only **citation-only** record carrying `nmbgmr:bibliography`. Those
records are left out of the front-page numbers, "recently published" and `/authors`, and are
listed under "Published elsewhere" on author pages. GeoInfo's search form caps each search at
500 results, so the busiest years can't be harvested completely; a complete copy needs an
export of GeoInfo's database. Field mapping, limits and next steps:
[`docs/nm-geology-bibliography.md`](docs/nm-geology-bibliography.md).

## Data & Web Services community

`scripts/seed_geoinfo.py --data-services` creates (or refreshes) the **Data & Web Services**
community and metadata-only records for the Bureau's live data services: the **Ocotillo OGC
API** (`ocotillo-api.newmexicowaterdata.org/ogcapi`, CC-BY 4.0) and the **Weaver API**
(`weaver-api.newmexicowaterdata.org`, the Data Integration Engine's integrated water data),
and files the supplemental datasets into it. New supplemental datasets are added to it on
import.

## Metadata import (DOI, MARCXML)

InvenioRDM exports DataCite and MARCXML but has no import for either (its REST API takes only
its own JSON and RO-Crate), so the site adds one. `nmbgmr_site/metadata_import.py` maps both
to Invenio's JSON; two ways in use it:

- **+ > Import metadata** (`/uploads/import`, signed-in users): a DOI, or a MARCXML file of up
  to 50 records. Each record becomes a draft owned by the person importing it, optionally
  filed for a community's review. The page then links each draft in the upload form, where
  the depositor checks it, adds files and submits it for review. Nothing is published there.
- `scripts/import_metadata.py`, for lists of DOIs and large catalog exports (`--dry-run`
  prints the drafts; `--community` files them for review; `--submit` submits them too).

A DOI is looked up in DataCite's REST API, then by doi.org content negotiation (which answers
in the same DataCite JSON for Crossref DOIs), so the pod needs outbound HTTPS to
`api.datacite.org` and `doi.org`. MARCXML can be a record, a collection or an OAI-PMH
response. What is mapped: title and other titles, creators and contributors (ORCID, ROR,
affiliations, MARC relator "editor"), publication and other dates, publisher, resource type
(DataCite `resourceTypeGeneral`, MARC leader, 502, 655, 773, or an InvenioRDM export's 980),
description and notes, subjects, language, DOI (as an external DOI) and other identifiers,
related identifiers, rights (Creative Commons and a few SPDX licences as vocabulary entries,
anything else as text), funding, sizes, formats, version, and for the Bureau's own
publications the series and number. Places become `metadata.locations`; a DataCite
`geoLocationBox` or MARC 034 becomes the map-search region, and New Mexico counties named in
the subjects (`Socorro County (N.M.)`) fill `nmbgmr:counties`. A DOI that a published record
already has is not imported again. Drafts are metadata-only by default, so they save without
files; untick *Metadata-only record* in the form to upload them.

## DOIs and OAI-PMH

The Bureau registers its own DOIs (10.58799/...) with DataCite. Records carry them as
externally managed DOIs (`pids.doi`, provider `external`): shown on the record page and in
citations, exports, OAI-PMH and Google Scholar tags. Nothing is minted here
(`DATACITE_ENABLED = False`); the DOI field is optional in the upload form.

OAI-PMH: `/oai2d` (e.g. `?verb=Identify`, `?verb=ListRecords&metadataPrefix=oai_dc`). The
contact shown to harvesters is `contact_email` in `envs/prod/app` (default
data-services-nmbg@nmt.edu).

## Bookstore (Lightspeed)

`/nmbgmr/lightspeed` (administrators; `image/site/nmbgmr_site/lightspeed.py`) registers
publications for sale in the bookstore's Lightspeed Retail (R-Series) inventory, so a new map
isn't typed into Lightspeed by hand. One item per format (`NMBGMR_LIGHTSPEED_FORMATS`), SKU from
series and number (`OF-GM-318`, `OF-GM-318-CD`); an existing item with the SKU is linked rather
than duplicated. The items are written back to the record as `nmbgmr:lightspeed_items`
([{sku, item_id, format, registered}]) and shown to administrators on the record page.
`KeepLightspeedItemsComponent` keeps that field when a record is saved from the upload form,
which doesn't know it. Staff steps: guide section 9, *Bookstore*.

Off by default. **Demo mode** shows the whole flow without a Lightspeed account: in
`terraform.tfvars` set `lightspeed_enabled = true` and `lightspeed_demo = true`, deploy, and run
the `custom-fields init` in step 4 below. The pages then work against a stand-in Lightspeed kept
in Redis (made-up item numbers from 900001; nothing is sent anywhere), and the items they link
are marked `demo` on the record. When demo mode is turned off, those are ignored and replaced
by the real ones on the next registration. No secrets are created in demo mode.

To turn it on for real:

1. In Lightspeed, register an API client with redirect URI
   `https://<hostname>/nmbgmr/lightspeed/callback` and scope `employee:inventory`.
2. `terraform.tfvars` (app stack): `lightspeed_enabled = true`, `lightspeed_client_id = "..."`,
   optionally `lightspeed_category_id` and `lightspeed_item_url`; `scripts/deploy.sh`. This
   creates the secrets `lightspeed-client-secret` and `lightspeed-refresh-token` and lets the
   pods use them (`envs/prod/app/lightspeed.tf`).
3. Add the client secret (it never passes through Terraform state):
   `printf %s 'SECRET' | gcloud secrets versions add lightspeed-client-secret --data-file=-`
4. Map the new custom field:
   `kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records custom-fields init -f nmbgmr:lightspeed_items`
5. As an administrator: `/nmbgmr/lightspeed` > **Connect Lightspeed**.

Lightspeed may replace the refresh token every time it is used, so the app stores each new one
as a version of `lightspeed-refresh-token` and destroys the one it replaces; the access token
is shared between pods through Redis. If the authorization is lost or revoked, the page says
so and an administrator connects again. Locally (`dev/`) set `NMBGMR_LIGHTSPEED_CLIENT_ID` and
`NMBGMR_LIGHTSPEED_CLIENT_SECRET`; the refresh token is then kept in Redis.

The Lightspeed client (`lightspeed_client.py`) has no Invenio imports and its own tests:
`cd image/site && python3 -m unittest discover -s tests`.

## Related publications

Record pages list other publications covering the same quadrangle(s), then the same
county(ies), in a sidebar box (`image/templates/nmbgmr/sidebar_facts.html`).

## Front page

`image/templates/nmbgmr/frontpage.html`: search, a strip of numbers, then three panels that
fit a 1440x900 screen without scrolling: series (plus map search, place lookup and a county
filter), topics (plus data services) and recently published. The numbers and recent
publications are rendered on the server from the records search as an anonymous visitor sees
it, cached 10 minutes (`nmbgmr_site.catalog.front_page`); if search is down the page still
renders, with links and no numbers. `/authors` lists every author A-Z (cached an hour).

**Announcements** ("maintenance Friday", "new: Bulletin 165"): Administration > Banners
(`/administration/banners`). Active banners show above the content on every page; on the
front page a banner pushes the panels about 50 px down, past the bottom of a 1440x900 screen,
so keep them short-lived.

## Static pages and communities

Static pages (`image/app_data/pages.yaml`): About, Deposit policy, Terms of use, Privacy policy
(the last three drafts for NMBGMR review; terms and privacy are adapted from GeoInfo's own
pages), How to cite, and API & data access. They're linked from the footer, and the bare `/api`
URL redirects to `/help/api`. Adding a page there plus `invenio rdm pages create --force` is
all it takes (routes come from the same file).

Communities (`scripts/seed_geoinfo.py`): NMBGMR Publications plus five topic communities, each
with a logo (`scripts/community_logos/`), description, about page, curation policy and website,
featured on the front page. Any signed-in user can submit to a community; curators review
submissions.

Publishing goes through a community (`RDM_COMMUNITY_REQUIRED_TO_PUBLISH`): staff submit a draft
to one and a curator accepts it. Only administrators can publish outside communities (the
importers do). The person who submitted a draft can't accept it, superusers included
(`image/site/nmbgmr_site/review.py`), so every submission gets a second reviewer. Whether
curators' own records are reviewed too is each community's review policy (Settings > Review
policy). The importers set every community they manage to *Review all submissions* (`closed`)
on each run, and `scripts/set_review_policy.py` sets it on all communities, including ones
made by hand (`--dry-run` first; `--policy open` or `members` to relax one with `--slugs`).

## Custom metadata fields

Defined in `image/invenio.cfg`, shown in the upload form and on record pages; Series and
County are search facets.

| Field | Type | Notes |
|---|---|---|
| `nmbgmr:series` | keyword, fixed list | Open-file Report, Bulletin, Circular, Memoir, Open-file Geologic Map, ... |
| `nmbgmr:number` | keyword | number within the series |
| `nmbgmr:physical_description` | text | "79 pp., 7 figs., 10 plates" |
| `nmbgmr:revision_date` | EDTF date | |
| `nmbgmr:counties` | keyword list, the 33 NM counties | |
| `nmbgmr:quadrangles` | keyword list | USGS quadrangle names |
| `nmbgmr:scale` | integer | 24000 for 1:24,000 |
| `nmbgmr:region_of_interest` | **geo_shape** | WKT `POLYGON`/`MULTIPOLYGON`, WGS84 lon lat. Upload form: map widget to draw a rectangle/polygon or pick USGS 7.5' quadrangles / counties. Record page: interactive map |
| `nmbgmr:region_precision` | keyword | `footprint` (default) or `county` (approximate, from the counties named) |
| `nmbgmr:fulltext` | text, index only | PDF text for full-text search; never stored on the record (see Full-text search) |
| `nmbgmr:bibliography` | object `{key, citation, container, editors, source, volume, issue, pages, in_gic, abstract_url, purchase_url, harvested}` | only on citation-only records of the Bibliography of New Mexico Geology (`scripts/seed_bibliography.py`); its presence is what keeps them out of the catalog's own pages. Not in the upload form; the sidebar shows the citation and whether the GIC library has a copy. Needs `invenio rdm-records custom-fields init -f nmbgmr:bibliography` once |
| `nmbgmr:commodities` | keyword list | commodities covered; the form offers `image/app_data/vocabularies/commodities.yaml` and accepts others. Commodity facet |
| `nmbgmr:accessibility` | keyword: `conforms`, `historical`, `remediation` | accessibility status of the files (`image/site/nmbgmr_site/accessibility.py`). Required for the first publish (or a new version) of a record with files; `historical` and `remediation` put a notice on the record page. The importers set `historical`; a record with files, no status and a publication date before 2027 (imported before the field existed) shows the historical notice too. Needs `invenio rdm-records custom-fields init -f nmbgmr:accessibility` once, **before** anything is published with it |
| `journal:journal` | InvenioRDM's journal field `{title, volume, issue, pages, issn}` | New Mexico Geology articles; its own "Journal" section in the upload form and on record pages |
| `nmbgmr:print_editions` | object list `{code, isbn, price, format}` | formats the bookstore sells, from GeoInfo (`GM00080F`, "One 62\" x 44\" folded sheet + 66 page booklet"). Not in the upload form; the sidebar lists format, code and ISBN. The price is stored as GeoInfo showed it at import, and not displayed |

The region of interest is indexed as an OpenSearch `geo_shape`, so it supports spatial
queries (intersects/within) directly against the index. `scripts/seed_geoinfo.py` fills it
for Open-file Geologic Maps from the NMBGMR map portal (maps.nmt.edu), and mirrors it into
the standard `metadata.locations` (exported to DataCite/OAI as geoLocations).

After changing custom fields, add their mappings to the existing index:

```bash
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records custom-fields init
```

## Sample data from GeoInfo

The importers and maintenance scripts read `INVENIO_URL` and `INVENIO_TOKEN` (and `RS_USER`/
`RS_KEY` for the photo archive) from the environment or from a `.env` file at the repo root
(`cp .env.example .env`; gitignored, read by `scripts/envfile.py`). A variable exported in the
shell wins over the file. `scripts/run_import_job.sh` takes `INVENIO_TOKEN` from it too.

`scripts/seed_geoinfo.py` imports New Mexico Bureau of Geology publications from
[GeoInfo](https://geoinfo.nmt.edu/publications/): Open-file Reports, Bulletins, Circulars,
Memoirs, Open-file Geologic Maps, the GM map series, the water reports, Resource Maps, Argon
reports, the journal New Mexico Geology, the magazines Lite Geology and Earth Matters, the
Scenic Trips and Decision-Makers guidebooks and Isochron/West (see below). Per publication it records title,
authors, year, abstract (or a generated description from catalog metadata), DOI, the custom
fields above, the cover or map image (as the record's preview), the bookstore order link and
its files (over `--max-file-mb`, default 250, skipped). Maps get footprints, quadrangles and
counties from the NMBGMR map portal. Geologic Maps the portal's 1:24,000 layer lacks get
their footprint, in this order, from: `SHEET_EXTENTS` in the script (extents read off the map
sheets, and corrections to the portal), the portal's other-scales layers, a
"lat ... to ..., long ... to ..." extent on the GeoInfo page, or, for a historic 15- or
30-minute quadrangle, the cell of that size holding the 7.5-minute quadrangle of the same
name. Refresh them with `--update --existing-only --series gm`. It also creates the communities (logos, pages, policies).

It also reads these fields from each page:

| On the GeoInfo page | In the record |
|---|---|
| ISBN | `metadata.identifiers` (scheme `isbn`, checksum-checked) |
| "Supersedes OFR-591" / "Superseded by Bulletin-162" | related identifier `obsoletes` / `isobsoletedby`, pointing at the other GeoInfo page |
| "Bulletin 134 is a companion", "This set includes ..." | related identifier `other` |
| bookstore items: product code, ISBN, price, format ("CD or DVD-ROM format", "Boxed set, Volumes A-F") | `nmbgmr:print_editions` |
| volumes or parts with their own authors (Memoir 50's A-F; Circular 209's "With an additional special emphasis on: ...") | `table-of-contents` description; their authors as contributors (role `other`) |
| a lettered volume of a set (Memoir 50A-F, at `/memoirs/50/A/`; OFR 220A, 377Q-AA, 620A-B; `VOLUME_SETS`) | number `50A`; related identifier `ispartof`, pointing at the set's GeoInfo page (Memoir 50, OFR 377) |
| "[eds]" / "Edited by" | creators get the role `editor` |
| "published jointly by ... and the New Mexico Geological Society", "NMGS Special Publication 13" | co-publisher as a contributor (role `other`), both in a `series-information` description |
| "cooperatively funded by the USGS through the STATEMAP program" | `metadata.funding` (U.S. Geological Survey, STATEMAP) |
| file captions ("Map sheet with shaded relief"), Last Modified dates | file entry `metadata` (`description`, `geoinfo_last_modified`) on upload. Captions also go in a `technical-info` description |
| GIS files (.mpk, .ppkx, .lpk, geodatabase, KMZ); the GeMS note on map pages | `technical-info` description |
| OF-GM "has not undergone the highest level of external peer review" | `other` description |

Invenio locks the files of published records, so file `metadata` is set only on new uploads.
`--update` refreshes everything else on records imported earlier. Before the first import or
`--update` with this version, deploy the image and run
`invenio rdm-records custom-fields init -f nmbgmr:print_editions`; until then the instance
rejects records that carry `nmbgmr:print_editions`.

Not read: the chapter lists that some Memoirs give in prose (Memoir 46's excursions) rather
than as a list.

### Water reports and Resource Maps

`--series hr,gw,hs,rm` imports the Hydrologic Reports (7), Groundwater Reports (10),
Hydrogeologic Sheets (3) and Resource Maps (16 of 22: RM-1, 3, 13, 14, 16 and 17 have no page or
download on GeoInfo), each from its detail page with DOI, files, bookstore items and counties.
The water reports have no abstract on GeoInfo, so their description is generated (or taken
from the PDF text). A Resource Map of the whole state ("... of New Mexico", no smaller area
named, small scale) gets New Mexico's outline as its region. They are in the default
`--series`, so a full import includes them.

### Argon reports and magazines

`--series ar,lg,em` imports:

- the Open-file Argon Reports (20, 2003-2011, from the argon lab's detail pages): 40Ar/39Ar
  data reports. A byline "prepared by <lab staff> for <researchers>" gives the lab staff as
  authors and the researchers as contributors (role `researcher`);
- Lite Geology (one record per issue, 1992 to today, from the back-issue list): titled
  "Lite Geology N: theme", the issue's articles (with pages) as the table of contents, and
  each article author once as a creator (initials and full names of one person merged);
- New Mexico Earth Matters (one record per issue, `vXnY`): titled after the issue's feature
  article, its authors as creators.

Both magazines carry `journal:journal` (title, issue, and volume for Earth Matters), so they
sort by issue on their series pages. A Data Repository dataset of an issue (Lite Geology 40
and 45, Earth Matters v18n1) is linked to it by the next `--datasets` run. They are in the
default `--series`.

### Guidebooks and Isochron/West

`--series st,dm,iw` imports:

- Scenic Trips to the Geologic Past (ST-1 to ST-19) and the Decision-Makers Field Guides
  (2001-2009), from their bookstore lists and detail pages. Title, authors (editors marked),
  year and edition ("5th Edition", in `metadata.version`) come from the list, which names the
  books better than their pages do. Decision-Makers pages have no download table: the
  "entire guidebook" PDF is the file when there is one, else every chapter PDF, and the
  chapters are the table of contents;
- Isochron/West (1971-1996, 299 papers in 63 issues), one record per paper from the
  all-issues list: its PDF, authors, issue and pages (`journal:journal`), the issue's editors
  as contributors (role `editor`) and the Nevada Bureau of Mines and Geology as co-publisher.
  The number is issue and first page ("63.21", sorted that way). Counties are only read from
  titles that name New Mexico, since most papers are about other western states.

They are in the default `--series`.

### New Mexico Mineral Symposium

`--series nmms` imports the abstracts of the Mineral Museum's annual symposium (527 in 2026,
1979-2023; 1981 and 2020 have none, and 2024-25 have no DOIs yet), one record per abstract
from the abstracts database's year lists (`/museum/nmms/abstracts/home.cfml?yr=2010`):

- the abstract's own Bureau DOI (`10.58799/NMMS-2010.350`) as its DOI, the suffix
  ("2010.350": year, abstract id) as its number, resource type `publication-conferencepaper`;
- the abstract text from its page (figures dropped), authors and pages;
- the PDF: the authors' own where the page links one (recent years), else the one GeoInfo
  generates from the abstract (`viewPDF.cfm`), saved as `NMMS-2010.350.pdf`;
- the meeting (`meeting:meeting`: title, acronym NMMS, dates, place) and the Program and
  Abstracts volume (`journal:journal`: title, volume = the symposium's ordinal, pages, ISSN
  2836-7308), with the volume's PDF and DOI as relation `ispartof`;
- counties only in strict forms ("Grant County", "Grant and Luna counties") and not when
  followed by another state ("Lincoln County, Nevada").

The meeting fields need `invenio rdm-records custom-fields init -f meeting:meeting` once,
after the deploy that adds them.

`--series nmmsv` imports one record per symposium volume (Program and Abstracts), so the
abstracts' *Is part of* links lead somewhere and the volume lists them under **Contents**.
The number is the year. Its address is the program PDF where GeoInfo has one (what older
abstracts point at), else its DOI (`10.58799/NMMS-2022`, what 2021 on point at), which is
also its DOI pid. Years with neither are skipped. Type `publication-conferenceproceeding`,
the Bureau as creator, the same series name as the abstracts. It is in the default
`--series`; import it once the abstracts are in, or in the same run.

### Data Repository datasets

`--datasets` goes through every entry of the GeoInfo Data Repository (26 in 2026) and imports
the ones not yet in the repository. Most come in as the supplement of their publication when
that is imported; this catches the rest:

- a dataset of a publication in an imported series (found from its "Pub-Info" link, bookstore
  code or Bureau DOI: `GM00080F` is Geologic Map 80, `10.58799/OF-GM-139` OF-GM 139, a New
  Mexico Geology issue link plus first page an article) is linked to it, both ways. If the
  publication isn't imported yet, it is imported first, which brings the dataset in when the
  publication's page names it;
- a dataset of a publication outside the imported series (an article without a DOI yet) is imported on its own: titled after the publication,
  with its authors, its citation, a link to it (DOI, else its GeoInfo link) and the counties
  the title and description name.

```bash
INVENIO_URL=https://... python3 scripts/seed_geoinfo.py --datasets --dry-run   # lists what it would import
INVENIO_TOKEN=<personal access token> scripts/run_import_job.sh --datasets
```

### New Mexico Geology

`--series nmg` imports the Bureau's journal, one record per article that has a DOI (451,
1979 to today), from the back-issue list (one page). Each record is a journal article
(`publication-article`) with:

- the article's DOI (`10.58799/NMG-v44n1.24`) and its PDF;
- InvenioRDM's own `journal:journal` field: title, volume, issue, pages ("1, 3-6" for split
  articles) and ISSN (print `0196-948X` before 2015, online `2837-6420` from 2015), which
  citations and DataCite/OAI exports use;
- series "New Mexico Geology" and number = the DOI's suffix (`v44n1.24`: volume 44, number 1,
  first page 24), sorted in that order;
- the abstract from the article's GeoInfo page where it has one (22 do); otherwise the import
  takes one from the PDF text, as for the other series;
- counties from GeoInfo's own county index (the back-issue search filtered by each county, 33
  requests per run) plus those named in the title or abstract, giving a county-level region for
  Map search;
- its Data Repository datasets as supplements.

Covers, columns and abstract digests without a DOI are left out. The newest volumes are listed
before GeoInfo shows their DOIs; in a volume with none on the list, the DOI is read from each
article's PDF (an article not yet given one is left out until it has). The one print-only article
(v35n4.103) is imported without a file and links to GeoInfo's subscription page. Records are
matched on the DOI, so a re-run never duplicates one even if GeoInfo adds an abstract page.
`parity_check.py` covers the numbered series only.

Before the first import, deploy the image, then:

```bash
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records custom-fields init -f journal:journal
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm pages create --force   # About page lists the journal
INVENIO_TOKEN=<personal access token> scripts/run_import_job.sh --series nmg --count 10000
```

`--count N` takes an evenly spaced sample of N publications per series (default 20); use
`--count 10000` for everything. Re-running never duplicates records.

| Option | What it does |
|---|---|
| `--series ofr,bulletin,...` / `--numbers 48,615` | limit to series / specific numbers |
| `--update` | refresh metadata of already-imported records (regions, abstracts, rights, DOIs) |
| `--existing-only` | skip publications not yet imported instead of creating them (no GeoInfo fetch for them). `--update --existing-only` refreshes what's there and imports nothing new. Needs `INVENIO_URL` even with `--dry-run` |
| `--fulltext` | extract PDF text, page by page, for records that have none or have it without page numbers (`--no-fulltext` skips extraction on import) |
| `--refresh-undated` | re-read only records stored with a placeholder date range |
| `--set-rights` | add the rights statement to imported records that have none (in place, no GeoInfo crawl; retries dropped connections, safe to re-run) |
| `--tidy-metadata` | in place, no GeoInfo crawl: type geologic maps as Map (`image-map`; load the vocabulary first, see above), add county and topic-collection subjects, drop the GeoInfo link repeated as "is variant form of", de-duplicate county lists, apply `SOURCE_CORRECTIONS` (errors on GeoInfo pages, e.g. OF-GM 139's county). `--dry-run` first; safe to re-run |
| `--dedupe` | delete records imported twice from the same GeoInfo page (keeps the oldest) |
| `--normalize-authors` | merge spellings of the same author (`Bauer, P. W.`, `Bauer, P.W.`, `Bauer, Paul` -> `Bauer, Paul W.`) on imported records, in place; a name is merged only when it fits exactly one fuller name, and the ones that fit several (typos, nicknames, two people) are listed for review. `--dry-run` first. Typos, nicknames and names that fit several fuller forms are settled by `NAME_ALIASES` in the script (each with the reason) before the automatic merge |
| `--datasets` | import every GeoInfo Data Repository dataset not yet imported (see below) |
| `--data-services` | create/refresh the Data & Web Services community and service records |
| `--communities-only` | create/update communities and file records into them |
| `--cleanup-drafts` | delete leftover unpublished drafts |
| `--no-files`, `--no-covers`, `--no-supplements` | metadata only / skip title-page covers / skip supplemental datasets |
| `--max-file-mb 250`, `--max-files 5` | skip larger files / cap files per publication |
| `--dry-run` | print what would happen; write nothing |

```bash
python3 scripts/seed_geoinfo.py --count 3 --dry-run         # preview; writes nothing
python3 scripts/seed_geoinfo.py --series ofr --numbers 48,615
python3 scripts/seed_geoinfo.py --set-rights --dry-run      # what would get a rights statement
```

### Full catalog import (in-cluster)

For the whole catalog (~1,300 publications, many GB) run it inside the cluster as a Job, so
files move at datacenter speed:

```bash
INVENIO_TOKEN=<personal access token> scripts/run_import_job.sh --count 10000
kubectl -n invenio logs -f job/geoinfo-import
# refresh the metadata of every imported record, without importing new ones:
INVENIO_TOKEN=<personal access token> scripts/run_import_job.sh --update --existing-only --count 10000
# backfill county-level regions and PDF text for records imported earlier:
INVENIO_TOKEN=<personal access token> scripts/run_import_job.sh --update --fulltext --count 10000
```

Create the token in Invenio under your user menu, **Applications > Personal access tokens**.

The Job asks Autopilot not to evict it and retries (up to 4 times) if its pod is lost anyway;
each retry skips what's already done. A new Pending pod can take a few minutes (node
provisioning and the image pull) before `logs -f` shows anything. Starting the script again
**deletes the running Job** first, so run other API-only modes (such as `--set-rights`) from
your machine while an import is running.

## Parity check (GeoInfo vs Invenio)

`scripts/parity_check.py` lists every publication in the GeoInfo series indexes, reads all
Invenio records, matches them (GeoInfo URL identifier, else series + number) and writes an
interactive HTML report (`parity-report.html`, git-ignored):

- per-series coverage and issue counts: missing, duplicate, not on GeoInfo, title / year /
  author differences, no files, not on the map (`--deep` adds DOIs and file lists);
- a **reason for every difference**, worked out from the GeoInfo publication page and the
  importer's own rules (outside the `--count` sample vs a failed import, GeoInfo's index and
  page disagreeing, reprint years, misread bylines, spelling variants, files over the size
  limit, ...), with a "Why the differences" summary that filters the table;
- filters, search, sortable columns, a side-by-side comparison per row, and CSV export.

```bash
python3 scripts/parity_check.py                  # ~2-4 min (index pages + pages of differing rows)
python3 scripts/parity_check.py --deep           # every publication page (~25 min first time; cached)
python3 scripts/parity_check.py --series ofr --out /tmp/ofr.html
```

GeoInfo pages are fetched at one per second and cached in `.parity-cache.json`.

## Prerequisites

- Terraform (version in `.terraform-version`)
- `gcloud` authenticated with rights to the project (`gcloud auth application-default login`)
- A GCP project with billing enabled
- DNS control for the hostname you'll serve Invenio on

## Deploy

Once the [software factory](docs/software-factory.md) is set up, merges to `main` deploy
themselves (after an approval). These steps are the first install and the manual path.

1. **Bootstrap** (once per project)

   ```bash
   cd bootstrap
   cp terraform.tfvars.example terraform.tfvars   # edit
   terraform init && terraform apply
   ```

2. **Platform**

   ```bash
   cd envs/prod
   cp backend.hcl.example backend.hcl            # set bucket from bootstrap output
   cd platform
   cp terraform.tfvars.example terraform.tfvars  # edit
   terraform init -backend-config=../backend.hcl
   terraform apply
   ```

   Create a DNS A record for your hostname pointing at the `ingress_ip` output.
   The managed certificate won't provision until it resolves.

3. **Image**: build the instance image and note the tag (see [Instance image](#instance-image)):

   ```bash
   scripts/build_image.sh
   ```

4. **App**

   ```bash
   cd ../app
   cp terraform.tfvars.example terraform.tfvars  # image_tag from step 3; invenio_init = true for the first install
   terraform init -backend-config=../backend.hcl
   terraform apply
   ```

   After the first successful install, set `invenio_init = false` and apply again.

## Known caveats

- **HMAC key in state.** The files service account's HMAC secret is in the platform and
  app Terraform state (and a Kubernetes secret). The state bucket must stay private.
- **OpenSearch on Autopilot.** Autopilot blocks privileged init containers, so the values
  disable mmap instead of setting `vm.max_map_count`. That's fine at small scale. Elastic
  Cloud or Aiven OpenSearch are the managed alternatives.
- **Redis has no AUTH/TLS.** The chart only accepts a hostname for external Redis. It's
  reachable only inside the VPC.
- **Secrets in state.** The DB password ends up in both stacks' state. The state bucket must
  stay private.
- **OpenSearch has no snapshots.** A single in-cluster node; the index can be rebuilt from the
  database (`invenio rdm rebuild-all-indices`) but that takes time, and the PDF-text index
  re-reads the text from the files bucket. Configure snapshots before relying on it.
- **Record views were not being counted** on the live site (downloads were); run
  `scripts/stats_check.sh` to see where they stop.
- **Ask costs money per question.** Signed-in users only; capped by `ask_daily_limit` and 30
  questions/hour per account; set a GCP budget alert.
- **Bitnami images.** The chart pins `bitnamilegacy/*` images for its subcharts. Upstream
  plans to move off Bitnami, so check chart release notes when upgrading.

## Development

To work on the site (templates, theme, map search, ...) locally without GCP, run the
docker-compose stack in [`dev/`](dev/README.md).

```bash
pre-commit install
terraform fmt -recursive
```

Before pushing, run the same checks CI does:

```bash
scripts/check.sh            # Python tests, terraform fmt/validate, tflint
```

Every PR gets the Python tests, Terraform `fmt`/`validate`/`tflint`, and an image build when
`image/` or `dev/` changed. PRs that touch `envs/` or `modules/` also get a `terraform plan`
against the real state. A merge to `main` deploys through `.github/workflows/deploy.yml`
after a reviewer approves it. A coding agent can take a labelled issue to a draft PR. See
[`docs/software-factory.md`](docs/software-factory.md) for the whole flow, its guardrails
and the one-time setup.
