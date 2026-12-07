# ADR-0019: Secrets

- **Status:** Accepted; node secrets until the run identity is built amended by [ADR-0033](0033-user-config-and-node-secrets-in-m1.md)
- **Date:** 2026-12-02

## Context

Runs need the OpenRouter, Runpod, Hugging Face, R2, Tailscale, MLflow and Cloudflare Access credentials on remote nodes. We do not want to be responsible for `.env` files scattered across machines.

## Decision

- **Locally**, users keep secrets in a `.env` file and/or the **OS keyring** (via the Python `keyring` library; on Linux this uses the Secret Service API, e.g. oo7 or gnome-keyring).
- **For runs**, secrets live in **Infisical, self-hosted** in Docker on the VPS, behind the `SecretProvider` interface.
- `distillery init` reads local secrets and pushes them to Infisical under the user's project. The write it needs is added to the Infisical provider with `init`; until then `SecretProvider` is read-only and users store local secrets with `keyring set` or a `.env` file.
- Config files only contain references (`secret://NAME`, ADR-0006).

### Run identity flow

1. At `distillery run`, the CLI asks the `SecretProvider` for a **run identity**: an Infisical machine identity limited to the secrets the plan needs, with a time-to-live slightly longer than the plan's deadline.
2. The node launch carries only this bootstrap credential (in the provider's secret or environment mechanism). No other secret is ever put into a node's launch configuration.
3. The supervisor exchanges the run identity for the actual secrets at bootstrap and keeps them in memory or in tmpfs.
4. Tailscale auth keys and Cloudflare Access tokens are issued per run (ephemeral, tagged) and stored under the run's secret path.
5. At run end (success, failure or stop), the run identity and per-run keys are revoked.

## Consequences

- The VPS's Infisical instance is a dependency of every stage bootstrap and relay. It must stay on the VPS, not on the laptop.
- Infisical requires its own Postgres and Redis; VPS capacity must be checked when `infra up` is first deployed.
