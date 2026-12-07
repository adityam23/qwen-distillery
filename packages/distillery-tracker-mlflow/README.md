# distillery-tracker-mlflow

Tracks runs in [MLflow](https://mlflow.org) through its REST API. Part of [qwen-distillery](../../README.md).

## Config

```yaml
tracker:
  kind: mlflow
  url: http://mlflow.tailnet.example:5000   # the tracking server
  experiment: distillery                    # optional; created if missing
  timeout_seconds: 10                       # optional
```

## What it records

- A pipeline run is an MLflow run named after its run id.
- Each stage is a nested run named after the stage. Its tags are the run id, stage, attempt id, stage kind, stage key and image, and its params are the stage's params, flattened to dotted keys.
- A stage that restarts on a new node reopens the same run, so its metrics stay one series, and its `distillery.attempt_id` tag shows the latest attempt.

The supervisor on each node sends its stage's metrics as the stage reports them. When a run settles, the watcher ends the pipeline run, along with any stage run still open because its node was lost for good. Tracking is best-effort: a write that fails is logged and dropped, and the stage carries on.

The plugin uses only the REST API, not the `mlflow` package, so the node image stays small. On nodes that join the tailnet (`node.mesh`), its requests go through the node's tailnet proxy. The server needs no auth plugin when it is reachable only over the tailnet.
