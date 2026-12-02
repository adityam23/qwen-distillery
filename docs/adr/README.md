# Architecture Decision Records

This directory holds the architecture decisions for qwen-distillery. See [ADR-0001](0001-record-architecture-decisions.md) for the process and status meanings.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-product-scope.md) | Product scope | Accepted |
| [0003](0003-system-architecture-and-package-layout.md) | System architecture and package layout | Accepted |
| [0004](0004-run-and-stage-domain-model.md) | Run and stage domain model | Accepted |
| [0005](0005-plugin-interfaces.md) | Plugin interfaces | Accepted |
| [0006](0006-configuration-system.md) | Configuration system | Accepted |
| [0007](0007-training-engines.md) | Training engines | Accepted (amended by [0030](0030-m1-spike-results.md)) |
| [0008](0008-compute-backends.md) | Compute backends | Accepted (SkyPilot-for-Runpod superseded by [0027](0027-runpod-backend.md)) |
| [0009](0009-networking.md) | Networking | Accepted (amended by [0030](0030-m1-spike-results.md)) |
| [0010](0010-stage-supervisor-and-relay.md) | Stage supervisor and relay protocol | Accepted (amended by [0028](0028-run-watcher.md)) |
| [0011](0011-budget-calculator-and-cost-control.md) | Budget calculator and cost control | Accepted |
| [0012](0012-checkpointing-and-resume.md) | Checkpointing and resume | Accepted |
| [0013](0013-teachers-and-generation.md) | Teachers and generation | Accepted |
| [0014](0014-data-pipeline-decontamination-and-licensing.md) | Data pipeline, decontamination and licensing | Accepted |
| [0015](0015-sandbox.md) | Sandbox | Accepted (amended by [0029](0029-local-sandbox-isolation-on-runpod.md)) |
| [0016](0016-coding-domain-pack.md) | Coding domain pack | Accepted |
| [0017](0017-evaluation.md) | Evaluation | Accepted |
| [0018](0018-observability.md) | Observability | Accepted |
| [0019](0019-secrets.md) | Secrets | Accepted |
| [0020](0020-storage-infrastructure-and-model-weights.md) | Storage, infrastructure hosting and model weights | Accepted (MinIO choice superseded by [0026](0026-self-hosted-s3-store-rustfs.md); amended by [0030](0030-m1-spike-results.md)) |
| [0021](0021-notifications.md) | Notifications | Accepted |
| [0022](0022-cli.md) | Command-line interface | Accepted |
| [0023](0023-engineering-standards.md) | Engineering standards | Accepted |
| [0024](0024-roadmap-and-deferred-work.md) | Roadmap and deferred work | Accepted (amended by [0028](0028-run-watcher.md) and [0030](0030-m1-spike-results.md)) |
| [0025](0025-python-version.md) | Python version | Accepted |
| [0026](0026-self-hosted-s3-store-rustfs.md) | Self-hosted S3 store: RustFS replaces MinIO | Accepted |
| [0027](0027-runpod-backend.md) | Runpod backend | Accepted |
| [0028](0028-run-watcher.md) | Run watcher | Accepted |
| [0029](0029-local-sandbox-isolation-on-runpod.md) | Local sandbox isolation on Runpod | Accepted |
| [0030](0030-m1-spike-results.md) | M1 spike results | Accepted |
