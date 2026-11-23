# Demo presentation: NMBGMR Data Repository (proof of concept)

Handoff brief for the agent building the slides. Everything below the "Outline" heading is a
draft to turn into a deck; the sections before it are context and constraints.

## Purpose and audience

- **Audience:** Bureau managers, mostly non-technical. They know GeoInfo and the publications
  program, not InvenioRDM, Kubernetes or Terraform.
- **Goal:** show that a modern repository can replace GeoInfo's publications pages (and grow
  into a data repository), get feedback, and get decisions on next steps.
- **Format:** about 15-20 minutes: ~10 slides plus a 6-8 minute live demo, then discussion.
- **Tone:** plain language, outcomes over technology. Lead with what staff and the public can
  do; keep the stack to one slide at the end (or an appendix).

## Constraints for the deck

- It is a **proof of concept** on a temporary address (`https://136-81-238-209.sslip.io`),
  not a launched service. Say so; don't call it production.
- **Re-check the numbers below right before presenting.** They were taken from the live site
  on 2026-11-20 after the full import and metadata refresh finished, but staff edits or new
  imports change them. Once the new home page is deployed, its numbers strip shows the current
  total, the share on the map and the full-text count. Otherwise the live API gives them:
  `/api/records?size=1` (total), `/api/nmbgmr/map-search?size=1&precision=all` (on the map).
- Don't quote costs that aren't in this brief; leave cost as a placeholder for the owner to
  fill in from GCP billing.
- Photo credit if the home-page photo appears on a slide: "San Ysidro anticline, Sandoval
  County. Photo: Adam Read, NMBGMR".
- Screenshots: capture from the live site at 2x (list under "Screenshots to capture").
- **The new home page, `/authors`, the county filter and the place/data tiles are on the
  branch `claude/admiring-goldberg-x2u7s8`, not yet deployed** when this was updated
  (2026-11-22). Before building slides 3b, 5b and 6b, open the live home page: if it still
  shows the large photo with "Browse by series" cards below and "Featured communities" further
  down, either deploy the branch first or describe the old home page.
- Title-page covers for older publications were built but not yet deployed when this was
  updated. Check `/series/bulletins`: if the older Bulletins show their title pages, describe
  them as covers; if they show red "NMBGMR Bulletin 29" placeholders, don't mention covers.

## Key facts (as of 2026-11-20, verify before use)

