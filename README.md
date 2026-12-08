# qwen-distillery

qwen-distillery distils open-weight teacher models into Qwen students for specific domains (coding first), on a budget. It is an orchestration layer: it plans, budgets, launches, supervises, evaluates and exports training runs on top of existing engines (Axolotl, verl), on cheap or free compute (Runpod first), with full observability in MLflow.

**Status:** pre-alpha. The design is recorded in [docs/adr/](docs/adr/README.md). The core platform runs pipelines on Runpod end to end, and LoRA supervised fine-tuning with Axolotl works as a stage. Building a post-release coding eval set and evaluating students on it are in progress ([ADR-0042](docs/adr/0042-post-release-coding-eval-set.md)).

## Development

Requirements: [uv](https://docs.astral.sh/uv/) and Python 3.12 ([ADR-0025](docs/adr/0025-python-version.md)).

```sh
make sync                                    # install every workspace package and dev tools
uv run pre-commit install --hook-type pre-commit --hook-type commit-msg
make check                                   # lint, type-check, import contracts, duplicate code, code comments, tests
uv run distillery --help
```

The repository is a uv workspace. Each package in `packages/` is published separately so users install only what they need ([ADR-0003](docs/adr/0003-system-architecture-and-package-layout.md)). Layering rules are enforced by import-linter: the core never imports plugins, plugins import only `distillery.core.api`, and plugins never import each other.

## License

[Apache-2.0](LICENSE)
