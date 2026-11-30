"""P5 target preparation and Ansible application, without routing validation."""

import json
import math
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Self

import yaml
from pydantic import model_validator

from twinci.errors import BaselineError
from twinci.interfaces import LabManager, LabRenderer
from twinci.models.base import SCHEMA_VERSION, Model, SchemaVersion
from twinci.models.ir import Topology
from twinci.models.lab import LabBundle, LabHandle


class BaselineTarget(Model):
    schema_version: SchemaVersion = SCHEMA_VERSION
    handle: LabHandle
    initial_topology: Topology
    initial_bundle: LabBundle

    @model_validator(mode="after")
    def identity(self) -> Self:
        names = {node.name for node in self.initial_topology.nodes}
        if (
            self.handle.lab_name != self.initial_bundle.lab_name
            or self.handle.topology_file.resolve() != self.initial_bundle.topology_file.resolve()
            or set(self.handle.containers) != names
            or set(self.initial_bundle.node_dirs) != names
        ):
            raise ValueError(
                "baseline handle, initial topology and bundle must identify the same lab"
            )
        return self

    def check_candidate(self, candidate: Topology) -> None:
        def physical(topo: Topology):
            return (
                {node.name for node in topo.nodes},
                {(link.a.key, link.b.key) for link in topo.links},
            )

        if physical(candidate) != physical(self.initial_topology):
            raise BaselineError(
                "candidate changes nodes/links; persistent baseline supports configuration-only "
                "changes; prepare an explicitly agreed physical target outside the measured run"
            )


class AnsibleConfigApplier:
    def __init__(
        self,
        playbook: Path,
        *,
        binary: str = "ansible-playbook",
        timeout_s: float = 300,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        if timeout_s <= 0 or not math.isfinite(timeout_s):
            raise ValueError("timeout_s must be positive and finite")
        self.playbook = playbook.resolve()
        self.binary = binary
        self.timeout_s = timeout_s
        self._runner = runner if runner is not None else subprocess.run

    def apply(self, bundle: LabBundle, target: BaselineTarget, work_dir: Path) -> None:
        """Apply to an existing marked target. Never deploy, restart or destroy it."""
        try:
            if not self.playbook.is_file():
                raise BaselineError(f"Ansible playbook does not exist: {self.playbook}")
            if bundle.lab_name != target.handle.lab_name:
                raise BaselineError("candidate bundle belongs to another lab")
            if set(bundle.node_dirs) != set(target.handle.containers):
                raise BaselineError("candidate node directories do not match baseline target")
            data = yaml.safe_load(bundle.topology_file.read_text(encoding="utf-8"))
            expected_links = {
                tuple(
                    sorted(
                        (f"{link.a.node}:{link.a.interface}", f"{link.b.node}:{link.b.interface}")
                    )
                )
                for link in target.initial_topology.links
            }
            actual_links = {tuple(sorted(link["endpoints"])) for link in data["topology"]["links"]}
            if (
                data["name"] != target.handle.lab_name
                or set(data["topology"]["nodes"]) != set(target.handle.containers)
                or actual_links != expected_links
            ):
                raise BaselineError("candidate bundle changes the persistent physical topology")
            root = bundle.root_dir.resolve()
            rows = []
            for node, container in sorted(target.handle.containers.items()):
                path = bundle.node_dirs[node] / "frr.conf"
                if (
                    not path.resolve().is_relative_to(root)
                    or not path.is_file()
                    or path.is_symlink()
                ):
                    raise BaselineError("candidate configs must be regular files inside the bundle")
                rows.append(dict(node=node, container=container, config_path=str(path.resolve())))
            work_dir.mkdir(parents=True, exist_ok=False)
            inventory = work_dir / "inventory.json"
            variables = work_dir / "vars.json"
            inventory.write_text(
                json.dumps(
                    {
                        "all": {
                            "hosts": {
                                "localhost": {
                                    "ansible_connection": "local",
                                    "ansible_python_interpreter": sys.executable,
                                }
                            }
                        }
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            variables.write_text(
                json.dumps(
                    {
                        "baseline_lab_name": target.handle.lab_name,
                        "baseline_topology_file": str(target.handle.topology_file.resolve()),
                        "baseline_nodes": rows,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            environment = {
                key: value
                for key, value in os.environ.items()
                if not key.upper().startswith("ANSIBLE_")
                and key.upper() not in {"NETBOX_TOKEN", "NETBOX_OPERATOR_TOKEN", "WEBHOOK_SECRET"}
            }
            environment.update(
                ANSIBLE_CONFIG=str(self.playbook.parent / "ansible.cfg"), ANSIBLE_NOCOLOR="1"
            )
            argv = [
                self.binary,
                "--inventory",
                str(inventory.resolve()),
                "--extra-vars",
                f"@{variables.resolve()}",
                "--forks",
                "1",
                str(self.playbook),
            ]
            result = self._runner(
                argv,
                cwd=self.playbook.parent,
                env=environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
                check=False,
                shell=False,
            )
            (work_dir / "stdout.log").write_text(result.stdout, encoding="utf-8")
            (work_dir / "stderr.log").write_text(result.stderr, encoding="utf-8")
            if result.returncode != 0:
                raise BaselineError(
                    f"Ansible exited {result.returncode}; inspect logs in {work_dir}"
                )
        except BaselineError:
            raise
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            yaml.YAMLError,
            subprocess.TimeoutExpired,
        ) as exc:
            raise BaselineError(f"Ansible configuration application failed: {exc}") from exc


def prepare_target(
    topo: Topology,
    renderer: LabRenderer,
    lab: LabManager,
    applier: AnsibleConfigApplier,
    out_dir: Path,
    lab_name: str,
) -> BaselineTarget:
    """Bootstrap once outside measurement; ownership transfers only on success.

    frr.conf is in the container's writable layer, not a read-only host bind.
    P2 source files remain intact; daemons/vtysh.conf keep their read-only binds.
    """
    out_dir.mkdir(parents=True, exist_ok=False)
    bundle = renderer.render(topo, out_dir / "lab", lab_name)
    data = yaml.safe_load(bundle.topology_file.read_text(encoding="utf-8"))
    data["topology"]["defaults"].setdefault("labels", {})["twinci.baseline"] = "ansible"
    for node in data["topology"]["nodes"].values():
        node["binds"] = [
            bind for bind in node["binds"] if bind.split(":")[1] != "/etc/frr/frr.conf"
        ]
    bundle.topology_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    handle = None
    try:
        handle = lab.deploy(bundle)
        target = BaselineTarget(handle=handle, initial_topology=topo, initial_bundle=bundle)
        applier.apply(bundle, target, out_dir / "bootstrap")
        with (out_dir / "target.json").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(target.model_dump_json(indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return target
    except BaseException as exc:
        try:
            lab.destroy(handle if handle is not None else bundle)
        except Exception as cleanup:
            exc.add_note(f"baseline bootstrap cleanup failed: {cleanup}")
        raise
