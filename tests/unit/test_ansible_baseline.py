"""P5 contract tests using explicit fakes, without Docker or Ansible execution."""

import json
import subprocess
from datetime import UTC, datetime
from ipaddress import IPv4Interface
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from pydantic import ValidationError

from twinci.baselines.ansible import AnsibleConfigApplier, BaselineTarget, prepare_target
from twinci.baselines.runner import AnsibleBaselineRunner
from twinci.config import Settings
from twinci.errors import BaselineError
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.lab import LabHandle
from twinci.models.metrics import ResourceSample, Stage
from twinci.models.report import PipelineRun
from twinci.synth.renderer import JinjaLabRenderer

ROOT = Path(__file__).resolve().parents[2]
PLAYBOOK = ROOT / "experiments/baselines/ansible/apply.yml"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
def renderer():
    return JinjaLabRenderer("quay.io/frrouting/frr:10.7.1")


@pytest.fixture
def target(topology, renderer, tmp_path):
    bundle = renderer.render(topology, tmp_path / "initial", "twin-baseline-unit")
    return BaselineTarget(
        handle=LabHandle(
            lab_name=bundle.lab_name,
            topology_file=bundle.topology_file,
            containers={node.name: f"synthetic-{node.name}" for node in topology.nodes},
            deployed_at=NOW,
        ),
        initial_topology=topology,
        initial_bundle=bundle,
    )


def test_target_roundtrip_and_identity(target):
    assert BaselineTarget.model_validate_json(target.model_dump_json()) == target
    data = target.model_dump()
    data["handle"]["lab_name"] = "twin-wrong"
    with pytest.raises(ValidationError, match="same lab"):
        BaselineTarget.model_validate(data)


def test_config_changes_allowed_but_physical_changes_rejected(target, topology):
    candidate = topology.model_copy(deep=True)
    candidate.nodes[0].asn = 65123
    candidate.nodes[0].loopback = IPv4Interface("10.255.0.99/32")
    candidate.nodes[0].interface("lo").ipv4 = candidate.nodes[0].loopback
    candidate.nodes[0].default_originate = False
    for session in candidate.bgp_sessions:
        if session.node == candidate.nodes[0].name:
            session.local_asn = candidate.nodes[0].asn
    candidate = type(topology).model_validate(candidate.model_dump())
    target.check_candidate(candidate)
    candidate.links.pop()
    with pytest.raises(BaselineError, match="nodes/links"):
        target.check_candidate(candidate)


def test_apply_explicit_target_environment_and_logs(target, tmp_path, monkeypatch):
    monkeypatch.setenv("ANSIBLE_CALLBACKS_ENABLED", "untrusted")
    monkeypatch.setenv("NETBOX_TOKEN", "synthetic-secret")
    runner = Mock(return_value=subprocess.CompletedProcess([], 0, "synthetic stdout", ""))
    work = tmp_path / "application with spaces"
    AnsibleConfigApplier(PLAYBOOK, runner=runner).apply(target.initial_bundle, target, work)
    argv = runner.call_args.args[0]
    kwargs = runner.call_args.kwargs
    assert argv[0] == "ansible-playbook"
    assert argv[argv.index("--extra-vars") + 1] == f"@{(work / 'vars.json').resolve()}"
    assert kwargs["shell"] is False
    assert kwargs["timeout"] == 300
    assert "NETBOX_TOKEN" not in kwargs["env"]
    assert "ANSIBLE_CALLBACKS_ENABLED" not in kwargs["env"]
    variables = json.loads((work / "vars.json").read_text())
    assert variables["baseline_topology_file"] == str(target.handle.topology_file.resolve())
    assert [row["node"] for row in variables["baseline_nodes"]] == sorted(target.handle.containers)
    assert (work / "stdout.log").read_text() == "synthetic stdout"
    with pytest.raises(BaselineError):
        AnsibleConfigApplier(PLAYBOOK, runner=runner).apply(target.initial_bundle, target, work)
    assert runner.call_count == 1


