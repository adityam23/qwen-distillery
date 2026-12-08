# syntax=docker/dockerfile:1
# The node images: the platform code a stage runs with, and tailscaled to reach the run's
# services over the tailnet (ADR-0009, ADR-0030). Each image is a target, built from the
# repository root:
#   docker build -f images/Dockerfile --target node .
#   docker build -f images/Dockerfile --target engine-axolotl .
#   docker build -f images/Dockerfile --target coding-builder .
# Runs are pinned to each image by digest (ADR-0037).

# The plugins every node runs with: the store, the backend and the tracker.
ARG NODE_PLUGINS="--package distillery-store-s3 --package distillery-backend-runpod --package distillery-tracker-mlflow"

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

# The newest stable Tailscale at build time, from its static release; the image digest pins
# what a run gets. Tailscale's own container images lag behind its releases.
FROM docker.io/library/python:3.12-slim-bookworm AS tailscale
ADD https://pkgs.tailscale.com/stable/?mode=json /tmp/tailscale.json
RUN python - <<'EOF'
import json, tarfile, urllib.request
tarball = json.load(open("/tmp/tailscale.json"))["Tarballs"]["amd64"]
path, _ = urllib.request.urlretrieve(f"https://pkgs.tailscale.com/stable/{tarball}")
with tarfile.open(path) as archive:
    for member in archive.getmembers():
        if member.name.rsplit("/", 1)[-1] in {"tailscale", "tailscaled"}:
            member.name = member.name.rsplit("/", 1)[-1]
            archive.extract(member, "/out", filter="data")
EOF

# What every node image adds to its base: tailscale and the entrypoint that joins the tailnet.
FROM scratch AS node-tools
COPY --from=tailscale /out/tailscaled /out/tailscale /usr/local/bin/
COPY images/entrypoint.sh /usr/local/bin/distillery-node-entrypoint

# Installs exactly what the lockfile pins for the packages it is given into /opt/distillery.
FROM docker.io/library/python:3.12-slim-bookworm AS packages
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY <<'EOF' /usr/local/bin/install-packages
#!/bin/sh
set -eu
uv export --frozen --no-dev --no-hashes --no-editable "$@" --output-file /tmp/requirements.txt
uv venv /opt/distillery
uv pip install --python /opt/distillery/bin/python --no-deps -r /tmp/requirements.txt
EOF
RUN chmod +x /usr/local/bin/install-packages

FROM packages AS node-build
ARG NODE_PLUGINS
RUN install-packages $NODE_PLUGINS

FROM packages AS coding-builder-build
ARG NODE_PLUGINS
RUN install-packages $NODE_PLUGINS --package distillery-sandbox --package distillery-domain-coding

# What the images without a GPU stack share; each adds its environment in /opt/distillery.
FROM docker.io/library/python:3.12-slim-bookworm AS node-base
COPY --from=node-tools / /
ENV PATH=/opt/distillery/bin:$PATH \
    PYTHONUNBUFFERED=1
ENTRYPOINT ["distillery-node-entrypoint"]
CMD ["distillery-supervisor", "--help"]

# The node image: no GPU stack, for stages such as noop.
FROM node-base AS node
COPY --from=node-build /opt/distillery /opt/distillery

# The pandoc release the statement conversion is tested with, checked against its digest.
FROM docker.io/library/python:3.12-slim-bookworm AS pandoc
ADD --checksum=sha256:8f8f67fdd540b6519326b0ac49d5c55c5d5d15e43920e80a086e02c8aff83268 \
    https://github.com/jgm/pandoc/releases/download/3.7.0.2/pandoc-3.7.0.2-linux-amd64.tar.gz \
    /tmp/pandoc.tar.gz
RUN tar -xzf /tmp/pandoc.tar.gz -C /tmp \
    && install -D /tmp/pandoc-3.7.0.2/bin/pandoc /out/pandoc

# The coding eval set builder image, for collect, filter and publish (ADR-0049): pandoc to
# convert statements, git to fetch sources, g++ to compile output validators in the sandbox.
FROM node-base AS coding-builder
RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates g++ git \
    && rm -rf /var/lib/apt/lists/*
COPY --from=pandoc /out/pandoc /usr/local/bin/pandoc
COPY --from=coding-builder-build /opt/distillery /opt/distillery

# The Axolotl engine image, for train_sft (ADR-0038): Axolotl's release image, with the node's
# packages and distillery-engine-axolotl installed into Axolotl's environment. The workspace
# packages come from the lockfile's export; their dependencies resolve against what Axolotl
# installed, as constraints, so the install never moves a package Axolotl pinned. Without
# --no-sources uv would install the workspace sources they name editable, linked to /src.
FROM docker.io/axolotlai/axolotl:0.21.1-py3.12-cu130-2.14.1@sha256:357264a320f9e3869550a9ac0b728c467ee1f151f26401a2fef1d7f238b6d524 AS engine-axolotl
ARG NODE_PLUGINS
COPY --from=node-tools / /
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=bind,source=.,target=/src,rw \
    cd /src \
    && uv export --frozen --no-dev --no-hashes --no-editable \
        $NODE_PLUGINS --package distillery-engine-axolotl \
        | grep '^\./packages/' > /tmp/distillery.txt \
    && uv pip freeze --python /workspace/axolotl-venv/bin/python --exclude-editable \
        > /tmp/axolotl.txt \
    && uv pip install --python /workspace/axolotl-venv/bin/python --no-cache --no-sources \
        --constraint /tmp/axolotl.txt --requirement /tmp/distillery.txt \
    && rm /tmp/distillery.txt /tmp/axolotl.txt
# Axolotl sends usage telemetry unless told not to.
ENV PYTHONUNBUFFERED=1 \
    AXOLOTL_DO_NOT_TRACK=1
WORKDIR /
ENTRYPOINT ["distillery-node-entrypoint"]
CMD ["distillery-supervisor", "--help"]
