# NMBGMR InvenioRDM instance image

The InvenioRDM application image deployed by `envs/prod/app`. Based on
[demo-inveniordm](https://github.com/inveniosoftware/demo-inveniordm) 14.1.0
(`pyproject.toml` and `uv.lock` are unchanged from it, so dependencies install exactly as upstream).

| Path | What |
|---|---|
| `invenio.cfg` | instance configuration: theme, custom fields, facets, CSP |
| `templates/nmbgmr/` | header, front page, footer, region-of-interest widget and record map |
| `assets/less/nmbgmr/` | LESS theme variables (NMBGMR colors), compiled into the site CSS |
| `static/` | logos, Leaflet 1.9.4 (BSD-2, `static/nmbgmr/leaflet-1.9.4/LICENSE`) |
| `site/` | `nmbgmr_site` Python package: map search page and `/api/nmbgmr/map-search` |
| `app_data/` | static pages (`pages.yaml`, `pages/`), empty `users.yaml` (no demo accounts) |

Build and push with `scripts/build_image.sh` (Cloud Build), then set the tag in
`envs/prod/app/terraform.tfvars`. See the repository README.
