from datetime import UTC, datetime
from ipaddress import IPv4Address
from typing import get_type_hints

import pytest
from pydantic import ValidationError

from twinci.models.events import NetBoxEvent
from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import Topology
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.lab import LabBundle, LabHandle
from twinci.models.metrics import ResourceSample, Stage, StageTiming
from twinci.models.probe import BgpPeerState, PingResult, RouteEntry
from twinci.models.report import (
    CheckResult,
    ConvergenceResult,
    PipelineRun,
    ReportingOutcome,
    ReportingStatus,
    Status,
    ValidationReport,
)

NOW = datetime(2026, 11, 30, tzinfo=UTC)


def test_default_requirement_survives_cr16(topology, expectations):
    assert expectations.default_route_targets(topology) == ["r2", "r3", "r4"]
    for node in topology.nodes:
        node.default_originate = False
    assert expectations.require_default_route
    assert expectations.default_route_targets(topology) == ["r1", "r2", "r3", "r4"]
    topology.node("r3").default_originate = True  # CR09 remains valid.
    assert expectations.default_route_targets(topology) == ["r1", "r2", "r4"]
    disabled = ValidationExpectations(profile_id="isolated-no-default", require_default_route=False)
    assert disabled.default_route_targets(topology) == []
    with pytest.raises(ValidationError):
        ValidationExpectations(profile_id="missing-intent")


def test_valid_candidate_changes_not_pinned_to_golden(golden_data, expectations):
    golden_data["nodes"][2]["loopback"] = "10.255.3.3/32"
    golden_data["nodes"][2]["interfaces"][2]["ipv4"] = "10.255.3.3/32"
    golden_data["nodes"][3]["asn"] = 65104
    for session in golden_data["bgp_sessions"]:
        if session["node"] == "r4":
            session["local_asn"] = 65104
        if session["remote_node"] == "r4":
            session["remote_asn"] = 65104
    golden_data["nodes"].append(
        dict(
            name="r5",
            site="jkt",
            asn=65005,
            loopback="10.255.0.5/32",
            interfaces=[dict(name="lo", ipv4="10.255.0.5/32")],
        )
    )
    candidate = Topology.model_validate(golden_data)
    assert candidate.node("r3").router_id == IPv4Address("10.255.3.3")
    assert candidate.node("r4").asn == 65104
    assert "r5" in expectations.default_route_targets(candidate)


def make_job(expectations):
    event = NetBoxEvent(
        event="deleted",
        timestamp=NOW,
        object_type="dcim.device",
        object_id=4,
        user="operator",
        request_id="request-123",
    )
    return PipelineJob(
        run_id="test-001",
        created_at=NOW,
        trigger=[event],
        context=RunContext(
            correlation_id="experiment-1", scenario_id="CR16", repetition=1, expected_verdict="FAIL"
        ),
        expectations=expectations,
    )


def test_job_to_run_preserves_correlation(expectations):
    job = make_job(expectations)
    run = PipelineRun(**job.model_dump(), status="running", started_at=NOW)
    assert run.context == job.context
    assert run.expectations == job.expectations
    assert run.trigger[0].request_id == "request-123"
    assert run.validation_started_from == NOW
    assert PipelineRun.model_validate_json(run.model_dump_json()) == run


def test_error_report_complete_and_no_fake_convergence():
    report = ValidationReport.error("partial deploy failed")
    assert report.verdict == Status.ERROR
    assert report.convergence is None
    assert report.checks == []
    assert ValidationReport.model_validate_json(report.model_dump_json()) == report
    with pytest.raises(ValidationError):
        ValidationReport(verdict="ERROR", convergence=None)
    with pytest.raises(ValidationError):
        ValidationReport(verdict="PASS", convergence=None)


