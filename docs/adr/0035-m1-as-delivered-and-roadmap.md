# ADR-0035: M1 as delivered, and what moves to M2

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0003 (components and package list), ADR-0004 (the `noop` stage kind), ADR-0022 (the M1 commands) and ADR-0024 (the scope of M1 and M2).

## Context

ADR-0024 scoped M1 as the core platform, including a SkyPilot backend, Infisical secrets, R2 and MinIO stores and `infra up`. The spikes and the build changed that scope (ADR-0026 to ADR-0034). M1 was declared done when a two-stage pipeline with no-op stages:

- is planned with live Runpod prices;
- runs on real Runpod on-demand pods, with the watcher relaying from the first stage to the second;
- keeps its run state in RustFS, shows its metrics in MLflow and sends a notification through ntfy;
- recovers from a forced node loss (its pod deleted through the Runpod API behind the watcher's back) by resuming from its checkpoint;
- leaves no orphan pods behind, as confirmed by `distillery gc`.

This passed live on 2026-12-05 (run `20261205-144534-2b4e`, an RTX 3070 on Community Cloud at $0.13 an hour). The first stage's pod was deleted after its fifth checkpoint, the watcher declared it lost after 3 minutes 6 seconds, the second attempt resumed at step 6, both stages succeeded, and `gc` found no orphans.

## Decision

### Components as built

- The control plane is the `distillery` CLI on the user's laptop plus the `distillery-watcher` process (ADR-0032). The CLI plans and creates runs and writes `stop` and `resume` to the store; the watcher starts, recovers and ends stages. There is no runner that provisions the first stage.
- Each node runs `distillery-supervisor` from the node image, wrapped on Runpod by `distillery-runpod-lifetime` (ADR-0031).
- The store is S3 on self-hosted RustFS (ADR-0026). MLflow and ntfy run on the user's server and are reached over the tailnet (ADR-0034).

### Packages

ADR-0003's package list changes as follows:

- `distillery-backend-runpod` replaces `distillery-backend-skypilot` (ADR-0027).
- `distillery-watcher` is added at the CLI's layer: it depends on the core, finds plugins through entry points and imports no plugin and not the CLI.
- `distillery-secrets-keyring` is added as the local `SecretProvider` (ADR-0033).
- `distillery-store-s3` targets RustFS; R2 stays in the design (ADR-0026).
- `infra/` does not exist yet. It comes with `infra up`.

The other packages of ADR-0003 exist as placeholders without code until their milestone.

### Stage kinds

The `noop` stage kind ships to users. It runs a set number of steps, checkpoints, emits metrics and writes a tiny output. Built-in stages run as `python -m distillery.core.stages <kind> --context FILE`.

### Commands

M1 has `plan`, `run`, `status`, `stop`, `resume`, `gc` and `selftest`, plus the separate `distillery-watcher` console script.

- Commands without a run id use the active run. Only one run may be active at a time.
- `run` shows the plan table and asks for confirmation unless `--yes` is given.
- Run ids are `<YYYYmmdd-HHMMSS>-<4 hex>`.
- Errors the user can fix print one `error:` line and exit 1.
- `selftest` runs a two-stage `noop` pipeline on the user's real setup, waits until the watcher settles it, then runs `gc`; Ctrl-C leaves the run going. `selftest --local` runs the same pipeline in-process on fakes, with one node lost mid-stage, and needs no config. `--step-seconds` sets the length of a step (3 s by default, 0.05 s locally).

### The node image

The node image (`images/node/`) holds the platform code a node runs and `tailscaled`. GitHub Actions builds it on every push to `main` that touches it and pushes it to `ghcr.io/<owner>/distillery-node`. The user puts its digest in `node.image`, and each plan records it (ADR-0033).

### Moved to M2

- **`infra up`**, and with it deploying the watcher to the always-on server. Until then the watcher runs on the operator's machine.
- **Infisical and the run identity** of ADR-0019, replacing the secrets the watcher passes in the node's environment (ADR-0033).
- **CUDA and the training engines** in the node image, with a CUDA floor for the offers a stage accepts.
- **Config layering**, presets and `--set` (ADR-0006).

### Not built, without a milestone yet

- Consent limits and Secure-only runs (ADR-0027, ADR-0031).
- Placement groups and the node-side relay (ADR-0004, ADR-0010).
- A local buffer for metrics (ADR-0018, ADR-0034).
- Pricing cached stages at zero in the plan, which needs stage keys at plan time and comes with the budget calculator (ADR-0011).
- The R2 conformance run (ADR-0026).

## Consequences

- ADR-0024's milestone list now reads: M1 as delivered above; M2 is coding SFT end to end as before, plus the four items moved to M2.
- The `init`, `infra up`, `calc`, `logs`, `data` and `export` commands of ADR-0022 are added with the milestones that need them.
