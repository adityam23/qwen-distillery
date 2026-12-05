"""Conformance suite for ``Backend`` (ADR-0027).

Subclass ``BackendContract`` and provide:

- ``backend``: the backend under test;
- ``requirement``: a ``ResourceRequirement`` the backend has at least one offer for.

Every node the suite provisions is terminated when its test ends. Against a real provider the
suite costs a few minutes of the cheapest matching node per provisioning test. Like the
watcher, the suite provisions the cheapest offer the provider can place, moving past offers that
raise ``NoCapacityError``.
"""

from collections.abc import Iterator

import pytest

from distillery.core.api.backend import (
    Backend,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    NodeTags,
    ResourceRequirement,
)
from distillery.core.api.ids import AttemptId, RunId, StageName

_LIVE = {NodeStatus.PENDING, NodeStatus.RUNNING}


class BackendContract:
    """Behaviour every Backend must show."""

    @pytest.fixture
    def launch(self) -> NodeLaunch:
        """What the suite starts on a node. Override to use an image the provider can pull."""
        return NodeLaunch(
            image="busybox:latest",
            command=("sleep", "600"),
            tags=NodeTags(
                run_id=RunId("contract-run"),
                stage=StageName("contract-stage"),
                attempt_id=AttemptId("1"),
            ),
        )

    @pytest.fixture
    def node(
        self, backend: Backend, requirement: ResourceRequirement, launch: NodeLaunch
    ) -> Iterator[NodeHandle]:
        handle = _provision_cheapest(backend, requirement, launch)
        try:
            yield handle
        finally:
            backend.terminate(handle)

    def test_offers_satisfy_requirement_cheapest_first(
        self, backend: Backend, requirement: ResourceRequirement
    ) -> None:
        offers = backend.offers(requirement)
        assert offers, "the requirement fixture must have at least one offer"
        assert all(o.backend == backend.name for o in offers)
        assert all(o.gpu_count == requirement.gpu_count for o in offers)
        assert all(o.gpu_memory_gb >= requirement.min_gpu_memory_gb for o in offers)
        prices = [o.price_per_hour for o in offers]
        assert prices == sorted(prices)

    def test_offers_respect_excluded_gpu_types(
        self, backend: Backend, requirement: ResourceRequirement
    ) -> None:
        gpu_types = {o.gpu_type for o in backend.offers(requirement) if o.gpu_type is not None}
        excluding = requirement.model_copy(update={"excluded_gpu_types": frozenset(gpu_types)})
        assert all(o.gpu_type is None for o in backend.offers(excluding))

    def test_provisioned_node_is_tagged_and_live(
        self, backend: Backend, node: NodeHandle, launch: NodeLaunch
    ) -> None:
        assert node.backend == backend.name
        assert node.tags == launch.tags
        assert backend.status(node) in _LIVE

    def test_nodes_lists_live_node_by_run(
        self, backend: Backend, node: NodeHandle, launch: NodeLaunch
    ) -> None:
        assert node in backend.nodes()
        assert node in backend.nodes(launch.tags.run_id)
        assert node not in backend.nodes(RunId("some-other-run"))

    def test_terminate_is_final_and_idempotent(self, backend: Backend, node: NodeHandle) -> None:
        backend.terminate(node)
        backend.terminate(node)
        assert backend.status(node) is NodeStatus.TERMINATED
        assert node not in backend.nodes()


def _provision_cheapest(
    backend: Backend, requirement: ResourceRequirement, launch: NodeLaunch
) -> NodeHandle:
    for offer in backend.offers(requirement):
        try:
            return backend.provision(offer, launch)
        except NoCapacityError:
            continue
    pytest.fail("the provider could place none of the offers for the requirement fixture")
