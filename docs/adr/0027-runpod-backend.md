# ADR-0027: Runpod backend

- **Status:** Accepted; the spot, bid, GraphQL and consent parts are superseded by [ADR-0031](0031-runpod-on-demand-pods.md)
- **Date:** 2026-12-02
- **Supersedes:** the statement in ADR-0008 that SkyPilot covers Runpod in v1; the rest of ADR-0008 stands.

## Context

ADR-0008 planned to reach Runpod through SkyPilot. The M1 spike (ADR-0030) showed that SkyPilot 0.14.3 cannot do what the plan relies on:

- its Runpod catalog has no spot prices, so asking for interruptible instances fails;
- it skips Community Cloud, which is where the cheapest stock is;
- its catalog is a snapshot refreshed every few hours, not live prices and stock.

Runpod's own API covers all of this. REST v2 gives live on-demand prices and stock for Community and Secure Cloud and handles pod create, read and terminate. Spot pods are only available through the older GraphQL API: creating a spot pod with a bid, resuming one, and reading spot prices.

Runpod behaviours that shape the design:

- A preempted spot pod is **stopped**, not terminated. Its container disk is wiped, its `/workspace` volume is kept (and billed while stopped), and it can only be resumed on the same host. Runpod documents no warning before preemption.
- Creating a pod asks for one exact GPU type; there is no fallback, and a request with no stock fails.
- Every pod receives `RUNPOD_POD_ID` and a pod-scoped `RUNPOD_API_KEY` in its environment. A check on a Community Cloud pod showed that this key can read and terminate its own pod, but cannot create pods, list the account's pods or read the GPU catalog.
- Runpod's cached models are a Serverless feature; Pods cannot use them.
- Instant Clusters (several co-located pods) are on-demand only.

## Decision

### One backend for all of Runpod

- We write our own `runpod` backend behind the `Backend` interface (ADR-0005). It handles **all** Runpod provisioning, so Runpod has a single code path.
- SkyPilot stays a possible backend for other clouds, but per YAGNI nothing other than Runpod is built in v1.
- A **generic backend contract test suite** runs against any `Backend` implementation (provision, observe, terminate, tag, list orphans, price an offer). The `runpod` backend and the in-memory fake both pass it, so a later backend only has to pass the same suite.
- We propose spot and Community Cloud support upstream to SkyPilot. If it is accepted and matches this design, Runpod may move to SkyPilot later.

### API use

- **REST v2 for everything it covers.** GraphQL only for spot create, spot resume and spot prices.
- All GraphQL calls live in **one internal module** of the backend, so they can be replaced in one place when REST v2 gains spot support.

### Offers and prices

- Prices and stock are read **live at plan time**. The plan records the price it was approved at.
- **Spot on Community Cloud is the default.** Secure Cloud is the fallback. A run can be set to **Secure only**.
- The planner ranks **every GPU type with enough memory** by estimated total run cost (price per hour times estimated hours, plus the expected restart overhead for spot), not by hourly price alone. The user can pin or exclude GPU types.
- The backend reads the Community and Secure catalogs at once. Offers at the same price are ordered by Runpod's reported stock, highest first, so the watcher tries the offer most likely to be placed before the others; then Community before Secure.
- The bid is the **minimum bid**. The hard limit is **10% above the price in the approved plan**; bidding higher needs consent.
- v1 places a stage on **one pod with 1 to 8 GPUs**. Instant Clusters are deferred (ADR-0024), not least because they have no spot option.

### Consent

The approved plan carries **pre-approved limits**, for example "on-demand up to $X per hour" and "bids up to $Y per hour". Anything within those limits happens automatically. Anything outside them pauses the run at a checkpoint and sends a notification (ADR-0021); the user approves or declines with `distillery resume`.

On-demand is only used when no spot stock exists, and only within the pre-approved limit or after consent.

### Lost pods

- The **heartbeat lease in the store is the truth** for whether a stage node is alive (ADR-0010). The Runpod API is only used to classify why a node was lost (preempted, failed, terminated).
- A **preempted pod is always terminated** (so its kept volume stops billing) and the stage is re-provisioned **anywhere** from its last checkpoint. Resuming on the same host is deferred.
- Because Runpod gives no preemption warning, the supervisor cannot rely on a grace period. Periodic checkpoints (ADR-0012) bound the loss, and the calculator includes it in the restart overhead.
- If there is no spot stock and no consent for on-demand, the watcher retries with backoff up to a configured maximum wait, then notifies and marks the stage `stalled`. Runpod's deploy-when-available queue is not used for now.

### Who holds the Runpod key

Stage nodes never hold the user's Runpod API key. All pod creation and termination is done by the run watcher (ADR-0028), which runs on the user's always-on server and holds the key. Each user supplies their own key.

### Weights

Pods download model weights from our S3 store, falling back to Hugging Face (ADR-0020). Network volumes are deferred (ADR-0024), because a network volume pins every pod that uses it to one data centre.

### Cleanup and runaway protection

- **Self-destruct timer:** the supervisor terminates its own pod when the stage's budgeted time plus the reserve (ADR-0011) has passed, using the pod-scoped `RUNPOD_API_KEY`. This works without the watcher, so a runaway pod ends even if the watcher is down.
- **Tags:** every pod is named and tagged with its run, stage and attempt.
- **Orphan cleanup:** the watcher and `distillery gc` list tagged pods and terminate any that no attempt in `state.json` holds. An ended attempt holds its node until the watcher releases it, so the sweep never races the release that books the node's cost.

## Consequences

- We own a small Runpod client, including a GraphQL corner that Runpod may change. Keeping it in one module and covering it with the contract suite limits the blast radius.
- Interruptible-by-default (ADR-0008) now also means "no warning": checkpoint frequency matters more than graceful-exit speed on Runpod.
- Runpod spending stops whenever the watcher is down, because nothing else can create pods. This is deliberate: a broken controller should fail closed.
- Users are still advised to set a spending limit on their Runpod account, since Runpod has no budget-scoped API keys.
