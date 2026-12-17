# distillery-backend-runpod

Runpod compute backend: on-demand GPU and CPU pods through Runpod's REST API v2 (ADR-0031). Part of [qwen-distillery](../../README.md).

## Config

```yaml
backend:
  kind: runpod
  api_key: secret://RUNPOD_API_KEY      # resolved by the secret provider, never written here
  registry: cm1abc...                   # optional; the registry credential for a private image
  rest_url: https://api.runpod.io/v2    # optional
  timeout_seconds: 30                   # optional; per HTTP request
```

## Offers and pods

Runpod has retired spot pods, so every offer is an on-demand pod at its list price and none is interruptible. For a stage with GPUs, the backend asks the GPU catalog of Community Cloud and Secure Cloud for types in stock that can hold the stage's GPU count and meet its per-GPU vCPU and RAM floors, then keeps the types with enough GPU memory that the stage allows. Offers are sorted cheapest first, with Community Cloud ahead of Secure Cloud at the same price. The plan's price cap bounds what a run spends.

For a stage without GPUs, the backend asks the CPU catalog for types in stock and offers one CPU pod per type, on Secure Cloud, the only cloud Runpod runs CPU pods on (ADR-0043). Runpod sizes a CPU pod by its vCPU count, which must be a power of two, and gives it RAM and container disk per vCPU, so each offer takes the fewest vCPUs that meet the stage's vCPU, memory and disk floors within the type's range. Its price is the type's price per vCPU times that count.

A pod is named `distillery.<run_id>.<stage>.<attempt_id>`, because the pod create API takes no tags. That name is how `nodes` and `distillery gc` find the pods a run owns; pods with any other name are never touched. Pods get no volume disk, since a stopped pod keeps billing for it; checkpoints live in the artifact store.

A node launch with a deadline runs its command under `distillery-runpod-lifetime --until T -- <command>`. Fifteen minutes before `T` (`NODE_STOP_GRACE`) the guard sends the command `SIGTERM`, so the stage can checkpoint and continue on a new node, and at `T` it kills the command. When the command exits or is killed, the guard deletes its own pod with the pod-scoped `RUNPOD_API_KEY` that Runpod puts in every pod, retrying for about ten minutes. Runpod restarts a pod's container whenever it exits, even with code 0, so the pod is deleted rather than left to restart, and `T` is a fixed time that a restart cannot extend. A pod whose watcher is gone therefore stops billing on its own; the watcher sets the deadline to the launch time plus the stage's estimated duration and a reserve.

Runpod pulls a public node image without credentials. For a private one, save a pull credential in Runpod once, in the console under Settings → Container Registry Auth or with `runpodctl registry create`. For GHCR, use a token that can only read packages. Then set `registry` to its id. distillery never sees the registry token.

The launch's environment and its secret environment both become the pod's environment variables. Anyone who can read the pod's settings in the Runpod console can read them, so nodes get credentials of their own with the least access they need.

When Runpod has no host for the pod (an HTTP 400 whose detail says no instances are available) or the account cannot use its pool (HTTP 403), `provision` raises `NoCapacityError` and the watcher tries the next offer. Any other 400, like a bad key (401), too little balance (402), a usage tier limit (409), a request too large (413) or a body that fails validation (422), raises `LaunchRejectedError`, because no other offer gets past it until the user acts. Other API errors raise `RunpodApiError`. A pod that no longer exists reports as terminated, so a pod deleted behind the watcher's back is recovered like any other lost node.

## Conformance

`make test-integration` runs the backend contract suite against the real Runpod API with the key from the local `keyring` provider (`secret://RUNPOD_API_KEY`), and is skipped without one. Each provisioning test rents the cheapest 1-GPU offer for a few minutes and terminates every pod it starts, so it costs money.
