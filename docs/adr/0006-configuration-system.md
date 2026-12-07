# ADR-0006: Configuration system

- **Status:** Accepted; the M1 inputs and the plaintext-secret check amended by [ADR-0033](0033-user-config-and-node-secrets-in-m1.md)
- **Date:** 2026-12-02

## Context

The product goal is a one-line launch with minimal configuration, while every value stays overridable and every run is reproducible. Mistakes must be caught before any money is spent.

## Decision

### Format and validation

Configuration is YAML validated by Pydantic v2 models in strict mode (unknown keys are errors). The fully resolved configuration is a `RunSpec`. A JSON Schema is generated from the models for editor completion.

### Layers (lowest to highest priority)

1. Framework defaults (in `distillery-core`).
2. Domain pack defaults.
3. Model/method preset, chosen by `(model size, method, domain)` (ADR-0016).
4. User-level config at `~/.config/distillery/config.yaml`: infrastructure endpoints (MLflow URL, artifact store, secrets manager, tailnet, notifier, default backend).
5. Run YAML, if given.
6. CLI flags (`--student`, `--method`, `--budget`, `--set path.to.key=value`).

Layers are deep-merged, then validated once. The resolver records which layer set each value, and `distillery plan --explain` prints it.

### Secrets

No layer may contain a secret value. Secrets are referenced as `secret://NAME` and resolved at runtime through the `SecretProvider` (ADR-0019). The validator rejects values that look like credentials (known key prefixes and high-entropy strings in fields typed as secrets).

### Presets and budget-only mode

- `distillery run --domain coding --student qwen3.6-9b --method lora --budget 80` selects the matching preset and fills every other value.
- `distillery run --domain coding --budget 80` (budget-only mode) asks the calculator for options over student size, method and backend (ADR-0011), and the user picks one.

### Reproducibility

The resolved `RunSpec` is stored with the plan in the ArtifactStore and logged to MLflow as an artifact. `distillery run --from-run <run_id>` replays a resolved spec exactly.

## Consequences

- Config errors appear at `plan` time on the laptop, not on a paid GPU.
- Presets carry real responsibility for good defaults and need tests that check they resolve and fit memory.
