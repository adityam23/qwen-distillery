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

`distillery selftest --local` runs the same pipeline inside the command, on an in-memory store and a fake backend, and simulates one preemption. It needs no config and no accounts, so it shows the whole flow before anything is set up.

## Files

The user config lives at `~/.config/distillery/config.yaml` (or under `$XDG_CONFIG_HOME`), and `--config` points elsewhere. It names the store and backend plugins and the stage image:

```yaml
store:
  kind: s3          # the plugin; its other keys are the plugin's settings
backend:
  kind: runpod
node_image: ghcr.io/example/distillery-node@sha256:...
```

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
