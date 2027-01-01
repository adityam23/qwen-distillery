# syntax=docker/dockerfile:1
# The node images: the platform code a stage runs with, and tailscaled to reach the run's
# services over the tailnet (ADR-0009, ADR-0030). Each image is a target, built from the
# repository root:
#   docker build -f images/Dockerfile --target node .
#   docker build -f images/Dockerfile --target engine-axolotl .
#   docker build -f images/Dockerfile --target engine-vllm .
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
RUN install-packages $NODE_PLUGINS --package distillery-sandbox --package distillery-domain-coding \
    --package distillery-teacher-openai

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

# The pandoc release the statement conversion is tested with, the same one CI installs.
FROM docker.io/library/python:3.12-slim-bookworm AS pandoc
RUN --mount=type=bind,source=tools/install_pandoc.py,target=/tmp/install_pandoc.py \
    python /tmp/install_pandoc.py /out

# The coding eval set builder image, for collect, generate, agree, filter and publish
# (ADR-0049, ADR-0054, ADR-0055): pandoc to convert statements, git to fetch sources, g++ to
# compile output validators and C++ solutions in the sandbox, and the openai_compatible teacher
# that generate asks. The training set stages run in it too (ADR-0071).
FROM node-base AS coding-builder
RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates g++ git \
    && rm -rf /var/lib/apt/lists/*
COPY --from=pandoc /out/pandoc /usr/local/bin/pandoc
COPY --from=coding-builder-build /opt/distillery /opt/distillery

# Installs the workspace packages it is given into an engine's own Python environment: the
# first argument is that Python, the rest select packages as uv export does. The workspace
# packages come from the lockfile's export; their dependencies resolve against what the engine
# image installed, as constraints, so the install never moves a package the engine pinned.
# Without --no-sources uv would install the workspace sources they name editable, linked to
# /src, which the engine target binds the repository to.
FROM scratch AS engine-install
COPY <<'EOF' /install-engine-packages
#!/bin/sh
set -eu
python="$1"
shift
cd /src
uv export --frozen --no-dev --no-hashes --no-editable "$@" | grep '^\./packages/' > /tmp/distillery.txt
uv pip freeze --python "$python" --exclude-editable > /tmp/engine.txt
uv pip install --python "$python" --no-cache --no-sources \
    --constraint /tmp/engine.txt --requirement /tmp/distillery.txt
rm /tmp/distillery.txt /tmp/engine.txt
EOF

# The Axolotl engine image, for train_sft (ADR-0038): Axolotl's release image, with the node's
# packages and distillery-engine-axolotl installed into Axolotl's environment.
FROM docker.io/axolotlai/axolotl:0.21.1-py3.12-cu130-2.14.1@sha256:357264a320f9e3869550a9ac0b728c467ee1f151f26401a2fef1d7f238b6d524 AS engine-axolotl
ARG NODE_PLUGINS
COPY --from=node-tools / /
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=from=engine-install,source=/install-engine-packages,target=/usr/local/bin/install-engine-packages \
    --mount=type=bind,source=.,target=/src,rw \
    sh /usr/local/bin/install-engine-packages /workspace/axolotl-venv/bin/python \
        $NODE_PLUGINS --package distillery-engine-axolotl
# Axolotl sends usage telemetry unless told not to.
ENV PYTHONUNBUFFERED=1 \
    AXOLOTL_DO_NOT_TRACK=1
WORKDIR /
ENTRYPOINT ["distillery-node-entrypoint"]
CMD ["distillery-supervisor", "--help"]

# The vLLM engine image, for eval (ADR-0044, ADR-0060): vLLM's release image for CUDA 12.9,
# the last vLLM publishes for CUDA 12, with g++ for the coding suite's checkers, and the
# node's packages, distillery-engine-vllm, the local sandbox and the coding domain installed
# into vLLM's system Python. Its ENTRYPOINT serves vLLM; the node's replaces it.
FROM docker.io/vllm/vllm-openai:v0.32.0-cu129@sha256:bc0445dac61accbf1c3b17fbb524a71eee0b1b32f55ba45952095e3be8991c3f AS engine-vllm
ARG NODE_PLUGINS
RUN apt-get update \
    && apt-get install --yes --no-install-recommends g++ \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node-tools / /
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=from=engine-install,source=/install-engine-packages,target=/usr/local/bin/install-engine-packages \
    --mount=type=bind,source=.,target=/src,rw \
    sh /usr/local/bin/install-engine-packages "$(command -v python3)" \
        $NODE_PLUGINS --package distillery-engine-vllm --package distillery-sandbox \
        --package distillery-domain-coding
# The release image's torchcodec is built for CUDA 13, so importing it fails with an OSError
# vLLM does not catch, and vLLM itself fails to import. The eval decodes no audio or video;
# without torchcodec vLLM takes its path for when it is not installed.
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    uv pip uninstall --python "$(command -v python3)" torchcodec
# vLLM reports usage statistics unless told not to.
ENV PYTHONUNBUFFERED=1 \
    VLLM_NO_USAGE_STATS=1 \
    DO_NOT_TRACK=1
WORKDIR /
ENTRYPOINT ["distillery-node-entrypoint"]
CMD ["distillery-supervisor", "--help"]
