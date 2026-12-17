# ADR-0031: Runpod on-demand pods

- **Status:** Accepted; CPU-only pods added by [ADR-0043](0043-eval-set-builder-as-stages.md)
- **Date:** 2026-12-07
- **Supersedes:** the spot, bid, GraphQL and consent parts of ADR-0027 ("API use", "Offers and prices", "Consent", "Lost pods", and the self-destruct and tags bullets of "Cleanup and runaway protection").
- **Amends:** ADR-0008 (interruptible instances on Community Cloud by default) and the context of ADR-0028 (routine preemption).

## Context

ADR-0027 made spot pods on Community Cloud the default on Runpod, bought through Runpod's GraphQL API with the minimum bid. On 2026-12-05, while building the backend, we found that Runpod has retired spot pods:

- every GPU type in the catalog returns null `minimumBidPrice`, `communitySpotPrice` and `secureSpotPrice`;
- a live `podRentInterruptable` call answers "Spot pods are no longer offered";
- Runpod's Terraform provider 2.0.0 migration guide says spot pods "were retired by the platform. The APIs stopped accepting bids";
- REST v2 has no spot fields.

Runpod also gives pod create no tags, has no machine-readable code for "no capacity", and restarts a pod's container whenever it exits, even with code 0 (checked live on 2026-12-05).

## Decision

### API and offers

- The `runpod` backend uses **on-demand pods through REST v2 only**. There is no GraphQL module, no bid and no market in pod names.
- Offers come from `GET /v2/catalog/gpus` with stock, read for Community and Secure Cloud at once. An offer is one GPU type in stock that fits the stage, on one cloud, at its list price, with `interruptible=False`. Offers are sorted by price, then by stock (highest first, so fewer creates fail before one is placed), then Community before Secure.
- A stage with no GPUs gets no offers: CPU pods are not supported yet.
- Pods are created with `POST /v2/pods` without a volume disk, because a stopped pod would keep billing for it. A private node image is pulled with the Runpod registry credential named by the backend's `registry` setting.

### Create errors

- **Try the next offer** (`NoCapacityError`): a `400` whose detail says there are "no longer any instances available", and a `403` (a GPU pool the account cannot use). Capacity exhaustion has no code of its own, so only the wording tells it apart from other `400`s.
- **Reject the launch** (`LaunchRejectedError`): any other `400`, `401`, `402` (balance), `409` (usage tier limit), `413` and `422`. No other offer gets past these until the user acts, so the watcher stalls the stage at once instead of waiting for capacity.
- Any other failure, such as a timeout or a `5xx`, is taken as one that may pass. The watcher retracts the attempt without counting it against the stage and tries again on the next pass.

### Node status and loss

- Pod statuses map to node statuses: `PROVISIONING` and `STARTING` are `pending`, `RUNNING` is `running`, `EXITED` is `stopped`, `ERROR` is `failed`, and `TERMINATED` or a pod Runpod no longer knows is `terminated`. Nothing on Runpod is reported `preempted`.
- The core keeps the `interruptible` offer flag, the `preempted` node and stage statuses and the rule that preemptions are always restarted, for backends that have interruptible capacity.
- On Runpod every lost node therefore counts against `max_lost_retries` (ADR-0032). The heartbeat lease stays the truth for liveness (ADR-0010); the API only labels the cause.

### Spend guard

- The plan's **per-stage price cap**, 10% above the cheapest live price at plan time, is the only spend guard in M1. The watcher never provisions an offer above the cap; a stage with only dearer offers waits for capacity and then stalls.
- The consent mechanism of ADR-0027 (pre-approved limits, pausing at a checkpoint for approval) and Secure-only runs are not built. They come with the consent work, which has no milestone yet (ADR-0035).

### Pod names and lifetime

- Pod create takes no tags, so a pod's name carries them: `distillery.<run_id>.<stage>.<attempt_id>`. Ids and stage names never contain `.`, so the name parses back unambiguously. The orphan sweep (ADR-0027) lists pods by this name.
- When a launch has a deadline, the pod's command is wrapped as `distillery-runpod-lifetime --until <deadline> -- <command>`. The guard runs the command and forwards termination signals to it. When the command exits, or is still running at the deadline and is stopped, the guard deletes its own pod with the pod-scoped `RUNPOD_API_KEY` that Runpod injects into every pod. It retries 10 times, 60 seconds apart, and after that leaves the pod to the watcher or `distillery gc`.
- Amended 2026-12-16 by ADR-0066: the guard sends the command `SIGTERM` `NODE_STOP_GRACE` (15 minutes) before the deadline, so the supervisor can have its stage checkpoint and hand the stage back, and kills the command at the deadline, instead of stopping it at the deadline with 30 seconds of grace.
- The deadline is an absolute time, so a container restart cannot extend it. A node runs one attempt only, so its pod is deleted when the command ends rather than left to restart.
- The deadline is the stage's estimated duration from the plan plus `lifetime_reserve` (one hour by default), counted from the attempt's start. This replaces the supervisor-run self-destruct timer of ADR-0027.

### The M1 forced-loss test

M1's node-loss test deletes the pod through the Runpod API behind the watcher's back. The lease goes stale, the watcher requeues the stage as a lost attempt, and a new attempt restarts it from its checkpoint. This passed live on 2026-12-05.

## Consequences

- The backend is a small REST client with no GraphQL corner. Its live contract suite runs on the cheapest one-GPU on-demand offer.
- Runs on Runpod cost list price. ADR-0011's restart overhead for interruptible instances does not apply on Runpod.
- Lost nodes on Runpod are rare failures rather than routine preemptions, so the default of two restarts per stage is the bound.
- A watcher that is gone cannot leave a pod billing past its deadline, and a pod whose command ended deletes itself at once.
- Users are still advised to set a spending limit on their Runpod account, since Runpod has no budget-scoped API keys.
