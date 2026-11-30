"""Opt-in P3 lifecycle proof on Linux; no BGP/convergence claim (P1/M2/M3)."""

import os
import platform
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from twinci.config import Settings
from twinci.lab.containerlab import ContainerlabManager
from twinci.models.lab import LabBundle

pytestmark = [
    pytest.mark.twin,
    pytest.mark.skipif(
        platform.system() != "Linux" or os.environ.get("TWINCI_RUN_LIFECYCLE") != "1",
        reason="requires Linux and explicit TWINCI_RUN_LIFECYCLE=1; deploys a real lab",
    ),
]


def test_real_deploy_destroy_and_repeated_cleanup(tmp_path):
    image = os.environ.get("FRR_IMAGE", "")
    # Explicit opt-in with missing configuration must fail rather than silently skip.
    Settings(_env_file=None, frr_image=image).require_lab()
    source = Path(__file__).resolve().parents[2] / "fixtures/golden_lab"
    root = tmp_path / "lifecycle"
    root.mkdir()
    shutil.copytree(source / "configs", root / "configs")
    topology = yaml.safe_load((source / "topology.clab.yml").read_text(encoding="utf-8"))
    name = f"twin-lifecycle-{uuid4().hex}"
    topology["name"] = name
    path = root / "topology.clab.yml"
    path.write_text(yaml.safe_dump(topology, sort_keys=False), encoding="utf-8")
    bundle = LabBundle(
        lab_name=name,
        root_dir=root,
        topology_file=path,
        node_dirs={node: root / "configs" / node for node in topology["topology"]["nodes"]},
    )
    manager = ContainerlabManager(
        timeout_s=180, runs_dir=tmp_path, environment={"FRR_IMAGE": image}
    )
    handle = None
    try:
        handle = manager.deploy(bundle)
        assert set(handle.containers) == {"r1", "r2", "r3", "r4"}
        assert len(set(handle.containers.values())) == 4
    finally:
        # Even a partial deployment without a handle must be cleaned up.
        manager.destroy(handle if handle is not None else bundle)
    manager.destroy(bundle)
    assert path.is_file(), "destroy must preserve source inputs and evidence"
    assert not (root / f"clab-{name}").exists()
