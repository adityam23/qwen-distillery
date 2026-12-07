# ADR-0008: Compute backends

- **Status:** Accepted; the SkyPilot-for-Runpod choice is superseded by [ADR-0027](0027-runpod-backend.md); interruptible instances by default amended by [ADR-0031](0031-runpod-on-demand-pods.md)
- **Date:** 2026-12-02

## Context

Runpod is the main paid backend. Free compute available as of December 2026 includes Kaggle (2×T4, about 30 GPU-hours a week, 12-hour sessions, no SSH), Modal Starter ($30 a month of real GPUs), Lightning AI (small credits, terms unclear), Colab free (unreliable, interactive only) and GCP's one-off $300 credit. SageMaker Studio Lab appears closed to new users. Cerebras, NVIDIA and Groq offer inference only.

SkyPilot already handles provisioning, spot recovery and teardown for Runpod and the major clouds.

## Decision

- Compute is accessed through our own `Backend` interface (ADR-0005).
- **SkyPilot** is one implementation and covers Runpod in v1 (and other SkyPilot-supported clouds for free).
- **Modal** and **Kaggle** get custom adapters in M5.
- On Runpod, the planner uses **interruptible instances on Community Cloud by default** where stock exists, with on-demand as a flag. The plan shows both prices, and the calculator adds the expected restart overhead for interruptible instances.
- **Free-tier notebook backends (Kaggle, Colab) are batch-only.** They pull their stage config, run, push metrics through the public Cloudflare endpoint and upload artifacts. They never join the tailnet. In v1 they would be used for eval, data generation and decontamination, not training.
- The user's laptop is the control plane only; it is never a training node.
- `BackendCapabilities` describes what each backend can do (joins mesh, interruptible, privileged containers, maximum session length, GPU catalogue). The planner only places a stage where the capabilities fit. M1 has `joins_mesh`, which the config checks against `node.mesh`, and `max_session`, which the planner checks against each stage's estimated duration; the others are added with the stages that need them.

## Consequences

- Runpod pods are unprivileged containers. Anything needing privileged containers or a VM (gVisor or Firecracker sandboxes) must run elsewhere (ADR-0015).
- Interruptible-by-default makes the checkpoint, graceful-exit and relay paths part of the normal flow, so they are exercised constantly rather than only in emergencies.
