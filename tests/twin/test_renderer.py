"""Opt-in P2 generated-lab startup test; full routing validation remains P1/M2."""

import os
import platform
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest

from twinci.config import Settings
from twinci.lab.containerlab import ContainerlabManager
from twinci.models.ir import Topology
from twinci.synth.renderer import JinjaLabRenderer

pytestmark = [
    pytest.mark.twin,
    pytest.mark.skipif(
        platform.system() != "Linux" or os.environ.get("TWINCI_RUN_RENDERED_LAB") != "1",
        reason="requires Linux and TWINCI_RUN_RENDERED_LAB=1; deploys a generated lab",
    ),
]


def test_rendered_configuration_loads_in_frr_and_cleans_up(tmp_path):
    image = os.environ.get("FRR_IMAGE", "")
    Settings(_env_file=None, frr_image=image).require_lab()
    fixture = Path(__file__).resolve().parents[2] / "fixtures/golden_ir.json"
    topo = Topology.model_validate_json(fixture.read_text(encoding="utf-8"))
    bundle = JinjaLabRenderer(image).render(
        topo,
        tmp_path / "rendered",
        f"twin-rendered-{uuid4().hex}",
    )
    manager = ContainerlabManager(timeout_s=180, runs_dir=tmp_path)
    handle = None
    try:
        handle = manager.deploy(bundle)
        assert set(handle.containers) == {node.name for node in topo.nodes}
        for node in topo.nodes:
            # Container running precedes FRR startup/config loading. This is
            # startup readiness only, not the BGP convergence algorithm M3.
            deadline = time.monotonic() + 30
            diagnostic = "FRR has not loaded its configuration"
            while time.monotonic() < deadline:
                result = subprocess.run(
                    [
                        "docker",
                        "exec",
                        handle.containers[node.name],
                        "vtysh",
                        "-c",
                        "show running-config",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                required = (
                    f"hostname {node.name}\n",
                    f"router bgp {node.asn}\n",
                    f"network {node.loopback}",
                )
                if result.returncode == 0 and all(line in result.stdout for line in required):
                    break
                diagnostic = (result.stderr or result.stdout or diagnostic)[-1000:]
                time.sleep(0.25)
            else:
                pytest.fail(f"FRR startup/config not ready on {node.name}: {diagnostic}")
    finally:
        manager.destroy(handle if handle is not None else bundle)
    assert bundle.topology_file.is_file()
    assert not (bundle.root_dir / f"clab-{bundle.lab_name}").exists()