@pytest.mark.parametrize("failure", ["exit", "timeout", "missing_binary"])
def test_apply_errors_are_operational(target, tmp_path, failure):
    runner = Mock(return_value=subprocess.CompletedProcess([], 2, "", "synthetic failure"))
    if failure == "timeout":
        runner.side_effect = subprocess.TimeoutExpired("ansible-playbook", 300)
    elif failure == "missing_binary":
        runner.side_effect = FileNotFoundError("ansible-playbook")
    with pytest.raises(BaselineError):
        AnsibleConfigApplier(PLAYBOOK, runner=runner).apply(
            target.initial_bundle, target, tmp_path / "apply"
        )
    if failure == "exit":
        assert (tmp_path / "apply/stderr.log").read_text() == "synthetic failure"


@pytest.mark.parametrize("mutation", ["lab_name", "wiring", "outside_config"])
def test_apply_rejects_mismatched_artifacts(target, tmp_path, mutation):
    bundle = target.initial_bundle.model_copy(deep=True)
    if mutation == "lab_name":
        bundle.lab_name = "twin-other"
    elif mutation == "wiring":
        data = yaml.safe_load(bundle.topology_file.read_text())
        data["topology"]["links"].pop()
        bundle.topology_file.write_text(yaml.safe_dump(data))
    else:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "frr.conf").write_text("synthetic config")
        bundle.node_dirs[next(iter(bundle.node_dirs))] = outside
    runner = Mock()
    with pytest.raises(BaselineError):
        AnsibleConfigApplier(PLAYBOOK, runner=runner).apply(bundle, target, tmp_path / "apply")
    runner.assert_not_called()


def lab_fake(topology):
    lab = Mock()
    lab.deploy.side_effect = lambda bundle: LabHandle(
        lab_name=bundle.lab_name,
        topology_file=bundle.topology_file,
        containers={node.name: f"synthetic-{node.name}" for node in topology.nodes},
        deployed_at=NOW,
    )
    return lab


def test_prepare_private_target_leaves_lab_running(topology, renderer, tmp_path):
    lab, applier = lab_fake(topology), Mock()
    target = prepare_target(topology, renderer, lab, applier, tmp_path / "target", "twin-unit")
    data = yaml.safe_load(target.initial_bundle.topology_file.read_text())
    assert data["topology"]["defaults"]["labels"]["twinci.baseline"] == "ansible"
    for node in data["topology"]["nodes"].values():
        assert not any(":/etc/frr/frr.conf:" in bind for bind in node["binds"])
        assert any(":/etc/frr/daemons:ro" in bind for bind in node["binds"])
    assert (
        BaselineTarget.model_validate_json((tmp_path / "target/target.json").read_text()) == target
    )
    applier.apply.assert_called_once()
    lab.destroy.assert_not_called()


@pytest.mark.parametrize("failure", ["partial_deploy", "bootstrap"])
def test_prepare_failure_attempts_cleanup(topology, renderer, tmp_path, failure):
    lab, applier = lab_fake(topology), Mock()
    if failure == "partial_deploy":
        lab.deploy.side_effect = BaselineError("synthetic partial deploy")
    else:
        applier.apply.side_effect = BaselineError("synthetic bootstrap")
    lab.destroy.side_effect = RuntimeError("synthetic cleanup failure")
    with pytest.raises(BaselineError) as caught:
        prepare_target(topology, renderer, lab, applier, tmp_path / "target", "twin-unit")
    assert "cleanup failed" in caught.value.__notes__[0]
    lab.destroy.assert_called_once()
    assert not (tmp_path / "target/target.json").exists()


@pytest.fixture
def composition(target, topology, expectations, renderer, tmp_path):
    source, applier, sampler, metrics = Mock(), Mock(), Mock(), Mock()
    source.fetch.return_value = topology
    sampler.stop.return_value = []
    runner = AnsibleBaselineRunner(
        source=source,
        renderer=renderer,
        target=target,
        applier=applier,
        sampler=sampler,
        metrics=metrics,
        settings=Settings(_env_file=None, runs_dir=tmp_path / "runs"),
    )
    job = PipelineJob(
        run_id="baseline-001",
        created_at=NOW,
        context=RunContext(correlation_id="synthetic-correlation", mode="baseline_ansible"),
        expectations=expectations,
    )
    return runner, job, source, applier, sampler, metrics


