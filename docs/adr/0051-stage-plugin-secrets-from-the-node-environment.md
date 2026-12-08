# ADR-0051: Stage processes get their plugins' secrets from the node environment

- **Status:** Accepted
- **Date:** 2026-12-08
- **Amends:** ADR-0033 (stage params refuse plaintext secrets, and reference variables of `node.env`) and ADR-0049 (how `filter` builds its sandbox plugin).

## Context

The `generate` stage of the coding eval set (ADR-0043) calls a teacher from a stage process on a node, and the teacher plugin's settings hold a `secret://OPENROUTER_API_KEY` reference. The core resolves references only for the plugins a user config names, on the user's machine or in the watcher (ADR-0033). A stage process may import only `distillery.core.api` and has no secret provider: `filter` builds its sandbox plugin from its params with `load_plugin`, which passes the settings through as they are. Nothing stops a user from writing a key into stage params either, where it would be stored in the plan and hashed into the stage key.

## Decision

- `build_plugin(group, section, secrets)` in `distillery.core.api` builds the plugin a `PluginSection` in stage params names, once its `secret://` references are resolved through `secrets`. `resolve_secrets` moves into the API with it.
- A stage process passes `EnvironmentSecrets(os.environ)`, a `SecretProvider` in the API that reads `secret://NAME` from the variable `NAME`. The user puts the secret in the config's `node.env` as a reference (`OPENROUTER_API_KEY: secret://OPENROUTER_API_KEY`), so the watcher resolves it and gives it to every node, as ADR-0033 does for the store's credentials. The supervisor passes its environment on to the stage process.
- The planner refuses stage params that hold a secret value instead of a reference, with the plaintext check of ADR-0033: any string that matches a known credential prefix, and any field the stage's params model types as `SecretStr` that holds anything but a reference. The plan, and the stage key built from the params, never hold a secret.
- `filter` builds its sandbox plugin this way, so a sandbox setting may reference a secret too.
- `InMemorySecrets`, the test provider, becomes an `EnvironmentSecrets` over the values it is given, and both pass the `SecretProviderContract`.

## Consequences

- Every node of a run gets the secrets in `node.env`, whichever stage it runs. A run whose teacher key should reach only the `generate` node waits for the run identity of ADR-0019.
- A stage whose params reference a secret that `node.env` does not set fails when its process starts, with `SecretNotFoundError` naming the reference, not at plan time: the planner does not know what the node environment will hold.
- The plaintext check does not see inside a plugin section in stage params beyond the credential prefixes, since the stage's params model does not know the plugin's `SecretStr` fields.
