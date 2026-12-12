"""The SandboxPool interface for running untrusted programs (ADR-0005, ADR-0015, ADR-0041).

Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.sandbox``.
"""

from collections.abc import Iterator, Sequence
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Annotated, Protocol, Self

from pydantic import Field, model_validator

from distillery.core.api._model import ApiModel, FrozenModel
from distillery.core.api.plugin import PluginGroup, PluginSection, node_plugin
from distillery.core.api.stage import NonSemantic


class Isolation(StrEnum):
    """How far a pool keeps a program from the host it runs on."""

    NONE = "none"
    """No isolation: the program runs as the caller. Only for tests of trusted code."""
    REDUCED = "reduced"
    """Landlock, seccomp, a separate user and rlimits, without namespaces (ADR-0029)."""


class SandboxCapabilities(ApiModel):
    """What a pool offers: its isolation and how many executions it runs at once."""

    isolation: Isolation
    concurrency: int = Field(ge=1)


class ExecLimits(ApiModel):
    """The resources one execution may use. Exceeding a limit ends the execution."""

    cpu_seconds: float = Field(gt=0)
    wall_seconds: float = Field(gt=0)
    memory_bytes: int = Field(gt=0)
    """The most memory the program may map, its stack included: the stack may grow that far."""
    processes: int = Field(ge=1)
    output_bytes: int = Field(gt=0)
    """The most of standard output, and of standard error, kept; the rest is dropped."""
    file_bytes: int = Field(gt=0)
    """The largest file the program may write, or one byte past ``output_bytes`` if that is
    larger: its standard output and standard error may be files too, held to ``output_bytes``."""


class ExecRequest(ApiModel):
    """One execution: a command run in a fresh scratch directory holding ``files``."""

    id: str = Field(min_length=1)
    command: tuple[str, ...] = Field(min_length=1)
    files: dict[str, bytes | Path] = Field(default_factory=dict[str, bytes | Path])
    """The scratch directory's files by relative name: their content, or a file to copy."""
    stdin: str | None = None
    """The name of the file in ``files`` given as standard input, or ``None`` for none."""
    limits: ExecLimits

    @model_validator(mode="after")
    def _files_stay_in_scratch(self) -> Self:
        for name in self.files:
            path = PurePosixPath(name)
            if not name or path.is_absolute() or ".." in path.parts:
                raise ValueError(f"file name {name!r} is not a path inside the scratch directory")
        if self.stdin is not None and self.stdin not in self.files:
            raise ValueError(f"stdin {self.stdin!r} is not one of the request's files")
        return self


class ExecResult(ApiModel):
    """How an execution ended. ``id`` names the request it answers."""

    id: str
    exit_code: int | None
    """The exit status, or ``None`` if a signal ended the program."""
    signal: int | None
    """The signal that ended the program, or ``None`` if it exited."""
    timed_out: bool
    """The wall-clock limit ended the program."""
    output_truncated: bool
    """Standard output or standard error went past ``ExecLimits.output_bytes``."""
    stdout: bytes
    stderr: bytes
    wall_seconds: float = Field(ge=0)


class SandboxPool(Protocol):
    """Runs programs, many at once, as isolated from the host as its capabilities say. Under
    any isolation but ``NONE``, no program reaches a network (ADR-0015)."""

    @property
    def capabilities(self) -> SandboxCapabilities: ...

    def run(self, requests: Sequence[ExecRequest]) -> Iterator[ExecResult]:
        """Run ``requests`` concurrently and yield each result as its execution finishes, in
        completion order (ADR-0041). Closing the iterator early cancels the executions not yet
        started."""
        ...


class SandboxParams(FrozenModel):
    """Settings of a stage that runs programs in a sandbox on its node."""

    sandbox: Annotated[PluginSection, NonSemantic]
    """The sandbox plugin the stage's programs run in, such as ``local``."""

    def sandbox_pool(self) -> SandboxPool:
        """The sandbox pool ``sandbox`` names, built on the node (ADR-0051)."""
        return node_plugin(SandboxPool, PluginGroup.SANDBOXES, self.sandbox)
