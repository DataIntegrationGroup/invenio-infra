# Errors found on GeoInfo during the repository import

Errors in GeoInfo's own pages (and the NMBGMR map portal) that the importer
(`scripts/seed_geoinfo.py`) corrects as it imports, so the repository records are right even
though the source still has them. Worth fixing at the source too; each row says where.

The corrections live in two tables in the importer, each entry with its reason:
`SOURCE_CORRECTIONS` (publication data) and `NAME_ALIASES` (author names). "Confidence" says
how sure the correction is: **certain** for plain misspellings, **likely** where the right
form was chosen from how the person is credited everywhere else (record counts, dates).

## Publication data

| Publication | On GeoInfo | Corrected to | How it was checked |
|---|---|---|---|
| OF-GM 139 | Title says *Rogers Ruins quadrangle, **Cibola** County* | **Otero** County | The map's own report ("Rogers Ruins Quadrangle, Otero County") and its footprint in the map portal (Timberon, Sacramento Mountains) |
| RM-12 | Byline scale "1:1,000,**00**" | 1:1,000,000 | Statewide Landsat photomap, the same scale as the other statewide Resource Maps |
| Mineral Symposium 2012.468 | Authors "W. W., **Jr Atkinson** and Sherman P. Marsh" | Atkinson, W. W., Jr.; Marsh, Sherman P. | The "Jr" sits between the initials and the surname, so the byline read as two people "W., W." and "Atkinson, Jr" |
| Scenic Trip 16 | Bookstore list byline "Lozinsky**.** R. P.; Harrison, ..." | Lozinsky, R. P. | A period for the comma split the name into "Lozinsky" and "R. P." |
| Isochron/West 12.5 | Authors "Taggart, J.E**'** Brookins, D.G." | Taggart, J.E.; Brookins, D.G. | An apostrophe for the semicolon |
| Isochron/West 47.12 | Authors "M.J. Aldrich **JR.**" | Aldrich, M.J., Jr. | The suffix read as a surname |
| Isochron/West 51.19 | Authors "Clark, **A,H.**" | A.H. Clark | A comma inside the initials |
| Isochron/West 56.21 | Authors "Sheriff, S.D. Gunderson, J.A." | Sheriff, S.D.; Gunderson, J.A. | No separator between the two authors |
| New Mexico Geology v30n1.3 | Authors "Williamson, Thomas E**.l** Nichols, Douglas J. and Anne Weil" | Thomas E. Williamson, **Douglas J. Nichols**, Anne Weil | A mistyped separator ("E.l" for "E.;") merged two authors and lost Douglas J. Nichols |

## Author names misspelled on GeoInfo

| On GeoInfo | Correct form | Where it appears | Confidence |
|---|---|---|---|
| McLemore, **Virgina** T. | McLemore, Virginia T. | OFR 459 | certain |
| **Mclemore**, V. T / Virginia T. | McLemore | NMG v37n3.59; OFR 533 | certain |
| Kempter, **Kurt** A. | Kempter, Kirt A. | OF-GM 136, 138 | certain |
| Clemons, **Russel** E. | Clemons, Russell E. | NMG v14n1.1 | certain |
| Frechette, **Jebediah** D. | Frechette, Jedediah D. | NMG v32n1.19 | certain |
| DuChene, **Harvet** R. | DuChene, Harvey R. | GM 45 | certain |
| **Cikowski**, Colin T. | Cikoski, Colin T. | OF-GM 136 | certain |
| **Andronicus**, Chris | Andronicos, Chris | OF-GM 16 | certain |
| **Ayakway**, G. | Ayakwah, Gertrude F. | OFR 523 | certain |
| **Boakue**, K. | Boakye, Kwaku | OFR 523 | certain |
| **Gutieerez**, L. | Gutierrez, Luiz A. F. | OFR 523 | certain |
| **Hallet**, Ben | Hallett, Benjamin | OF-GM 145 | certain |
| **Kelly**, V. C. | Kelley, Vincent C. | Circular 156 | certain |
| **Sandford**, A. R. | Sanford, Allan R. | Circular 126 | certain |
| **Shoemaker**, John W. | Shomaker, John W. | OFR 84 | certain |
| **Blagborough**, John W. | Blagbrough, John W. | NMG v27n2.31 | certain |
| **Froost**, S.J. | Frost, Stephen J. | RM-11 | certain |
| Pearthree, **Kristen** | Pearthree, Kristin S. | NMG v42n2.82 | likely |
| Hook, **Steven** C. | Hook, Stephen C. | OF-GM 92, 142 | likely (Stephen C. on 13 records) |
| Koning, Daniel **H.** | Koning, Daniel J. | OF-GM 245 | likely (Daniel J. on 60 records) |
| Heynekamp, Michael **H.** | Heynekamp, Michael R. | OFR 444A | likely (M. R. elsewhere) |
| Jones, Glen **R.** | Jones, Glen E. | OFR 494 | likely (Glen E. on 9 records) |
| Land, Lewis **B.** | Land, Lewis A. | OFR 558 | likely (Lewis A. on 4 records) |
| Timmons, Stacy **W.** | Timmons, Stacy S. | OFR 511 | likely (Stacy S. on 5 records) |
| Arkell, Brian **M.** | Arkell, Brian W. | OFR 211 | likely (Brian W. on 2 records, same year) |
| Osburn, **Glen** R. | Osburn, G. Robert (Glenn R.) | OFR 352 | likely |

