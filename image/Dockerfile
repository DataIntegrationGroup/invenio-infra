# syntax=docker/dockerfile:1
#
# NMBGMR InvenioRDM instance image.
#
# Follows demo-inveniordm 14.1.0's Dockerfile (MIT, CERN) so the locked dependency set in
# uv.lock installs exactly as upstream; NMBGMR additions are marked "NMBGMR".
# The base image (https://github.com/inveniosoftware/docker-invenio) provides Python 3.14,
# uv, Node.js and pnpm. Built by Cloud Build: see cloudbuild.yaml and scripts/build_image.sh.

FROM ghcr.io/inveniosoftware/invenio:14-debian AS base

FROM base AS builder

COPY README.md pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# NMBGMR: site package (map search). --no-deps keeps the locked dependency set untouched.
COPY ./site/ ./site/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python .venv/bin/python --no-deps ./site

# NMBGMR: for scripts/seed_geoinfo.py, which runs in this image as a Job: pypdf extracts PDF
# text (full-text search); pypdfium2 renders title pages as covers. No other dependencies
# (pypdfium2 bundles PDFium; Pillow is already in the lock).
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python .venv/bin/python --no-deps "pypdf==7.1.1" "pypdfium2==5.15.2"

COPY ./docker/uwsgi/ ${INVENIO_INSTANCE_PATH}
COPY ./invenio.cfg ${INVENIO_INSTANCE_PATH}
COPY ./templates/ ${INVENIO_INSTANCE_PATH}/templates/
COPY ./app_data/ ${INVENIO_INSTANCE_PATH}/app_data/
COPY ./translations/ ${INVENIO_INSTANCE_PATH}/translations/
COPY ./assets/ ./assets/
COPY ./static/ ./static/

# Collect static files (incl. NMBGMR logos and Leaflet) and build the JS/CSS bundles with
# the NMBGMR LESS theme (assets/less/nmbgmr).
RUN cp -r ./static/. ${INVENIO_INSTANCE_PATH}/static/ && \
    cp -r ./assets/. ${INVENIO_INSTANCE_PATH}/assets/ && \
    invenio collect --verbose && \
    invenio webpack buildall && \
    rm -rf \
        /root/.cache \
        /tmp/* \
        ${INVENIO_INSTANCE_PATH}/assets

FROM base

COPY . .
COPY --from=builder ${WORKING_DIR}/src/.venv ./.venv
COPY --from=builder ${INVENIO_INSTANCE_PATH}/static/ ${INVENIO_INSTANCE_PATH}/static/
COPY ./docker/uwsgi/ ${INVENIO_INSTANCE_PATH}
COPY ./invenio.cfg ${INVENIO_INSTANCE_PATH}
COPY ./templates/ ${INVENIO_INSTANCE_PATH}/templates/
COPY ./app_data/ ${INVENIO_INSTANCE_PATH}/app_data/
COPY ./translations/ ${INVENIO_INSTANCE_PATH}/translations/

# application build args to be exposed as environment variables
ARG IMAGE_BUILD_TIMESTAMP
ARG SENTRY_RELEASE

ENV INVENIO_IMAGE_BUILD_TIMESTAMP="'${IMAGE_BUILD_TIMESTAMP}'"
ENV SENTRY_RELEASE=${SENTRY_RELEASE}

RUN echo "Image build timestamp $INVENIO_IMAGE_BUILD_TIMESTAMP"

ENTRYPOINT [ "bash", "-c"]
