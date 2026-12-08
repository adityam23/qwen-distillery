# ADR-0033: User config and node secrets in M1

- **Status:** Accepted; the plaintext check extended to stage params by [ADR-0051](0051-stage-plugin-secrets-from-the-node-environment.md)
- **Date:** 2026-12-07
- **Amends:** ADR-0006 (the M1 inputs and the plaintext-secret check) and ADR-0019 (how nodes get their secrets until the run identity is built).

## Context

ADR-0006 describes a layered config resolved into one `RunSpec`, and ADR-0019 has every node exchange a short-lived Infisical run identity for its secrets. M1 needed to run real pods before either was built, so it took a smaller shape: one user config for the infrastructure, one run file for the stages, local secrets in the OS keyring, and secrets passed to nodes by the watcher. The plugin mechanism itself is in ADR-0005.

## Decision

### Inputs

- M1 reads two files. The **user config** is `~/.config/distillery/config.yaml` (or under `$XDG_CONFIG_HOME`, or `--config`). The **run file** is a `stages:` list of stage specs (name, kind, params, needs, resources). Layering, presets and `--set` come in M2.
- YAML is validated through JSON, so the strict models accept the strings YAML gives for enums.
- The user config is read only when a command needs it, so `--help` and `selftest --local` work without one.

### The user config

| Section | Meaning |
|---|---|
| `secrets` | The `SecretProvider` plugin; `kind: keyring` unless set. Its own settings cannot reference secrets. |
| `store`, `backend` | The `ArtifactStore` and `Backend` plugins. |
| `tracker` | The `Tracker` plugin, optional (ADR-0034). |
| `notifiers` | A list of `Notifier` plugins, each with an `events` filter (ADR-0034). |
| `node` | What stage nodes run and get: `image`, `mesh`, `store` and `tracker` overlays, and `env`. |

- Each plugin section is `kind` plus the plugin's own settings, validated by the plugin's config model (ADR-0005).
- `node.image` is the node image, pinned by digest. The plan records it, so a whole run and a replay of it use one image.
- `node.mesh.auth_key` is a reference to the key nodes join the tailnet with. When it is set, every plugin on the node sends its requests through the node's tailnet proxy (ADR-0030), and a backend whose nodes cannot join the tailnet is refused.
- `node.store` and `node.tracker` are laid over the `store` and `tracker` sections for nodes. A key set to `null` is removed, for example `{profile: null}` to drop the laptop's AWS profile. An overlay cannot change `kind`.
- `node.env` holds variables every node gets, such as the store's credentials. Variables the core sets itself cannot be set there.

### Secrets on the laptop

- References are `secret://NAME` (ADR-0006). The core resolves them through the provider of the `secrets` section, loaded from the `distillery.secrets` entry-point group like any other plugin.
- `distillery-secrets-keyring` is the local provider. `secret://NAME` is the keyring item of service `distillery` (configurable as `service`) and username `NAME`, stored with `keyring set distillery NAME`. If the keyring has no value, or there is no usable keyring, it falls back to `NAME` in an optional `env_file`.
- The plaintext check refuses a plugin section, or `node.env`, in which any string matches a known credential prefix (`sk-`, `rpa_`, `hf_`, `tskey-`, GitHub, AWS access key ids, Slack), and any field the plugin types as `SecretStr` that holds anything but a reference. This replaces ADR-0006's entropy heuristic, which would also flag digests and ETags in ordinary fields.
- `SecretProvider` has `get` only. Issuing and revoking run identities will be a separate interface, added with the Infisical provider, so the keyring provider does not stub out methods it cannot support.

### Secrets on nodes

- Until the run identity of ADR-0019 is built, the **watcher resolves every secret a node needs and passes it in the node's environment**. A launch keeps these values in `secret_env`, masked wherever the launch is printed or logged.
- A node gets: its store section as JSON with references resolved in `DISTILLERY_STORE`, its tracker section the same way in `DISTILLERY_TRACKER`, the tailnet key in `TS_AUTHKEY` and the proxy address in `DISTILLERY_MESH_PROXY`, and `node.env` with references resolved. The supervisor rebuilds its store and tracker from these variables through the same entry points.
- The store credentials are one dedicated RustFS user whose policy allows only the distillery bucket, kept in the keyring and rotated by hand. The tailnet key is one reusable, ephemeral, pre-approved key tagged `tag:distillery-node`, whose tailnet policy allows only the RustFS, MLflow and ntfy ports.
- Infisical and the run identity of ADR-0019 move to M2 (ADR-0035).

## Consequences

- A pod's environment is visible in the Runpod console and to anyone holding the user's Runpod key. That is accepted for M1, where that key holder is the operator, and is what the run identity of ADR-0019 removes.
- The store and tailnet credentials are long-lived and shared by every run, so a leaked node environment exposes the bucket until the key is rotated. The tailnet policy and the bucket-only policy limit what it reaches.
- Every plugin, on the laptop, in the watcher and on nodes, is built from the same sections by the same code.
