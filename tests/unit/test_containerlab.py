"""Synthetic CLI responses only; these tests do not claim a real lab deployment."""

import json
import subprocess
from datetime import UTC, datetime

import pytest

from twinci.errors import LabError
from twinci.lab.containerlab import ContainerlabManager
from twinci.models.lab import LabBundle, LabHandle


class ScriptedCLI:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        assert self.responses, f"Unexpected external command: {argv}"
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, tuple):
            code, stdout, stderr = response
        else:
            code, stdout, stderr = 0, response, ""
        return subprocess.CompletedProcess(argv, code, stdout, stderr)


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / "lab with spaces"
    root.mkdir()
    topology_file = root / "topology.clab.yml"
    topology_file.write_text(
        "name: twin-unit\ntopology:\n  nodes:\n    r1: {}\n    r2: {}\n",
        encoding="utf-8",
    )
    node_dirs = {node: root / node for node in ("r1", "r2")}
    for directory in node_dirs.values():
        directory.mkdir()
    return LabBundle(
        lab_name="twin-unit", root_dir=root, topology_file=topology_file, node_dirs=node_dirs
    )


def summary(bundle, *, state="running"):
    return {
        bundle.lab_name: [
            dict(
                lab_name=bundle.lab_name,
                absLabPath=str(bundle.topology_file.resolve()),
                name=f"observed-container-{i}",
                container_id=(f"{i:02x}" * 32)[:12],
                state=state,
            )
            for i in (1, 2)
        ]
    }


def docker_details(bundle):
    return [
        dict(
            Name=f"/observed-container-{i}",
            Id=f"{i:02x}" * 32,
            State={"Running": True},
            Config={
                "Labels": {
                    "containerlab": bundle.lab_name,
                    "clab-node-name": f"r{i}",
                    "clab-topo-file": str(bundle.topology_file.resolve()),
                }
            },
        )
        for i in (2, 1)  # Different ordering must not affect node mapping.
    ]


def handle(bundle):
    return LabHandle(
        lab_name=bundle.lab_name,
        topology_file=bundle.topology_file,
        containers={},
        deployed_at=datetime.now(UTC),
    )


def test_deploy_maps_real_names_from_labels_and_preserves_paths(bundle, monkeypatch):
    cli = ScriptedCLI(
        "{}", "deployed", json.dumps(summary(bundle)), json.dumps(docker_details(bundle))
    )
    monkeypatch.setenv("CLAB_DESTROY_ALL", "1")
    monkeypatch.setenv("CLAB_NODE_FILTER", "r1")
    monkeypatch.setenv("CLAB_LABDIR_BASE", "/unrelated")
    manager = ContainerlabManager(
        timeout_s=17, runner=cli, environment={"FRR_IMAGE": "test@sha256:abc"}
    )
    start = datetime.now(UTC)
    result = manager.deploy(bundle)
    assert result.containers == {"r1": "observed-container-1", "r2": "observed-container-2"}
    assert start <= result.deployed_at <= datetime.now(UTC)
    assert result.topology_file == bundle.topology_file.resolve()
    assert cli.calls[1][0] == [
        "containerlab",
        "--runtime",
        "docker",
        "deploy",
        "--topo",
        str(bundle.topology_file.resolve()),
    ]
    assert cli.calls[1][1]["cwd"] == bundle.root_dir.resolve()
    assert cli.calls[-1][0][0] == "docker"
    for _, options in cli.calls:
        assert options["shell"] is False
        assert options["stdin"] == subprocess.DEVNULL
        assert options["timeout"] == 17
        assert options["env"]["FRR_IMAGE"] == "test@sha256:abc"
        assert not any(key.upper().startswith("CLAB_") for key in options["env"])
    assert not cli.responses


def test_existing_lab_is_not_reconfigured(bundle):
    cli = ScriptedCLI(json.dumps(summary(bundle)))
    with pytest.raises(LabError, match="already exists"):
        ContainerlabManager(runner=cli).deploy(bundle)
    assert len(cli.calls) == 1


@pytest.mark.parametrize(
    "failure",
    [
        FileNotFoundError("binary missing"),
        PermissionError("denied"),
        subprocess.TimeoutExpired("containerlab", 1),
        (2, "", "deploy failed"),
    ],
)
def test_deploy_errors_are_wrapped_and_leave_cleanup_to_caller(bundle, failure):
    cli = ScriptedCLI("{}", failure)
    with pytest.raises(LabError) as error:
        ContainerlabManager(runner=cli).deploy(bundle)
    if isinstance(failure, Exception):
        assert error.value.__cause__ is failure
    assert len(cli.calls) == 2
    assert all("destroy" not in argv for argv, _ in cli.calls)


