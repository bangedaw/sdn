"""Opt-in real P5 application test; no routing verdict or experiment dataset."""

import json
import os
import platform
import subprocess
from ipaddress import IPv4Interface
from pathlib import Path
from uuid import uuid4

import pytest

from twinci.baselines.ansible import AnsibleConfigApplier, prepare_target
from twinci.config import Settings
from twinci.lab.containerlab import ContainerlabManager
from twinci.models.ir import Topology
from twinci.synth.renderer import JinjaLabRenderer

pytestmark = [
    pytest.mark.twin,
    pytest.mark.skipif(
        platform.system() != "Linux" or os.environ.get("TWINCI_RUN_ANSIBLE_BASELINE") != "1",
        reason="requires Linux and TWINCI_RUN_ANSIBLE_BASELINE=1; deploys persistent target",
    ),
]


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True, timeout=30
    ).stdout


def test_reload_removes_old_commands_without_replacing_containers(tmp_path):
    root = Path(__file__).resolve().parents[2]
    settings = Settings(_env_file=None, frr_image=os.environ.get("FRR_IMAGE"))
    settings.require_lab()
    topo = Topology.model_validate_json((root / "fixtures/golden_ir.json").read_text())
    renderer = JinjaLabRenderer(settings.frr_image)
    manager = ContainerlabManager(timeout_s=180, runs_dir=tmp_path)
    applier = AnsibleConfigApplier(root / "experiments/baselines/ansible/apply.yml")
    target = prepare_target(
        topo, renderer, manager, applier, tmp_path / "persistent", f"twin-baseline-{uuid4().hex}"
    )
    try:
        before = {
            node: json.loads(docker("inspect", container))[0]["Id"]
            for node, container in target.handle.containers.items()
        }
        candidate = topo.model_copy(deep=True)
        r3 = candidate.node("r3")
        old_loopback = str(r3.loopback)
        r3.loopback = IPv4Interface("10.255.0.33/32")
        next(interface for interface in r3.interfaces if interface.name == "lo").ipv4 = r3.loopback
        candidate.node("r1").default_originate = False
        bundle = renderer.render(candidate, tmp_path / "candidate", target.handle.lab_name)
        applier.apply(bundle, target, tmp_path / "apply")
        for node, container in target.handle.containers.items():
            info = json.loads(docker("inspect", container))[0]
            assert info["Id"] == before[node] and info["State"]["Running"]
        r3_config = docker(
            "exec", target.handle.containers["r3"], "vtysh", "-c", "show running-config"
        )
        assert "network 10.255.0.33/32" in r3_config
        assert f"network {old_loopback}" not in r3_config
        assert "ip address 10.255.0.33/32" in r3_config
        assert f"ip address {old_loopback}" not in r3_config
        r1_config = docker(
            "exec", target.handle.containers["r1"], "vtysh", "-c", "show running-config"
        )
        assert "default-originate" not in r1_config
        # Explicit reset is outside measurement and still uses the same containers.
        applier.apply(target.initial_bundle, target, tmp_path / "reset")
        restored = docker(
            "exec", target.handle.containers["r3"], "vtysh", "-c", "show running-config"
        )
        assert f"network {old_loopback}" in restored
    finally:
        manager.destroy(target.handle)
