# ADR-0009: Networking

- **Status:** Accepted; tailnet traffic from Runpod pods amended by [ADR-0030](0030-m1-spike-results.md)
- **Date:** 2026-12-02

## Context

Nodes play different roles (trainer, rollout or teacher workers, sandbox pool, observability and secrets services) across providers. Synchronous gradient sync over the public internet between providers is bandwidth- and latency-bound, and mixing GPU types makes every step as slow as the slowest card. Some nodes (Kaggle, Colab) cannot or should not join a private network.

## Decision

- **Tailscale is a mesh between nodes playing different roles.** It is not used for cross-provider synchronous gradient sync.
- Real multi-node training uses co-located nodes, such as Runpod Instant Clusters. Low-communication training across the internet (DiLoCo-style) is out of scope for v1.
- Nodes join the tailnet with **ephemeral, tagged auth keys** issued per run, so dead nodes disappear automatically. Tailscale ACLs allow `tag:distillery-node` to reach the VPS services and other nodes of the same run, and nothing else on the user's tailnet.
- Nodes outside the tailnet reach the VPS services (MLflow, Infisical, ntfy) through a **Cloudflare Tunnel protected by Cloudflare Access service tokens**. Nothing on the VPS has an open inbound port. Tokens are per run and revocable.
- Tailnet members (Runpod, later Modal, the user's own servers) also prefer the tailnet path to the VPS.

## Consequences

- Every node image includes `tailscaled` (in userspace networking mode where the container cannot create a TUN device). Off-tailnet nodes authenticate to Cloudflare Access by sending the service-token headers on each HTTP request; they need no extra daemon.
- The supervisor must handle both connectivity modes, so service URLs come from the resolved config per placement, not from hard-coded hostnames.
