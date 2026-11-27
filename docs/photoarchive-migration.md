# Photo & Document Archive → InvenioRDM

Plan, field mapping and open questions for moving the NMBGMR Photo & Document Archive
(photoarchive.nmt.edu, ResourceSpace SVN 10.7) into this repository. The importer is
`scripts/seed_photoarchive.py`; its tests are `scripts/tests/test_seed_photoarchive.py`.

## What the archive holds

Counted from the archive's anonymous CSV export, November 2026:

| ResourceSpace type | Resources | Restricted | Goes to |
|---|---:|---:|---|
| Photo | 7,520 | 307 | community `nmbgmr-photo-archive` ("Photo Archive") |
| Document | 3,138 | 359 | community `nmbgmr-document-archive` ("Historic Document Archive") |
| Samples | 3,531 | 2 | **not imported**: Ocotillo (see below) |
| PubVisuals, PubMaps | 1 each | 2 | not imported (test records) |

Photos are mostly scanned prints, slides and negatives (JPEG; 323 TIFF). Documents are
almost all PDFs (3,101), mostly mine reports, sketch maps, field notes, assays,
correspondence and newspaper clippings.

**Samples stay out.** Core, cuttings, thin-section and hand-sample images carry a well or
mine, a box number and a depth interval (`SampleBox`, `IntervalTop`, `IntervalBottom`,
`IntervalUnit`, `SampleType`), keyed to Subsurface Library well and core headers. That is
Ocotillo's Thing → Sample model (`depth_top`/`depth_bottom`), and Ocotillo already has
`Asset` + `AssetThingAssociation` for files on a well. Imported here, they would become
records whose depth and box live in free text with no link to the well.

## Field mapping

`row[...]` is the CSV column; "tech info" is the record's *Technical information*
additional description, a labelled list (shown on the record page, searchable).

### Identity, access, files

| Archive | InvenioRDM | Notes |
|---|---|---|
| Resource ID | `metadata.identifiers` url `https://photoarchive.nmt.edu/pages/view.php?ref=<id>`; tech info | The import key: re-runs match on it. `--map-out` gives the redirect table. |
| Resource type | community; `resource_type` | Photo → `image-photo`. Document → see below. |
| Access Open / Restricted | `access.record` public; `access.files` public / restricted | The archive already shows restricted items' metadata to anyone. |
| original file | file, `default_preview` | TIFF originals also get the archive's screen JPEG (`<name>_screen.jpg`) as the preview. |
| alternative files | extra files, with the alternative's description | e.g. the back of a photo, another view (251 photos say "See alternative photo"). |
| "pre" preview | search-result thumbnail (cover sidecar, `nmbgmr_site/covers.py`) | PDFs without one get their title page rendered, as for publications. |
| PDF text | full-text index (`/api/nmbgmr/fulltext`) | Same as GeoInfo publications. |
| Status, Contributed by, Date entered | `dates` (available) for Date entered | Status is always Active. Contributed by (the archive staff member who uploaded) is dropped. |

Document resource type, first match wins: PublishedDocType (newspaper / journal article,
newsletter → `publication-article`; book, guidebook → `publication-book`; excerpt →
`publication-section`; bulletin, circular → `publication-report`); Unpublished = Thesis →
`publication-dissertation`; Document Type Report or Unpublished Other/Consultant Report →
`publication-report`; any Map Type, Document Type Sketch Maps / Maps / Mine Locations, or
subject keyword Map → `image-map`; otherwise `publication-other`. Result: 1,823 reports,
654 maps, 271 articles, 110 excerpts, 35 books, 11 theses, 234 other.

### Description

