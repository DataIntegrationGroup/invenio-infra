# Local development

A docker-compose stack for working on the site's front end (templates, LESS theme, static
pages, the `nmbgmr_site` views) without GCP. It runs the same image `scripts/build_image.sh`
builds, with the deployed `image/invenio.cfg` plus a few overrides (`invenio.dev.cfg`).

It does not reproduce the GKE deployment:

| Deployed | Here |
|---|---|
| uWSGI + nginx, separate UI and API pods | one Flask dev server on :5000 (UI, `/api` mounted under it), auto-reload |
| HTTPS, HSTS, secure cookies | plain HTTP on localhost |
| Cloud SQL, Memorystore | `postgres:16`, `redis:7` containers |
| OpenSearch and RabbitMQ in-cluster | the same, as containers |
| Record files in Cloud Storage (invenio-s3) | the `files` volume (local disk) |
| Ask the library (Vertex AI) | off (`NMBGMR_ASK_ENABLED = False`) |

Needs Docker with Compose v2 and ~6 GB of free memory (OpenSearch takes 1 GB of heap).

The app image is built on `dev/base.Dockerfile`, a stand-in for the upstream Invenio base
image built for your machine's own architecture (the upstream one is amd64 only, and Node
crashes building the site under emulation on Apple Silicon). `image/Dockerfile` is used
as is.

`docker compose` needs the Compose and buildx (BuildKit) plugins. Docker Desktop has both.
With the Homebrew `docker` CLI and Colima:

```bash
brew install docker-compose docker-buildx
mkdir -p ~/.docker/cli-plugins
ln -sfn "$(brew --prefix)/opt/docker-compose/bin/docker-compose" ~/.docker/cli-plugins/docker-compose
ln -sfn "$(brew --prefix)/opt/docker-buildx/bin/docker-buildx" ~/.docker/cli-plugins/docker-buildx
colima start --cpu 4 --memory 8      # the 2 GB default is too small for OpenSearch + webpack
```

## First run

```bash
cd dev
docker compose up -d --build     # first build ~15-25 min (Python deps + webpack)
./setup.sh                       # tables, indices, vocabularies (a few minutes), admin user
```

Open http://localhost:5000 and log in as `admin@example.org` / `changeme123` (or pass your
own: `./setup.sh you@example.edu 'a-password'`). The script ends by printing a personal access
token.

The site starts empty. To fill it with real publications from GeoInfo (needs internet),
run the importer from the repository root with that token:

```bash
INVENIO_URL=http://localhost:5000 INVENIO_TOKEN=<token> python3 scripts/seed_geoinfo.py --count 3
INVENIO_URL=http://localhost:5000 INVENIO_TOKEN=<token> python3 scripts/seed_geoinfo.py --communities-only
```

`--count 3` takes 3 publications per series (~18 records, files included); add `--no-files`
for metadata only, which is much faster. Covers and PDF text go to the `files` volume like
the record files.

## Editing

| You change | To see it |
|---|---|
| `image/templates/**`, `image/site/nmbgmr_site/templates/**` | reload the page |
| `image/site/nmbgmr_site/*.py`, `image/invenio.cfg`, `dev/invenio.dev.cfg` | reload; the dev server restarts itself (watch `docker compose logs -f web`) |
| `image/app_data/pages/*.html`, `pages.yaml` | `docker compose exec web invenio rdm pages create --force` (new routes in `pages.yaml` also need `docker compose restart web`) |
| `image/assets/**` (LESS theme), `image/static/**` | `./assets.sh` (first run installs npm packages, several minutes) |
| `image/pyproject.toml`, `uv.lock`, `image/Dockerfile` | `docker compose up -d --build` |

`assets.sh` rebuilds the bundles inside the running `web` container. Restarting keeps them;
recreating the container (`docker compose down`, or a change to `docker-compose.yml`) goes
back to the bundles baked into the image. Run `./assets.sh` again, or rebuild the image.

Custom fields added to `invenio.cfg` also need their index mappings:
`docker compose exec web invenio rdm-records custom-fields init`.

## Everyday commands

```bash
docker compose logs -f web worker                  # app logs, tracebacks
docker compose exec web invenio shell              # Flask shell with the app loaded
docker compose exec web invenio rdm rebuild-all-indices
docker compose stop                                # stop, keep data
docker compose down -v                             # remove everything, data included
./setup.sh --reset                                 # wipe database and indices, re-initialize
```

Ports (bound to localhost): 5000 the site, 5432 Postgres (`invenio`/`invenio`), 9200
OpenSearch, 15672 RabbitMQ management (`guest`/`guest`).

## Notes

- Place pages (`/place`) and map search fetch from maps.nmt.edu, the USGS basemap and the
  Weaver API in the browser, so they need internet but nothing local.
- No mail is sent; sign-up needs no confirmation e-mail.
- Leave `INVENIO_SECRET_KEY` and the passwords in `docker-compose.yml` for local use only.