@pytest.mark.parametrize("payload", ["not json", "[]", "null", '{"twin-unit": {}}'])
def test_invalid_inspect_does_not_deploy(bundle, payload):
    cli = ScriptedCLI(payload)
    with pytest.raises(LabError):
        ContainerlabManager(runner=cli).deploy(bundle)
    assert len(cli.calls) == 1


@pytest.mark.parametrize(
    "fault", ["empty", "exited", "wrong_path", "wrong_lab", "duplicate", "missing_name"]
)
def test_bad_post_deploy_inspect_cannot_create_handle(bundle, fault, tmp_path):
    data = summary(bundle)
    rows = data[bundle.lab_name]
    if fault == "empty":
        data = {}
    elif fault == "exited":
        rows[0]["state"] = "exited"
    elif fault == "wrong_path":
        rows[0]["absLabPath"] = str(tmp_path / "another.clab.yml")
    elif fault == "wrong_lab":
        rows[0]["lab_name"] = "another-lab"
    elif fault == "duplicate":
        rows.append(rows[0])
    else:
        del rows[0]["name"]
    cli = ScriptedCLI("{}", "", json.dumps(data))
    with pytest.raises(LabError):
        ContainerlabManager(runner=cli).deploy(bundle)


@pytest.mark.parametrize(
    "fault", ["labels", "node", "duplicate_node", "path", "id", "state", "name", "count", "json"]
)
def test_bad_docker_identity_is_rejected(bundle, fault):
    details = docker_details(bundle)
    item = details[0]
    labels = item["Config"]["Labels"]
    if fault == "labels":
        labels["containerlab"] = "unrelated-lab"
    elif fault == "node":
        del labels["clab-node-name"]
    elif fault == "duplicate_node":
        labels["clab-node-name"] = "r1"
    elif fault == "path":
        labels["clab-topo-file"] = "/different"
    elif fault == "id":
        item["Id"] = "different-instance"
    elif fault == "state":
        item["State"]["Running"] = False
    elif fault == "name":
        item["Name"] = "/unrelated-container"
    elif fault == "count":
        details.pop()
    payload = "invalid" if fault == "json" else json.dumps(details)
    cli = ScriptedCLI("{}", "", json.dumps(summary(bundle)), payload)
    with pytest.raises(LabError):
        ContainerlabManager(runner=cli).deploy(bundle)


def test_partial_deploy_cleanup_works_without_handle(bundle):
    cli = ScriptedCLI(
        "{}", (1, "", "partial deployment"), json.dumps(summary(bundle, state="created")), "", "{}"
    )
    manager = ContainerlabManager(runner=cli)
    with pytest.raises(LabError, match="partial deployment"):
        manager.deploy(bundle)
    manager.destroy(bundle)
    assert "destroy" in cli.calls[3][0]
    assert "--cleanup" in cli.calls[3][0]
    assert all(not ("destroy" in argv and "--all" in argv) for argv, _ in cli.calls)


def test_destroy_is_repeatable_and_attempted_with_zero_containers(bundle):
    cli = ScriptedCLI(json.dumps(summary(bundle)), "", "{}", "{}", "", "{}")
    manager = ContainerlabManager(runner=cli)
    manager.destroy(handle(bundle))
    manager.destroy(bundle)
    assert sum("destroy" in argv for argv, _ in cli.calls) == 2
    assert not cli.responses


def test_destroy_failure_is_not_treated_as_absent_lab(bundle):
    cli = ScriptedCLI("{}", (1, "", "daemon unavailable"))
    with pytest.raises(LabError, match="daemon unavailable"):
        ContainerlabManager(runner=cli).destroy(bundle)


def test_destroy_detects_remaining_containers(bundle):
    cli = ScriptedCLI(json.dumps(summary(bundle)), "", json.dumps(summary(bundle)))
    with pytest.raises(LabError, match="containers remain"):
        ContainerlabManager(runner=cli).destroy(bundle)


def test_destroy_detects_remaining_artifacts(bundle):
    (bundle.root_dir / f"clab-{bundle.lab_name}").mkdir()
    cli = ScriptedCLI("{}", "", "{}")
    with pytest.raises(LabError, match="artifact directory remains"):
        ContainerlabManager(runner=cli).destroy(bundle)


def test_destroy_refuses_reused_name_at_another_path(bundle, tmp_path):
    data = summary(bundle)
    for row in data[bundle.lab_name]:
        row["absLabPath"] = str(tmp_path / "other.clab.yml")
    cli = ScriptedCLI(json.dumps(data))
    with pytest.raises(LabError, match="identity/path differs"):
        ContainerlabManager(runner=cli).destroy(bundle)
    assert len(cli.calls) == 1


