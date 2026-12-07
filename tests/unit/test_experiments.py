from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from pydantic import ValidationError

from twinci.config import Settings
from twinci.errors import BaselineError, DataContractError
from twinci.experiments import runner as experiments
from twinci.experiments.runner import (
    BaselineScenarioRunner,
    ExperimentRecord,
    ScenarioRunner,
    completed,
    write_record,
)
from twinci.experiments.scenarios import (
    ChangeApplier,
    Scenario,
    load_scenarios,
    referenced_asns,
)
from twinci.models.jobs import RunContext
from twinci.models.report import PipelineRun, ValidationReport
from twinci.netbox.client import connect
from twinci.runtime import create_runtime_app
from twinci.validation.probe import FrrProbe
from twinci.validation.runner import ValidationRunner

SCENARIOS = Path(__file__).resolve().parents[2] / "experiments/scenarios"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def scenario(**changes):
    data = {
        "id": "CR07",
        "title": "unit",
        "faulty": True,
        "fault_class": "wrong_asn",
        "expected_verdict": "FAIL",
        "changes": [
            {
                "op": "update",
                "endpoint": "plugins.bgp.session",
                "lookup": {"name": "r1-r2"},
                "data": {
                    "remote_as": {"$ref": {"endpoint": "ipam.asns", "lookup": {"asn": 65099}}}
                },
            }
        ],
    }
    return Scenario.model_validate({**data, **changes})


# Scenario files


def test_the_twenty_scenarios_match_the_design():
    scenarios = load_scenarios(SCENARIOS)
    assert [s.id for s in scenarios] == [f"CR{n:02}" for n in range(1, 21)]
    assert {s.id: s.fault_class for s in scenarios if s.faulty} == {
        "CR07": "wrong_asn",
        "CR10": "duplicate_ip",
        "CR13": "wrong_asn",
        "CR16": "no_default_route",
        "CR18": "duplicate_ip",
    }


def test_referenced_asns_include_nested_refs():
    assert referenced_asns([scenario()]) == [65099]


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_verdict": "PASS"},
        {"fault_class": "none"},
        {"changes": []},
        {"changes": [{"op": "delete", "endpoint": "dcim.cables"}]},
        {"changes": [{"op": "create", "endpoint": "dcim.cables", "lookup": {"id": 1}}]},
        {"changes": [{"op": "create", "endpoint": "ipam.asns", "data": {"asn": 1}}]},
        {"changes": [{"op": "create", "endpoint": "dcim.cables", "data": {"a": {"$ref": {}}}}]},
    ],
)
def test_invalid_scenario_is_rejected(changes):
    with pytest.raises(ValidationError):
        scenario(**changes)


def test_unknown_or_misnamed_scenario(tmp_path):
    with pytest.raises(DataContractError, match="CR99"):
        load_scenarios(SCENARIOS, ["CR99"])
    (tmp_path / "CR02.yaml").write_bytes((SCENARIOS / "CR01.yaml").read_bytes())
    with pytest.raises(DataContractError, match="contains scenario CR01"):
        load_scenarios(tmp_path)


# Applying changes


