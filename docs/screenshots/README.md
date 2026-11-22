# Documentation screenshots

The images in this folder are generated, not hand-made. `shots.json` describes each one and
[`scripts/docs_screenshots.js`](../../scripts/docs_screenshots.js) takes them with a headless
Chromium (Playwright). When the site changes, re-run the script; don't edit the PNGs.

| File | What it is |
|---|---|
| `shots.json` | One entry per screenshot: page, window size, steps, crop |
| `<name>.png` | The screenshots, used by [`../inveniordm-guide.md`](../inveniordm-guide.md) |
| `captured.json` | Written by the script: the URL, window size and date of each capture |

## One-time setup

Node 18+ and Playwright with its Chromium, from the repository root:

```bash
npm install --no-save playwright
npx playwright install chromium
```

Optional, makes the PNGs about 70% smaller with no visible loss (the script uses it when it's
on your PATH): `brew install pngquant` or `apt install pngquant`.

## Regenerate

```bash
node scripts/docs_screenshots.js --list              # every shot, its page and caption
node scripts/docs_screenshots.js                     # all public shots, from the live site
node scripts/docs_screenshots.js --only home,map-search
node scripts/docs_screenshots.js --check             # every image the docs use exists; exit 1 if not
```

Shots are taken at device scale 2 (sharp on high-DPI screens). A shot that fails keeps its
previous image, and the script exits non-zero.

The base URL is `defaults.baseUrl` in `shots.json`, the live site. Override it with
`--base-url https://...` or `DOCS_BASE_URL`; when the site moves to its Bureau hostname, change
`defaults.baseUrl`.

### Signed-in shots (upload form, dashboard, curation, administration)

Shots marked `"auth": true` sign in through the site's login form with `INVENIO_EMAIL` and
`INVENIO_PASSWORD`; `"admin": true` ones need that account to have the `admin` role. Without
credentials they're skipped.

Take them from the **local dev stack** rather than the live site, so no test drafts or
submissions are created in production, and so the pages show the same sample content each time:

```bash
cd dev && docker compose up -d && ./setup.sh && cd ..       # see dev/README.md
INVENIO_URL=http://localhost:5000 INVENIO_TOKEN=<token from setup.sh> \
  python3 scripts/seed_geoinfo.py --count 2 --no-files
INVENIO_URL=http://localhost:5000 INVENIO_TOKEN=<token> \
  python3 scripts/seed_geoinfo.py --communities-only
```

`request-review` and `community-requests` need a submission waiting for review in
`nm-hydrogeology`, made by a user who **isn't** a curator there (a curator's own submissions are
accepted automatically). Create a second account (`docker compose exec web invenio users create
staff@example.org --password changeme123 --active --confirm`), sign in as that user, start an
upload from the Hydrogeology & Water Resources community and **Submit for review**. Then:

```bash
INVENIO_EMAIL=admin@example.org INVENIO_PASSWORD=changeme123 \
  node scripts/docs_screenshots.js --base-url http://localhost:5000 --auth-only
```

`ask` is marked `auth` because Ask currently fails for anonymous visitors (see the guide's
Known issues). It must be taken from the live site, signed in, since Ask is off in the dev
stack, and each capture costs one Gemini call. Once the CSRF bug is fixed, drop `"auth": true`
and add it back to the guide's Ask section.

```bash
INVENIO_EMAIL=you@nmt.edu INVENIO_PASSWORD='...' node scripts/docs_screenshots.js --only ask
```

### Network

Maps load tiles from `basemap.nationalmap.gov` and `maps.nmt.edu`, and place pages read wells
from `weaver-api.newmexicowaterdata.org`. Take the map and place shots from a machine that can
reach all three. Otherwise the basemap is blank or the place page says it couldn't reach the
Weaver API.

## Add or change a screenshot

1. Add an entry to `shots.json`:

   ```json
   {
     "name": "series-index",
     "path": "/series",
     "caption": "All series with counts"
   }
   ```

2. Reference it from a doc as `![All series](screenshots/series-index.png)`.
3. `node scripts/docs_screenshots.js --only series-index`, look at the PNG, adjust, repeat.
4. `node scripts/docs_screenshots.js --check`, then commit the entry, the PNG and
   `captured.json` together.

Entry fields (only `name` and `path` are required):

| Field | Meaning |
|---|---|
| `name` | File name without `.png`: lowercase letters, digits, `-` |
| `path` | Path on the site, with any query string |
| `caption` | What it shows (for `--list` and reviewers) |
| `viewport` | `[width, height]` in CSS pixels; default `[1280, 800]` |
| `auth` / `admin` | Needs a signed-in user / an administrator |
| `waitFor` | CSS selector that must be visible before anything else happens |
| `steps` | Actions to run first, in order (below) |
| `hide` | CSS selectors to hide (e.g. a banner or a user's e-mail) |
| `selector` | Screenshot just this element instead of the window |
| `fullPage`, `maxHeight` | Whole page, cut at `maxHeight` CSS px (default 2400) |
| `settle` | Milliseconds to wait before the screenshot (default 1000), for maps and charts |
| `baseUrl` | Take this one shot from a different site |

Steps (one key each):

| Step | Example |
|---|---|
| `click` | `{ "click": "#ms-layers label:has-text('Counties') input" }` |
| `fill` | `{ "fill": ["#ms-q", "Mancos"] }` |
| `press` | `{ "press": ["#ms-q", "Enter"] }` |
| `select` | `{ "select": ["select[name=sort]", "newest"] }` |
| `hover` | `{ "hover": "#ms-results a" }` |
| `waitFor` | `{ "waitFor": "#ms-results a" }` |
| `wait` | `{ "wait": 2000 }` |
| `scrollTo` | `{ "scrollTo": "#nmbgmr-citation" }` (just into view) |
| `scrollTop` | `{ "scrollTop": ["text=NMBGMR publication", 20] }` (to the top, 20 px gap) |
| `scrollBy` | `{ "scrollBy": 400 }` |
| `highlight` | `{ "highlight": "#nmbgmr-series-nav" }` (orange outline, to point something out) |
| `eval` | `{ "eval": "document.querySelector('details').open = true" }` |

Selectors are [Playwright selectors](https://playwright.dev/docs/locators): CSS, plus
`text=...` and `:has-text(...)`. `node scripts/docs_screenshots.js --headed --only <name>`
opens a visible browser window, which helps when a selector doesn't match.
