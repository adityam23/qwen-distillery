from pathlib import Path

import pytest

from distillery.core.api import RunId
from distillery.core.config import load_graph
from distillery.core.planner import make_plan
from distillery.core.plugins import load_programs
from distillery.core.testing import FakeBackend, cpu_offer, gpu_offer, node_images

EXAMPLES = Path(__file__).parents[3] / "examples"


@pytest.mark.parametrize("example", sorted(EXAMPLES.glob("*.yaml")), ids=lambda path: path.stem)
def test_each_example_run_file_plans(example: Path) -> None:
    backend = FakeBackend()
    backend.add_offer(cpu_offer())
    backend.add_offer(gpu_offer(gpu_memory_gb=80))
    graph = load_graph(example)
    plan = make_plan(
        graph,
        run_id=RunId("r1"),
        images=node_images(),
        backend=backend,
        programs=load_programs(),
    )
    assert list(plan.placements) == [stage.name for stage in graph.stages]
