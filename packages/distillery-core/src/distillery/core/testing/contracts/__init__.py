"""Conformance suites that every implementation of a core interface must pass (ADR-0005).

Each suite is a pytest class whose name does not start with ``Test``, so pytest does not collect
it directly. An implementation's tests subclass it and provide the fixtures it documents.
"""

from distillery.core.testing.contracts.backend import BackendContract
from distillery.core.testing.contracts.domain import DomainPackContract
from distillery.core.testing.contracts.eval import EvalSuiteContract, Solver
from distillery.core.testing.contracts.notifier import NotifierContract
from distillery.core.testing.contracts.sandbox import SandboxPoolContract
from distillery.core.testing.contracts.secrets import Holding, SecretProviderContract
from distillery.core.testing.contracts.store import ArtifactStoreContract
from distillery.core.testing.contracts.teacher import TeacherClientContract
from distillery.core.testing.contracts.tracker import TrackerContract, TrackerView

__all__ = [
    "ArtifactStoreContract",
    "BackendContract",
    "DomainPackContract",
    "EvalSuiteContract",
    "Holding",
    "NotifierContract",
    "SandboxPoolContract",
    "SecretProviderContract",
    "Solver",
    "TeacherClientContract",
    "TrackerContract",
    "TrackerView",
]