class FakeNetBox(requests.adapters.BaseAdapter):
    """HTTP transport under the real pynetbox: one session, one ASN."""

    def __init__(self):
        super().__init__()
        self.writes = []
        self.missing = False

    def send(self, request, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.request = request
        response.url = request.url
        response.headers["Content-Type"] = "application/json"
        if request.method != "GET":
            self.writes.append((request.method, request.url, request.body))
            response.headers["X-Request-ID"] = f"req-{len(self.writes)}"
        if request.method == "DELETE":
            response.status_code = 204
        elif request.method == "GET":
            base = request.url.split("?")[0]
            item = (
                {"id": 99, "url": f"{base}99/", "asn": 65099}
                if "/ipam/asns/" in base
                else {"id": 1, "url": f"{base}1/", "name": "r1-r2", "remote_as": 2}
            )
            found = [] if self.missing else [item]
            response.headers["X-Request-ID"] = "read-only"
            response._content = requests.compat.json.dumps(
                {"count": len(found), "next": None, "previous": None, "results": found}
            ).encode()
        else:
            response._content = b'{"id": 1, "url": "http://netbox.test/api/x/1/"}'
        return response

    def close(self):
        pass


@pytest.fixture
def netbox():
    api = connect("http://netbox.test", "nbt_unit.unit")
    transport = FakeNetBox()
    api.http_session.mount("http://", transport)
    return ChangeApplier(api), transport


def test_update_resolves_refs_and_collects_only_write_request_ids(netbox):
    applier, transport = netbox
    assert applier.apply(scenario().changes, "n") == ["req-1"]
    method, url, body = transport.writes[0]
    assert method == "PATCH" and url.endswith("/plugins/bgp/session/1/")
    assert b'"remote_as": 99' in (body if isinstance(body, bytes) else body.encode())


def test_request_ids_do_not_leak_into_the_next_scenario(netbox):
    applier, _ = netbox
    applier.apply(scenario().changes, "n")
    assert applier.apply(scenario().changes, "n") == ["req-2"]


def test_nonce_create_and_delete(netbox):
    applier, transport = netbox
    changes = scenario(
        changes=[
            {"op": "create", "endpoint": "dcim.devices", "data": {"name": "x-{nonce}"}},
            {"op": "delete", "endpoint": "plugins.bgp.session", "lookup": {"name": "r1-r2"}},
        ]
    ).changes
    assert applier.apply(changes, "abc") == ["req-1", "req-2"]
    assert [write[0] for write in transport.writes] == ["POST", "DELETE"]
    assert "x-abc" in str(transport.writes[0][2])


def test_change_without_effect_is_rejected(netbox):
    applier, transport = netbox
    changes = scenario(
        changes=[
            {
                "op": "update",
                "endpoint": "plugins.bgp.session",
                "lookup": {"name": "r1-r2"},
                "data": {"remote_as": 2},
            }
        ]
    ).changes
    with pytest.raises(DataContractError, match="changed nothing"):
        applier.apply(changes, "n")
    assert not transport.writes


def test_missing_object_is_reported_with_its_position(netbox):
    applier, transport = netbox
    transport.missing = True
    with pytest.raises(DataContractError, match="change 1 .*not found"):
        applier.apply(scenario().changes, "n")


# Correlating the run


def pipeline_run(expectations, *request_ids, status="done", run_id="run-1"):
    return PipelineRun.model_validate(
        {
            "run_id": run_id,
            "created_at": NOW,
            "trigger": [
                {
                    "event": "updated",
                    "timestamp": NOW,
                    "object_type": "ipam.ipaddress",
                    "object_id": 1,
                    "request_id": request_id,
                }
                for request_id in request_ids
            ],
            "context": RunContext(correlation_id=f"corr-{run_id}"),
            "expectations": expectations,
            "status": status,
            "report": ValidationReport.error("unit") if status == "done" else None,
        }
    )


def scenario_runner(*polls, ids=("a", "b")):
    now = [0.0]
    api = Mock()
    # The last answer repeats until the runner gives up.
    api.runs_after.side_effect = lambda after: polls[min(api.runs_after.call_count, len(polls)) - 1]
    events = []
    applier = Mock()
    applier.apply.side_effect = lambda changes, nonce: events.append("apply") or list(ids)
    runner = ScenarioRunner(
        reset=lambda: events.append("reset"),
        applier=applier,
        api=api,
        run_timeout_s=10,
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    return runner, events


def test_run_resets_changes_and_waits(expectations):
    runner, events = scenario_runner(
        [],
        [pipeline_run(expectations, "a", status="queued")],
        [pipeline_run(expectations, "a", "b", status="running")],
        [pipeline_run(expectations, "a", "b", "b")],  # one request may touch many objects
    )
    record = runner.run(scenario(), 2)
    assert events == ["reset", "apply"]
    assert (record.outcome, record.actual_verdict, record.error) == ("done", "ERROR", None)
    assert (record.run_id, record.correlation_id) == ("run-1", "corr-run-1")
    assert (record.scenario_id, record.repetition) == ("CR07", 2)


@pytest.mark.parametrize(
    ("runs", "message"),
    [
        ([], "no run"),
        ([("a", "b", "foreign")], "elsewhere"),
        ([()], "elsewhere"),
        ([("a",)], "lacks 1 of 2"),
        ([("a",), ("b",)], "several runs"),
    ],
)
def test_ambiguous_run_is_an_error_and_never_guessed(expectations, runs, message):
    poll = [pipeline_run(expectations, *ids, run_id=f"run-{n}") for n, ids in enumerate(runs)]
    runner, _ = scenario_runner(poll)
    record = runner.run(scenario(), 1)
    assert record.outcome == "error" and message in record.error
    assert record.run_id is None and record.actual_verdict is None


def test_failed_reset_applies_nothing(expectations):
    runner, events = scenario_runner([])
    runner._reset = experiments.checked(lambda: 1)
    record = runner.run(scenario(), 1)
    assert record.outcome == "error" and "reset failed" in record.error and events == []


# Ansible baseline


def baseline_runner(expectations, *, unsupported=None, error=None):
    calls = []

    def run(job):
        calls.append(job)
        return PipelineRun(**job.model_dump(), status="done", error=error)

    runner = BaselineScenarioRunner(
        reset_netbox=Mock(),
        reset_lab=Mock(),
        check_supported=Mock(side_effect=unsupported),
        applier=Mock(apply=Mock(return_value=["a"])),
        baseline=run,
        expectations=expectations,
    )
    return runner, calls


def test_baseline_carries_the_scenario_context(expectations):
    runner, calls = baseline_runner(expectations)
    record = runner.run(scenario(), 4)
    context = calls[0].context
    assert (context.mode, context.scenario_id, context.repetition) == (
        "baseline_ansible",
        "CR07",
        4,
    )
    assert record.outcome == "done" and record.actual_verdict is None
    assert record.run_id == calls[0].run_id


def test_physical_change_is_skipped_by_the_baseline(expectations):
    runner, calls = baseline_runner(expectations, unsupported=BaselineError("nodes changed"))
    record = runner.run(scenario(), 1)
    assert record.outcome == "skipped" and not calls


def test_invalid_data_is_still_measured_by_the_baseline(expectations):
    runner, calls = baseline_runner(
        expectations, unsupported=DataContractError("local_as"), error="DataContractError: local_as"
    )
    record = runner.run(scenario(), 1)
    assert record.outcome == "error" and len(calls) == 1


# Records


def test_resume_only_skips_usable_attempts(tmp_path):
    path = tmp_path / "experiment_runs.csv"
    for repetition, outcome in enumerate(("done", "error", "skipped"), 1):
        write_record(
            path,
            ExperimentRecord(
                scenario_id="CR01",
                repetition=repetition,
                mode="pipeline",
                fault_class="none",
                expected_verdict="PASS",
                started_at=NOW,
                outcome=outcome,
            ),
        )
    assert completed(path, "pipeline") == {("CR01", 1), ("CR01", 3)}
    assert completed(path, "baseline_ansible") == set()
    assert completed(tmp_path / "none.csv", "pipeline") == set()


def test_pipeline_api_parses_runs(monkeypatch, expectations):
    run = pipeline_run(expectations, "a")
    get = Mock(
        return_value=SimpleNamespace(
            json=lambda: [run.model_dump(mode="json")], raise_for_status=lambda: None
        )
    )
    monkeypatch.setattr(requests, "get", get)
    after = NOW - timedelta(seconds=1)
    assert experiments.PipelineApi("http://x/").runs_after(after) == [run]
    assert get.call_args.kwargs["params"] == {"triggered_after": after.isoformat()}


# Runtime entrypoint


def test_runtime_app_uses_the_real_components(tmp_path):
    app = create_runtime_app(
        Settings(
            _env_file=None,
            netbox_token="unit",
            webhook_secret="unit",
            frr_image="quay.io/frrouting/frr:10.7.1",
            runs_dir=tmp_path / "runs",
            ping_count=5,
        )
    )
    pipeline = app.state.orchestrator
    assert pipeline.probe_factory is FrrProbe
    assert isinstance(pipeline.validator, ValidationRunner)
    assert pipeline.validator.checks[-1].ping_count == 5
    assert pipeline.metrics.directory == tmp_path / "runs/metrics"
    assert not (tmp_path / "runs").exists()
