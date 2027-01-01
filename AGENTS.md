# AGENTS.md

This file guides coding agents working in this repository.

qwen-distillery is an orchestration layer that distils open-weight teacher models into Qwen students. It plans, budgets, launches, supervises, evaluates and exports training runs on existing engines (Axolotl, verl), on cheap compute (Runpod first), with observability in MLflow. The design lives in `docs/adr/`. Read the relevant ADR before changing behaviour, and amend or supersede it in the same PR when the behaviour changes.

## Commands

Use `uv run` for every Python invocation. Never use the system `python3`, not even for a one-off or temporary script; run those with `uv run python` too.

```sh
make sync               # install every workspace package and the dev tools
make fmt                # ruff format + ruff check --fix
make check              # lint, typecheck (pyright strict), import contracts, duplicate code, code comments,
                        # tests with coverage
make test-integration   # tests marked `integration`: throwaway RustFS, ntfy and MLflow containers
                        # unless their DISTILLERY_*_TEST_* variables name servers; the sandbox as root
                        # in a container; the OS keyring;
                        # billed Runpod pods if the keyring holds RUNPOD_API_KEY;
                        # billed OpenRouter completions if it holds OPENROUTER_API_KEY
uv run pytest packages/distillery-core/tests/test_watch.py::test_name -q   # one test
uv run distillery --help
```

`make check` must pass before every commit. The `checks` job of the `ci` workflow (`.github/workflows/ci.yml`) runs it on every pull request and push to `main`, and `main` merges only pull requests it passed on (ADR-0050). The pre-commit hooks run the same checks and enforce Conventional Commits messages (`feat(scope): ...`, `fix: ...`). Integration tests are excluded from the default run by `-m "not integration"`. Coverage is measured on `distillery.core` and must stay at or above 85%.

The repository uses SHA-256 git object names, so tools that assume SHA-1 (for example `actions/checkout`) do not work with it.

## Architecture

The repository is a uv workspace. Every package in `packages/` is published separately (ADR-0003), and all share the `distillery` namespace.

- `distillery-core` (`distillery.core`) holds the domain and the orchestration logic. `distillery.core.api` is the only surface plugins may import: the plugin protocols (`Backend`, `ArtifactStore`, `SecretProvider`, `Notifier`, `Tracker`, `SandboxPool`, `TeacherClient`, `DomainPack` with its `EvalSuite`s), the stage program protocol (`distillery.core.api.program`), `load_plugin` with the `PluginSection` that names a plugin in a config or in stage params, `build_plugin` with `EnvironmentSecrets` for a stage process to build such a plugin with secrets from the node environment (ADR-0051), the ids, events and stage models.
- Plugins (`distillery-backend-*`, `distillery-store-*`, `distillery-secrets-*`, `distillery-notifier-*`, `distillery-tracker-*`, `distillery-teacher-*`, `distillery-domain-*`) each export a `PLUGIN = Plugin(config_model, factory)` and register it under an entry-point group from `PluginGroup` in `distillery.core.api.plugin`. The core finds them through `distillery.core.plugins`; it never imports them by name.
- `distillery-http` (`distillery.http`) is a library for plugins, not a plugin: `connect` builds the client of a plugin's HTTP service (through the mesh proxy on mesh nodes), and `Service` turns error replies and requests without a reply into the plugin's own error. The Runpod, MLflow, ntfy and OpenAI-compatible teacher plugins use it.
- `distillery-cli` and `distillery-watcher` sit on top of the core and wire plugins together only through entry points.
- `distillery-engine-axolotl` (`distillery.engines.axolotl`) provides the `train_sft` stage, which trains on a pinned Hub dataset or on the chats of a `dataset` stage (ADR-0038, ADR-0072). Its planning side, config translation and control logic import neither Axolotl nor transformers; only `trainer` does, and it runs only in the engine image.
- `distillery-engine-vllm` (`distillery.engines.vllm`) provides the `eval` stage (ADR-0044, ADR-0060), which merges an adapter, generates with vLLM and scores a domain's eval suite in a sandbox. Its planning side and `runtime` import neither vLLM nor torch; only `generator` does, and it runs only in the engine image.
- `distillery-sandbox` (`distillery.sandbox`) provides the `local` sandbox pool (ADR-0029, ADR-0045). It must run as root; its escape tests run as root in a throwaway container when the tests do not.
- `distillery-domain-coding` (`distillery.domains.coding`) provides the `coding` domain pack, the `collect`, `generate`, `agree`, `filter` and `publish` stages that build its eval set from ICPC-style packages, COCI, USACO, Codeforces, AtCoder, CodeChef and LeetCode (ADR-0049, ADR-0052, ADR-0054, ADR-0055, ADR-0056, ADR-0057, ADR-0058, ADR-0059), and the `select`, `solve`, `verify`, `summarise` and `dataset` stages that build a training set from `open-r1/codeforces` (ADR-0070, ADR-0071). Its tests need pandoc 3, g++ and git; `uv run python tools/install_pandoc.py DIR` installs the pinned pandoc.
- Packages without code yet (verl engine, models, Infisical secrets) are placeholders for later milestones.

