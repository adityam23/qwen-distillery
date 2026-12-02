# ADR-0020: Storage, infrastructure hosting and model weights

- **Status:** Accepted; the MinIO choice is superseded by [ADR-0026](0026-self-hosted-s3-store-rustfs.md); model weights on Runpod amended by [ADR-0030](0030-m1-spike-results.md)
- **Date:** 2026-12-02

## Context

Backends are ephemeral, so every durable output must leave the node. Checkpoints are large (about 16 GB for a full 8–9B model). The user has a VPS with 4 vCPU and 8 GB, and a laptop that should not be a hard dependency of running stages.

## Decision

### Artifact storage

- All artifacts (datasets, checkpoints, eval reports, run state, ledger, cache index) go through the `ArtifactStore` interface, implemented over S3-compatible storage.
- **Cloudflare R2 is the default** (no egress fees). **MinIO on the VPS** is used for testing.
- The `local` store (the user's laptop) may be used as the artifact store between stages **for testing only**.
- Run-state correctness relies on **conditional writes** (`If-Match` / `If-None-Match`). Support in R2 and MinIO is verified in the M1 spike; if a store lacks it, that store cannot hold run state.
- Final models are pushed to **Hugging Face private repos**.

### Infrastructure hosting

- The VPS hosts the **control and observability services**: MLflow (with Postgres), Infisical (with its Postgres and Redis), ntfy and cloudflared. `distillery infra up` deploys them from a docker-compose file shipped in `infra/`.
- The VPS is only a **fallback** sandbox location (ADR-0015).
- If the VPS runs short of capacity, only **non-critical, testing-only services** (MinIO for testing, ntfy) may move to the laptop. Anything a running stage or the relay depends on (MLflow, Infisical, the R2 path) stays on the VPS.

### Model weights

- Training pods **download weights from the Hugging Face Hub** at each run. The calculator includes download time.
- Runpod's cached-models feature is documented for Serverless endpoints only. The M1 spike checks whether Pods (or SkyPilot) can use a model cache by then.
- The M4 self-hosted teacher will run as a **Runpod Serverless vLLM endpoint with cached models**.

## Consequences

- Upload bandwidth from the training node to R2 enters the reserve computation (ADR-0011).
- A VPS outage stops new stage bootstraps and relays (secrets) but not running stages (buffered metrics).