def test_measured_apply_has_no_routing_verdict(composition, tmp_path):
    runner, job, source, applier, sampler, metrics = composition
    run = runner.run(job)
    assert run.status == "done" and run.error is None
    assert run.report is None and run.time_to_validation_s is None
    assert run.reporting.status == "not_attempted"
    assert run.cleanup_status == "not_needed"
    assert [timing.stage for timing in run.timings] == [
        Stage.API_FETCH,
        Stage.RENDER,
        Stage.CONFIG_APPLY,
    ]
    assert (
        PipelineRun.model_validate_json((tmp_path / "runs/baseline-001/run.json").read_text())
        == run
    )
    applier.apply.assert_called_once()
    sampler.stop.assert_called_once()
    metrics.write_result.assert_called_once()
    snapshot = metrics.write_result.call_args.args[0]
    assert snapshot.status == "done" and snapshot.report is None
    assert job.context.mode == "baseline_ansible"


@pytest.mark.parametrize(
    "failure", ["fetch", "apply", "sampler_start", "samples", "timings", "result"]
)
def test_failure_isolation_preserves_measurements(composition, failure):
    runner, job, source, applier, sampler, metrics = composition
    if failure == "fetch":
        source.fetch.side_effect = BaselineError("synthetic fetch")
    elif failure == "apply":
        applier.apply.side_effect = BaselineError("synthetic apply")
    elif failure == "sampler_start":
        sampler.start.side_effect = RuntimeError("synthetic sampler")
    else:
        getattr(metrics, f"write_{failure}").side_effect = RuntimeError("synthetic metrics")
    run = runner.run(job)
    assert run.status == "done" and run.report is None
    if failure in {"fetch", "apply"}:
        assert run.error is not None
    else:
        assert run.error is None and run.metrics_error is not None
    sampler.stop.assert_called_once()
    metrics.write_samples.assert_called_once()
    metrics.write_timings.assert_called_once()
    metrics.write_result.assert_called_once()


def test_foreign_resource_samples_are_discarded(composition):
    runner, job, _, _, sampler, metrics = composition
    sampler.stop.return_value = [
        ResourceSample(
            run_id="another-run",
            ts=NOW,
            stage=Stage.CONFIG_APPLY,
            cpu_percent=0,
            mem_used_mb=1,
            mem_percent=1,
        )
    ]
    run = runner.run(job)
    assert "another run" in run.metrics_error
    metrics.write_samples.assert_called_once_with([])


def test_wrong_mode_and_duplicate_run_do_not_apply(composition):
    runner, job, source, applier, sampler, _ = composition
    job.context.mode = "pipeline"
    run = runner.run(job)
    assert "baseline_ansible" in run.error
    source.fetch.assert_not_called()
    sampler.start.assert_not_called()
    job.context.mode = "baseline_ansible"
    assert runner.run(job).error is None
    assert "FileExistsError" in runner.run(job).error
    applier.apply.assert_called_once()


def test_stage_source_tracks_real_operations(composition):
    runner, job, source, applier, sampler, _ = composition
    topo = source.fetch.return_value
    observed = []

    def fetch():
        observed.append(sampler.start.call_args.args[1].current_stage)
        return topo

    def apply(*args):
        observed.append(sampler.start.call_args.args[1].current_stage)

    source.fetch.side_effect = fetch
    applier.apply.side_effect = apply
    run = runner.run(job)
    assert run.error is None
    assert observed == [Stage.API_FETCH, Stage.CONFIG_APPLY]
    assert sampler.start.call_args.args[1].current_stage is None


def test_changed_physical_target_stops_before_render(composition):
    runner, job, source, applier, _, _ = composition
    candidate = source.fetch.return_value.model_copy(deep=True)
    candidate.links.pop()
    source.fetch.return_value = candidate
    run = runner.run(job)
    assert "nodes/links" in run.error
    assert [timing.stage for timing in run.timings] == [Stage.API_FETCH]
    applier.apply.assert_not_called()


def test_sampler_stop_failure_does_not_lose_result(composition):
    runner, job, _, _, sampler, metrics = composition
    sampler.stop.side_effect = RuntimeError("synthetic stop failure")
    run = runner.run(job)
    assert run.error is None and "sampler.stop" in run.metrics_error
    metrics.write_samples.assert_called_once_with([])
    metrics.write_result.assert_called_once()


def test_schema_12_roundtrip_rejects_old_envelope(topology, expectations):
    for model in (topology, expectations):
        assert model.schema_version == "1.2"
        payload = model.model_dump()
        payload["schema_version"] = "1.1"
        with pytest.raises(ValidationError):
            type(model).model_validate(payload)
