# The node image: the platform code a stage runs with, and tailscaled to reach the run's
# services over the tailnet (ADR-0009, ADR-0030). Built from the repository root:
#   docker build -f images/node/Dockerfile .
# Runs are pinned to the image by digest. CUDA and the training engines join with M2.

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM docker.io/library/python:3.12-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
# Exactly what the lockfile pins for the packages a node runs.
RUN uv export --frozen --no-dev --no-hashes --no-editable \
        --package distillery-store-s3 --package distillery-backend-runpod \
        --package distillery-tracker-mlflow \
        --output-file /tmp/requirements.txt \
    && uv venv /opt/distillery \
    && uv pip install --python /opt/distillery/bin/python --no-deps -r /tmp/requirements.txt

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

FROM docker.io/library/python:3.12-slim-bookworm
COPY --from=tailscale /out/tailscaled /out/tailscale /usr/local/bin/
COPY --from=build /opt/distillery /opt/distillery
COPY images/node/entrypoint.sh /usr/local/bin/distillery-node-entrypoint
ENV PATH=/opt/distillery/bin:$PATH \
    PYTHONUNBUFFERED=1
ENTRYPOINT ["distillery-node-entrypoint"]
CMD ["distillery-supervisor", "--help"]
