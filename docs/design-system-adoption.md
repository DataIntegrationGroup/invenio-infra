# Using the DataServices Design System (DSDS) in InvenioRDM

Status: **proposed**, not yet acted on. Written 2026-11-27, when the site ran InvenioRDM 14.0.4.

## Question

Can the repository's user interface be built from the DataServices Design System
(`DataIntegrationGroup/DataServicesDesignSystem`, "DSDS") instead of InvenioRDM's Semantic UI, so
that it looks and works like Ocotillo and the other DataServices apps?

## Short answer

Not for every screen. The stock InvenioRDM screens (search, deposit, communities, requests,
dashboard, admin) are React apps that InvenioRDM maintains. Switching them to DSDS means rewriting
InvenioRDM's frontend and repeating that work after every upgrade.

What is realistic:

1. Share DSDS's colors, fonts and radius across the whole site.
2. Build the pages this repo owns from DSDS components, one page at a time.
3. Leave the stock screens on Semantic UI, styled with the shared colors and fonts.

Look at this again if InvenioRDM moves to React 19 or away from Semantic UI.

## What the two stacks are

| | InvenioRDM 14 | DSDS |
| --- | --- | --- |
| Components | semantic-ui-react `^3.0.0-beta.2`, react-searchkit `^4`, react-invenio-forms `^5` with Formik | shadcn (base-nova style) on Base UI `~1.8` |
| React | `^18.3.1` | `^19.2` |
| CSS | Semantic UI built from LESS (`image/assets/less/nmbgmr/`) | Tailwind v4 with CSS variable tokens |
| Build | rspack through invenio-assets (`invenio webpack buildall` in the Dockerfile) | Vite. Apps install components with the `shadcn` command-line tool. |
| Server-rendered pages | Jinja templates using Semantic UI class names | none |

The InvenioRDM versions come from the npm dependencies declared in invenio-app-rdm 14.0.4,
invenio-assets 4.2.6, invenio-rdm-records 38.1.0 and invenio-search-ui 6.0.0. The DSDS versions
come from its `package.json`. Check both again before acting on this document.

## Why DSDS can't simply replace Semantic UI

**React version.** Current shadcn components pass `ref` as an ordinary prop instead of using
`forwardRef`, and that only works in React 19. They can't share a bundle with InvenioRDM's React
18 apps. A DSDS page needs its own bundle with its own React, and that adds a second copy of React
to any page that also loads InvenioRDM's bundle.

**CSS.** Semantic UI styles bare HTML elements (headings, `a`, `input`, `table`) across the whole
site. Tailwind's preflight resets those same elements. Loaded together, each restyles the other's
components. DSDS on an InvenioRDM page therefore needs preflight turned off and its styles scoped
to one container, or it has to render inside a shadow DOM.

**Upgrades.** InvenioRDM lets a site replace individual React components through
`react-overridable` (components are registered by ID in an overridable mapping). That works for a
handful of components. Each replacement has to run inside InvenioRDM's React 18 bundle, so it
can't be built from DSDS components. It must also keep working through every InvenioRDM release.
The deposit form is built on semantic-ui-react and Formik all the way down. Replacing it means
writing a new form, not restyling the old one.

## The three kinds of page

| Kind | Where | Can it use DSDS? |
| --- | --- | --- |
| Pages this repo owns | `image/site/nmbgmr_site/templates/semantic-ui/nmbgmr_site/` (14 templates: map search, place, place report, series, authors, ask, lightspeed, usage, vocabulary and others) | **Yes.** Each page can become a standalone DSDS bundle mounted into its template (see "How a DSDS page fits"). |
| Template overrides of stock pages | `image/templates/nmbgmr/` (18 templates: header, footer, front page, record region map and others) | **Partly.** A DSDS bundle can be mounted inside one of them, but the surrounding page stays Semantic UI. |
| InvenioRDM's React apps | search, deposit form, communities, requests, user dashboard, admin | **No, short of a rewrite.** Restyle them with the shared tokens and override individual components only where it pays off, in semantic-ui-react. |

## Options

1. **Shared tokens everywhere.** This is cheap and gives most of the visual consistency.
   - Add a `theme-nmbgmr` item to DSDS, holding the terracotta and teal palette currently in
     `site.variables`.
   - Generate the LESS brand variables from it with a script, so Semantic UI pages and DSDS pages
     take their colors from one place.
   - Weigh switching the site font from Open Sans to DSDS's Public Sans and Outfit as a separate
     decision.
2. **DSDS on owned pages.** Do it page by page, starting with map search; see
   `docs/mockups/map-search-controls.html`. Its `layer-selector`, `basemap-selector` and `map`
   items already cover most of that page.
3. **Selective overrides of stock components** where InvenioRDM's UI holds us back, for example
   search result cards and facets. These are written in semantic-ui-react and styled with the
   shared tokens. They are not DSDS components.
4. **A separate frontend.** InvenioRDM serves everything over its REST API, so a DSDS app could
   cover public browsing and search. Deposit, curation review and admin would stay on InvenioRDM's
   screens or have to be rebuilt. Treat this as a new project with its own decision, not a
   refactor.

**Recommendation:** options 1 and 2 now. Option 3 only for specific pain points. Option 4 only if
the public site has to match the DataServices apps exactly and the team accepts owning a second
frontend.

## How a DSDS page fits

The same approach MapLibre uses today, which is a vendored static asset:

- A small Vite project per page or shared, for example `image/frontend/`. It installs items with
  `shadcn add @dataservices/<item>` and builds one ES module and one CSS file into
  `image/static/nmbgmr/<page>/`.
- Tailwind runs with preflight off, and its utilities are scoped under the page's root class, for
  example `.nmbgmr-mapsearch`.
- The Jinja template keeps the site header, footer and Semantic UI page shell. It renders a mount
  `<div>` and passes configuration (series names, colors, translated strings) in a
  `<script type="application/json">` block, so translation stays in Flask-Babel.
- The Dockerfile gets a Node build stage before `invenio collect`.
- Server-side code and its tests (for example `image/site/tests/test_search_layers.py`) don't
  change.

What it costs:
- A second React (roughly 60 KB gzipped for React 19 and React DOM, plus Base UI) on each DSDS page.
- A Node toolchain in the image build.
- Moving that page's translated strings out of the template's Jinja `_()` calls into the JSON
  block.

## Gaps in DSDS this site would need filled

These belong upstream in DSDS because Ocotillo would use them as well:

- `layer-selector`: section headings, a per-layer count, All/None, and a polygon or dashed-outline
  swatch. Today `PointSwatch` draws only a circle, square or line.
- `filter-controls`: a three-way area choice (whole state, map view, drawn box) next to the
  existing map-view switch.
- `theme-nmbgmr`, described under option 1.

## What would change this decision

- InvenioRDM moving its frontend to React 19, or replacing Semantic UI. Either one lowers the cost
  of option 3 a great deal.
- DSDS adding a React 18 compatible build. Unlikely, because shadcn tracks the latest React.
- A requirement that the public site be visually identical to the DataServices apps. That pushes
  toward option 4.