import-linter enforces these layers in `make check`: the core imports no plugin, CLI or watcher, and no heavy library (torch, mlflow, sky, boto3, ray, transformers, vllm); plugins and `distillery.http` import only `distillery.core.api`; plugins never import each other; only plugins import `distillery.http`; the CLI and watcher never import plugins. Fix a violation by moving the code to the right layer, never by loosening a contract.

### Run lifecycle

The artifact store is the single source of truth. Each run has a plan, a `state.json`, an event log and per-attempt heartbeat leases, kept in the store under `distillery.core.run` (`RunRepository`, `RunState`, `ActiveRuns`, `RunClaim`, the stage-key cache, checkpoints, ledger). The run claim lets one run spend at a time (ADR-0047). Every state change is one conditional write (`if_match` / `if_none_match` on the store's etag) through `RunRepository.update`, so two writers racing cannot both win. Reads of the state are conditional GETs (`if_none_match` with the last known etag), so an unchanged state is never downloaded again.

- `distillery run` (`service.py`) plans the run (`planner.py`: live offers within a price cap per stage), creates its state and marks it active.
- The watcher (`watch.py`, run in a loop by `distillery-watcher`) polls active runs. Each pass it declares attempts with stale leases lost and sends them back to pending, releases nodes of ended attempts and books their cost in the run's ledger, starts ready stages on the cheapest offer, settles finished runs, relays unsent events to notifiers, and, every `WatcherSettings.orphan_sweep_interval`, terminates orphan nodes.
- On each node, `distillery-supervisor` (`supervisor.py`) restores the latest checkpoint, runs the stage program, writes the heartbeat lease, uploads checkpoints and outputs, and records the attempt's outcome in the state. It books reported teacher costs and uploads the node's log at every heartbeat; on `SIGTERM`, which the backend sends `NODE_STOP_GRACE` before the node's deadline, it has the stage checkpoint and sends it back to `pending` to continue on a new node (ADR-0066). The node images are targets of `images/Dockerfile`: `node` for stages without a GPU stack, `engine-axolotl` for `train_sft`, `engine-vllm` for `eval` and `coding-builder` for the eval and training set builders, all built by the `images` job of the `ci` workflow once its checks pass.
- Each stage kind is a `StageProgram` registered under the `distillery.stages` entry-point group by the package that provides it, and loaded by `distillery.core.plugins.load_programs` (ADR-0037). The core provides `noop` (`distillery.core.stages.noop`), which `distillery selftest` drives through the whole flow without training. `distillery-engine-axolotl` provides `train_sft`, `distillery-engine-vllm` `eval`, and `distillery-domain-coding` the eval set builder's `collect`, `generate`, `agree`, `filter` and `publish` and the training set builder's `select`, `solve`, `verify`, `summarise` and `dataset`. A stage that runs as a process of its own builds its program with `ModuleProgram`, which declares the stages it may need as `StageInputs` that the planner checks, then checks its params against the kinds of those stages (ADR-0061, ADR-0072), and starts through `stage_main`. A stage that does a list of independent pieces of work records them in a `WorkLog` (`distillery.core.api.work`), the one implementation of resumable work: it checkpoints every `checkpoint_interval` and when asked to stop, adding a segment per checkpoint, and the supervisor uploads each checkpoint file once, as a blob named by its SHA-256 (`run/checkpoints.py`). A stage skips downloading the input files its `StageInputs.unread` matches and passes input files on unchanged with `StageChannel.carry`, which commits a reference rather than a copy; a stage that calls teachers wraps its client in `CachedTeacher`, which keeps every completion in the store for later runs (ADR-0066). An engine stage checks its engine's release with `require_release`. Each kind runs the node image the config's `node.images` (or `node.image`) gives it, recorded per stage in the plan.

Plugin interfaces are synchronous. The supervisor is asyncio and calls plugins through `asyncio.to_thread`. `RunWatcher.check_once` is synchronous; `distillery-watcher` runs it in an asyncio loop through `asyncio.to_thread`. Time goes through `distillery.core.api.clock.Clock` so tests can drive it with `ManualClock`.

### Testing

- Fakes, fixtures and harnesses live in `distillery.core.testing` (in-memory store, fake backend shaped like Runpod with an in-process launcher, recording notifier and tracker, in-memory secrets, a subprocess sandbox pool without isolation, an echoing teacher, a word-printing eval suite and domain pack, manual clock, sample offers, graphs and sandbox requests). In-process nodes start through `run_node` like real ones and find the test's store and tracker through the `memory` and `recording` plugins (`testing.node_environment`). Plugin-specific stand-ins live in that plugin's own `testing.py` (for example `FakeRunpod`); stand-ins for HTTP services subclass `distillery.http.testing.FakeService`. `InProcessSite` wires a whole deployment (store, fake backend with in-process nodes, watcher) in one process. The local `distillery selftest` runs on these same fakes through the `memory` and `recording` entry points, by design. Each plugin's entry point is tested with `testing.check_entry_point`, and an engine's image pin with `testing.check_engine_image`. Import them; never re-declare a fake in a test file.
- Every implementation of a plugin protocol must pass its shared contract suite in `distillery.core.testing.contracts` (`ArtifactStoreContract`, `BackendContract`, `SecretProviderContract`, `NotifierContract`, `TrackerContract`, `SandboxPoolContract`, `TeacherClientContract`, `EvalSuiteContract`, `DomainPackContract`), by subclassing it and providing its fixtures. Write-only protocols take a read-back fixture (`delivered`, a `TrackerView`). The fakes, the plugins' stand-ins and the live services all run the same suite. Add a protocol, add its contract suite.
- Sample offers, graphs, events and tracking labels come from `distillery.core.testing` (`gpu_offer`, `noop_graph`, `stage_event`, `stage_run_info`, ...).
- Live-service tests are marked `integration`. They get their server from `distillery.core.testing.services` (`live_service`, `throwaway_container`), which starts a container and removes it afterwards.

## Rules for changes

These rules exist because duplication crept in one PR at a time, each copying the pattern of the one before.

- **Search before you write.** Before adding a function, constant, model, loop, fixture, fake, settings field or error format, grep the whole repository (`packages/*/src` and `packages/*/tests`) for the same concept by name and by shape. Reuse or extend what exists.
- **The second occurrence means refactor.** When a change would write the same logic, boilerplate or guard a second time, extract it into one shared place first, in the same PR. If a feature needs the same edit at several call sites, change the underlying mechanism instead.
- **An existing copy-paste is a defect, not a template.** If the code you extend is already duplicated, consolidate it as part of the change.
- **No speculative surface.** Do not add optional parameters, protocol members, enum values or config fields that nothing uses yet. If an ADR calls for them in a later milestone, leave them out until a real consumer lands with them.
- **Copied code fails `make check`.** pylint's `duplicate-code` check (`make duplicates`) runs over every package's sources and tests and fails on four or more repeated lines. Fix a hit by extracting the shared code, never by raising the threshold or disabling the check.
- **No code comments.** Python code has no `#` comments other than tool directives (`noqa`, `type: ignore`, `pyright:`, `pragma:`, `fmt:`, `ruff:`), because comments go stale and mislead the next reader (ADR-0036). Put what a reader needs to know in a name or a docstring. Docstrings must match the code: fix any your change makes wrong. `make comments` checks this as part of `make check`.
- **Self-review the diff for duplication before every commit.** For each new symbol, grep for siblings. In the PR body, state what was reused and what was consolidated.
- **Code is the source of truth.** Comments, docs and ADRs can be out of date. Check the real implementation before relying on them, and fix stale ones you touch.

## Conventions

- Python 3.12 (ADR-0025). Ruff with line length 100, absolute imports only, pyright strict. Pydantic models for config, settings and params subclass `FrozenModel` (frozen, `extra="forbid"`); API types subclass the strict `ApiModel`.
- Secrets in config are references such as `secret://NAME`, resolved by the core (ADR-0019). Never log or print a resolved secret.
- `docs/DECISIONS.md` is a local, gitignored scratch file for decisions not yet recorded in an ADR. Never commit it.
- Write Markdown prose in full sentences without hard-wrapping paragraphs.
- Work on a branch off `main` and merge through a pull request.
