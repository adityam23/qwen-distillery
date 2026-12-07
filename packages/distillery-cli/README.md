# distillery-cli

The `distillery` command-line interface. Part of [qwen-distillery](../../README.md).

## Commands

| Command | What it does |
| --- | --- |
| `distillery plan RUN_FILE` | Prices every stage of a run with live offers and prints the estimated cost and the price cap, without starting anything. |
| `distillery run RUN_FILE` | Plans the run, asks you to confirm the cost and starts it. The run watcher provisions the stages. |
| `distillery status [RUN_ID]` | Shows the stages of a run. |
| `distillery stop [RUN_ID]` | Asks a run to stop. Running stages save a checkpoint and exit, and nothing new starts. |
| `distillery resume [RUN_ID]` | Continues a stopped, stalled or preempted run from its latest checkpoints. |
| `distillery gc` | Terminates nodes that no live attempt owns. |
| `distillery selftest` | Runs a two-stage `noop` pipeline on your setup and reports whether it passed. |

Commands that take a run id default to the active run. Only one run is active at a time.

`distillery selftest --local` runs the same pipeline inside the command, on an in-memory store and a fake backend, and loses one node mid-stage. It needs no config and no accounts, so it shows the whole flow before anything is set up. This is by design: it runs on the fakes from `distillery.core.testing` (`InProcessSite`), and its in-process nodes find the store and tracker through the `memory` and `recording` entry points, as real nodes find theirs.

## Files

The user config lives at `~/.config/distillery/config.yaml` (or under `$XDG_CONFIG_HOME`), and `--config` points elsewhere. It names the secret provider, store, backend, tracker and notifier plugins and the stage image:

```yaml
secrets:
  kind: keyring     # optional; keyring is the default
store:
  kind: s3          # the plugin; its other keys are the plugin's settings
  bucket: distillery
backend:
  kind: runpod
  api_key: secret://RUNPOD_API_KEY
tracker:            # optional; where metrics go
  kind: mlflow
  url: http://mlflow.tailnet.example:5000
node:
  image: ghcr.io/example/distillery-node@sha256:...
  mesh:             # optional; nodes join the tailnet with this key
    auth_key: secret://NODE_TAILNET_KEY
  store:            # optional; changes to the store section for nodes
    profile: null   # null removes a setting
  env:              # handed to every node; secret:// values are resolved by the watcher
    AWS_ACCESS_KEY_ID: secret://NODE_STORE_KEY_ID
    AWS_SECRET_ACCESS_KEY: secret://NODE_STORE_SECRET
notifiers:          # optional; the watcher sends run events to each
  - kind: ntfy
    url: https://ntfy.tailnet.example
    topic: distillery
    events: all     # optional; "all" or a list of event names, default the important ones
```

The file never holds secret values. A setting names a secret as `secret://NAME`, and the secret provider resolves it; values that look like credentials are refused. With the `keyring` provider, store a secret with `keyring set distillery NAME`.

The `node` section is what the watcher (`distillery-watcher`) gives each node it starts: the image, the store and tracker sections, and extra environment variables. Nodes use the top-level `store` and `tracker` sections with the settings in `node.store` and `node.tracker` laid over them; a setting set to `null` there is removed, and the plugin `kind` cannot change. The watcher resolves the `secret://` references on its own machine and passes the values in the node's environment, so give nodes credentials of their own with the least access they need.

With `node.mesh`, nodes join the tailnet and every distillery plugin on a node sends its requests through the node's tailnet proxy, so the store and tracker can be tailnet hosts (ADR-0030). It needs a backend whose nodes can join the tailnet, such as `runpod`.

A run file lists the stages of a run:

```yaml
stages:
  - name: first
    kind: noop
    params: {steps: 20, step_seconds: 3}
    resources: {gpu_count: 1}
  - name: second
    kind: noop
    needs: [first]
    resources: {gpu_count: 1}
```
