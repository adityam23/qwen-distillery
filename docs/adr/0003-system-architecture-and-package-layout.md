# ADR-0003: System architecture and package layout

- **Status:** Accepted; components and package list amended by [ADR-0035](0035-m1-as-delivered-and-roadmap.md) and [ADR-0044](0044-eval-stage-and-m2-scope.md)
- **Date:** 2026-12-02

## Context

The framework must let users install only what they need, let third parties contribute engines, backends and domains without touching the core, and stay free of the copy-paste sprawl that orchestration projects tend to accumulate. The grilling session settled on a uv workspace monorepo with separate packages and enforced layering.

## Decision

### Components

```
                 ┌──────────────────────── control plane (user laptop) ───────────────────────┐
                 │  distillery CLI → Config resolver → Planner (+ Calculator) → Runner         │
                 └───────────────┬────────────────────────────────────────────────────────────┘
                                 │ provisions first stage, then may disconnect
                                 ▼
 ┌──────────────── stage node (Runpod pod / CPU pod / later Modal, Kaggle) ────────────────┐
 │  Supervisor ── budget watchdog ── degradation watchdog ── heartbeat ── metric buffer     │
 │      │                                                                                   │
 │      ├── Stage implementation (generate / filter / train / eval / export ...)            │
 │      │       └── Engine adapter → native engine (Axolotl, verl) on a per-stage Ray       │
 │      │                             cluster when multi-node or multi-role                  │
 │      └── Relay: provisions the next stage's node, then tears this node down              │
 └───────────┬───────────────────────────┬─────────────────────────┬────────────────────────┘
             │ artifacts, run state      │ metrics, traces          │ secrets
             ▼                           ▼                          ▼
     ArtifactStore (R2 / MinIO)   Tracker (MLflow on VPS)    SecretProvider (Infisical on VPS)
                                         ▲
                              Cloudflare Tunnel + Access for nodes outside the tailnet
```

- **CLI** parses commands and renders plans; it contains no business logic.
- **Config resolver** merges config layers into one validated `RunSpec` (ADR-0006).
- **Planner** turns a `RunSpec` into a `Plan`: a stage graph with placements, budgets and cost estimates (ADR-0004, ADR-0011).
- **Runner** starts a planned run by provisioning the first stage. It also implements `resume`, `stop` and `status` by reading and writing run state in the ArtifactStore.
- **Supervisor** runs on every stage node and owns the lifecycle of one stage attempt (ADR-0010).
- **Plugins** implement the interfaces in ADR-0005.

### Package layout (uv workspace)

```
qwen-distillery/
├── packages/
│   ├── distillery-core/            # domain model, interfaces, config, planner, calculator,
│   │                               # runner, supervisor, ledger, data pipeline, decontamination
│   ├── distillery-cli/             # `distillery` command (Typer)
│   ├── distillery-http/            # HTTP client and service stand-ins shared by plugins
│   ├── distillery-engine-axolotl/
│   ├── distillery-engine-verl/
│   ├── distillery-backend-skypilot/
│   ├── distillery-store-s3/        # R2 and MinIO
│   ├── distillery-tracker-mlflow/
│   ├── distillery-secrets-infisical/
│   ├── distillery-notifier-ntfy/
│   ├── distillery-teacher-openai/  # any OpenAI-compatible endpoint, incl. OpenRouter
│   ├── distillery-sandbox/         # local (nsjail/bubblewrap) pool, remote pool client and server
│   ├── distillery-models-qwen/     # Qwen model-family profiles (chat template, LoRA targets, memory)
│   └── distillery-domain-coding/
├── images/                         # Dockerfiles: engine-axolotl, engine-verl, eval, data, sandbox-*
├── infra/                          # docker-compose for the VPS: MLflow, Postgres, Infisical, ntfy, cloudflared
├── docs/adr/
└── pyproject.toml                  # workspace root, shared tool config
```

The Python import namespace is `distillery` (implicit namespace packages: `distillery.core`, `distillery.engines.axolotl`, ...). The PyPI distribution `qwen-distillery` is a meta-package that installs core plus the CLI; extras pull in plugin packages.

### Layering rules

1. `distillery.core` depends on no plugin package and on no heavy runtime library (no torch, mlflow, skypilot, boto3, ray). It defines interfaces and pure logic.
2. Plugins depend only on `distillery.core.api`, the public interface module. Importing anything else from core is a lint error.
   Plugin libraries such as `distillery.http` hold code that several plugins share. They follow the same rule, import no plugin, and only plugins import them, so the core, the CLI and the watcher never do.
3. Plugins never import other plugins. Cross-plugin composition happens in core through interfaces.
4. The CLI depends on core and discovers plugins at runtime through Python entry points (ADR-0005).
5. These rules are enforced by import-linter contracts in CI (ADR-0023).

## Consequences

- The core can be unit-tested on CPU with fakes for every interface, without GPU or network.
- Each image installs only the packages it needs, which keeps images smaller.
- There is some packaging overhead (many `pyproject.toml` files). uv workspaces make this manageable.

## Alternatives considered

- **Single package with extras.** Rejected: weaker boundaries, and layering would rely on discipline rather than packaging.
