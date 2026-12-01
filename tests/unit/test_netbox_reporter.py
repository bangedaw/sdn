import json
from datetime import UTC, datetime

import pynetbox
import pytest
import requests

from twinci.errors import ConfigurationError, NetBoxUnavailableError
from twinci.models.events import NetBoxEvent
from twinci.models.jobs import RunContext
from twinci.models.report import (
    CheckResult,
    ConvergenceResult,
    PipelineRun,
    ReportingStatus,
    RunStatus,
    Status,
    ValidationReport,
)
from twinci.netbox.client import NetBoxClient, ObjectNotFound
from twinci.netbox.reporter import NetBoxReporter, journal_text

AT = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


class FakeNetBox:
    def __init__(self, device_ids=(1, 2, 3, 4), objects=(), failures=None) -> None:
        self.device_ids = list(device_ids)
        self.objects = set(objects) | {("dcim.device", i) for i in device_ids}
        self.failures = failures or {}
        self.fields: dict[int, dict] = {}
        self.journals: list[tuple[str, int, str, str]] = []

    def _maybe_fail(self, key) -> None:
        if key in self.failures:
            raise self.failures[key]

    def devices(self, tag: str) -> list[dict]:
        self._maybe_fail("devices")
        return [{"id": i, "name": f"r{i}"} for i in self.device_ids]

    def get_object(self, object_type: str, object_id: int) -> dict:
        self._maybe_fail(("get", object_type, object_id))
        if (object_type, object_id) not in self.objects:
            raise ObjectNotFound(f"{object_type}:{object_id}")
        return {"id": object_id}

    def set_custom_fields(self, device_id: int, fields: dict) -> dict:
        self._maybe_fail(("fields", device_id))
        if ("dcim.device", device_id) not in self.objects:
            raise ObjectNotFound(f"device {device_id}")
        self.fields[device_id] = dict(fields)
        return {"id": device_id}

    def add_journal(self, object_type: str, object_id: int, kind: str, comments: str) -> dict:
        self._maybe_fail(("journal", object_type, object_id))
        self.journals.append((object_type, object_id, kind, comments))
        return {"id": len(self.journals)}


def check(status: Status, check_id: str = "bgp_established", detail: str = "") -> CheckResult:
    return CheckResult(check_id=check_id, node="r1", target="r2", status=status, detail=detail)


CONVERGED = ConvergenceResult(converged=True, duration_s=12.5, timed_out=False)


def event(object_type: str, object_id: int | None, kind: str = "updated") -> NetBoxEvent:
    return NetBoxEvent(
        event=kind, timestamp=AT, object_type=object_type, object_id=object_id, user="operator"
    )


def make_run(expectations, report=None, trigger=(), reason=None, error=None) -> PipelineRun:
    return PipelineRun(
        run_id="20261201t100000z-abcd1234",
        created_at=AT,
        trigger=list(trigger),
        trigger_reason=reason,
        context=RunContext(correlation_id="corr-1"),
        expectations=expectations,
        status=RunStatus.RUNNING,
        report=report,
        error=error,
    )


def passing(expectations, **kwargs) -> PipelineRun:
    report = ValidationReport(
        verdict=Status.PASS, checks=[check(Status.PASS)], convergence=CONVERGED
    )
    return make_run(expectations, report=report, **kwargs)


def failing(expectations, **kwargs) -> PipelineRun:
    checks = [check(Status.PASS), check(Status.FAIL, "loopback_reachable", "100% loss")]
    report = ValidationReport(verdict=Status.FAIL, checks=checks, convergence=CONVERGED)
    return make_run(expectations, report=report, **kwargs)


def test_manual_pass_marks_scope_verified_and_journals_devices(expectations):
    netbox = FakeNetBox()
    outcome = NetBoxReporter(netbox).report(passing(expectations, reason="smoke"))

    assert outcome.status == ReportingStatus.SUCCEEDED
    assert outcome.skipped_targets == [] and outcome.errors == []
    assert netbox.fields == {
        i: {"twin_validation": "verified", "twin_last_run": "20261201t100000z-abcd1234"}
        for i in (1, 2, 3, 4)
    }
    assert [(t, i, k) for t, i, k, _ in netbox.journals] == [
        ("dcim.device", i, "success") for i in (1, 2, 3, 4)
    ]
    assert "Manual run: smoke" in netbox.journals[0][3]