| Archive | InvenioRDM | Notes |
|---|---|---|
| Title | `title` | 99% present; otherwise "Photo <id> (<filename>)". Titles are already descriptive. |
| Comments | `description` | |
| Creator | `creators` | Parsed with the GeoInfo importer's name parser ("Schrader, F. C.", "Dr. Virginia McLemore"). Blank for 2,260 photos and 1,393 documents → one organizational creator "Unknown", not the Bureau. |
| Historic date | `publication_date`; `dates` (created, with the original text) | Free text in 1,400+ spellings; see Dates. |
| Keywords Main / Subject / Other, Commodity, document genre columns, RockTypeTree, county | `subjects` | Free keywords. |
| Credit | `rights[].description`, prefixed "Credit: …" | The line to cite when reproducing. |
| Copyright code | `rights` | See Rights. |
| GrantFund | `funding` | USGS NGGDPP award numbers (G20AS00008, G21AP10434, G24AP00166) → funder U.S. Geological Survey, award number. Healy Foundation → funder. Internal codes (UPGA10/20, Laramide Porphyry, ...) → tech info. |
| URL-DOI | `related_identifiers`, relation `isderivedfrom` | The archive copy is a scan of the cited publication. |
| PublicationTitle, Volume, Issue, PageRange, Publisher | tech info "Published in" | e.g. "Bulletin 111: One Hundred Years of Coal Mining…, p. 177 (NMBGMR)". |

### Place

| Archive | InvenioRDM | Notes |
|---|---|---|
| Latitude, Longitude | `metadata.locations` GeoJSON Point; `nmbgmr:region_of_interest` ~110 m square, `nmbgmr:region_precision` = `point` | Map search matches regions, so a point becomes a small square; it draws as a tiny footprint. 6,775 photos and 2,599 documents mapped. |
| datumcoord, LocationSource | tech info "Coordinates" | Not converted. NAD27 → WGS84 is 40–90 m in New Mexico, inside the square. |
| Location | `locations[].place` | |
| County | `nmbgmr:counties` | Only New Mexico counties ("Dona Ana" → "Doña Ana"); out-of-state counties stay in subjects and place. |
| Mining District | `nmbgmr:mining_districts` (new) | Kept as catalogued, e.g. "Magdalena DIS221". |
| Mines database ID; Database_RecordID when the category is Mines DBase | `nmbgmr:mine_ids` (new) | e.g. NMSJ0400: the link to the mines database. |
| Historic mine ID, other Database_CategoryTree/RecordID | tech info | |

Coordinates of a New Mexico item that fall outside the state are dropped (16), and six
that lost the minus sign on the longitude are fixed (noted in tech info).

### Archive and physical item

| Archive | InvenioRDM |
|---|---|
| Collection or Project name | `nmbgmr:archive_collection` (new), e.g. "Clarence L. Krebs Collection" |
| Commodity | `nmbgmr:commodities` (new), lower-cased; also subjects |
| Media, Print Color, Source, dpi, Scan date, Camera, Negative No., Slide No., DocumentQuality, MapNo, Map Type, RoomLocated, Folders, NMBGMRCollectionID, HistoricExplanation | tech info |

## Dates

The "Historic date" column is free text. `parse_date()` reads ISO dates and months,
`2025/09/25`, US-order `12/31/2021` / `11-19-91`, `~1890` and "circa"/"early"/"late"
(approximate), decades (`1990s` → 1990/1999), ranges (`~1930-1950`, `1890/1910`,
`1989-01/1989-02`) and "June 1979". 82% of photos and 79% of documents get a date.

The rest is "Unknown", blank, "Pre 1998" and a handful of typos. Those get an interval as
`publication_date`: 1850 to the "Pre" year, or to the year the item was entered. Invenio
needs a date, and an interval is honest where a guessed year is not.

`publication_date` holds the historic date because that is what people browse a photo
archive by ("Newest/Oldest", the date facet). DataCite would put the digitization year
there and the historic date under Created; this does the reverse, and keeps both.

## Rights

The archive's copyright codes say how to use an item more than who holds the copyright.
The mapping is cautious, and **the archivist should confirm it before the import**:

| Copyright code | Count (photo / doc) | Rights statement |
|---|---:|---|
| Please use citation included with item. | 5,276 / 1,159 | "Use with credit" (custom: reproduce with the credit line; contact NMBGMR for publication or commercial use) |
| NMBGMR | 1,395 / 1,661 | the Bureau statement used for publications (InC-EDU) |
| Educational use only. Contact NMBGMR. | 433 / 61 | InC-EDU |
| Copyright unknown. | 281 / 66 | UND (Copyright Undetermined) |
| USGS | 92 / 36 | NoC-US (U.S. government work) |
| BLM | 20 / 9 | NoC-US (U.S. government work) |
| All rights reserved. | 3 / 121 | InC |
| NMGS | 0 / 2 | InC, © New Mexico Geological Society |
| blank | 20 / 23 | CNE (Copyright Not Evaluated) |

## Repository changes

