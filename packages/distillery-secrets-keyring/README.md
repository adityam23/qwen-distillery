# distillery-secrets-keyring

Local secret provider for the laptop: the OS keyring, with a `.env` file as fallback (ADR-0019). Part of [qwen-distillery](../../README.md).

## Config

```yaml
secrets:
  kind: keyring                         # the default when the section is left out
  service: distillery                   # optional; the keyring service secrets are stored under
  env_file: ~/.config/distillery/.env   # optional; read for secrets the keyring does not have
```

Other sections name secrets as `secret://NAME`. The provider reads `NAME` from the keyring item with service `distillery` and username `NAME`, then from the `env_file` if it is set. Store a secret with the `keyring` command, which prompts for the value:

```sh
keyring set distillery RUNPOD_API_KEY
```

On Linux the `keyring` library uses the Secret Service (GNOME Keyring, KWallet, oo7), so `secret-tool store --label=RUNPOD_API_KEY service distillery username RUNPOD_API_KEY` stores the same item.

Nodes never read this provider. The watcher resolves the secrets a node needs with it and passes them in the node's environment (ADR-0033); the Infisical run identity of ADR-0019 is planned to replace that.