def test_fail_journals_only_trigger_objects(expectations):
    netbox = FakeNetBox(objects={("ipam.ipaddress", 12)})
    run = failing(expectations, trigger=[event("ipam.ipaddress", 12)])
    outcome = NetBoxReporter(netbox).report(run)

    assert outcome.status == ReportingStatus.SUCCEEDED
    assert {f["twin_validation"] for f in netbox.fields.values()} == {"failed"}
    assert len(netbox.fields) == 4
    assert [(t, i, k) for t, i, k, _ in netbox.journals] == [("ipam.ipaddress", 12, "danger")]
    text = netbox.journals[0][3]
    assert "1/2 checks passed." in text
    assert "loopback_reachable r1 -> r2: 100% loss" in text
    assert "updated ipam.ipaddress:12 by operator" in text


def test_error_without_report_uses_run_error(expectations):
    netbox = FakeNetBox(device_ids=[1])
    run = make_run(expectations, error="fetch failed: no site", reason="manual")
    outcome = NetBoxReporter(netbox).report(run)

    assert outcome.status == ReportingStatus.SUCCEEDED
    assert netbox.fields[1]["twin_validation"] == "error"
    assert netbox.journals[0][2] == "warning"
    assert "Pipeline error: fetch failed: no site" in netbox.journals[0][3]


def test_error_report_keeps_measured_convergence(expectations):
    timed_out = ConvergenceResult(converged=False, duration_s=90, timed_out=True)
    report = ValidationReport.error("probe crashed", convergence=timed_out)
    text = journal_text(make_run(expectations, report=report), [])

    assert "Pipeline error: probe crashed" in text
    assert "BGP did not converge after 90.0s." in text


def test_deleted_trigger_falls_back_to_existing_scope_devices(expectations):
    netbox = FakeNetBox(device_ids=[1, 2])
    run = passing(expectations, trigger=[event("ipam.ipaddress", 99, "deleted")])
    outcome = NetBoxReporter(netbox).report(run)

    assert outcome.status == ReportingStatus.PARTIAL
    assert outcome.skipped_targets == ["ipam.ipaddress:99 not found"]
    assert [(t, i) for t, i, _, _ in netbox.journals] == [("dcim.device", 1), ("dcim.device", 2)]
    assert "no longer available: ipam.ipaddress:99 (deleted)" in netbox.journals[0][3]


def test_partially_deleted_trigger_keeps_remaining_targets(expectations):
    netbox = FakeNetBox(objects={("dcim.cable", 5)})
    trigger = [event("dcim.cable", 5), event("dcim.interface", 77, "deleted")]
    outcome = NetBoxReporter(netbox).report(passing(expectations, trigger=trigger))

    assert outcome.status == ReportingStatus.PARTIAL
    assert outcome.skipped_targets == ["dcim.interface:77 not found"]
    assert [(t, i) for t, i, _, _ in netbox.journals] == [("dcim.cable", 5)]


def test_event_without_id_is_skipped(expectations):
    netbox = FakeNetBox(device_ids=[1])
    outcome = NetBoxReporter(netbox).report(
        passing(expectations, trigger=[event("dcim.cable", None)])
    )

    assert outcome.status == ReportingStatus.PARTIAL
    assert outcome.skipped_targets == ["dcim.cable:? has no object id"]
    assert [(t, i) for t, i, _, _ in netbox.journals] == [("dcim.device", 1)]


def test_unsupported_object_type_is_skipped(expectations):
    netbox = FakeNetBox(device_ids=[1])
    outcome = NetBoxReporter(netbox).report(passing(expectations, trigger=[event("dcim.site", 3)]))

    assert outcome.skipped_targets == ["dcim.site:3 unsupported object type"]
    assert outcome.status == ReportingStatus.PARTIAL


def test_duplicate_trigger_objects_get_one_journal(expectations):
    netbox = FakeNetBox(objects={("ipam.ipaddress", 12)})
    trigger = [event("ipam.ipaddress", 12), event("ipam.ipaddress", 12)]
    NetBoxReporter(netbox).report(passing(expectations, trigger=trigger))

    assert len(netbox.journals) == 1


def test_device_deleted_before_update_is_skipped(expectations):
    netbox = FakeNetBox(device_ids=[1, 2])
    netbox.objects.discard(("dcim.device", 2))
    outcome = NetBoxReporter(netbox).report(passing(expectations, reason="manual"))

    assert outcome.status == ReportingStatus.PARTIAL
    assert "dcim.device:2 not found" in outcome.skipped_targets
    assert list(netbox.fields) == [1]