`image/invenio.cfg`:

- New custom fields `nmbgmr:commodities`, `nmbgmr:mining_districts` (multiple keywords),
  `nmbgmr:archive_collection`, `nmbgmr:mine_ids`, in an "NMBGMR archive" section shown under
  the record's additional details.
- `nmbgmr:region_precision` accepts `point`. Map search's "footprint" filter only leaves out
  `county`, so points are included.

Map search (`image/site/nmbgmr_site`): archive items are their own layers, **Photos** and
**Documents**, off until switched on in the Layers panel, so the page stays publication-first. They are
drawn as dots in the archive logos' colours, clustered when zoomed out (click a cluster to zoom
in), with the archive thumbnail in the results list and the hover popup. The API takes
`layers=publications,photos,documents`; archive items are the `point` records, photos the
`image-photo` ones, and the series filter narrows only the publications layer. Without `layers`
the API behaves as before.
- Commodity and Mining district facets on the search page (hidden when empty, so they show up
  only once archive records are in a result).

New custom fields need the record index mapping updated after the deploy, as for the earlier
`nmbgmr:` fields:

```bash
kubectl -n invenio exec deploy/invenio-worker -- invenio rdm-records custom-fields init
```

## Demo

`scripts/seed_photoarchive.py --demo` imports a 47-item sample (37 photos, 10 documents)
shipped in `scripts/photoarchive_demo/`: its export rows and the files the archive offers
anonymously. No API key or file copy needed; see that folder's README.

## Running it

1. **Export metadata.** On photoarchive.nmt.edu, search with the type filter (Photo, then
   Document), choose Actions → *CSV Export - metadata*, tick *Include data from all
   accessible fields*. Signed in as an admin, the export also covers anything hidden from
   anonymous users.
2. **Get file access.** Either an API key for a ResourceSpace admin account (user → API key)
   plus an allow rule for the importer in the site's browser check, or a copy of the
   originals from the archive server (`--files-dir`, matched on Original filename, then on
   resource ID).
3. **Check the mapping.** `--stats` summarizes everything offline; `--refs 1,25,983 --dry-run`
   prints records as JSON.
4. **Check the API.** `--check-files --limit 5` resolves and downloads five originals. The API
   client follows ResourceSpace's documented request signing (`sha256(key + query)`, positional
   `paramN`) but has not yet run against this archive.
5. **Trial import.** `--limit 50` into a test instance; review a few records, the map search
   and the thumbnails.
6. **Full import.** Both exports, `--map-out photoarchive-map.csv`. Run from Cloud Shell or
   another GCP host so files move at datacenter speed (the exports are too big for the
   ConfigMap `scripts/run_import_job.sh` uses). About 10,700 records with every original;
   `--workers` (default 4) sets parallelism. Re-runs skip what's imported.
7. **Cut over.** Redirect `view.php?ref=<id>` to the record using the map file, freeze the
   archive read-only, and retire it after a parity check.

```bash
X=path/to/exports
python3 scripts/seed_photoarchive.py --export $X/photo.csv --export $X/document.csv --stats
```

```bash
RS_USER=... RS_KEY=... INVENIO_URL=... INVENIO_TOKEN=... \
  python3 scripts/seed_photoarchive.py --export $X/photo.csv --export $X/document.csv \
  --rs-url https://photoarchive.nmt.edu --map-out photoarchive-map.csv
```

## Open questions

- **Rights**: confirm the table above, especially "Use with credit" for the 6,400 items coded
  "Please use citation included with item."
- **Restricted items**: their files go in restricted (staff only). Are any so sensitive that
  their metadata should be restricted too?
- **Ongoing cataloguing**: if staff still add material weekly, InvenioRDM's one-record deposit
  form is slower than ResourceSpace's batch upload and edit. Either keep cataloguing in a
  spreadsheet and re-run this importer (it adds new IDs), or build a batch-upload page.
- **Download sizes**: the archive offers original / low-resolution print / screen sizes;
  InvenioRDM serves the files as stored (originals, plus screen JPEGs for TIFFs).
- **Vocabularies**: commodities and mining districts are free keywords with the archive's
  spellings ("Carlsbad Potash DIS038", "silver, gold"). A curated vocabulary would tidy the
  facets.
- **Samples**: load into Ocotillo as Sample + Asset, from the same export (`samples.csv`).