| | |
|---|---|
| Records | 735: 729 publications imported from GeoInfo (722 with files: PDFs, plates, map packages) + 6 supplemental datasets |
| By series | Open-file Reports 200, Open-file Geologic Maps 198, Circulars 162, Bulletins 112, Memoirs 51, Geologic Maps 6 |
| On the map | 568 records (78% of publications): 194 mapped footprints (geologic maps) + county-level areas for reports. Up from 399 before the PDF text was used to locate reports |
| Full-text search | Text of the PDFs is searchable: "Abo Formation" finds 160 records, "Santa Fe Group" 190, "Ogallala" 66, most only mentioning it inside the report. Results show the matching passage ("In the PDF: ...") |
| Located from the PDF text | 167 reports got a location from the counties their text keeps naming (e.g. OFR on the Fra Cristobal Range: Sierra County) |
| Abstracts from the PDF text | 36 records now show the report's own abstract instead of a generated summary |
| Communities | 6: NMBGMR Publications (all) + Hydrogeology & Water, Petroleum & Energy, Mining & Minerals, Geologic Mapping & Stratigraphy, Geothermal; each with its own logo |
| DOIs | 690 records carry the Bureau's existing DOIs (10.58799/...); record pages, citations, exports, the harvesting feed and Google Scholar tags include them. The other 39 have no DOI on GeoInfo either |
| Standards | OAI-PMH harvesting (libraries, catalogs, Google Scholar), DataCite/Dublin Core/BibTeX/CSL exports, REST API; Google Scholar tags now include the publication date and report series/number |
| Browsing | Series pages with covers in number order (e.g. 112 Bulletins, 1949-2024), author pages (publications, years, co-authors), previous/next within a series, "Recently published" on the home page |
| Supplemental data | 6 datasets from the GeoInfo Data Repository (e.g. Bulletin 162's water-level tables, Bulletin 163's appendices) as their own records, linked both ways to their publication |
| Covers | Publications with a cover image show it in series pages and search results; for the rest, covers rendered from each PDF's title page (**pending: verify they're live before presenting**; see constraints) |
| Speed | Map search answers in well under a second (was 3-18 s) |
| Search lands on the page | "In the PDF:" passages open the PDF at the page where the passage is (**verify after the page re-extraction run**; before it, they open the record page) |
| Ask the library | `/ask`: plain-language questions answered by Google Gemini (Vertex AI, in the Bureau's Google Cloud project) from passages of the publications, every statement cited and linked to the PDF page. Signed-in users only. Capped at 500 questions/day (**verify it answers before presenting**) |
| Place pages | `/place?lat=..&lon=..`: geology at the surface, county/quadrangle, nearest wells with water-level history (NM Water Data Initiative's Weaver API), the maps covering the spot and reports about the area. `/place` with no point opens a clickable state map |
| Home page (on the branch) | Redesigned from a staff reviewer's comments. Everything fits one laptop screen (1440x900) without scrolling: search; a numbers strip (records, % on the map, PDFs searchable by full text, years since 1946); then three panels. **Series:** with counts, plus Map search, "Look up a place" and a county filter. **Topics:** with descriptions and counts, plus a "Data & live data services" entry. **Recently published:** with covers. It stays up, without numbers, if search is down |
| Authors A-Z (on the branch) | `/authors`: every author with their number of publications, in the main menu; each name opens the author page |
| Announcements | Staff can post a site-wide banner ("maintenance Friday", "new: Bulletin 165") from Administration > Banners, no deploy needed |

## Outline

### 1. Title
"A modern home for Bureau publications and data" - NMBGMR Data Repository, proof of concept.
Presenter, date. Background: the home-page hero photo.

### 2. Why look at this now
- GeoInfo's publications pages are hand-built; search is limited to titles and catalog fields.
- Users want to find publications by place and by content, and cite them reliably.
- Data (not just reports) needs a home with DOIs and open access.
- Every new publication is typed in by hand three times: GeoInfo, the bookstore's Lightspeed
  inventory and NMMaps (slide 2b).
- *Speaker note:* keep it to the problem; no technology yet.

### 2b. One publication, typed in three times
- Diagram: a new publication (e.g. the next Open-file Report) with three arrows out of the
  publications office, each one a person typing the same title, authors, series, number, year
  and price into a different system: **GeoInfo** (the catalog pages), **Lightspeed** (bookstore
  inventory, for print and CD sales) and **NMMaps**. The DOI is registered by hand in DataCite
  Fabrica as well.
- Points:
  - Three copies of the same record drift apart: a typo fixed in one stays in the others, and
    nothing says which one is right.
  - Each step is a chance to skip one. The repository found that the most recent Open-file
    Reports (about 629 on) and Open-file Geologic Maps (about 305 on) have no DOI on GeoInfo
    (**check against Fabrica before presenting**: registered but never posted, or never
    registered).
  - Staff time per publication: **[owner to fill in: who keys what, minutes per publication]**.
- The proposal: **enter a publication once, in the repository**, through a publications-office
  review step, and let the other systems take it from there:
  - DOI registered from the repository with the Bureau's own prefix and numbering (10.58799/OFR-652),
    instead of by hand in Fabrica;
  - GeoInfo's publication pages read from the repository (or are retired and redirect to it);
  - Lightspeed and NMMaps get the new item from the repository's API or an export, instead of
    being keyed again (**to confirm with whoever runs each: what each needs, and how it
    accepts new items**).
- *Speaker note:* this is the workflow argument, and it matters more to the publications office
  than any of the search features. Today the repository is a fourth copy: it imports from
  GeoInfo after the fact. Launching it without changing that adds work instead of removing it.

### 3. What we built (one sentence + three pillars)
"A searchable, map-enabled repository holding the Bureau's publication catalog, built on
InvenioRDM, the open-source platform behind CERN's Zenodo."
- **Find:** full-text search inside PDFs, map search, look up a place, filters by series,
  county, date; browse by series (covers in number order), by topic or by author (A-Z).
- **Trust and cite:** DOIs, permanent links, standard citations and exports.
- **Grow:** communities by topic, staff uploads with review, supplemental datasets linked to
  their publications.

### 3b. The front door: built from feedback
- Screenshot: the home page at 1440x900 (whole screen, no scrolling).
- Points: a staff reviewer's comments on the first version, and what changed:
  - every way in (series, topics, recently published, map, place, county) is on one screen;
  - the topics show what each one covers;
  - the numbers say what they mean ("78% of them can be found on the map");
  - the duplicate "featured communities" carousel is gone, and "About the Bureau" became its own page.
- *Speaker note:* the point is that the site can change quickly in response to staff; each
  change was tried on a local copy of the site before going live.

### 4. Live demo (see the demo script below)
Slide is just a title and the URL, then switch to the browser.

### 5. Finding things: search that reads the reports
- Screenshot: a search for "Abo Formation": each result shows the passage from the PDF where it
  matched, highlighted ("In the PDF: The Abo Formation of Permian age directly overlies...").
- Points: a 1974 open-file report is now findable by a formation, well or place it discusses on
  page 40, not just by its title, and the result shows why it matched.
- Results show each publication's cover; filters down the left: series, county, date, file type.

### 5b. Browsing like a catalog: series and authors
- Screenshot: `/series/bulletins`, the cover grid in number order (112 Bulletins, 1949-2024).
- Screenshot: an author page, e.g. R. F. Broadhead: their publications, years, series and
  co-authors; and `/authors`, every author A-Z with counts.
- Points: the familiar GeoInfo "by series, by number" view, but with covers; every author
  name on the site leads to that author's page, and `/authors` lists them all; record pages
  step to the previous/next number in the series.

### 5c. Ask the library
- Screenshot: `/ask` with an answer to "What is the Abo Formation and where is it exposed?",
  the numbered citations and the Sources list.
- Points: ask in plain language; the answer comes only from Bureau publications and cites
  each statement; a citation opens the report at the page it came from. Runs on Google's
  Gemini inside the Bureau's own Google Cloud project, no outside AI account.
- *Speaker note:* it's a reading aid, labeled as AI-written; the sources are the authority.

### 6. Finding things: the map
- Screenshot: map search with satellite imagery, footprints colored by series, the state
  geologic map overlay.
- Points: draw an area and see every map and report covering it; geologic maps have exact
  footprints, reports are located by the counties they cover (labeled "approximate").
- 78% of the catalog is on the map. Many old reports were located by reading their text: a
  report that keeps mentioning "Sierra County" is placed in Sierra County.
- Overlays from the Bureau's own map portal: state geologic map, counties, 7.5' quadrangles;
  filters for series and years; fast (under a second).

### 6b. What do we know about this place?
- Screenshot: `/place?lat=34.06&lon=-106.9` (Socorro): geologic unit, nearest wells with a
  hydrograph, the geologic maps covering the spot, reports about the area.
- Points: one click on the map pulls together the Bureau's geologic map, groundwater data
  from the NM Water Data Initiative and our publications: the kind of answer the public
  phones in for. It's one click from the home page ("Look up a place"), next to a county
  filter for "everything about Socorro County".

### 7. A publication page
- Screenshot: Cedar Hill geologic map record: cover, PDF preview, sidebar facts (series,
  scale, counties, quadrangles), order-a-print button, satellite region map, related
  publications.
- Points: everything GeoInfo shows plus a preview, the DOI, a citation box near the top in any
  style, and "other publications covering this quadrangle or county."
- Files are labeled in plain language (Map sheet, Report, Plate 2, ArcGIS Pro map package);
  maps have "View the map sheet full screen" (zoomable, crisp).
- Reports open on their PDF; previous/next in the series at the top of the sidebar.
- Where GeoInfo had no abstract, many records now show the report's own abstract, taken from
  the PDF.

### 7b. Publications and their data
- Screenshot: Bulletin 162's record with its "Supplemental data" dataset linked, and the
  dataset record (water-level tables as CSV/XLS) linking back.
- Points: data that supported a report sits next to it, citable and on the map; this is how
  the repository grows from publications into data. The home page has its own entry for
  data ("Data & live data services": datasets plus the Bureau's live water and well data APIs).

### 8. Communities and contributing
- Screenshot: communities page with the topic logos.
- Points: topic collections curated by staff; authors can upload new work, curators review
  before publishing; records can belong to several communities.

### 9. Standards and reach
- DOIs on every record that has one; citations in APA/BibTeX/etc.
- OAI-PMH feed for library catalogs and Google Scholar; open API for partners.
- Exports in DataCite, Dublin Core, JSON.
- *Speaker note:* this is what makes the content discoverable outside our own site.

### 10. How it runs (one slide, light)
- Google Cloud, in the Bureau's project; everything defined as code (repeatable, reviewable).
- Database and files in managed Google services; backup settings still to be verified (slide 11).
- Open-source software; no license fees. Cost: **[owner to fill in from GCP billing]**.
- The whole site also runs on a laptop (Docker), so design changes are tried and reviewed
  locally before they go live.

### 11. What's left before launch (decisions needed)
- **Publishing workflow (slide 2b):** is the repository where new publications are entered?
  If yes: DOI registration from the repository, a publications-office review community with
  per-series upload forms, and feeds to GeoInfo, Lightspeed and NMMaps. If no, it stays a copy
  of GeoInfo and adds a step.
- **Address:** a real domain, e.g. repository.nmbgmr.nmt.edu (needs DNS from NMT IT).
- **Sign-in:** NMT accounts (Microsoft) and/or ORCID for staff and authors.
- **Email:** an outgoing mail service for sign-up and review notifications.
- **More data:** the 6 supplemental datasets came only from links on publication pages; the
  rest of the GeoInfo Data Repository could follow.
- **Content review:** staff pass over imported metadata: 163 records still without a location
  (mostly lab analyses and statewide reports) and 129 with a generated summary instead of an
  abstract; scanned PDFs without a text layer need OCR to become searchable.
- **Operations:** backups verified, monitoring, ownership (who maintains it).
- **Scope:** publications only at launch, or datasets too?
- **More user feedback:** the home page was reworked from one reviewer's comments; a short
  round with a few more staff and outside users before launch.

### 12. Ask / discussion
- Feedback on what managers want to see.
- Decisions: go ahead toward launch? owner? timeline? domain and sign-in approvals.

## Demo script (6-8 minutes)

Rehearse once on the day: the import may still be changing counts.

1. **Home page** `/` - everything on one screen: the search box, the numbers strip, then
   the three panels (series with counts, topics with descriptions, recently published with
   covers). Mention it was reworked from staff feedback. (Old home page, if the branch isn't
   deployed: hero, "Browse by series" cards, "Recently published", "Explore by topic" buttons.)
2. **Full-text search** - search `"Abo Formation"` (with quotes). Point at the "In the PDF:"
   passages under each result; click a passage: the PDF opens at that page.
2b. **Ask the library** `/ask` - log in first (Ask is for signed-in users only); click the example "What is the Abo Formation and where is it
   exposed?"; hover a citation, click one to open the PDF page.
3. **Filters** - on the results page, filter Series = Bulletin and a County; show the date
   histogram.
4. **Browse a series** - home page, click "Bulletins": `/series/bulletins`, covers in number
   order. Open one, then use "← Bulletin … · Bulletin … →" in the sidebar to step through the
   series. Click an author's name to reach their author page; "Authors" in the menu lists
   everyone A-Z.
4b. **County** - back on the home page, pick "Socorro" in "Browse by county…": search
   filtered to that county.
5. **Map search** `/map-search` - satellite basemap; toggle "Geologic map (1:500,000)" and
   "Counties"; draw a box around Socorro; hover a footprint; type `Mancos` to bring in reports
   located by county. Click an empty spot near Socorro, then "What do we know about this
   place?": geology, wells and hydrograph, maps covering it.
6. **A geologic map record** `/records/49893-r7c29` (Cedar Hill 7.5' quadrangle) - preview,
   sidebar facts, the Citation box (choose APA), the file labels, "View the map sheet full
   screen" and zoom in, satellite region map (switch to Topo, then "NM" to zoom out), related
   publications, "Order a print", the DOI, Export (BibTeX).
7. **A report located from its text** `/records/vh0wf-dzv75` (southern Fra Cristobal Range):
   GeoInfo gave no county; the report's text did (Sierra County), so it appears on the map
   with an "approximate region".
8. **Publication + data** - Bulletin 162 (open from `/series/bulletins`): follow its
   "Supplemental data" link to the dataset record and back.
9. **Communities** `/communities` - topic logos; open Geothermal.
10. Optional, for technical managers: `/oai2d?verb=Identify` and `/help/api`.

Backup plan: if the site or network is down, use the screenshots in slides 3b-8.
Timing: this is now 11 steps; if the slot is short, drop 4b, 7 and 10 and keep 4 brief.

## Screenshots to capture

At 1280x800, device scale 2, from the live site:
- Home page at **1440x900** (it's designed to fit that screen; the rest at 1280x800).
- Search results for `"Abo Formation"`, with covers, the "In the PDF" passages and the filter
  sidebar visible.
- `/series/bulletins` (cover grid), an author page (e.g. `/authors/Broadhead%2C%20R.%20F.`)
  and `/authors` (A-Z).
- Bulletin 162 record and its supplemental dataset record.
- Map search: satellite, overlays on, a drawn area with results listed.
- Record page `/records/49893-r7c29` (full page: citation box, file labels, map button).
- Record page `/records/vh0wf-dzv75`, sidebar with the county-level region map.
- Communities page.
- Cite dialog showing an APA citation with the DOI.

## Open questions for the owner

- Who presents, and how long is the slot?
- Cost figure for slide 10.
- Should slide 11 name a target launch date?
- Any manager-specific interests (e.g. data products, bookstore sales, partner agencies)?
- Slide 2b: who keys each publication into GeoInfo, Lightspeed and NMMaps today, and how long
  it takes; who runs Lightspeed and NMMaps, and can they take new items from a feed or import?
- Slide 2b: are the recent Open-file Reports and Open-file Geologic Maps without a DOI on
  GeoInfo registered in Fabrica?