def test_unreachable_netbox_fails(expectations):
    down = NetBoxUnavailableError("cannot reach NetBox")
    netbox = FakeNetBox(failures={"devices": down, ("get", "ipam.ipaddress", 12): down})
    run = passing(expectations, trigger=[event("ipam.ipaddress", 12)])
    outcome = NetBoxReporter(netbox).report(run)

    assert outcome.status == ReportingStatus.FAILED
    assert outcome.errors == [
        "scope devices: cannot reach NetBox",
        "ipam.ipaddress:12: cannot reach NetBox",
    ]
    assert netbox.fields == {} and netbox.journals == []


def test_single_write_failure_is_partial(expectations):
    netbox = FakeNetBox(
        device_ids=[1, 2], failures={("journal", "dcim.device", 2): NetBoxUnavailableError("502")}
    )
    outcome = NetBoxReporter(netbox).report(passing(expectations, reason="manual"))

    assert outcome.status == ReportingStatus.PARTIAL
    assert outcome.errors == ["dcim.device:2: 502"]


def test_no_scope_and_no_trigger_is_partial(expectations):
    netbox = FakeNetBox(device_ids=[])
    outcome = NetBoxReporter(netbox, scope_tag="twin").report(passing(expectations))

    assert outcome.status == ReportingStatus.PARTIAL
    assert outcome.skipped_targets == ["no active device tagged 'twin'"]


class FakeSession:
    def __init__(self, status: int = 200, payload=None, exc: Exception | None = None) -> None:
        self.status = status
        self.payload = payload if payload is not None else {"id": 1}
        self.exc = exc
        self.calls: list[tuple[str, str, dict | None]] = []

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append((method, url, json))
        if self.exc:
            raise self.exc
        response = requests.Response()
        response.status_code = self.status
        response._content = (
            self.payload.encode() if isinstance(self.payload, str) else _dumps(self.payload)
        )
        response.url = url
        return response


def _dumps(payload) -> bytes:
    return json.dumps(payload).encode()


def client_with(session: FakeSession) -> NetBoxClient:
    api = pynetbox.api("http://netbox.test", token="nbt_key.secret")
    api.http_session = session
    return NetBoxClient(api)


def test_client_writes_custom_fields_and_journal():
    session = FakeSession()
    client = client_with(session)
    client.set_custom_fields(3, {"twin_validation": "verified"})
    client.add_journal("dcim.cable", 5, "success", "ok")

    assert session.calls == [
        (
            "PATCH",
            "http://netbox.test/api/dcim/devices/3/",
            {"custom_fields": {"twin_validation": "verified"}},
        ),
        (
            "POST",
            "http://netbox.test/api/extras/journal-entries/",
            {
                "assigned_object_type": "dcim.cable",
                "assigned_object_id": 5,
                "kind": "success",
                "comments": "ok",
            },
        ),
    ]


def test_client_get_object_uses_plugin_path():
    session = FakeSession()
    client_with(session).get_object("netbox_bgp.bgpsession", 8)

    assert session.calls[0][1] == "http://netbox.test/api/plugins/bgp/session/8/"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (404, ObjectNotFound),
        (401, ConfigurationError),
        (403, ConfigurationError),
        (503, NetBoxUnavailableError),
        (400, requests.HTTPError),
    ],
)
def test_client_classifies_status_codes(status, error):
    with pytest.raises(error):
        client_with(FakeSession(status=status)).get_object("dcim.device", 1)


def test_client_wraps_connection_errors():
    session = FakeSession(exc=requests.ConnectionError("refused"))
    with pytest.raises(NetBoxUnavailableError):
        client_with(session).add_journal("dcim.device", 1, "success", "ok")


def test_reporter_describes_bad_request(expectations):
    response = requests.Response()
    response.status_code = 400
    response._content = b'{"custom_fields": ["invalid choice"]}'
    bad = requests.HTTPError(response=response)
    netbox = FakeNetBox(device_ids=[1], failures={("fields", 1): bad})
    outcome = NetBoxReporter(netbox).report(passing(expectations, reason="manual"))

    assert outcome.status == ReportingStatus.PARTIAL
    assert outcome.errors == [
        'dcim.device:1: NetBox returned 400: {"custom_fields": ["invalid choice"]}'
    ]
