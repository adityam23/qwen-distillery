# ADR-0030: M1 spike results

- **Status:** Accepted
- **Date:** 2026-12-02
- **Amends:** ADR-0007 and ADR-0009 (tailnet traffic from Runpod pods), ADR-0020 (model cache), ADR-0024 (milestones, spikes and deferred work).

## Context

ADR-0024 listed seven assumptions to check at the start of M1 before building on them. This ADR records what each check found and what changes as a result.

## Spike results

| # | Assumption | Result | Follow-up |
|---|---|---|---|
| 1 | Conditional writes on the S3 stores | **Pass** on RustFS (19 of 19 checks). R2 not yet tested. | ADR-0026; v1 runs on RustFS, and R2 is tested when it is added after v1. |
| 2 | SkyPilot supports Runpod spot instances and live prices | **Fail.** No spot prices, no Community Cloud, catalog snapshot only. | Own `runpod` backend, ADR-0027. |
| 3 | User namespaces for nsjail or bubblewrap in Runpod containers | **Fail.** Docker's default seccomp and AppArmor block them. Landlock ABI 4 and self-installed seccomp are available. | Landlock-based `local` sandbox, ADR-0029. |
| 4 | Tailscale userspace networking in Runpod containers | **Pass,** with a limit (below). An ephemeral tagged node joined, connected directly (no relay), reached the one allowed service, and was refused everything else by the tailnet policy. | This ADR. |
| 5 | Runpod Pods can use a model cache | **No.** Runpod's cached models are Serverless-only, one model per endpoint. | This ADR. |
| 6 | Axolotl and verl hooks for step control, `start_decay` and in-process eval | **Axolotl pass:** plugins can supply the LR scheduler and Trainer callbacks handle save, stop and eval at step boundaries. **verl partial:** periodic validation and a save callback exist, but there is no warmup-stable-decay schedule and no per-step callback. | This ADR. |
| 7 | Kaggle GPU sessions have internet access | **Yes** when the kernel metadata sets `enable_internet`, including for kernels pushed through the API. Pushing through the CLI resets attached Kaggle Secrets. | Recorded for M5. |

## Decision

### Tailnet traffic from Runpod pods (amends ADR-0007 and ADR-0009)

Runpod containers have no TUN device, so `tailscaled` runs in userspace mode. In that mode, **inbound** tailnet connections work, but a process on the pod reaches other tailnet nodes **only through the local SOCKS5 or HTTP proxy** that `tailscaled` offers; ordinary sockets go to the public internet.

- Nodes join the tailnet when the user config has a `node.mesh` section, which holds a `secret://` reference to the auth key. The core then gives every node the key and the address of the proxy (`DISTILLERY_MESH_PROXY`), which is defined once in the core and which the node image's entrypoint has `tailscaled` serve. A config with `node.mesh` and a backend whose nodes cannot join the tailnet (`BackendCapabilities.joins_mesh`) is refused.
- On a mesh node, every distillery plugin (store, tracker, secrets and notifier clients) sends all its requests through the proxy (`distillery.core.api.mesh_proxy`). The proxy also reaches public hosts, so plugins do not need to know which of their services are on the tailnet, and no plugin has its own proxy setting. Training code and model downloads are not proxied.
- **Ray across nodes over the tailnet is not possible as-is from a Runpod pod**, because Ray does not use a SOCKS proxy. ADR-0007's "remote roles join over Tailscale" therefore does not hold for Runpod in this form. Remote roles talk to a stage over plain HTTP APIs through the proxy (for example a teacher served over an OpenAI-compatible endpoint, or the `remote` sandbox service), and a multi-node Ray cluster stays inside co-located nodes. Revisited when M3 or M4 need remote Ray roles.

### Model weights (amends ADR-0020)

Pods do not get a model cache. Weights come from our S3 store with a Hugging Face fallback (ADR-0027). Network volumes are deferred because they pin pods to one data centre.

### Trainer hooks (affects M3 and M4)

- Axolotl's extension points cover everything ADR-0007 and ADR-0017 need for M2.
- For verl, `start_decay` and shortening a run need a small trainer subclass that adds a per-step hook and a decay schedule. It couples to verl internals, so it is pinned to a verl version and covered by a test. Built in M3.

### Roadmap changes (amends ADR-0024)

- **M1** builds the `runpod` backend (ADR-0027) instead of a SkyPilot backend, uses RustFS instead of MinIO (ADR-0026), and includes the run watcher (ADR-0028).
- The **long-running controller** is no longer deferred: it is the run watcher.
- Newly **deferred**, recorded so v1 does not block them:
  - Cloudflare R2 as a store (after v1, once it passes the conformance suite);
  - network volumes for weights and checkpoints;
  - resuming a preempted spot pod on the same host;
  - Runpod Instant Clusters for multi-node stages;
  - Runpod's deploy-when-available queue when there is no stock;
  - Ray roles across Runpod pods over the tailnet.

## Consequences

- Every M1 assumption is now either confirmed or replaced by a decision; none remains open except the R2 conformance run.
- ADR-0024's milestone list and spike list are read together with this ADR; its other content stands.
