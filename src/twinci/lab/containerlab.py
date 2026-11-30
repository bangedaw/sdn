"""P3: bounded Docker-backed Containerlab lifecycle, with no service startup on import."""

import json
import math
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from twinci.errors import LabError
from twinci.models.lab import LabBundle, LabHandle

_LAB_NAME = re.compile(r"twin-[a-z0-9-]+\Z")
_NODE_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_CONTAINER_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\Z")


@dataclass(frozen=True)
class _Container:
    lab: str
    topology_file: Path
    name: str
    container_id: str
    state: str


class ContainerlabManager:
    """Implements LabManager; commands execute only when a method is called.

    runner is a subprocess.run-compatible test seam. runs_dir limits stale
    cleanup, not explicit deploy/destroy of the manually maintained P1 lab.
    Single-worker/exclusive host use is the caller's responsibility (C7).
    """

    def __init__(
        self,
        binary: str = "containerlab",
        *,
        docker_binary: str = "docker",
        timeout_s: float = 120,
        runs_dir: Path = Path("runs"),
        environment: Mapping[str, str] | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be positive and finite")
        if not binary or not docker_binary:
            raise ValueError("binary paths must not be empty")
        self.binary = binary
        self.docker_binary = docker_binary
        self.timeout_s = timeout_s
        self.runs_dir = runs_dir.resolve()
        self._environment = dict(environment or {})
        self._runner = runner if runner is not None else subprocess.run

    def deploy(self, bundle: LabBundle) -> LabHandle:
        path = bundle.topology_file.resolve()
        root = bundle.root_dir.resolve()
        if not path.is_relative_to(root):
            raise LabError("topology_file must be inside bundle.root_dir")
        expected_nodes = self._topology_nodes(bundle.lab_name, path)
        if bundle.node_dirs and set(bundle.node_dirs) != expected_nodes:
            raise LabError("bundle.node_dirs does not match topology nodes")
        for node_dir in bundle.node_dirs.values():
            if not node_dir.resolve().is_relative_to(root) or not node_dir.is_dir():
                raise LabError("node directories must exist inside bundle.root_dir")
        if self._inspect(bundle.lab_name):
            raise LabError(f"lab {bundle.lab_name} already exists; deploy will not reconfigure it")
        # Do not auto-destroy on failure: P4 owns KEEP_LAB_ON_FAIL and finally.
        self._clab("deploy", "--topo", str(path), cwd=path.parent)
        rows = self._inspect(bundle.lab_name)
        self._check_target(rows, bundle.lab_name, path)
        containers = self._node_mapping(rows, bundle.lab_name, path, expected_nodes)
        return LabHandle(
            lab_name=bundle.lab_name,
            topology_file=path,
            containers=containers,
            deployed_at=datetime.now(UTC),
        )

    def destroy(self, target: LabHandle | LabBundle) -> None:
        """Destroy one lab, including a partial deployment without a handle.

        Keep the topology file until cleanup succeeds. Missing/changed topology
        is an error, not a reason to fall back to broad deletion by prefix.
        """
        self._destroy(target.lab_name, target.topology_file.resolve())

    def cleanup_stale(self, prefix: str = "twin-") -> list[str]:
        """Explicit maintenance while the worker is stopped, never run on deploy.

        No age/liveness is inferred: matching labs under runs_dir are eligible,
        including retained debugging labs. Paths outside runs_dir are skipped.
        """
        if re.fullmatch(r"twin-[a-z0-9-]*", prefix) is None:
            raise LabError("cleanup prefix must be twin- or a narrower literal twin- prefix")
        grouped: dict[str, list[_Container]] = {}
        for row in self._inspect():
            if row.lab.startswith(prefix):
                grouped.setdefault(row.lab, []).append(row)
        cleaned: list[str] = []
        errors: list[str] = []
        for name, rows in sorted(grouped.items()):
            paths = {row.topology_file for row in rows}
            if len(paths) != 1:
                errors.append(f"{name}: inconsistent topology paths")
                continue
            path = next(iter(paths))
            if not path.is_relative_to(self.runs_dir):
                continue
            try:
                self._destroy(name, path)
            except LabError as exc:
                errors.append(f"{name}: {exc}")
            else:
                cleaned.append(name)
        if errors:
            raise LabError(f"stale cleanup incomplete; cleaned={cleaned}; errors={errors}")
        return cleaned

    def _destroy(self, name: str, path: Path) -> None:
        self._topology_nodes(name, path)
        self._check_target(self._inspect(name), name, path)
        # Still attempt destroy with no visible containers: deploy may have
        # created links/network/artifacts before it failed to create a container.
        self._clab("destroy", "--topo", str(path), "--cleanup", cwd=path.parent)
        if self._inspect(name):
            raise LabError(f"containers remain after destroy of {name}")
        if (path.parent / f"clab-{name}").exists():
            raise LabError(f"Containerlab artifact directory remains after destroy of {name}")

    def _clab(self, *args: str, cwd: Path | None = None) -> str:
        return self._run([self.binary, "--runtime", "docker", *args], cwd=cwd)

    def _run(self, argv: list[str], *, cwd: Path | None = None) -> str:
        environment = {**os.environ, **self._environment}
        # Inherited CLAB_DESTROY_ALL / NODE_FILTER / TOPO / LABDIR_BASE must not
        # change the scope or location of an otherwise explicit command.
        environment = {k: v for k, v in environment.items() if not k.upper().startswith("CLAB_")}
        try:
            result = self._runner(
                argv,
                cwd=cwd,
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
        except subprocess.TimeoutExpired as exc:
            raise LabError(f"{Path(argv[0]).name} timed out after {self.timeout_s}s") from exc
        except OSError as exc:
            raise LabError(f"cannot execute {Path(argv[0]).name}: {exc}") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "no diagnostic output").strip()[-1500:]
            raise LabError(f"{Path(argv[0]).name} exited {result.returncode}: {detail}")
        return result.stdout

    @staticmethod
    def _topology_nodes(name: str, path: Path) -> set[str]:
        if _LAB_NAME.fullmatch(name) is None:
            raise LabError(
                "lab name must start with twin- and contain lowercase letters/digits/hyphens"
            )
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise LabError(f"cannot read topology {path}: {exc}") from exc
        if not isinstance(data, dict) or data.get("name") != name:
            raise LabError("topology name does not match the requested lab")
        topology = data.get("topology")
        nodes = topology.get("nodes") if isinstance(topology, dict) else None
        if (
            not isinstance(nodes, dict)
            or not nodes
            or any(
                not isinstance(node, str) or _NODE_NAME.fullmatch(node) is None for node in nodes
            )
        ):
            raise LabError("topology must define nonempty nodes with C1 names")
        return set(nodes)

    @staticmethod
    def _json(text: str, source: str) -> Any:
        try:
            return json.loads(text)
        except (ValueError, TypeError) as exc:
            raise LabError(f"{source} returned invalid JSON") from exc

    def _inspect(self, name: str | None = None) -> list[_Container]:
        scope = ["--name", name] if name is not None else ["--all"]
        data = self._json(self._clab("inspect", *scope, "--format", "json"), "Containerlab inspect")
        if not isinstance(data, dict):
            raise LabError("Containerlab inspect must return a JSON object grouped by lab")
        result: list[_Container] = []
        seen: set[str] = set()
        for lab, rows in data.items():
            if not isinstance(lab, str) or not lab or not isinstance(rows, list):
                raise LabError("invalid inspect lab group")
            if name is not None and lab != name:
                raise LabError("inspect returned a different lab")
            for row in rows:
                if not isinstance(row, dict) or row.get("lab_name") != lab:
                    raise LabError("inspect row has inconsistent lab_name")
                container = row.get("name")
                raw_path = row.get("absLabPath")
                cid = row.get("container_id")
                state = row.get("state")
                if (
                    not isinstance(container, str)
                    or _CONTAINER_NAME.fullmatch(container) is None
                    or container in seen
                    or not isinstance(raw_path, str)
                    or not Path(raw_path).is_absolute()
                    or not isinstance(cid, str)
                    or not cid
                    or not isinstance(state, str)
                    or not state
                ):
                    raise LabError("inspect row has missing/invalid name, identity, path or state")
                seen.add(container)
                result.append(_Container(lab, Path(raw_path).resolve(), container, cid, state))
        return result

    @staticmethod
    def _check_target(rows: list[_Container], name: str, path: Path) -> None:
        if any(row.lab != name or row.topology_file != path for row in rows):
            raise LabError("existing lab identity/path differs from the cleanup/deploy target")

    def _node_mapping(
        self,
        rows: list[_Container],
        name: str,
        path: Path,
        expected: set[str],
    ) -> dict[str, str]:
        if not rows or len(rows) != len(expected) or any(row.state != "running" for row in rows):
            raise LabError("deploy inspect does not contain all expected running containers")
        # Summary has real container names but no reliable node key. Resolve
        # official Docker labels instead of reverse-engineering those names.
        data = self._json(
            self._run(
                [
                    self.docker_binary,
                    "inspect",
                    "--type",
                    "container",
                    *(row.name for row in rows),
                ]
            ),
            "Docker inspect",
        )
        if not isinstance(data, list) or len(data) != len(rows):
            raise LabError("Docker inspect returned an unexpected container count")
        summary = {row.name: row for row in rows}
        containers: dict[str, str] = {}
        seen: set[str] = set()
        for item in data:
            if not isinstance(item, dict):
                raise LabError("invalid Docker inspect container")
            actual = item.get("Name")
            actual = actual.removeprefix("/") if isinstance(actual, str) else None
            row = summary.get(actual)
            config, state, cid = item.get("Config"), item.get("State"), item.get("Id")
            labels = config.get("Labels") if isinstance(config, dict) else None
            if (
                row is None
                or actual in seen
                or not isinstance(labels, dict)
                or not isinstance(state, dict)
                or state.get("Running") is not True
                or not isinstance(cid, str)
                or not cid.startswith(row.container_id)
                or labels.get("containerlab") != name
                or labels.get("clab-topo-file") != str(path)
            ):
                raise LabError("Docker identity/labels/state do not match deploy inspect")
            node = labels.get("clab-node-name")
            if not isinstance(node, str) or node not in expected or node in containers:
                raise LabError("missing, duplicate or unexpected node label in Docker inspect")
            containers[node] = actual
            seen.add(actual)
        if set(containers) != expected:
            raise LabError("not all topology nodes were resolved")
        return dict(sorted(containers.items()))