@pytest.mark.parametrize(
    "fault", ["name", "malformed", "missing", "no_nodes", "escape", "node_dirs"]
)
def test_bad_bundle_fails_before_running_any_process(bundle, fault, tmp_path):
    if fault == "name":
        bundle.topology_file.write_text("name: twin-another\ntopology: {nodes: {r1: {}}}")
    elif fault == "malformed":
        bundle.topology_file.write_text("name: [invalid yaml")
    elif fault == "missing":
        bundle.topology_file = tmp_path / "missing.clab.yml"
    elif fault == "no_nodes":
        bundle.topology_file.write_text("name: twin-unit\ntopology: {nodes: {}}")
    elif fault == "escape":
        bundle.root_dir = tmp_path / "other-root"
    else:
        bundle.node_dirs["r1"] = tmp_path
    cli = ScriptedCLI()
    with pytest.raises(LabError):
        ContainerlabManager(runner=cli).deploy(bundle)
    assert not cli.calls


@pytest.mark.parametrize("fault", ["missing", "changed_name"])
def test_destroy_requires_original_topology(bundle, fault):
    if fault == "missing":
        bundle.topology_file.unlink()
    else:
        bundle.topology_file.write_text("name: twin-other\ntopology: {nodes: {r1: {}}}")
    cli = ScriptedCLI()
    with pytest.raises(LabError):
        ContainerlabManager(runner=cli).destroy(bundle)
    assert not cli.calls


def test_stale_cleanup_is_limited_to_runs_directory_and_prefix(bundle, tmp_path):
    other = summary(bundle)
    for index, row in enumerate(other[bundle.lab_name]):
        row["lab_name"] = "production"
        row["name"] = f"production-container-{index}"
    discovery = {**summary(bundle), "production": other[bundle.lab_name]}
    cli = ScriptedCLI(json.dumps(discovery), json.dumps(summary(bundle)), "", "{}")
    manager = ContainerlabManager(runs_dir=bundle.root_dir, runner=cli)
    assert manager.cleanup_stale() == [bundle.lab_name]
    assert sum("destroy" in argv for argv, _ in cli.calls) == 1
    assert all("production" not in argv for argv, _ in cli.calls)
    outside = ScriptedCLI(json.dumps(summary(bundle)))
    assert ContainerlabManager(runs_dir=tmp_path / "runs", runner=outside).cleanup_stale() == []
    assert len(outside.calls) == 1


def test_stale_cleanup_reports_errors_and_continues_other_candidates(bundle):
    data = summary(bundle)
    orphan = dict(
        data[bundle.lab_name][0],
        lab_name="twin-orphan",
        absLabPath=str(bundle.root_dir / "missing.clab.yml"),
        name="orphan-container",
    )
    data["twin-orphan"] = [orphan]
    cli = ScriptedCLI(json.dumps(data), json.dumps(summary(bundle)), "", "{}")
    with pytest.raises(LabError, match=r"cleaned=\['twin-unit'\]"):
        ContainerlabManager(runs_dir=bundle.root_dir, runner=cli).cleanup_stale()
    assert not cli.responses


@pytest.mark.parametrize("prefix", ["", "twin", "prod", "twin-*", "twin-;destroy"])
def test_stale_cleanup_rejects_overbroad_or_pattern_prefix(prefix):
    cli = ScriptedCLI()
    with pytest.raises(LabError):
        ContainerlabManager(runner=cli).cleanup_stale(prefix)
    assert not cli.calls


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_timeout_rejected(timeout):
    with pytest.raises(ValueError):
        ContainerlabManager(timeout_s=timeout)


def test_inspect_lists_all_labs_and_ignores_other_labs(bundle):
    other = {
        "twin-golden": [
            dict(
                lab_name="twin-golden",
                absLabPath="/elsewhere/topology.clab.yml",
                name="clab-twin-golden-r1",
                container_id="ab" * 6,
                state="running",
            )
        ]
    }
    cli = ScriptedCLI(
        json.dumps(other),
        "deployed",
        json.dumps({**other, **summary(bundle)}),
        json.dumps(docker_details(bundle)),
    )
    result = ContainerlabManager(runner=cli).deploy(bundle)
    assert result.containers == {"r1": "observed-container-1", "r2": "observed-container-2"}
    inspects = [argv for argv, _ in cli.calls if argv[0] == "containerlab" and "inspect" in argv]
    assert inspects and all(argv[-3:] == ["--all", "--format", "json"] for argv in inspects)