@pytest.mark.parametrize(
    "verdict,keep,expected",
    [
        ("PASS", True, False),
        ("PASS", False, False),
        ("FAIL", True, True),
        ("ERROR", True, True),
        ("FAIL", False, False),
        ("ERROR", False, False),
    ],
)
def test_retention_and_reporting_are_separate(expectations, verdict, keep, expected):
    if verdict == "ERROR":
        report = ValidationReport.error("probe unavailable")
    else:
        report = ValidationReport(
            verdict=verdict,
            convergence=ConvergenceResult(
                converged=True,
                duration_s=1,
                timed_out=False,
            ),
            checks=[
                CheckResult(check_id="default_route", node="r2", target="0.0.0.0/0", status=verdict)
            ],
        )
    run = PipelineRun(
        **make_job(expectations).model_dump(),
        report=report,
        reporting=ReportingOutcome(status="failed", errors=["NetBox offline"]),
    )
    assert run.should_retain_lab(keep) is expected
    assert run.report.verdict == verdict
    assert run.reporting.status == ReportingStatus.FAILED


def test_mutable_defaults_are_isolated(expectations):
    first = PipelineRun(**make_job(expectations).model_dump())
    second = PipelineRun(**make_job(expectations).model_dump())
    first.reporting.errors.append("one")
    first.timings.append(StageTiming(stage="render", started_at=NOW, duration_s=0.2))
    assert second.reporting.errors == []
    assert second.timings == []


def test_primary_model_roundtrips(topology, expectations, tmp_path):
    models = [
        topology,
        expectations,
        make_job(expectations),
        LabBundle(
            lab_name="twin-test-001",
            root_dir=tmp_path,
            topology_file=tmp_path / "topology.clab.yml",
            node_dirs={"r1": tmp_path / "r1"},
        ),
        LabHandle(
            lab_name="twin-test-001",
            topology_file=tmp_path / "topology.clab.yml",
            containers={"r1": "observed-container-name"},
            deployed_at=NOW,
        ),
        BgpPeerState(peer_ip="10.0.12.1", remote_asn=65002, state="Active"),
        RouteEntry(prefix="0.0.0.0/0", protocol="bgp", selected=True),
        PingResult(src_node="r1", dst="10.255.0.2", sent=3, received=2),
        StageTiming(stage=Stage.RENDER, started_at=NOW, duration_s=0.3),
        ResourceSample(
            run_id="test-001", ts=NOW, stage=None, cpu_percent=0, mem_used_mb=123, mem_percent=10
        ),
    ]
    for model in models:
        assert type(model).model_validate_json(model.model_dump_json()) == model


def test_invalid_probe_and_convergence_values():
    with pytest.raises(ValidationError):
        PingResult(src_node="r1", dst="10.255.0.2", sent=1, received=2)
    with pytest.raises(ValidationError):
        ConvergenceResult(converged=True, timed_out=True, duration_s=0)
    with pytest.raises(ValidationError):
        StageTiming(stage="unknown", started_at=NOW, duration_s=1)
    with pytest.raises(ValidationError):
        RunContext(correlation_id="scenario", scenario_id="CR16")


def test_protocol_types_resolve_without_services():
    from twinci import interfaces

    validator = get_type_hints(interfaces.Validator.validate)
    assert validator["expectations"] is ValidationExpectations
    assert get_type_hints(interfaces.ResultReporter.report)["return"] is ReportingOutcome
    assert get_type_hints(PipelineRun)["timings"] == list[StageTiming]
    for protocol in (
        interfaces.TopologySource,
        interfaces.LabRenderer,
        interfaces.LabManager,
        interfaces.RouterProbe,
        interfaces.ProbeFactory,
        interfaces.Validator,
        interfaces.Check,
        interfaces.ResultReporter,
        interfaces.ResourceSampler,
        interfaces.MetricsWriter,
    ):
        for method in vars(protocol).values():
            if callable(method) and hasattr(method, "__annotations__"):
                get_type_hints(method)  # Unresolved/circular model references must fail here.
