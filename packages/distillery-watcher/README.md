# distillery-watcher

Run watcher service: starts stages, recovers lost nodes and cleans up orphans ([ADR-0028](../../docs/adr/0028-run-watcher.md), [ADR-0032](../../docs/adr/0032-watcher-protocol-as-built.md)). Part of [qwen-distillery](../../README.md).

## Running it

```sh
distillery-watcher [--config PATH]
```

It reads the same user config as the `distillery` CLI (`~/.config/distillery/config.yaml` unless `--config` is given) and, every poll interval, makes one pass over the active runs in the store: it starts the stages whose dependencies are done, notices nodes that stopped renewing their lease and restarts their stage from its last checkpoint, restarts from its checkpoint a stage whose node was asked to stop ahead of its deadline (ADR-0066), and ends nodes no run needs any more. After each run it sends the run's events it has not sent yet to the config's `notifiers`, and when a run ends it closes the run in the config's `tracker`. A pass that fails is logged and the next one carries on. SIGINT or SIGTERM stops it after the pass in flight.

Each node it starts gets the config's `node` section: the image, the store section the node works against, and the extra environment variables, with `secret://` references resolved by the watcher's secret provider. Every node also gets a maximum lifetime of the stage's estimated duration plus one hour, after which the backend ends it even if the watcher is gone.

The watcher and the CLI never import each other; both build what they need from `distillery.core`.
