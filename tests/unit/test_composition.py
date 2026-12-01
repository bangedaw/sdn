"""Composition tests: real E3/E4/P2/P4/E5, explicit fake transport/lab/M1-M4."""

import json
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient

from twinci.baselines.ansible import BaselineTarget
from twinci.config import Settings
from twinci.errors import ConfigurationError, NetBoxUnavailableError
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.lab import LabHandle
from twinci.models.report import ConvergenceResult, ValidationReport
from twinci.netbox.fetcher import NetBoxTopologyFetcher
from twinci.netbox.reporter import NetBoxReporter
from twinci.pipeline.composition import (
    build_ansible_baseline,
    build_pipeline,
    create_pipeline_app,
)
from twinci.synth.renderer import JinjaLabRenderer

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        netbox_token="synthetic-unit-token",
        webhook_secret="synthetic-unit-secret",
        frr_image="quay.io/frrouting/frr:10.7.1",
        runs_dir=tmp_path / "runs",
        debounce_s=0,
    )


@pytest.fixture
def parts():
    validator = Mock()
    validator.wait_converged.return_value = ConvergenceResult(
        converged=False,
        timed_out=True,
        duration_s=1,
    )
    validator.validate.return_value = ValidationReport.error(
        "synthetic unit validation failure",
        convergence=validator.wait_converged.return_value,
    )
    return dict(
        probe_factory=Mock(name="synthetic-probe-factory"),
        validator=validator,
        sampler=Mock(stop=Mock(return_value=[])),
        metrics=Mock(),
    )


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unit composition must never access the network")

    monkeypatch.setattr(requests.Session, "request", unexpected)


def recorded_transport(client):
    for name in ("devices", "interfaces", "ip_addresses", "cables", "bgp_sessions"):
        records = json.loads((ROOT / f"fixtures/netbox_api/{name}.json").read_text("utf-8"))
        setattr(client, name, Mock(return_value=records))
    client.set_custom_fields = Mock(return_value={"id": 1})
    client.add_journal = Mock(return_value={"id": 1})


def test_build_has_real_components_and_no_startup_side_effects(settings, parts):
    pipeline = build_pipeline(settings, **parts)
    assert isinstance(pipeline.source, NetBoxTopologyFetcher)
    assert isinstance(pipeline.renderer, JinjaLabRenderer)
    assert isinstance(pipeline.reporter, NetBoxReporter)
    assert pipeline.source.client is pipeline.reporter.client
    assert pipeline.lab.runs_dir == settings.runs_dir.resolve()
    assert pipeline.probe_factory is parts["probe_factory"]
    assert pipeline.validator is parts["validator"]
    assert not settings.runs_dir.exists()
    parts["sampler"].start.assert_not_called()
    settings.runs_dir = Path("different-after-construction")
    assert pipeline.settings.runs_dir != settings.runs_dir


@pytest.mark.parametrize("missing", ["netbox", "image", "component", "webhook"])
def test_configuration_fails_before_starting_worker(settings, parts, missing):
    if missing == "netbox":
        settings.netbox_token = None
    elif missing == "image":
        settings.frr_image = None
    elif missing == "component":
        parts["validator"] = None
    else:
        settings.webhook_secret = None
    with pytest.raises(ConfigurationError):
        create_pipeline_app(settings, **parts)
    parts["sampler"].start.assert_not_called()
    assert not settings.runs_dir.exists()


@pytest.mark.parametrize("reporter_fails", [False, True])
def test_api_worker_runs_real_composed_pipeline(
    settings, parts, expectations, monkeypatch, reporter_fails
):
    app = create_pipeline_app(settings, **parts)
    pipeline = app.state.orchestrator
    recorded_transport(pipeline.source.client)
    if reporter_fails:
        pipeline.source.client.set_custom_fields.side_effect = NetBoxUnavailableError(
            "synthetic write outage"
        )
        pipeline.source.client.add_journal.side_effect = NetBoxUnavailableError(
            "synthetic journal outage"
        )
    destroy = Mock()
    monkeypatch.setattr(pipeline.lab, "destroy", destroy)
    monkeypatch.setattr(
        pipeline.lab,
        "deploy",
        lambda bundle: LabHandle(
            lab_name=bundle.lab_name,
            topology_file=bundle.topology_file,
            containers={name: f"synthetic-{name}" for name in bundle.node_dirs},
            deployed_at=NOW,
        ),
    )
    written = Event()
    parts["metrics"].write_result.side_effect = lambda *args: written.set()
    with TestClient(app) as http:
        response = http.post(
            "/runs",
            json={
                "reason": "synthetic composition run",
                "context": {"correlation_id": "composition-unit"},
                "expectations": expectations.model_dump(mode="json"),
            },
        )
        assert response.status_code == 202
        run_id = response.json()["run_id"]
        assert written.wait(timeout=5), "worker did not reach metrics finalization"
        app.state.queue.stop_worker()
        result = http.get(f"/runs/{run_id}").json()
    assert result["status"] == "done" and result["report"]["verdict"] == "ERROR"
    assert result["reporting"]["status"] == ("failed" if reporter_fails else "succeeded")
    assert result["cleanup_status"] == "succeeded"
    assert result["context"]["correlation_id"] == "composition-unit"
    assert pipeline.source.client.set_custom_fields.call_count == 4
    assert pipeline.source.client.add_journal.call_count == 4
    destroy.assert_called_once()
    parts["sampler"].stop.assert_called_once()
    assert (settings.runs_dir / run_id / "lab/topology.clab.yml").is_file()
    assert (settings.runs_dir / run_id / "run.json").is_file()


def test_baseline_composes_live_fetch_and_render_without_reporter(
    settings,
    parts,
    topology,
    expectations,
    tmp_path,
    monkeypatch,
):
    initial = JinjaLabRenderer(settings.frr_image).render(
        topology,
        tmp_path / "initial",
        "twin-composition-baseline",
    )
    target = BaselineTarget(
        handle=LabHandle(
            lab_name=initial.lab_name,
            topology_file=initial.topology_file,
            containers={name: f"synthetic-{name}" for name in initial.node_dirs},
            deployed_at=NOW,
        ),
        initial_topology=topology,
        initial_bundle=initial,
    )
    runner = build_ansible_baseline(
        settings,
        target=target,
        playbook=ROOT / "experiments/baselines/ansible/apply.yml",
        sampler=parts["sampler"],
        metrics=parts["metrics"],
    )
    recorded_transport(runner.source.client)
    apply = Mock()
    monkeypatch.setattr(runner.applier, "apply", apply)
    result = runner.run(
        PipelineJob(
            run_id="composition-baseline",
            created_at=NOW,
            expectations=expectations,
            context=RunContext(correlation_id="baseline-unit", mode="baseline_ansible"),
        )
    )
    assert result.error is None and result.report is None
    assert [timing.stage for timing in result.timings] == ["api_fetch", "render", "config_apply"]
    apply.assert_called_once()
    runner.source.client.set_custom_fields.assert_not_called()
    runner.source.client.add_journal.assert_not_called()
    parts["metrics"].write_result.assert_called_once()
