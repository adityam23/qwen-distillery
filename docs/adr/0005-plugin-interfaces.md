# ADR-0005: Plugin interfaces

- **Status:** Accepted; stage programs amended by [ADR-0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md), the `SandboxPool` protocol by [ADR-0041](0041-synchronous-sandbox-interface.md), the first `DomainPack` by [ADR-0044](0044-eval-stage-and-m2-scope.md)
- **Date:** 2026-12-02

## Context

Every external integration (engines, compute backends, storage, tracking, secrets, notifications, teachers, sandboxes) and every domain must sit behind an interface. That lets others contribute plugins without touching the core, lets the core be tested with fakes, and prevents several ad-hoc implementations of the same concern.

## Decision

All interfaces live in `distillery.core.api` as `typing.Protocol` classes with Pydantic models for their data. Plugins are discovered through Python entry points. Each plugin exposes a factory that takes its validated config section and returns an implementation.

### Entry point groups

| Group | Interface | v1 implementations |
|---|---|---|
| `distillery.engines` | `Engine` | `axolotl`, `verl` (verl wired in M3) |
| `distillery.backends` | `Backend` | `skypilot` (Runpod) |
| `distillery.stores` | `ArtifactStore` | `s3` (R2, MinIO), `local` (testing; laptop) |
| `distillery.trackers` | `Tracker` | `mlflow` |
| `distillery.secrets` | `SecretProvider` | `infisical`, `keyring` (local only) |
| `distillery.notifiers` | `Notifier` | `ntfy`, `webhook` |
| `distillery.teachers` | `TeacherClient` | `openai_compatible` |
| `distillery.sandboxes` | `SandboxPool` | `local`, `remote` |
| `distillery.domains` | `DomainPack` | `coding` |
| `distillery.models` | `ModelFamily` | `qwen3_6` |

Domain packs supply their own `PromptSource`, `Verifier`, `Ranker`, `RewardFn` and `EvalSuite` objects through the `DomainPack` interface rather than through separate entry point groups. This keeps a domain self-contained.

### Interface sketches

These signatures are normative in shape. Exact names may be refined during M1, but any change to the responsibilities requires a superseding ADR.

```python
class Engine(Protocol):
    name: str
    methods: frozenset[TrainingMethod]           # lora, qlora, full_sft, grpo, onpolicy_distill, ...
    def image(self) -> ImageRef: ...
    def resource_requirement(self, spec: TrainSpec, model: ModelProfile) -> ResourceRequirement: ...
    def throughput_prior(self, spec: TrainSpec, model: ModelProfile, gpu: GpuType) -> ThroughputPrior: ...
    def build_launch(self, spec: TrainSpec, ctx: StageContext) -> LaunchCommand: ...
    def checkpoint_format(self, spec: TrainSpec) -> CheckpointFormat: ...

class Backend(Protocol):
    name: str
    capabilities: BackendCapabilities            # joins_mesh, max_session; more as stages need them
    def offers(self, req: ResourceRequirement) -> list[Offer]: ...   # live price and stock
    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle: ...
    def status(self, node: NodeHandle) -> NodeStatus: ...
    def terminate(self, node: NodeHandle) -> None: ...
    def nodes(self) -> list[NodeHandle]: ...                     # live tagged nodes, for orphan cleanup

class ArtifactStore(Protocol):
    def put(self, key: str, data: BinaryIO, *, if_match: ETag | None = None,
            if_none_match: bool = False) -> ETag: ...
    def get(self, key: str, *, if_none_match: ETag | None = None
            ) -> tuple[BinaryIO, ETag]: ...                      # NotModifiedError if unchanged
    def list(self, prefix: str) -> Iterator[ObjectInfo]: ...
    def head(self, key: str) -> ObjectInfo: ...
    def delete(self, *keys: str) -> None: ...                      # one request for many keys
    def presign(self, key: str, ttl: timedelta) -> str: ...

class Tracker(Protocol):
    def start_run(self, ctx: TrackingContext) -> TrackedRun: ...   # parent or nested child run

class SecretProvider(Protocol):
    def get(self, ref: SecretRef) -> SecretStr: ...              # read-only: users store secrets with the provider's own tools
    def issue_run_identity(self, run_id: RunId, refs: set[SecretRef], ttl: timedelta) -> RunIdentity: ...
    def revoke_run_identity(self, identity: RunIdentity) -> None: ...

class Notifier(Protocol):
    def notify(self, event: RunEvent) -> None: ...

class TeacherClient(Protocol):
    def generate(self, request: GenerationRequest) -> GenerationResult: ...   # includes usage and cost
    def pricing(self, model: TeacherModelId) -> TokenPricing: ...             # live

class SandboxPool(Protocol):
    capabilities: SandboxCapabilities           # languages, isolation level, concurrency
    async def run(self, requests: Sequence[ExecRequest]) -> AsyncIterator[ExecResult]: ...

class DomainPack(Protocol):
    name: str
    def prompt_sources(self, cfg: DomainConfig) -> list[PromptSource]: ...
    def teacher_messages(self, problem: Problem, cfg: DomainConfig) -> list[ChatMessage]: ...
    def verifier(self, cfg: DomainConfig) -> Verifier: ...
    def ranker(self, cfg: DomainConfig) -> Ranker: ...
    def reward(self, cfg: DomainConfig) -> RewardFn: ...            # used from M3
    def eval_suites(self, cfg: DomainConfig) -> list[EvalSuite]: ...
    def benchmarks(self) -> list[BenchmarkRef]: ...                 # feeds the decontamination registry
    def presets(self) -> list[Preset]: ...
    def default_teachers(self) -> list[TeacherRef]: ...

class PromptSource(Protocol):
    def problems(self) -> Iterator[Problem]: ...                    # always wrapped by the decontaminator
    def license(self) -> LicenseRef: ...

class Verifier(Protocol):
    async def verify(self, problem: Problem, candidates: Sequence[Candidate]) -> list[Verdict]: ...

class Ranker(Protocol):
    def select(self, problem: Problem, passing: Sequence[VerifiedCandidate], k: int) -> list[VerifiedCandidate]: ...

class ModelFamily(Protocol):
    name: str
    def profiles(self) -> list[ModelProfile]: ...    # params, layers, hidden size, chat template,
                                                     # LoRA target modules, tested status per size
```

### Plugin rules

- A plugin declares the core API version it targets. The core refuses to load a plugin with an incompatible major API version.
- Plugins validate their own config section with a Pydantic model that the config resolver includes in the schema (ADR-0006).
- Every interface ships with an in-memory fake in `distillery.core.testing` for unit tests.

## Consequences

- New integrations add a package, not edits across the codebase.
- The `DomainPack` interface is fairly wide. It is the price of keeping a domain self-contained; it should be split only if contributors find it hard to implement.