Not errors but merged into one form: nicknames and short forms the same person uses in
different publications (Bill / William C. McIntosh, Dan / Daniel J. Koning, Dave / David W.
Love, Rudy / Rudolph R. Schwarzer, ...) and initials. Those are in `NAME_ALIASES` too, and
the automatic merge (`--normalize-authors`) handles initials ("Koning, D. J.").

## Other problems on GeoInfo pages

| Where | Problem |
|---|---|
| Lite Geology 7 | Byline "other staff of the New Mexico Bureau of Mines and **MI**neral Resources" (read as the Bureau). |
| Lite Geology 3 | Author "George**.** Zamora" in the issue's article list. |
| Decision-Makers 2002 | The download link reads "PDF of the entire **2001** guidebook" (it is the 2002 one); the Introduction link is never closed, so the page's last-modified date sits inside it; "New **Mixico**", "**Mutiple** Land Use". |
| GM 6, 12, 13, 14, 15, 23 | The "Related 30-minute geologic maps" lists spell GM 1 as "**Hillboro** Peak" (Hillsboro Peak). |
| New Mexico Geology back issues | 15 Data Repository links read `http://geoinfo.nmt.edu.nmt.edu/repository/index.cfm?rid=...` (domain doubled; they don't resolve). The import uses the repository ID, so it isn't affected. |
| New Mexico Geology volumes 45-46 | The back-issue list shows no DOIs, though the article PDFs print them (10.58799/NMG-v45n1.1, v46n1.1, v46n2.21, v46n3.31). The import reads them from the PDFs. v47n1.1 has none in either place yet. |

## In the NMBGMR map portal

| Where | Problem |
|---|---|
| Geologic_Resources layer 141 ("Geologic Maps at Other Scales") | Two rows for GM 13: one is Alum Mountain (108°30'-108° W, 33°-33°30' N, as on the map sheet), the other is the Virden cell (109°-108°30' W, 32°30'-33° N, GM 15). The importer uses the sheet's extent (`SHEET_EXTENTS`). |

## Still to confirm (not corrected, or corrected on a guess)

- **Watrus / Watrous**: "Watrus, James M." (OFR 445) and "Watrous, Jim" (Circular 209). Merged
  as Watrous, James M.; if the right spelling is Watrus, change the two entries in
  `NAME_ALIASES`.
- **Kelley, Scott** (OF-GM 96): left as is. The same map also credits Shari Kelley, so it may be
  a second person or a duplicate entry on GeoInfo.
- **Isochron/West 6.37 and 7.1**: GeoInfo credits 6.37 to just "Shell" and lists the last
  author of 7.1 as "Mangum" with no initials; left as listed.
- **Rogers, S. A.** (OF-GM 27, 2000) and **Rogers, Stephen** (OF-GM 56, 2002): possibly one
  person; left separate.

## For reference: importer problems, not GeoInfo errors

These came up during the same work but were bugs in the import, since fixed: two-word
surnames split wrongly ("Allen, Bruce R. Van" for Bruce R. Van Allen; Donald G. Van
Delinder), the GM "Related maps" lists read as contributors ("Peak, Hillsboro"), map scales
in bylines read as author names, a byline naming people and "staff of" the Bureau read as one
organization, and the longest form of a name winning a merge even when it was a one-off
("John Rick" for John R. Lawrence).
