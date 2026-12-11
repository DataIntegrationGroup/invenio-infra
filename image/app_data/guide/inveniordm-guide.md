# NMBGMR Data Repository: staff guide

How the Bureau uses its InvenioRDM repository: finding things, depositing publications and
data, curating communities, running the site's administration, and the importer and
maintenance jobs behind it.

The repository runs [InvenioRDM](https://inveniordm.docs.cern.ch/) v14, the platform behind
CERN's Zenodo, with Bureau additions: series and county fields, map search, full-text search
inside PDFs, place pages and "Ask the library". This guide covers how the Bureau uses it.
For anything generic it links to the upstream documentation, marked **(Invenio docs)**.

You can read it on the site at **`/help/guide`** (signed-in users; *Staff guide* in the footer)
or in the repository at `image/app_data/guide/inveniordm-guide.md`. Both are the same file: the
site renders the copy shipped in the instance image, so edits go live with the next image
deploy.

> **Status.** This is a proof of concept at `https://136-81-238-209.sslip.io`, not a launched
> service. There is no Bureau domain yet, no NMT single sign-on and no outgoing e-mail; see
> [Known issues and gaps](#14-known-issues-and-gaps).

**Contents**

1. [Who does what](#1-who-does-what)
2. [Finding publications and data](#2-finding-publications-and-data)
3. [Anatomy of a record page](#3-anatomy-of-a-record-page)
4. [Accounts, roles and tokens](#4-accounts-roles-and-tokens)
5. [Workflow: publishing a new Bureau publication](#5-workflow-publishing-a-new-bureau-publication)
6. [Workflow: revised editions, corrections and withdrawals](#6-workflow-revised-editions-corrections-and-withdrawals)
7. [Workflow: supplemental data for a publication](#7-workflow-supplemental-data-for-a-publication)
8. [Workflow: curating a community](#8-workflow-curating-a-community)
9. [Site administration](#9-site-administration)
10. [Bulk work: the GeoInfo importer and parity check](#10-bulk-work-the-geoinfo-importer-and-parity-check)
11. [Usage statistics](#11-usage-statistics)
12. [DOIs, citations, OAI-PMH and the API](#12-dois-citations-oai-pmh-and-the-api)
13. [Operations quick reference](#13-operations-quick-reference)
14. [Known issues and gaps](#14-known-issues-and-gaps)
15. [Keeping this guide and its screenshots current](#15-keeping-this-guide-and-its-screenshots-current)
16. [InvenioRDM documentation index](#16-inveniordm-documentation-index)

---

## 1. Who does what

| Role | Who at the Bureau | Can | How they get it |
|---|---|---|---|
| **Visitor** | The public, partner agencies, staff looking something up | Search, browse, map search, download, cite, export, harvest (OAI-PMH, API) | Nothing: everything published is public |
| **Signed-in user** | Anyone with an account | Also *Ask the library* | An account (section 4) |
| **Depositor** | Authors, program staff (Aquifer Mapping, Geologic Mapping, Petroleum, ...) | Create drafts, upload files, submit to a community, publish new versions of their own records | An account (section 4) |
| **Community curator** | Publications office, program leads | Review and accept/decline submissions to their community; publish directly into it | Invited to the community with the *curator* role (section 8) |
| **Community manager / owner** | Publications office | Also manage members, the community's profile, logo, pages and policies | *Manager* or *owner* role in the community |
| **Repository administrator** | Data services / IT | Administration panel: banners, static pages, users, all records and communities | The `admin` role (superuser access) |
| **Operator** | Whoever maintains `invenio-infra` | Deploy images, run the importer, fix statistics, reindex | GCP project access and `kubectl` to the cluster |

Upstream terms: a *record* is a published item; a *draft* is an unpublished one; a
*community* is a curated collection with its own members and review policy; a *request* is a
submission (or invitation) waiting for someone to act on it. See
[Records](https://inveniordm.docs.cern.ch/use/records/),
[Communities](https://inveniordm.docs.cern.ch/use/communities/) and
[Requests](https://inveniordm.docs.cern.ch/use/requests/) **(Invenio docs)**.

---

## 2. Finding publications and data

### Home page

![Home page](screenshots/home.png)

Everything fits one 1440x900 screen: a search box, a numbers strip (computed from the search
index as an anonymous visitor sees it, cached 10 minutes), then three panels:

- **Browse by series** with counts, plus *Map search*, *Look up a place* and a *Browse by
  county* menu (a search filtered to that county).
- **Explore by topic**: the topic communities with descriptions and counts, plus *Data & live
  data services*.
- **Recently published**, by publication date, with covers.

If search is down the page still renders, with links and no numbers.

### Search

![Search results for "Abo Formation"](screenshots/search-fulltext.png)

The search box searches titles, abstracts, authors, keywords and the **text inside the PDFs**.
PDF text counts for less than title and abstract, so a publication *about* the Abo Formation
ranks above one that mentions it on page 40. Under each hit, **In the PDF:** shows the
matching passages. Clicking a passage opens the PDF previewer at that page.

Filters down the left: **Series**, **County** (all 33), **Publication date** (drag the
histogram), resource type, file type and access. Sort options:

| Sort | Meaning |
|---|---|
| Best match | Relevance (the default when you've typed something) |
| Newest / Oldest | Publication date (the default with an empty query is Newest) |
| Recently added / First added | When the record was created **here**. For imported publications that is import order, not publication date |
| Series number | Number within the series, numerically (Bulletin 9 before Bulletin 10) |
| Most viewed / Most downloaded | Usage statistics (section 11) |

Query syntax that helps with the Bureau's catalog:

| You want | Type |
|---|---|
| An exact phrase | `"Santa Fe Group"` |
| Both words, anywhere | `Ogallala Curry` (every term is required) |
| Either word | `Ogallala OR "High Plains"` |
| Exclude a word | `Mancos -coal` |
| One series | `custom_fields.nmbgmr\:series:Bulletin` |
| A series number | `custom_fields.nmbgmr\:series:"Open-file Report" AND custom_fields.nmbgmr\:number:615` |
| A county | `custom_fields.nmbgmr\:counties:"Doña Ana"` |
| A quadrangle | `custom_fields.nmbgmr\:quadrangles:Socorro` |
| An author | `metadata.creators.person_or_org.name:"Broadhead, Ronald F."` |
| A DOI | `pids.doi.identifier:"10.58799/OFR-615"` |

The colon in `nmbgmr:series` must be escaped with a backslash. The site's own search guide,
`/help/search` (linked from the search page), covers the rest of the syntax; the same queries
work in the API's `q=` parameter
([search records](https://inveniordm.docs.cern.ch/reference/rest_api_drafts_records/#search-records)
**(Invenio docs)**).

Full-text search only covers PDFs with a text layer. Scanned PDFs with no OCR add nothing, so
an old report can still be findable only by its catalog metadata.

### Series, authors and communities

| Page | What it is |
|---|---|
| `/series` and `/series/<slug>` (e.g. `/series/bulletins`) | Each series as a cover grid in number order, like GeoInfo's "Ordered by Number". Record pages step through the series with ← → in the sidebar |
| `/authors` | Every author A-Z with publication counts (rebuilt in the background every 30 minutes) |
| `/authors/<name>` | One author's publications, years, series and co-authors. Every author name on the site links here. Below the covers, **Published elsewhere** lists the author's other work (journal articles, abstracts, guidebook chapters, theses) from the Bibliography of New Mexico Geology, each with its DOI or publisher link and "In GIC library" when the Geologic Information Center has a copy. The first visit to an author takes a few seconds while GeoInfo is asked |
| `/communities` | NMBGMR Publications (everything), the five topic communities, and Data & Web Services |

![Bulletins series page](screenshots/series-bulletins.png)

![Authors A-Z](screenshots/authors-index.png)

![An author page](screenshots/author-page.png)

Topic communities are filled **by keyword** (title + abstract) when the importer runs, so a
publication can belong to several. A record deposited by hand joins only the communities it is
submitted to (section 5).

### Map search

![Map search](screenshots/map-search.png)

`/map-search` finds records whose **region of interest** touches (or lies within) an area:

1. Choose the **Area**: *All of NM*, *Map view* (what the map shows now), or *Draw a box* (then
   drag on the map; the **B** key does the same, **Esc** cancels). After you pan or zoom, a
   **Search this map view** button offers to search the new view. *Touching* / *Inside* decides
   whether a record's region may extend past the area.
2. Optional keywords (also searched inside PDFs). **Filters** holds the year range (with
   presets), *County-level locations* and *Has files*.
3. The **Layers** panel on the map: each publication series and the archive's Photos and
   Documents with its colour, how many records it has in the area, and a switch; the basemap
   (satellite, topographic, shaded relief); and overlays from the Bureau's map portal (the
   1:500,000 state geologic map, counties, 7.5' quadrangles), each with an opacity slider.
4. Every active filter shows as a pill under the toolbar; click its × to drop it. **Copy link**
   copies a link to exactly this search. Results can be sorted and exported as CSV or GeoJSON.

The map always shows **every** record that matches, not just the ones loaded in the list; the
note at the top of the map says how many are drawn. Geologic maps have **mapped footprints**.
Reports, bulletins and circulars usually have only a **county-level** region (the outline of the
counties they name, or that their PDF text keeps naming). Those appear on the map as one dashed
circle per county with how many there are; click a circle to list that county's records. In the
list they are marked *approximate*, and hovering one outlines its counties. Turn off *County-level
locations* (in **Filters**) to hide them. The count is the same for *All of NM* and for an area
drawn around the whole state.

Click an empty spot on the map and choose **What do we know about this place?** to get a place
page.

### What do we know about this place?

![Place page for Socorro](screenshots/place.png)

`/place?lat=..&lon=..` combines, for one point: the geologic unit at the surface, the county
and 7.5' quadrangle (NMBGMR map portal), the nearest wells within 10 km with their latest depth
to water and a hydrograph (the NM Water Data Initiative's
[Weaver API](https://weaver-api.newmexicowaterdata.org)), the maps covering the point and the
reports about the area. `/place` with no point opens a clickable state map. This is the page to
send people who phone in asking "what's under my property?"

**Find a place.** The box above the map takes an address, town or place name (searched with
OpenStreetMap, New Mexico only) or coordinates as `lat, lon`, and opens the place page for it.
Under the map, choose a **Satellite**, **Topographic** or **Shaded relief** basemap and turn the
geologic map on or off; the choice is remembered on the next spot you click.

**Printable report.** *Printable report (PDF)* next to the coordinates opens
`/place/report?lat=..&lon=..`: the same answer as one letter-size page to print or save as PDF
(the browser's print dialog). It has:
- a satellite map with the state geologic map, the point and the five nearest wells, numbered;
- the geologic unit;
- a table of those wells with their latest depth to water;
- the hydrograph of the nearest well with a history;
- the geologic maps and reports to cite, with DOIs;
- a note that it is not a site investigation.

Use it to answer phone and e-mail requests: send the PDF, or the link (anyone can open it;
`?print=1` opens the print dialog straight away).

![Printable place report for Socorro](screenshots/place-report.png)

### Groundwater since a publication

Record pages of publications in **Hydrogeology & Water Resources** or **Data & Web Services**
that have a region of interest get a **Groundwater in this area since publication** section
under the citation. When it scrolls into view, the browser asks the Weaver API for every well
with water-level records inside the record's region. It then shows:
- how many wells there are, and how many were measured in the last three years;
- the median change in depth to water since the publication year, at the wells measured
  within two years of publication and recently;
- up to four small hydrographs with the publication date marked.

Weaver combines the Bureau's own monitoring network with other agencies'. A report from 1985
then sits next to what the aquifer has done since. For county-level regions the wells are in
the same counties, not necessarily the study area, and the section says so.

![Groundwater since publication on Bulletin 162](screenshots/water-panel.png)

### Ask the library

`/ask` answers a plain-language question from passages of the publications. Google Gemini, in
the Bureau's own Google Cloud project, writes the answer, and every statement cites a numbered
source that opens the PDF at the right page. It is a reading aid; the cited publications are
the authority.

**Ask is for signed-in users only.** Each question costs a Gemini call, so the menu item, the
home-page link and the footer button appear only after you log in. A visitor who opens `/ask`
directly is sent to the login page and brought back to the question afterwards. The API
(`POST /api/nmbgmr/ask`) refuses anonymous calls.

Limits: 500 questions a day for the whole site, 30 an hour per account. Questions are logged
without the asker's identity (the privacy policy says so). How it works and how to tune it:
the README's [Ask the library](../../../README.md#ask-the-library-gemini-on-vertex-ai) section.

---

## 3. Anatomy of a record page

![A geologic map record](screenshots/record-map.png)

Main column, top to bottom:

- **Title, creators, publication year and version.** Creator names link to their author page.
- **Description**, collapsed after a few paragraphs (*Show more*).
- **Files**: a preview (PDFs open in the browser's previewer; images inline) and the file
  list. Files are labelled in plain language, so staff and visitors can tell the map sheet
  from the text:

  ![File list with labels](screenshots/record-files.png)

  Maps get a **View the map sheet full screen** button (pdf.js zooms vector maps crisply).
  *Download all* zips the record's files.
- **Citation**: the Bureau's own style first (*Authors, year, Title: Publisher, Series Number*,
  then the DOI link, with **Copy citation**), as GeoInfo and the Bibliography print it; then
  the other styles (APA, Chicago, IEEE, ...) with a style picker. A record with a DOI shows it
  as its **Permanent link**:

  ![Citation box](screenshots/record-citation.png)

- **Additional details**: identifiers (the GeoInfo page) and related works (supplemental
  data, previous editions).
- **Publication and its parts**: what the record is **Part of** (the volume, issue or
  proceedings), its **Contents** (articles, abstracts, chapters that are part of it) and, for
  journal articles, the other articles **In this issue**. Read from either end: one *Is part
  of* link on the item is enough for both records to show it.
- **Related publications**: other records covering the same quadrangle(s), then the same
  county(ies).
- An **accessibility notice** above the description on historical documents (created before
  April 2027, not checked) and on documents whose accessible version is still being made.

Sidebar:

- **NMBGMR publication**: series and number, scale, counties and quadrangles (each a link to a
  search), ← previous / next → in the series, *Order a print or CD/DVD copy* (the Bureau
  bookstore), and the **region of interest** map with *What else do we know about this
  place?*. A county-level region is drawn dashed and labelled approximate:

  ![Sidebar for a report located by county](screenshots/record-sidebar-facts.png)

- Views and downloads (shown only once there are some), versions, communities, keywords,
  details (DOI, resource type, publisher), geographic locations, rights, **Export** (JSON,
  DataCite, Dublin Core, BibTeX, CSL, MARCXML, ...).

---

## 4. Accounts, roles and tokens

**Everyone signs in with their Bureau account through Authentik.** **Log in** (and **Deposit**)
goes straight to the Authentik sign-in page and back. The first sign-in creates the repository
account from the Authentik profile, or links the existing account with the same e-mail. There
is no repository password, sign-up form or password reset.

Who may sign in is decided in Authentik (the application's bindings). Administrators are the
members of the Authentik group `Invenio.Admin`: the `admin` role is granted or removed at each
sign-in. Setup and troubleshooting: `docs/authentik-login.md` in `invenio-infra`.

Roles: **repository administrator** (superuser access, the administration panel) comes from
the Authentik group `Invenio.Admin`. Add or remove the person there; the change applies at their
next sign-in. Don't use `invenio roles add/remove ... admin`: the next sign-in puts the role
back in line with the group. Other roles, if any are created, can still be given by hand:

```bash
kubectl -n invenio exec deploy/invenio-web -c web -- invenio roles add someone@nmt.edu <role>
```

Community roles (reader, curator, manager, owner) are **not** set here. A community manager
gives them from the community's **Members** tab (section 8). Upstream reference:
[Manage users and roles](https://inveniordm.docs.cern.ch/operate/customize/users/) and
[access control in the administration panel](https://inveniordm.docs.cern.ch/use/administration/#access-control)
**(Invenio docs)**.

### Personal access tokens

The importer, the parity check and any script that writes through the API use a personal access
token. Create one under your user menu, **Applications > Personal access tokens > New token**.
Copy it at once; it is shown only once.

![Applications page](screenshots/tokens.png)

A token carries **your** permissions. The importer needs an administrator's token (it writes
full text, covers and records into every community). Keep tokens out of git and chat; revoke
one from the same page when someone leaves.

---

## 5. Workflow: publishing a new Bureau publication

There are three ways in. Pick by where the publication already lives:

| The publication... | Do this | You get automatically |
|---|---|---|
| ...is already on GeoInfo (the publications office has posted it) | **Import it** (5A) | Metadata from GeoInfo, files, DOI, footprint/counties, cover, **full text**, communities, rights |
| ...isn't on GeoInfo (new data, a draft, a partner's report about NM) | **Upload it** through the form (5B) | Only what you enter. No PDF full text and no generated cover (see the note in 5B) |
| ...has a DOI, or a record in a library catalog (MARCXML) | **Import its metadata** (5C), then finish it in the form | Title, authors with ORCID iDs, date, publisher, subjects, identifiers, relations, rights; series and number for Bureau publications |

### 5A. Import from GeoInfo (preferred for Bureau series)

```bash
INVENIO_TOKEN=<admin token> python3 scripts/seed_geoinfo.py --series ofr --numbers 652 --dry-run
INVENIO_TOKEN=<admin token> python3 scripts/seed_geoinfo.py --series ofr --numbers 652
```

Series keys: `ofr`, `bulletin`, `circular`, `memoir`, `ofgm` (Open-file Geologic Maps), `gm`.
Big files (over `--max-file-mb`, default 250) are skipped. For those, or for many
publications, run it inside the cluster with `scripts/run_import_job.sh` (section 10).
Re-running never duplicates: the importer matches the GeoInfo page URL in the record's
identifiers.

Then open the new record and check it as in step 7 below.

### 5B. Upload through the form

**Before you start**, have:

- [ ] the final PDF (PDF/A if possible) and any plates, map packages, data tables;
- [ ] the **DOI**, if the publications office has registered one with DataCite (prefix
      `10.58799`). This repository does **not** mint DOIs (section 12);
- [ ] series and number, counties, quadrangles and the map scale (for maps);
- [ ] the area it covers: a footprint you can draw, quadrangles, or at least counties;
- [ ] the GeoInfo page URL, if there is one.

**1. Start an upload.** Click **Deposit** in the header (or **+ > New upload**). To file it
straight into a community, use **Select a community** at the top, or the community's own
**New upload** button.

![Upload form, top](screenshots/deposit-form.png)

**2. Files.** Drag them in or click **Upload files**. Files of up to 1 GB upload in one go.
Name them so the label is obvious (`OFR-652_report.pdf`, `OFR-652_plate1.pdf`). For a record
with no files (a live web service, say), tick **Metadata-only record**. Files can't be added,
removed or replaced after publishing without a new version (section 6).

**3. Basic information.**

| Field | What to enter for a Bureau publication |
|---|---|
| **Digital Object Identifier** | *Yes, I already have one*: paste the Bureau DOI, e.g. `10.58799/OFR-652`. *No, I don't need one* if it has none. Don't use *Get a DOI now!*: nothing is registered with DataCite from here |
| **Resource type** | Publication / Report for reports, bulletins, circulars, memoirs; **Map** for geologic maps; Dataset for data |
| **Title** | As printed, without the series and number (those go in the NMBGMR section) |
| **Publication date** | `YYYY`, `YYYY-MM` or `YYYY-MM-DD`; the date on the publication, not today |
| **Creators** | Authors in order. Start typing the family name and **pick the person from the suggestions**: their ORCID and affiliation are filled in. Someone new: enter `Family name, Given names`, ORCID and affiliation (*New Mexico Bureau of Geology and Mineral Resources* for staff) once; after the record is published they are suggested, with those details, on the next one |
| **Description** | The abstract. Paste plain paragraphs |
| **Licenses / rights** | **In Copyright - Educational Use Permitted** for Bureau publications and GeoInfo datasets (what every imported record carries). CC-BY 4.0 only when the Bureau has decided to openly license that item |
| **Publisher** | New Mexico Bureau of Geology and Mineral Resources |

![DOI question in the upload form](screenshots/deposit-doi.png)

**4. Recommended information**: **Keywords and subjects**: pick **NMBGMR** in the scheme
menu to choose from the Bureau's geology and water terms (and **LCSH** once loaded), or type a
free keyword (formations, basins, programs); languages (English),
and **Alternate identifiers > URL** = the GeoInfo page, if there is one. That last one matters:
it is how the importer, the parity check and `--set-rights` recognise the record as a Bureau
publication.

**5. Related works.** Link what belongs with it: *Is supplemented by* a dataset record, *Is new
version of* a previous edition's DOI, *Is part of* the volume, issue or proceedings an article,
abstract or chapter belongs to. Use the DOI or the record's URL. One *Is part of* on the item
is enough: the container's page lists it under **Contents** by itself, so don't add *Has
part* to the container too.

**6. NMBGMR publication** (near the bottom of the form):

![NMBGMR publication section](screenshots/deposit-nmbgmr-fields.png)

| Field | Notes |
|---|---|
| **Series** | One of: Open-file Report, Bulletin, Circular, Memoir, Open-file Geologic Map, Geologic Map, Other. Drives the series pages, the colour on map search and the Series facet |
| **Number in series** | e.g. `652`; series pages and the *Series number* sort order it numerically |
| **Physical description** | `79 pp., 7 figs., 10 plates` |
| **Print / CD order link** | The bookstore page (`https://geoinfo.nmt.edu/publications/cart/...`); shows *Order a print or CD/DVD copy* |
| **Last revised** | Only for a revision of the same edition |
| **Counties** | Every county covered. Feeds the County facet, county pages and related publications |
| **USGS quadrangles** | One name per entry, as USGS spells it (`Cedar Hill`) |
| **Map scale (1:n)** | `24000` for 1:24,000 |
| **Region of interest** | See below |
| **Commodities** | Every mineral or energy commodity the item covers (produced, evaluated or discussed). Pick as many as apply; type one that isn't listed and press Enter. Feeds the Commodity facet |
| **Region accuracy** | *Mapped footprint* when you drew or picked the real area; *County-level (approximate)* when it is just the outline of the counties |

**Region of interest.** This is what puts the record on map search and place pages. Use the map
widget under the text box rather than typing WKT:

![Region of interest widget](screenshots/deposit-roi-widget.png)

- **Rectangle** / **Polygon**: draw the footprint;
- **Pick quadrangle**: click 7.5' quadrangles (several allowed), best for quadrangle maps;
- **Pick county**: click counties, for reports about a county or basin (set *Region accuracy*
  to county-level);
- **Clear** to start again.

The widget writes a WKT `POLYGON` / `MULTIPOLYGON` in longitude-latitude order into the text
box. If you paste one yourself, it must be closed (first point repeated last). The form tells
you what's wrong if it isn't.

**7. Accessibility** (its own section): the status of the files. **Required** for a record
with files:

| Status | When |
|---|---|
| *Checked: meets WCAG 2.1 AA* | The files were checked (tagged PDF, reading order, alt text, contrast) |
| *Historical document, not checked* | Created before April 2027. The record page says so and offers an accessible copy on request |
| *Not yet accessible: remediation in progress* | SOPs and required reading that must be made accessible; replace the files with a new version when they are |

**8. Save, preview, submit.** **Save draft** often; the draft is private and appears under
**My dashboard > Uploads**. **Preview** shows the record page as it will look. Then pick a
community (**Select a community** at the top: *NMBGMR Publications* for Bureau publications)
and **Submit for review**. Every record is published through a community: its curators get a
request (section 8), and the record is published when one of them accepts it. **Nobody can
accept their own submission**, curators and administrators included, so a second person
always reviews it.

Check the published page: the sidebar facts, the region map, the citation (does it show the
DOI?), and that the files preview.

**Selling it in the bookstore?** An administrator registers it in Lightspeed from the record
page's *Bookstore* box (section 9, *Bookstore: register a publication for sale*). No retyping
of the title or number in Lightspeed.

**Visibility.** Bureau publications are **Public** (record and files). *Restricted* hides
files (or the whole record) from everyone without access; use it only for embargoed data, with
an end date under **Apply an embargo**. See
[Restrict records](https://inveniordm.docs.cern.ch/use/records/#restrict-records)
**(Invenio docs)**.

> **Full text and covers for hand-uploaded records.** The full-text index and the title-page
> covers are filled by the importer, not by the upload form. A publication deposited by hand
> is searchable by its metadata only, and series pages show a placeholder cover. If it has a
> GeoInfo page (and you entered it as an alternate identifier), an operator can backfill both
> with `scripts/run_import_job.sh --update --fulltext --series <s> --numbers <n>`. Note that
> `--update` refreshes the record's metadata from GeoInfo.

The dashboard lists your drafts and published records, with *Shared with me* for records
others have shared with you:

![My dashboard: uploads](screenshots/dashboard-uploads.png)

Upstream reference: [Create a record](https://inveniordm.docs.cern.ch/use/records/#create-a-record)
and [Submit to a community](https://inveniordm.docs.cern.ch/use/records/#submit-to-a-community)
**(Invenio docs)**.

### 5C. Import metadata from a DOI or MARCXML

For a publication that already has a DOI (a USGS data release, a journal article, a Bureau
DOI) or a record in a library catalog, don't retype it:

1. Click **+ > Import metadata** in the header (or go to `/uploads/import`).
2. Enter the **DOI** (`10.5066/...` or a `https://doi.org/...` link), **or** choose a
   **MARCXML file**: a catalog export (OCLC Connexion, a library system, or another
   repository's *Export > MARCXML*) of one record or up to 50.
3. Pick the **Community** it belongs in, or leave it to choose in the form. Leave
   **Metadata-only record** ticked unless you are about to add files.
4. Press **Import**. The next page lists the drafts it made, with an **Edit draft** button
   for each. Already-present DOIs are listed with a link to the existing record instead.
5. In the form, check every field against the source (catalog records often abbreviate),
   add what it lacks (counties, quadrangles, scale, the region of interest, accessibility
   status), untick *Metadata-only record* and upload the files if there are any, then
   **Submit for review** as in step 8 of 5B. The review rules are the same: a second person
   accepts it.

A DOI the Bureau did not register is still recorded as the record's DOI, as an external one:
nothing is registered or changed at DataCite. For many DOIs or a whole catalog export, an
administrator runs `scripts/import_metadata.py` (README, *Metadata import*).

---

## 6. Workflow: revised editions, corrections and withdrawals

| Situation | Do | Why |
|---|---|---|
| Typo in the title, a missing county, a better abstract | **Edit** on the record page, change, **Publish**. Same version, same DOI | Metadata edits don't need a new version |
| A corrected or revised PDF, an extra plate, a new edition | **New version** on the record page: files start empty, metadata is copied; upload, adjust (date, *Last revised*, description of the change), **Publish** | Published files are fixed. Earlier versions stay available and the record page lists all of them |
| Wrong file published by mistake, minutes ago | Ask an administrator: they can delete it (below) | Deleting is for mistakes, not for superseded editions |
| Must come down (legal reasons, rights not cleared) | Administrator deletes the record with a reason | The landing page becomes a tombstone that keeps the citation and DOI resolving |

A new edition with its **own** DOI from the publications office: enter that DOI in the new
version. Cite the version you used; the citation box follows the version on screen.

The record's DOI is **not** updated in DataCite from here. If a DOI's landing page should point
somewhere else (a new version, or this repository instead of GeoInfo), the publications office
changes it in DataCite Fabrica.

**Deleting (administrators):** **Administration > Records**, find the record, **Delete**, pick a
reason, and choose whether to remove the files. Deleted records can be restored from the
*Deleted* tab.

![Administration: records](screenshots/admin-records.png)

Upstream reference:
[Files and versioning](https://inveniordm.docs.cern.ch/operate/customize/file-uploads/files-and-versioning/),
[Record deletion](https://inveniordm.docs.cern.ch/operate/customize/record_deletion/)
**(Invenio docs)**. The Bureau's own policy is on `/policies/deposit` ("Changes and
withdrawal").

---

## 7. Workflow: supplemental data for a publication

Data behind a report (water-level tables, appendices, GIS layers) gets its **own** record, so
it has its own files, citation and (optionally) DOI, and is linked both ways:

1. Upload the dataset (section 5B) with resource type **Dataset**. Use the same authors and
   region as the publication, and the title `<Publication title>: supplemental data`. Prefer
   open formats (CSV, GeoPackage, GeoTIFF) alongside proprietary ones (ArcGIS packages).
2. In **Related works**: *Is supplement to* → the publication's DOI or record URL.
3. Submit it to **Data & Web Services** (`nmbgmr-data`) and the publication's topic community.
4. Edit the **publication**: *Related works* → *Is supplemented by* → the dataset's record URL.

![Bulletin 162 linking to its dataset](screenshots/record-supplement.png)

For datasets already in the GeoInfo Data Repository and linked from a publication page, the
importer does all of this itself (its default; `--no-supplements` turns it off).

---

## 8. Workflow: curating a community

### How the Bureau's communities are set up

| Community | Slug | Holds |
|---|---|---|
| NMBGMR Publications | `nmbgmr` | Every Bureau publication (the umbrella) |
| Hydrogeology & Water Resources | `nm-hydrogeology` | By subject |
| Geologic Mapping & Stratigraphy | `nm-geologic-mapping` | By subject |
| Mining & Mineral Resources | `nm-mining-minerals` | By subject |
| Petroleum & Energy | `nm-petroleum-energy` | By subject |
| Geothermal | `nm-geothermal` | By subject |
| Data & Web Services | `nmbgmr-data` | Supplemental datasets and the live data service records (Ocotillo OGC API, Weaver API) |
| Bibliography of New Mexico Geology | `nm-geology-bibliography` | The GIC's bibliography: Bureau publications (the full records) and **citation-only** records for everything published elsewhere (proof of concept; `scripts/seed_bibliography.py`) |

![Communities](screenshots/communities.png)

All of them: public; membership **closed** (curators invite members); **any signed-in user can
submit** a record for review. The review policy is the publications office's call, in each
community's **Settings > Review policy**: *Review all submissions* for communities staff
deposit into, so curators' own records are reviewed too. The importer keeps whatever is set
there. Each has
a curation policy and about page (set by `scripts/seed_geoinfo.py --communities-only`).

![A topic community](screenshots/community-page.png)

### Reviewing a submission

New submissions show up for curators under **My dashboard > Requests** and on the community's
**Requests** tab:

![A community's requests tab](screenshots/community-requests.png)

Open one to see the conversation and, on the **Record** tab, the draft as it will be published:

![Reviewing a submission](screenshots/request-review.png)

Check it against the community's curation policy:

- [ ] in scope for the community (New Mexico geology, water, energy or mineral resources);
- [ ] title, creators (spelled as on `/authors`), date, description;
- [ ] resource type; Map for geologic maps;
- [ ] series and number for Bureau publications; counties; a region of interest with the right
      accuracy;
- [ ] DOI entered if it has one, and the rights statement;
- [ ] files open, with sensible names; an open format alongside proprietary ones;
- [ ] the **Accessibility** status is right: *Checked* only if the files really were checked
      (open the PDF: tagged, reading order, alt text); *Historical* only for documents created
      before April 2027;
- [ ] an article, abstract or chapter has *Is part of* its volume, issue or proceedings.

Then:

- **Accept and publish**: it's published into the community at once. You can't accept a
  record you submitted yourself: another curator must;
- **Decline**, with a comment saying why. The draft goes back to the depositor, who can fix it
  and submit again;
- or **comment** to ask for changes first. The depositor edits the draft and replies.

> **No e-mail yet.** The site can't send notifications, so neither curators nor depositors are
> told about new requests or comments. Until mail is set up, check **My dashboard >
> Requests** (the inbox icon in the header) regularly, and tell people directly when you've
> acted.

### Adding records that are already published

A record can be in several communities. From the record page, **Communities > Manage > Submit
to community** sends an inclusion request (accepted straight away for a curator). Curators can
also remove records from their community there. The importer's `--communities-only` re-files
every imported record by keyword.

### Members and settings

**Members** tab: **Invite** staff with a role (reader, curator, manager, owner). **Settings**:
profile, logo, curation policy, about page, and the submission/review policies. Keep the
policies as above unless the publications office decides otherwise. Logos and pages written by
`seed_geoinfo.py --communities-only` are **overwritten** each time it runs; change them in
`scripts/seed_geoinfo.py` (and `scripts/community_logos/`) instead.

Upstream reference: [Community settings](https://inveniordm.docs.cern.ch/use/communities/#community-settings),
[Members](https://inveniordm.docs.cern.ch/use/communities/#members),
[Curate records](https://inveniordm.docs.cern.ch/use/communities/#curate-records) and
[Requests](https://inveniordm.docs.cern.ch/use/requests/) **(Invenio docs)**.

---

## 9. Site administration

Administrators get **Administration** in the user menu (`/administration`). Upstream reference
for every panel: [Administration](https://inveniordm.docs.cern.ch/use/administration/)
**(Invenio docs)**.

### Banners: announcements

**Site management > Banners > Create**: a message, start and end times, and a category (info,
warning). Active banners show above every page; no deploy needed. Good for "Maintenance Friday
7-9 am" or "New: Bulletin 165". On the home page a banner pushes the panels about 50 px down,
below the fold of a 1440x900 screen, so give it an end date.

![Administration: banners](screenshots/admin-banners.png)

### Pages: About, policies, help

The static pages (About, Deposit policy, Terms of use, Privacy policy, How to cite, API & data
access) live in git, in `image/app_data/pages/`, and are listed in `image/app_data/pages.yaml`.
**Administration > Pages** can edit them in place, but the next
`invenio rdm pages create --force` (run after deploys that change pages) **resets them to the
files in git**. So:

- quick fix that must go out now: edit in the panel, **and** make the same change in
  `image/app_data/pages/*.html` so it survives;
- anything else: edit the file, deploy, run `invenio rdm pages create --force`.

The terms, privacy and deposit policies are **drafts for the Bureau to review**.

![Administration: pages](screenshots/admin-pages.png)

Upstream: [Static pages](https://inveniordm.docs.cern.ch/operate/customize/static_pages/)
**(Invenio docs)**.

### Users

**Moderation > Users**: search accounts, see their records, and **block**, **deactivate** or
**suspend** spam accounts. Creating accounts and granting `admin` is done with the CLI
(section 4).

![Administration: users](screenshots/admin-users.png)

### Records, drafts, communities

**Deposits > Records / Drafts** and **Communities**: every item, whoever owns it. Use them to
delete or restore records (section 6), clear abandoned drafts, and fix community settings when
the owner isn't available. The importer's `--cleanup-drafts` deletes leftover importer drafts.

### Bookstore: register a publication for sale

New maps (and any other publication the bookstore sells) are registered in **Lightspeed**, the
bookstore's inventory, from here instead of being typed in again.

**Where:** the record page's **Bookstore** box (administrators only, under *NMBGMR
publication*) > **Register for sale**, or **`/nmbgmr/lightspeed`**, which lists maps newest
first; tick *Not in the bookstore yet* to see what still needs doing, or pick another series.

**The form** has one row per format the bookstore sells (paper copy, CD/DVD):

| Column | What to do |
|---|---|
| **Sell** | Tick each format to create. Formats already in Lightspeed show their item instead |
| **SKU** | Filled in from the series and number (`OF-GM-318`, `OF-GM-318-CD`; the same abbreviations as the DOIs). Change it only if the bookstore uses a different code for this one |
| **Price** | Optional. Leave blank and the bookstore sets it in Lightspeed |

**Register in Lightspeed** creates one Lightspeed item per ticked format, named "OF-GM 318:
*title*", and lists the items on the record (a metadata edit: same version, same DOI; the box
on the record page shows them). If Lightspeed already has an item with that SKU, it is linked
instead and its price is left alone, so registering twice never makes duplicates.

Stock counts, taxes and the price (if left blank) are set in Lightspeed as usual.

**If it says the record has unpublished edits:** someone has a draft of the record open. Publish
or discard that draft, then register again; any items already created are just linked.

**Demo mode.** While the site is in demo mode (a blue *Demo mode* note at the top of the page),
nothing reaches Lightspeed: the items are made up (numbers from 900001) and tagged *demo* on the
record. Use it to try the steps; the demo items are replaced when the real account is connected.

**Connecting Lightspeed (once, and after a "reconnect" message):** `/nmbgmr/lightspeed` >
**Connect Lightspeed**, sign in with a Lightspeed employee login allowed to edit inventory, and
approve. The site keeps the authorization in Google Secret Manager; nobody needs to copy keys.

### Audit logs and OAI-PMH sets

**Logs > Audit logs** records who created, edited, published or deleted what (enabled here).
**Site management > OAI-PMH** defines extra harvesting sets, e.g. one per series for a library
catalog. See [Sets](https://inveniordm.docs.cern.ch/reference/oai_pmh/#sets)
**(Invenio docs)**.

---

## 10. Bulk work: the GeoInfo importer and parity check

`scripts/seed_geoinfo.py` is the bridge between GeoInfo's catalog and the repository. It needs
an administrator's personal access token. Every mode is safe to re-run, and most take
`--dry-run`. The full option list is in the README's
[Sample data from GeoInfo](../../../README.md#sample-data-from-geoinfo); the ones staff use day to day:

| Task | Command |
|---|---|
| Bring in newly posted GeoInfo publications | `--series ofr --numbers 652,653` |
| Everything in a series that's missing | `--series circular --count 10000` |
| Refresh metadata after GeoInfo was corrected | `--update --series ofr --numbers 615` |
| Backfill PDF text (full-text search, "In the PDF" page jumps) | `--update --fulltext --count 10000` |
| Add the rights statement where it's missing | `--set-rights --dry-run`, then without `--dry-run` |
| Merge author name spellings | `--normalize-authors --dry-run`; it lists the names it won't merge for you to review |
| Tidy types, subjects, duplicated county lists | `--tidy-metadata --dry-run` |
| Remove accidental duplicate imports | `--dedupe` |
| Refresh community logos, pages and membership | `--communities-only` |
| Refresh the Data & Web Services records | `--data-services` |

Run small jobs from your machine. To avoid re-exporting the token in every terminal, copy
`.env.example` to `.env` at the repo root and put `INVENIO_URL` and `INVENIO_TOKEN` in it; the
scripts read it (it is gitignored, so it stays on your machine). A variable exported in the
shell still wins.

```bash
INVENIO_TOKEN=<token> python3 scripts/seed_geoinfo.py --series ofr --numbers 652 --dry-run
```

Run big ones (whole series, files of hundreds of MB, full-text backfills) **inside the
cluster**, where files move at datacenter speed:

```bash
INVENIO_TOKEN=<token> scripts/run_import_job.sh --update --fulltext --count 10000
kubectl -n invenio logs -f job/geoinfo-import
```

Starting `run_import_job.sh` again **deletes the running job first**. While a big import runs,
use your own machine for anything else.

### Parity check: is everything from GeoInfo here?

```bash
python3 scripts/parity_check.py              # ~2-4 min, writes parity-report.html
python3 scripts/parity_check.py --deep       # also DOIs and file lists (~25 min first run)
```

The report lists, per series, what's missing, duplicated, not on GeoInfo, or different (title,
year, authors, files, not on the map), with a reason for each difference and CSV export. Run it
after a big import and before telling anyone the catalog is complete.

---

## 11. Usage statistics

Views and downloads appear on record pages (once non-zero) and drive the *Most viewed* / *Most
downloaded* sorts. They are **not** live: events go through a queue and are aggregated by
scheduled tasks, so new activity shows up within about an hour.

What is not counted: the in-page PDF preview, and the importer fetching PDFs back for covers
and full text. Bots are flagged as machine traffic.

### The usage dashboard

**Usage dashboard** in the footer (signed-in users) opens `/usage`:

- totals, views and downloads in the last 30 days compared with the 30 before, and questions
  to Ask the library;
- views and downloads per month for two years (complete months; the current month's count so
  far is given in words), with the numbers as a table;
- views and downloads by series and by county (top 15);
- the most downloaded and most viewed publications, last 30 days or all time;
- Ask the library questions per day, and, for **administrators only**, the latest questions
  (text and time, no user, kept 30 days).

![Usage dashboard](screenshots/usage.png)

**Download CSV** gives one row per publication with its all-time views and downloads: the
figures for annual reports and grant applications.

If counts stop moving, an operator runs `scripts/stats_check.sh` to see which stage stopped
(`--fix` pushes everything through). The other two stats scripts and their caveats are in the
README's
[Usage statistics](../../../README.md#usage-statistics-rights-policies) section.
Upstream: [Usage statistics](https://inveniordm.docs.cern.ch/maintenance/internals/statistics/)
**(Invenio docs)**.

---

## 12. DOIs, citations, OAI-PMH and the API

**DOIs.** The Bureau registers its DOIs (`10.58799/...`) with DataCite itself. Records carry
them as **externally managed** DOIs: shown on the page and used in citations, exports, OAI-PMH
and Google Scholar tags, but **nothing is minted or updated** from this site
(`DATACITE_ENABLED = False`). The DataCite metadata and landing URL are maintained in DataCite
Fabrica, as before. If the Bureau later wants the repository to register DOIs, that is a
configuration change:
[DOI registration](https://inveniordm.docs.cern.ch/operate/customize/dois/) **(Invenio docs)**.

**Citations.** Every record page has the citation box and *Export*. The box leads with the
Bureau's style (series and number included, DOI as the link); the CSL styles below it (APA,
...) can't show the series. The site's `/help/cite` page tells the public to cite the DOI.

**DOI requests.** Depositors don't request DOIs here. The upload form's DOI question only
records a DOI the publications office has already registered (*Yes, I already have one*);
*Get a DOI now!* registers nothing. Ask the publications office for a DOI before depositing a
publication that needs one, and leave the field empty until then: a curator adds it when the
DOI is registered.

**OAI-PMH**, for library catalogs, Google Scholar and aggregators:
`/oai2d?verb=Identify`, `/oai2d?verb=ListRecords&metadataPrefix=oai_dc` (also `datacite`,
`oai_datacite`, `datacite4`, `marcxml`, `marc21`, `dcat`). The contact shown to harvesters is
`data-services-nmbg@nmt.edu` (`contact_email` in `envs/prod/app`). Reference:
[OAI-PMH](https://inveniordm.docs.cern.ch/reference/oai_pmh/) **(Invenio docs)**.

**REST API**, for partners and scripts. Reading needs no token:

```bash
curl -s "https://136-81-238-209.sslip.io/api/records?q=Ogallala&size=5"
curl -s "https://136-81-238-209.sslip.io/api/nmbgmr/map-search?bbox=-107.1,33.9,-106.7,34.2&size=20"
```

`/help/api` on the site documents the Bureau endpoints (map search, GeoJSON). The standard
endpoints are in the [REST API reference](https://inveniordm.docs.cern.ch/reference/rest_api_index/)
**(Invenio docs)**.

---

## 13. Operations quick reference

For operators. The README has the details: [Deploy](../../../README.md#deploy),
[Instance image](../../../README.md#instance-image), and
[Known caveats](../../../README.md#known-caveats).

| Task | Command |
|---|---|
| Cluster credentials | `gcloud container clusters get-credentials invenio-prod --region us-west3` |
| Build and deploy a new image | `scripts/deploy.sh` |
| After deploying: new custom fields | `kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records custom-fields init` |
| After deploying: static pages changed | `kubectl -n invenio exec deploy/invenio-worker -- invenio rdm pages create --force` |
| After deploying: vocabularies changed | `kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records add-to-fixture resourcetypes` |
| Web logs | `kubectl -n invenio logs deploy/invenio-web -c web --tail=200` |
| Worker logs | `kubectl -n invenio logs deploy/invenio-worker --tail=200` |
| Ask the library log lines | `kubectl -n invenio logs -l app.kubernetes.io/component=web --tail=-1 --prefix \| grep "nmbgmr ask"` |
| Rebuild search indices (slow) | `kubectl -n invenio exec deploy/invenio-worker -- invenio rdm rebuild-all-indices` |
| Shell with the app loaded | `kubectl -n invenio exec -it deploy/invenio-web -c web -- invenio shell` |
| Try a template or page change locally | the docker-compose stack in [`dev/`](../../../dev/README.md) |

Upstream: [Logs](https://inveniordm.docs.cern.ch/operate/ops/logging/),
[Back up search indices](https://inveniordm.docs.cern.ch/operate/ops/backup_search_indices/),
[Invenio CLI commands](https://inveniordm.docs.cern.ch/reference/cli_invenio/),
[Upgrade from v13 to v14](https://inveniordm.docs.cern.ch/releases/v14/upgrade-v14.0/) and the
[release notes](https://inveniordm.docs.cern.ch/releases/) **(Invenio docs)**.

---

## 14. Known issues and gaps

| Issue | Effect | Workaround / what's needed |
|---|---|---|
| No outgoing e-mail | No request or comment notifications | Curators check their requests. Needs an SMTP/relay service |
| No ORCID login | Sign-in is through the Bureau's Authentik only | Add ORCID as a second [login provider](https://inveniordm.docs.cern.ch/operate/customize/authentication/) **(Invenio docs)** if outside depositors need accounts |
| Temporary address (`*.sslip.io`) | Links and harvesters point at an IP-based name | A Bureau hostname and DNS from NMT IT; then update the DataCite landing URLs |
| Hand-uploaded records get no full text or generated cover | They're findable by metadata only | Section 5B note |
| Scanned PDFs have no text layer | Not full-text searchable | OCR them (e.g. `ocrmypdf`) and publish a new version |
| OpenSearch has no snapshots | A lost index is rebuilt from the database, slowly | README [Known caveats](../../../README.md#known-caveats) |
| Terms, privacy and deposit policies are drafts | | Bureau review, then edit `image/app_data/pages/` |
| Bibliography of New Mexico Geology is a partial copy | GeoInfo's search lists at most 500 results, so busy years (1980 on) can't be read completely; citations added through the upload form aren't marked as citation-only | An export of the GIC's bibliography database; an upload-form widget for `nmbgmr:bibliography` (docs/nm-geology-bibliography.md) |

---

## 15. Keeping this guide and its screenshots current

Every screenshot here is generated. `image/app_data/guide/screenshots/shots.json` lists each one: the page,
window size, what to click or type first, what to crop to. `scripts/docs_screenshots.js`
replays the list in a headless browser. When the site changes, regenerate rather than
hand-editing images.

```bash
npm install --no-save playwright && npx playwright install chromium   # once
node scripts/docs_screenshots.js                                      # public pages, live site
INVENIO_EMAIL=you@nmt.edu INVENIO_PASSWORD='...' \
  node scripts/docs_screenshots.js --auth-only                        # upload form, dashboard, admin
node scripts/docs_screenshots.js --check                              # every image in the docs exists
```

Full instructions, including adding a new screenshot and taking the signed-in ones from the
local `dev/` stack so no test data lands on the live site, are in
[`image/app_data/guide/screenshots/README.md`](screenshots/README.md). `image/app_data/guide/screenshots/captured.json`
records where and when each image was taken.

When you change a workflow, update the section here in the same pull request, and add or
re-take the screenshot that shows it.

Text and screenshots reach `/help/guide` on the site only with the next image build and deploy
(`scripts/deploy.sh`); no `invenio` command is needed afterwards.

---

## 16. InvenioRDM documentation index

The upstream pages most useful to Bureau staff, by task:

| Task | Upstream page |
|---|---|
| What InvenioRDM is | [Features overview](https://inveniordm.docs.cern.ch/features/) |
| Records: create, restrict, export | [Records](https://inveniordm.docs.cern.ch/use/records/) |
| Communities: settings, members, curation | [Communities](https://inveniordm.docs.cern.ch/use/communities/) |
| Reviewing, commenting | [Requests](https://inveniordm.docs.cern.ch/use/requests/) |
| Administration panel | [Administration](https://inveniordm.docs.cern.ch/use/administration/) |
| Notifications (once e-mail exists) | [Notifications](https://inveniordm.docs.cern.ch/use/notifications/) |
| Users and roles from the CLI | [Manage users and roles](https://inveniordm.docs.cern.ch/operate/customize/users/) |
| Custom fields (how `nmbgmr:*` work) | [Add fields to records](https://inveniordm.docs.cern.ch/operate/customize/metadata/custom_fields/records/) |
| Resource types and other vocabularies | [Vocabularies](https://inveniordm.docs.cern.ch/operate/customize/vocabularies/) |
| Facets and sort options | [Change facets/sorting](https://inveniordm.docs.cern.ch/operate/customize/search/) |
| Static pages | [Static pages](https://inveniordm.docs.cern.ch/operate/customize/static_pages/) |
| Versions and file changes | [Files and versioning](https://inveniordm.docs.cern.ch/operate/customize/file-uploads/files-and-versioning/) |
| Deleting records | [Record deletion](https://inveniordm.docs.cern.ch/operate/customize/record_deletion/) |
| DOIs | [DOI registration](https://inveniordm.docs.cern.ch/operate/customize/dois/) |
| Sign-in providers | [Authentication](https://inveniordm.docs.cern.ch/operate/customize/authentication/) |
| E-mail | [Emails](https://inveniordm.docs.cern.ch/operate/customize/emails/) |
| Metadata model and export formats | [Metadata reference](https://inveniordm.docs.cern.ch/reference/metadata/) |
| Harvesting | [OAI-PMH](https://inveniordm.docs.cern.ch/reference/oai_pmh/) |
| API | [REST API](https://inveniordm.docs.cern.ch/reference/rest_api_index/) |
| Upgrading | [Releases and upgrade guides](https://inveniordm.docs.cern.ch/releases/) |
