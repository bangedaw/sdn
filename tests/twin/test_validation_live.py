"""M2/M3 against a lab that is already running. Deploys and destroys nothing.

TWINCI_LAB_NAME=twin-golden uv run --no-sync pytest tests/twin/test_validation_live.py -v
"""

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import Topology
from twinci.models.lab import LabHandle
from twinci.models.report import Status
from twinci.validation.checks import default_checks
from twinci.validation.probe import FrrProbe
from twinci.validation.runner import ValidationRunner

LAB = os.environ.get("TWINCI_LAB_NAME")
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

pytestmark = [
    pytest.mark.twin,
    pytest.mark.skipif(not LAB, reason="set TWINCI_LAB_NAME to a running lab"),
]


@pytest.fixture(scope="module")
def topo():
    path = Path(os.environ.get("TWINCI_LAB_IR", FIXTURES / "golden_ir.json"))
    return Topology.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def expectations():
    path = FIXTURES / "golden_expectations.json"
    return ValidationExpectations.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def probe(topo):
    listed = subprocess.run(
        ["docker", "ps", "--filter", f"label=containerlab={LAB}"]
        + ["--format", '{{.Label "twinci.node"}} {{.Names}}'],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    containers = dict(line.split() for line in listed.splitlines())
    assert set(containers) == {node.name for node in topo.nodes}, f"lab {LAB} is not running"
    return FrrProbe(
        LabHandle(
            lab_name=LAB,
            topology_file=Path("topology.clab.yml"),
            containers=containers,
            deployed_at=datetime.now(UTC),
        )
    )


@pytest.fixture(scope="module")
def convergence(topo, probe):
    result = ValidationRunner().wait_converged(topo, probe, 90)
    print(result)
    return result


def test_converges(convergence):
    assert convergence.converged and not convergence.timed_out


@pytest.mark.parametrize("check", default_checks(), ids=lambda check: check.check_id)
def test_check(check, topo, probe, expectations, convergence):
    failed = [r for r in check.run(topo, probe, expectations) if r.status != Status.PASS]
    assert not failed, "\n".join(f"{r.node} -> {r.target}: {r.detail}" for r in failed)
