# Local stand-in for ghcr.io/inveniosoftware/invenio:14-debian, built for the machine's own
# architecture. The upstream image is amd64 only; on Apple Silicon, building the site
# under emulation crashes Node (segfault in pnpm install). dev/docker-compose.yml swaps
# this in for the upstream image when it builds image/Dockerfile, so that Dockerfile and
# the deployed image are unchanged.
#
# Same contents as upstream (docker-invenio debian/Dockerfile): Python 3.14, Node 24,
# pnpm, uv, the /opt/invenio layout. Node comes from the official node image and the
# build tools and -dev headers from python:3.14-trixie (buildpack-deps), so no apt.

FROM node:24-trixie AS node

FROM python:3.14-trixie

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && npm install -g pnpm@latest-11

COPY --from=docker.io/astral/uv:0.13 /uv /uvx /bin/

ENV WORKING_DIR=/opt/invenio \
    INVENIO_INSTANCE_PATH=/opt/invenio/var/instance \
    INVENIO_USER_ID=1000 \
    INVENIO_WEBPACKEXT_NPM_PKG_CLS=pynpm:PNPMPackage \
    PATH=/opt/invenio/src/.venv/bin:${PATH} \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

RUN mkdir -p ${WORKING_DIR}/src ${INVENIO_INSTANCE_PATH}/data \
        ${INVENIO_INSTANCE_PATH}/archive ${INVENIO_INSTANCE_PATH}/static \
    && useradd invenio --uid ${INVENIO_USER_ID} --gid 0 \
    && chgrp -R 0 ${WORKING_DIR} && chmod -R g=u ${WORKING_DIR} \
    && chown -R invenio:root ${WORKING_DIR}

WORKDIR ${WORKING_DIR}/src
